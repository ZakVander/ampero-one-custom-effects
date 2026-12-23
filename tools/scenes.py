#!/usr/bin/env python3
"""Scenes and audio files of an Ampero One with the scene mode
(build_firmware.py --scenes), over USB-MIDI. Linux and Windows.

Usage:
  scenes.py gui              opens the page to edit them in the browser
  scenes.py check            tests the connection; it only reads
  scenes.py status           what is stored, and how the player is doing
  scenes.py add FILE...      stores audio files [--mono] [--kbps N]
  scenes.py backup FILE      saves all the patches, scenes and audio in a file
  scenes.py restore FILE     puts them back [--audio: only the missing audio]

On Linux, the Ampero Editor can be open at the same time.
gui writes all that is done in work/scenes-log/DATE.txt.
Needs ffmpeg with libopus to convert the files.
"""

import argparse
import contextlib
import dataclasses
import json
import locale
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import alsa_midi
import scene_probe
import scene_store as st
import winmm_midi

VERSION = 35                     # arm/scenes/scenes.c
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "scenes.html")
LOGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work",
                    "scenes-log")
COPIES = os.path.join(os.path.dirname(LOGS), "scenes-copies")
THEME = os.path.join(os.path.dirname(LOGS), "scenes-theme.txt")
USER_PATCHES, RECORD = 0x778000, 0x22C
# Bytes per upload message. The pedal takes 256 bytes per USB packet, 192 of
# MIDI: messages from 208 bytes on arrive damaged. This makes 144.
# Data bytes in each message. Through the ALSA sequencer, Linux cuts the
# messages in pieces of 32 bytes, and from 80 on they often arrive damaged;
# 14 bytes of data make a message of 32.
PIECE, PIECE_SHARED = 112, 14
MAX_UPLOAD = 200 << 20


def pack7(data):
    """As pack7 in arm/scenes/scenes.c."""
    out = bytearray()
    for i in range(0, len(data), 7):
        part = data[i:i + 7]
        out.append(sum((b >> 7) << j for j, b in enumerate(part)))
        out += bytes(b & 0x7F for b in part)
    return bytes(out)


def number(value, n):
    return bytes(value >> 7 * i & 0x7F for i in reversed(range(n)))


class Link(scene_probe.Link):
    """The pedal, for scene_store.Store."""

    heard = 0.0                 # when the last reply came
    pattern = scene_probe.CARD  # name of its port, on Windows

    def __init__(self, port):
        super().__init__(port)
        hello = self.request(0)
        if hello is None or hello[0] != VERSION:
            raise st.StoreError("The pedal does not reply with the scene mode "
                                f"(version {VERSION})")

    def request(self, op, data=b"", timeout=2.0):
        """Reply, or None. Scene changes and writes are not repeated."""
        for _ in range(1 if op in (3, 5, 14) else 3):
            if (r := self.send(op, data, timeout)) is not None:
                self.heard = time.monotonic()
                return r
        return None

    def connect_again(self):
        """After a restart of the pedal, which leaves our port connected to
        nothing. Returns 0 if the pedal is not there."""
        if isinstance(self.port, winmm_midi.WinPort):
            self.port.close()           # only one can be open
            self.pending = b""
            address = winmm_midi.find_port(self.pattern)
            if address is None:
                return False
            self.port = winmm_midi.WinPort(address)
            return True
        if not isinstance(self.port, alsa_midi.SeqPort):
            return scene_probe.find_card() is not None
        address = alsa_midi.find_port(scene_probe.CARD)
        if address is None:
            return False
        old, self.port = self.port, alsa_midi.SeqPort(address)
        self.pending = b""
        old.close()
        return True

    def check(self, op, data=b"", what="The pedal could not do it"):
        r = self.request(op, data)
        if not r or r[0] != 1:
            raise st.StoreError(what)
        return scene_probe.unpack7(r[1:])

    def state(self):
        r = self.request(0)
        if r is None:
            raise st.StoreError("The pedal stopped replying")
        return dict(scene=r[1], enabled=bool(r[2]), playing=bool(r[3]),
                    patch=r[4] << 7 | r[5], general=r[6], volume=r[7],
                    monitor_off=len(r) > 8 and bool(r[8]))

    def flash(self, addr):
        return self.check(2, number(addr, 4), "Could not read the memory")

    def read_sector(self, sector):
        addr = st.physical(sector)
        r = self.check(1, number(addr, 4), "Could not read the memory")
        if int.from_bytes(r[4:], "little") == 0:
            return b"\xff" * st.SECTOR
        data = b"".join(self.flash(addr + o)
                        for o in range(0, st.SECTOR, 256))
        if zlib.crc32(data) != int.from_bytes(r[:4], "little"):
            raise st.StoreError("Damaged read: try again")
        return data

    def sector_crc(self, sector):
        r = self.check(1, number(st.physical(sector), 4),
                       "Could not read the memory")
        return int.from_bytes(r[:4], "little")

    def patch(self, slot):
        """The stored patch, as it is in the flash."""
        at, end = slot * RECORD, (slot + 1) * RECORD
        first = at - at % 256
        return b"".join(self.flash(USER_PATCHES + a) for a in range(
            first, end, 256))[at - first:end - first]

    def read_end(self, sector, end):
        """The 256 bytes of a sector before end."""
        return self.flash(st.physical(sector) + end - 256)

    def write_sector(self, sector, data):
        st.physical(sector)
        self._write(5, sector, data)

    def patch_area(self):
        """The sectors with all the user patches."""
        return b"".join(self.flash(USER_PATCHES + a) for a in range(
            0, st.PATCH_SECTORS * st.SECTOR, 256))

    def write_patch_sector(self, n, data):
        """Load the patch again (load_patch) after the last one."""
        self._write(14, n, data)

    def load_patch(self):
        self.check(15)

    def _write(self, op, sector, data):
        assert len(data) == st.SECTOR
        port = getattr(self, "port", None)
        piece = PIECE_SHARED if isinstance(port, alsa_midi.SeqPort) else PIECE
        for _ in range(3):                  # if the data arrives damaged
            for o in range(0, st.SECTOR, piece):
                self.check(4, number(o, 2) + pack7(data[o:o + piece]),
                           "Could not send the data")
            r = self.request(op, number(sector, 2) +
                             number(zlib.crc32(data), 5), 60.0)
            if r == b"\1":
                return
            if r is None:
                raise st.StoreError("The pedal stopped replying while "
                                    f"writing sector {sector}" +
                                    " of the patches" * (op == 14))
            if isinstance(port, winmm_midi.WinPort):
                piece = PIECE_SHARED    # in case Windows cuts them too
            if r != b"\2":              # not damaged on the way: the flash
                raise st.StoreError("The pedal could not write to its "
                                    "memory: " + self.last_fault())
        raise st.StoreError("The data arrives damaged over USB; the "
                            "pedal has not written it")

    def last_fault(self):
        r = self.check(8)
        f = st.FAULT.unpack_from(r, 4)
        return (f"{int.from_bytes(r[:4], 'little')} fallos, sector 0x"
                f"{f[1]:X}, paso {f[2]}, intento {f[3]}, intr {f[4]:X}, "
                f"sts0 {f[5]:X}, estado {f[6]:X}")

    def reload(self):
        self.check(6)

    def set_monitor(self, off):
        """MONITOR ON or OFF (docs/direct-monitor.md)."""
        self.check(16, bytes((1 if off else 0,)), "The pedal could not "
                   "change the monitor")

    def go_to(self, scene):
        self.check(3, bytes((scene,)), "That scene is not in use in the "
                   "loaded patch")

    def name(self, slot):
        """Name of a user patch."""
        name = self.flash(USER_PATCHES + slot * RECORD)[:16]
        return name.split(b"\0")[0].split(b"\xff")[0].decode(
            "latin1").strip()

    def names(self):
        return [self.name(n) for n in range(st.USER_PATCHES)]

    def player(self):
        r = self.check(7)
        return [int.from_bytes(r[i:i + 4], "little") for i in (0, 4, 8, 12)]


class Journal:
    """Text file with all that is done, one per day. An action is written
    before doing it and again when it ends: if the pedal hangs, the last line
    tells what was being done."""

    def __init__(self, folder):
        self.folder, self.lock = folder, threading.Lock()
        self.state = self.error = None

    @property
    def path(self):
        return os.path.join(self.folder, time.strftime("%Y-%m-%d") + ".txt")

    def write(self, who, text):
        now = time.time()
        text = "".join(c if c.isprintable() else " " for c in text)
        line = (f"{time.strftime('%H:%M:%S', time.localtime(now))}."
                f"{int(now * 1000) % 1000:03d}  {who:<8}  {text}\n")
        with self.lock:
            if self.folder is None:
                return
            try:
                os.makedirs(self.folder, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError as e:            # the page goes on without it
                print(f"warning: no log: {e}", file=sys.stderr)
                self.folder = None

    def pedal(self, state):
        """What has changed on the pedal since the last time."""
        old, self.state = self.state, state
        if self.error:
            self.write("pedal", "replies again")
            self.error = None
        names = dict(patch="patch", scene="scene", enabled="with scenes",
                     playing="audio playing", general="general volume",
                     volume="scene volume")

        def show(k):
            v = state[k]
            if isinstance(v, bool):
                return f"{names[k]} {'yes' if v else 'no'}"
            return f"{names[k]} {v + 1 if k == 'patch' else v}"

        changes = [show(k) for k in names
                   if old is None or old[k] != state[k]]
        if changes:
            self.write("pedal", ", ".join(changes))

    def failed(self, action, path, error):
        """The page reads all the time: the same error, only once."""
        if action or error != self.error:
            self.write("ERROR", f"{action or 'read ' + path}: {error}")
        if not action:
            self.error = error


def notify(text):
    """A notice on the desktop that stays until it is closed."""
    try:
        subprocess.run(["notify-send", "-u", "critical", "-a", "Ampero One",
                        "Ampero One", text], timeout=5, check=False,
                       stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        pass                            # the page tells it too


class Guard:
    """Notices that the pedal no longer replies, with the page hidden too."""
    EVERY = 4.0                         # seconds

    def __init__(self, app, journal, tell=notify):
        self.app, self.journal, self.tell = app, journal, tell
        self.trouble = None     # or dict(frozen, since): what /alive tells
        self.last = time.time()         # when it last replied

    def look(self):
        link = self.app.link
        with self.app.lock:
            quiet = time.monotonic() - link.heard
            try:
                if quiet >= self.EVERY or self.trouble:
                    link.state()
                    quiet = 0
                there = replies = True
            except (st.StoreError, OSError):
                replies = False
                try:
                    there = link.connect_again()
                except OSError:
                    there = False
        if replies:
            self.last = time.time() - quiet
            if self.trouble:
                self.journal.write("pedal", "REPLIES AGAIN")
            self.trouble = None
            return
        if self.trouble and self.trouble["frozen"] == there:
            return
        since = time.strftime("%H:%M:%S", time.localtime(self.last))
        self.journal.write("pedal", (
            "NOT REPLYING" if there else "OFF OR DISCONNECTED") +
            f", last reply at {since}, last state "
            f"{self.journal.state}")
        first, self.trouble = not self.trouble, dict(frozen=there, since=since)
        if there and first:
            self.tell("The pedal has stopped replying. It may have "
                      f"frozen (last reply: {since}).")

    def run(self):
        while True:
            time.sleep(self.EVERY)
            try:
                self.look()
            except Exception as e:      # it must not stop watching
                self.journal.write("ERROR", f"watching the pedal: {e!r}")


@contextlib.contextmanager
def temporary(data=None):
    """Path of a temporary file, closed: Windows does not let anyone open
    again a NamedTemporaryFile that is still open."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "file")
        if data is not None:
            with open(path, "wb") as f:
                f.write(data)
        yield path


class App:
    """What the page asks for. One request at a time."""

    def __init__(self, link, copies=None):
        self.link, self.lock = link, threading.Lock()
        self.copies = copies        # folder for what a restore replaces
        self.theme = None           # file with the colours of the page
        self.store = st.Store(link)
        self.progress = self.guard = None

    def overview(self):
        self.store.refresh()
        used = sum(f.sectors for f in self.store.files if f)
        return dict(
            state=self.link.state(), patches=st.USER_PATCHES,
            total=st.FILE_SECTORS * st.SECTOR,
            used=used * st.SECTOR,
            files=[dict(id=i, name=f.name, seconds=f.seconds, size=f.size,
                        channels=f.channels, lost=self.store.lost(i),
                        erased_by=f.erased_by)
                   for i, f in enumerate(self.store.files) if f])

    def watch(self, slot):
        """What can change outside the page: SAVE, footswitches, editor."""
        return dict(state=self.link.state(), mark=self.store.mark(slot))

    def patch(self, slot):
        mark = self.store.mark(slot)        # before: a change is not missed
        c = self.store.config(slot)
        shown = c or st.Config()

        def effects(s):
            return sum(p == st.THE_EFFECT for _, p in s.places())

        return dict(mark=mark, name=self.link.name(slot),
                    exists=c is not None, volume=shown.volume,
                    balance=shown.balance,
                    master=dataclasses.asdict(shown.master), scenes=[
            dict(used=s.used, file=s.file, mono=s.mono, volume=s.volume,
                 times=s.times, lowpass=s.lowpass, cutoff=s.cutoff,
                 highpass=s.highpass, high_cutoff=s.high_cutoff,
                 parameters=len(s.places()) - effects(s) - s.own_order
                 - s.own_pedal - s.own_quick, effects=effects(s),
                 order=s.own_order, pedal=s.own_pedal > 0,
                 quick=s.own_quick > 0,
                 own=s.power_mask != 0,
                 modules=[name for m, name in enumerate(st.MODULES)
                          if (s.power & s.power_mask) >> m & 1])
            for i, s in enumerate(shown.scenes)])

    def save(self, slot, data):
        scenes = None if data is None else [
            (bool(s["used"]), None if s["file"] is None else int(s["file"]),
             bool(s["mono"]), int(s["volume"]), int(s["times"]),
             bool(s["lowpass"]), int(s["cutoff"]),
             bool(s["highpass"]), int(s["high_cutoff"])) for s in data["scenes"]]
        self.store.set_config(slot, data and int(data["volume"]), scenes,
                              data and int(data["balance"]),
                              data and filters_of(data["master"]))
        return self.patch(slot)

    def add(self, name, path, mono, kbps):
        audio = st.convert(path, mono, kbps)

        def progress(done, total):
            self.progress = done / total

        try:
            index = self.store.add(name, audio, progress)
        finally:
            self.progress = None
        return dict(id=index, channels=audio.channels, gain=audio.gain,
                    almost_mono=audio.channels == 2 and audio.side < -15)

    def backup(self):
        """(contents of the file, summary)"""
        with temporary() as path:
            try:
                n = st.save_copy(self.store, path, self._progress)
            finally:
                self.progress = None
            with open(path, "rb") as g:
                return g.read(), n

    def restore(self, path, scenes):
        try:
            if scenes:
                st.read_copy(path)          # first, that it is a copy
                keep_copy(self.store, self.copies, self._progress)
            return st.restore_copy(self.store, path, scenes, self._progress)
        finally:
            self.progress = None

    def _progress(self, done, total):
        self.progress = done / total


def filters_of(d):
    return st.Master(bool(d["highpass"]), int(d["high_cutoff"]),
                     bool(d["lowpass"]), int(d["cutoff"]), bool(d["mono"]))


def filters_text(d):
    return f", high-pass {d['high_cutoff']} Hz" * bool(
        d["highpass"]) + f", low-pass {d['cutoff']} Hz" * bool(
        d["lowpass"])


def read_theme(path):
    try:
        with open(path, encoding="ascii") as f:
            return re.fullmatch(r"[a-z]{1,20}", f.read().strip())[0]
    except (OSError, TypeError, ValueError):    # None: not chosen yet
        return ""


def keep_copy(store, folder, progress):
    """What there is in the pedal, before a restore. Returns its path."""
    if folder is None:
        return None
    try:
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime(
            "before-restore-%Y-%m-%d-%H%M%S.scenes"))
        st.save_copy(store, path, progress)
        return path
    except OSError as e:
        raise st.StoreError("Could not save a copy of what there is first "
                            f"({e.strerror}). Nothing has been changed") \
            from None


def describe(app, path, q, body):
    """The actions, in words; None for what the page only reads."""
    def audio(i):
        files = app.store.files
        f = files[int(i)] if 0 <= int(i) < len(files) else None
        return f"«{f.name}»" if f else f"audio {i}"

    try:
        patch = f"patch {int(q['slot']) + 1}" if "slot" in q else ""
        if path == "/save":
            data = json.loads(body)
            if data is None:
                return f"remove the scenes of {patch}"
            b = data["balance"]
            return f"save {patch}: general volume {data['volume']}" + \
                (f", balance {abs(b)} to the {'right' if b > 0 else 'left'}"
                 if b else "") + filters_text(data["master"]) + \
                ", all in mono" * bool(data["master"]["mono"]) + \
                "".join(f"; scene {i + 1}: " + (
                    "no audio" if s["file"] is None else audio(s["file"])) +
                    f", {s['times']} {'time' if s['times'] == 1 else 'times'}"
                    f", volume {s['volume']}" + ", mono" * bool(s["mono"])
                    + filters_text(s)
                    for i, s in enumerate(data["scenes"]) if s["used"])
        if path == "/copy":
            return (f"copy scene {q['source']} to {q['scene']} "
                    f"of {patch}")
        if path == "/scene":
            return f"go to scene {q['scene']}"
        if path == "/monitor":
            return ("turn off" if q.get("off") == "1" else "turn on") + \
                " the monitor"
        if path == "/delete":
            return f"delete {audio(q['id'])}"
        if path == "/backup":
            return "save a copy to a file"
        if path == "/restore":
            return ("restore a copy, " + ("patches, scenes and audio files" if
                    q.get("scenes") == "1" else "only the missing audio files"))
        if path == "/add":
            return (f"convert and load «{q['name']}», {len(body)} bytes, "
                    f"{'in mono' if q.get('mono') == '1' else 'as it is'}"
                    f", quality {q.get('kbps') or 'normal'}")
    except (KeyError, ValueError, TypeError, AttributeError):
        return f"bad request {path}"
    return None


def handler(app, token, journal=None):
    journal = journal or Journal(None)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, code, data, kind="application/json"):
            body = data if isinstance(data, bytes) else json.dumps(
                data).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            q = urllib.parse.parse_qs(url.query)
            if url.path == "/" and q.get("token") == [token]:
                with open(PAGE, "rb") as f:
                    self.reply(200, f.read().replace(
                        b'data-theme=""', b'data-theme="%s"' %
                        read_theme(app.theme).encode(), 1), "text/html")
            else:
                self.reply(404, {"error": "Open the address that the "
                                          "terminal shows"})

        def do_POST(self):
            # Only the page knows the token: other sites cannot ask.
            if self.headers.get("X-Token") != token:
                return self.reply(403, {"error": "Reload the page"})
            url = urllib.parse.urlsplit(self.path)
            q = {k: v[0] for k, v in
                 urllib.parse.parse_qs(url.query).items()}
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_UPLOAD:
                return self.reply(413, {"error": "File too big"})
            body = self.rfile.read(size)
            if url.path == "/theme":
                if app.theme and re.fullmatch(r"[a-z]{1,20}", q.get("id", "")):
                    try:
                        with open(app.theme, "w", encoding="ascii") as f:
                            f.write(q["id"])
                    except OSError:         # only the colours: they are not kept
                        pass
                return self.reply(200, {})
            if url.path == "/progress":
                return self.reply(200, {"progress": app.progress})
            if url.path == "/alive":        # without waiting for the pedal
                return self.reply(200, {
                    "trouble": app.guard and app.guard.trouble})
            if url.path == "/log":          # clicks and messages of the page
                journal.write("page", body[:2000].decode("utf-8",
                                                           "replace"))
                return self.reply(200, {})
            what = start = None
            try:
                with app.lock:
                    what, start = describe(app, url.path, q, body), time.time()
                    if what:
                        journal.write("action", f"starts: {what}")
                    result = self.run(url.path, q, body)
                    if what:
                        journal.write(
                            "action", f"done in {time.time() - start:.1f} s: "
                            + what.split(":")[0])
                    state = {} if isinstance(result, bytes) else \
                        result.get("state", result)
                    if "enabled" in state:
                        journal.pedal(state)
                self.reply(200, result, "application/zip" if isinstance(
                    result, bytes) else "application/json")
            except ConnectionError:         # the page has been closed
                self.close_connection = True
            except (st.StoreError, OSError) as e:
                journal.failed(what, url.path, str(e))
                self.reply(400, {"error": str(e)})
            except (KeyError, ValueError, TypeError) as e:
                journal.failed(what, url.path, repr(e))
                self.reply(400, {"error": f"Bad request: {e}"})

        def run(self, path, q, body):
            if path == "/overview":
                return app.overview()
            if path == "/state":
                return app.link.state()
            if path == "/watch":
                return app.watch(int(q["slot"]))
            if path == "/patch":
                return app.patch(int(q["slot"]))
            if path == "/save":
                return app.save(int(q["slot"]), json.loads(body))
            if path == "/copy":
                app.store.copy_effects(int(q["slot"]), int(q["scene"]),
                                       int(q["source"]))
                return app.patch(int(q["slot"]))
            if path == "/scene":
                app.link.go_to(int(q["scene"]))
                return app.link.state()
            if path == "/monitor":
                app.link.set_monitor(q["off"] == "1")
                return app.link.state()
            if path == "/delete":
                app.store.delete(int(q["id"]))
                return app.overview()
            if path == "/backup":
                data, (patches, files, lost) = app.backup()
                journal.write("copy", f"{patches} patches, "
                              f"{files} audio files" + "; missing: " * bool(lost) +
                              ", ".join(lost))
                return data
            if path == "/restore":
                with temporary(body) as name:
                    return app.restore(name, q.get("scenes") == "1")
            if path == "/add":
                with temporary(body) as name:
                    return app.add(q["name"], name, q.get("mono") == "1",
                                   int(q["kbps"]) if q.get("kbps") else None)
            raise ValueError(path)

    return Handler


def gui(link, browser=True):
    journal = Journal(LOGS)
    journal.write("program", f"opened, version {VERSION}")
    app, token = App(link, COPIES), secrets.token_urlsafe(16)
    app.theme = THEME
    app.guard = Guard(app, journal)
    threading.Thread(target=app.guard.run, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 handler(app, token, journal))
    url = f"http://127.0.0.1:{server.server_port}/?token={token}"
    print(f"Open at {url}\nLog in {os.path.normpath(journal.path)}\n"
          "Ctrl+C to close.", flush=True)
    if browser:
        # With a language that is not installed, Chromium browsers cannot read
        # files whose path has accents.
        try:
            locale.setlocale(locale.LC_ALL, "")
        except locale.Error:
            os.environ["LC_ALL"] = "C.UTF-8"
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
        journal.write("program", "closed")


def check(link):
    """Tests the connection. It only sends requests that read: state, name of
    the patches and contents of the flash."""
    state = link.state()
    n = state["patch"]
    name = f" {link.name(n)}" if n < st.USER_PATCHES else ""
    print(f"scene mode {VERSION}, patch {n + 1}{name}, "
          f"scene {state['scene']}")
    times = []
    for _ in range(200):
        start = time.perf_counter()
        link.state()
        times.append(1000 * (time.perf_counter() - start))
    times.sort()
    print(f"200 requests: {times[100]:.1f} ms each, the slowest "
          f"{times[-1]:.1f} ms")
    start, bad = time.perf_counter(), 0
    sectors = [st.DIRECTORY, *range(st.CONFIGS, st.CONFIGS + 19)]
    for sector in sectors:
        try:
            link.read_sector(sector)        # it compares the CRC
        except st.StoreError as e:
            bad += 1
            print(f"sector {sector}: {e}")
    print(f"{len(sectors)} sectors read in "
          f"{time.perf_counter() - start:.1f} s, {bad} with errors")
    print("result:", "NOT right" if bad else
          "the connection works. Nothing has been written")
    return not bad


def status(link):
    store, names, state = st.Store(link), link.names(), link.state()
    print(f"patch {state['patch'] + 1}, scene {state['scene']}, "
          f"{'playing' if state['playing'] else 'not playing'}")
    cycles, gaps, count, ms = link.player()
    print(f"slowest frame {cycles} cycles, {gaps} blocks without data")
    for f in store.faults():
        print(f"flash fault at 0x{f['addr']:X}: {st.FAULT_STEPS[f['step']]}, "
              f"{'try ' + str(f['tries']) if f['tries'] else 'not written'}, "
              f"intr {f['intr']:X} sts0 {f['sts0']:X} "
              f"status {f['status']:X}")
    for step, sp, frame, *_ in store.hangs():
        print(f"hang: stage {step}, pc 0x{frame[6]:X}, lr 0x{frame[5]:X}, "
              f"sp 0x{sp:X}")
    for i, f in enumerate(store.files):
        if f:
            print(f"file {i}: {f.name}, {f.seconds:.1f} s, {f.size} bytes, "
                  f"{'stereo' if f.channels == 2 else 'mono'}, sectors "
                  + " + ".join(f"{s}-{s + n - 1}" for s, n in f.pieces)
                  + ", LOST" * store.lost(i))
    for n, c in enumerate(store.configs()):
        if c:
            print(f"patch {n + 1} {names[n]}: scenes", ", ".join(
                str(i + 1) for i, s in enumerate(c.scenes) if s.used))


def show_progress(done, total):
    print(f"\r{100 * done // total} %", end="", flush=True)


def backup(link, path):
    if os.path.exists(path):
        raise st.StoreError(f"{path} already exists")
    part = path + ".part"
    try:
        patches, files, lost = st.save_copy(st.Store(link), part,
                                            show_progress)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)
    print(f"\r{path}: {patches} patches with their scenes, {files} audio files")
    if lost:
        print("not saved, they are not in the pedal any more:",
              ", ".join(lost))


def restore(link, path, scenes):
    store = st.Store(link)
    if scenes:
        st.read_copy(path)
        print("\rwhat there was is in", keep_copy(store, COPIES,
                                                  show_progress))
    r = st.restore_copy(store, path, scenes, show_progress)
    print("\raudio files written:", ", ".join(r["files"]) or "none")
    if scenes:
        print("patches that were not as in the copy, written:",
              ", ".join(r["patches"]) or "none")
        print("patches with scenes:", ", ".join(r["scenes"]) or "none")


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    if sys.platform == "win32":
        p.add_argument("--midi", metavar="NAME", help="name of the MIDI port "
                       "of the pedal, or part of it, if it is not found")
        # A name the console cannot show must not stop the program.
        sys.stdout.reconfigure(errors="replace")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gui")
    g.add_argument("--no-browser", action="store_true")
    sub.add_parser("check")
    sub.add_parser("status")
    a = sub.add_parser("add")
    a.add_argument("files", nargs="+")
    a.add_argument("--mono", action="store_true")
    a.add_argument("--kbps", type=int, choices=range(8, 129), metavar="N")
    b = sub.add_parser("backup")
    b.add_argument("file")
    b = sub.add_parser("restore")
    b.add_argument("file")
    b.add_argument("--audio", action="store_true")
    a = p.parse_args()
    if getattr(a, "midi", None):
        Link.pattern = re.compile(re.escape(a.midi), re.I)
    link, midi = None, scene_probe.open_pedal(Link.pattern)
    try:
        link = Link(midi)
        if a.cmd == "check":
            if not check(link):
                sys.exit(1)
        elif a.cmd == "gui":
            gui(link, not a.no_browser)
        elif a.cmd == "status":
            status(link)
        elif a.cmd == "backup":
            backup(link, a.file)
        elif a.cmd == "restore":
            restore(link, a.file, not a.audio)
        else:
            store = st.Store(link)
            for path in a.files:
                audio = st.convert(path, a.mono, a.kbps)
                name = os.path.splitext(os.path.basename(path))[0]
                print(f"file {store.add(name, audio)}: {name}, "
                      f"{len(audio.data)} bytes, gain {audio.gain:+.1f} dB")
    except (st.StoreError, OSError) as e:
        sys.exit(f"error: {e}")
    finally:
        (link.port if link else midi).close()   # a new one if it reconnected


if __name__ == "__main__":
    main()
