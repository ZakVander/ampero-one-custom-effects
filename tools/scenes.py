#!/usr/bin/env python3
"""Scenes and audio files of an Ampero One with the scene mode
(build_firmware.py --scenes), over USB-MIDI. Linux.

Usage:
  scenes.py gui              opens the page to edit them in the browser
  scenes.py status           what is stored, and how the player is doing
  scenes.py add FILE...      stores audio files [--mono] [--kbps N]
  scenes.py backup DIR       copies all the scene data to DIR

The Ampero Editor can be open at the same time.
gui writes all that is done in work/scenes-log/DATE.txt.
Needs ffmpeg with libopus to convert the files.
"""

import argparse
import json
import os
import secrets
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

VERSION = 22                     # arm/scenes/scenes.c
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "scenes.html")
LOGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work",
                    "scenes-log")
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

    def __init__(self, port):
        super().__init__(port)
        hello = self.request(0)
        if hello is None or hello[0] != VERSION:
            raise st.StoreError("La pedalera no responde con el modo de "
                                f"escenas (versión {VERSION})")

    def request(self, op, data=b"", timeout=2.0):
        """Reply, or None. Scene changes and writes are not repeated."""
        for _ in range(1 if op in (3, 5) else 3):
            if (r := self.send(op, data, timeout)) is not None:
                return r
        return None

    def check(self, op, data=b"", what="La pedalera no pudo hacerlo"):
        r = self.request(op, data)
        if not r or r[0] != 1:
            raise st.StoreError(what)
        return scene_probe.unpack7(r[1:])

    def state(self):
        r = self.request(0)
        if r is None:
            raise st.StoreError("La pedalera dejó de responder")
        return dict(scene=r[1], enabled=bool(r[2]), playing=bool(r[3]),
                    patch=r[4] << 7 | r[5], general=r[6], volume=r[7])

    def flash(self, addr):
        return self.check(2, number(addr, 4), "No se pudo leer la memoria")

    def read_sector(self, sector):
        addr = st.physical(sector)
        r = self.check(1, number(addr, 4), "No se pudo leer la memoria")
        if int.from_bytes(r[4:], "little") == 0:
            return b"\xff" * st.SECTOR
        data = b"".join(self.flash(addr + o)
                        for o in range(0, st.SECTOR, 256))
        if zlib.crc32(data) != int.from_bytes(r[:4], "little"):
            raise st.StoreError("Lectura dañada: vuelve a intentarlo")
        return data

    def read_end(self, sector, end):
        """The 256 bytes of a sector before end."""
        return self.flash(st.physical(sector) + end - 256)

    def write_sector(self, sector, data):
        assert len(data) == st.SECTOR
        st.physical(sector)
        piece = PIECE_SHARED if isinstance(
            getattr(self, "port", None), alsa_midi.SeqPort) else PIECE
        for _ in range(3):                  # if the data arrives damaged
            for o in range(0, st.SECTOR, piece):
                self.check(4, number(o, 2) + pack7(data[o:o + piece]),
                           "No se pudieron enviar los datos")
            r = self.request(5, number(sector, 2) +
                             number(zlib.crc32(data), 5), 60.0)
            if r == b"\1":
                return
            if r is None:
                raise st.StoreError("La pedalera dejó de responder al "
                                    f"escribir el sector {sector}")
            if r != b"\2":              # not damaged on the way: the flash
                raise st.StoreError("La pedalera no pudo escribir en su "
                                    "memoria: " + self.last_fault())
        raise st.StoreError("Los datos llegan dañados por el USB; la "
                            "pedalera no los ha escrito")

    def last_fault(self):
        r = self.check(8)
        f = st.FAULT.unpack_from(r, 4)
        return (f"{int.from_bytes(r[:4], 'little')} fallos, sector 0x"
                f"{f[1]:X}, paso {f[2]}, intento {f[3]}, intr {f[4]:X}, "
                f"sts0 {f[5]:X}, estado {f[6]:X}")

    def reload(self):
        self.check(6)

    def go_to(self, scene):
        self.check(3, bytes((scene,)), "Esa escena no está en uso en el "
                   "patch cargado")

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
            self.write("pedalera", "vuelve a responder")
            self.error = None
        names = dict(patch="patch", scene="escena", enabled="con escenas",
                     playing="audio sonando", general="volumen general",
                     volume="volumen de la escena")

        def show(k):
            v = state[k]
            if isinstance(v, bool):
                return f"{names[k]} {'sí' if v else 'no'}"
            return f"{names[k]} {v + 1 if k == 'patch' else v}"

        changes = [show(k) for k in names
                   if old is None or old[k] != state[k]]
        if changes:
            self.write("pedalera", ", ".join(changes))

    def failed(self, action, path, error):
        """The page reads all the time: the same error, only once."""
        if action or error != self.error:
            self.write("ERROR", f"{action or 'leer ' + path}: {error}")
        if not action:
            self.error = error


class App:
    """What the page asks for. One request at a time."""

    def __init__(self, link):
        self.link, self.lock = link, threading.Lock()
        self.store = st.Store(link)
        self.store.upgrade()
        self.progress = None

    def overview(self):
        self.store.refresh()
        used = sum(f.sectors for f in self.store.files if f)
        return dict(
            state=self.link.state(), patches=st.USER_PATCHES,
            total=st.FILE_SECTORS * st.SECTOR,
            used=used * st.SECTOR,
            files=[dict(id=i, name=f.name, seconds=f.seconds, size=f.size,
                        channels=f.channels, lost=self.store.lost(i))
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
                    exists=c is not None, volume=shown.volume, scenes=[
            dict(used=s.used, file=s.file, mono=s.mono, volume=s.volume,
                 times=s.times,
                 parameters=len(s.places()) - effects(s), effects=effects(s),
                 own=s.power_mask != 0,
                 modules=[name for m, name in enumerate(st.MODULES)
                          if (s.power & s.power_mask) >> m & 1])
            for i, s in enumerate(shown.scenes)])

    def save(self, slot, data):
        scenes = None if data is None else [
            (bool(s["used"]), None if s["file"] is None else int(s["file"]),
             bool(s["mono"]), int(s["volume"]), int(s["times"])) for s in data["scenes"]]
        self.store.set_config(slot, data and int(data["volume"]), scenes)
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
                return f"quitar las escenas del {patch}"
            return f"guardar el {patch}: volumen general {data['volume']}" + \
                "".join(f"; escena {i + 1}: " + (
                    "sin audio" if s["file"] is None else audio(s["file"])) +
                    f", {s['times']} {'vez' if s['times'] == 1 else 'veces'}"
                    f", volumen {s['volume']}" + ", mono" * bool(s["mono"])
                    for i, s in enumerate(data["scenes"]) if s["used"])
        if path == "/copy":
            return f"copiar la escena 0 a la {q['scene']} del {patch}"
        if path == "/scene":
            return f"ir a la escena {q['scene']}"
        if path == "/delete":
            return f"borrar {audio(q['id'])}"
        if path == "/add":
            return (f"convertir y cargar «{q['name']}», {len(body)} bytes, "
                    f"{'en mono' if q.get('mono') == '1' else 'como está'}"
                    f", calidad {q.get('kbps') or 'normal'}")
    except (KeyError, ValueError, TypeError, AttributeError):
        return f"petición incorrecta {path}"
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
                    self.reply(200, f.read(), "text/html")
            else:
                self.reply(404, {"error": "Abre la dirección que muestra la "
                                          "terminal"})

        def do_POST(self):
            # Only the page knows the token: other sites cannot ask.
            if self.headers.get("X-Token") != token:
                return self.reply(403, {"error": "Recarga la página"})
            url = urllib.parse.urlsplit(self.path)
            q = {k: v[0] for k, v in
                 urllib.parse.parse_qs(url.query).items()}
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_UPLOAD:
                return self.reply(413, {"error": "Archivo demasiado grande"})
            body = self.rfile.read(size)
            if url.path == "/progress":
                return self.reply(200, {"progress": app.progress})
            if url.path == "/log":          # clicks and messages of the page
                journal.write("página", body[:2000].decode("utf-8",
                                                           "replace"))
                return self.reply(200, {})
            what = start = None
            try:
                with app.lock:
                    what, start = describe(app, url.path, q, body), time.time()
                    if what:
                        journal.write("acción", f"empieza: {what}")
                    result = self.run(url.path, q, body)
                    if what:
                        journal.write(
                            "acción", f"hecho en {time.time() - start:.1f} s: "
                            + what.split(":")[0])
                    state = result.get("state", result)
                    if "enabled" in state:
                        journal.pedal(state)
                self.reply(200, result)
            except ConnectionError:         # the page has been closed
                self.close_connection = True
            except (st.StoreError, OSError) as e:
                journal.failed(what, url.path, str(e))
                self.reply(400, {"error": str(e)})
            except (KeyError, ValueError, TypeError) as e:
                journal.failed(what, url.path, repr(e))
                self.reply(400, {"error": f"Petición incorrecta: {e}"})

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
                app.store.copy_patch(int(q["slot"]), int(q["scene"]))
                return app.patch(int(q["slot"]))
            if path == "/scene":
                app.link.go_to(int(q["scene"]))
                return app.link.state()
            if path == "/delete":
                app.store.delete(int(q["id"]))
                return app.overview()
            if path == "/add":
                with tempfile.NamedTemporaryFile() as f:
                    f.write(body)
                    f.flush()
                    return app.add(q["name"], f.name, q.get("mono") == "1",
                                   int(q["kbps"]) if q.get("kbps") else None)
            raise ValueError(path)

    return Handler


def gui(link, browser=True):
    journal = Journal(LOGS)
    journal.write("programa", f"abierto, versión {VERSION}")
    app, token = App(link), secrets.token_urlsafe(16)
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 handler(app, token, journal))
    url = f"http://127.0.0.1:{server.server_port}/?token={token}"
    print(f"Abierto en {url}\nRegistro en {os.path.normpath(journal.path)}\n"
          "Ctrl+C para cerrar.", flush=True)
    if browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
        journal.write("programa", "cerrado")


def status(link):
    store, names, state = st.Store(link), link.names(), link.state()
    store.upgrade()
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
                  f"{'stereo' if f.channels == 2 else 'mono'}")
    for n, c in enumerate(store.configs()):
        if c:
            print(f"patch {n + 1} {names[n]}: scenes", ", ".join(
                str(i + 1) for i, s in enumerate(c.scenes) if s.used))


def backup(link, folder):
    os.makedirs(folder, exist_ok=True)
    total = 0
    for s in range(st.SECTORS):
        data = link.read_sector(s)
        if data.count(0xFF) != st.SECTOR:
            with open(os.path.join(folder, f"{s:03d}.bin"), "wb") as f:
                f.write(data)
            total += 1
    print(f"{total} sectors in {folder}")


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gui")
    g.add_argument("--no-browser", action="store_true")
    sub.add_parser("status")
    a = sub.add_parser("add")
    a.add_argument("files", nargs="+")
    a.add_argument("--mono", action="store_true")
    a.add_argument("--kbps", type=int, choices=range(8, 129), metavar="N")
    b = sub.add_parser("backup")
    b.add_argument("folder")
    a = p.parse_args()
    card = scene_probe.find_card()
    port = scene_probe.midi_port(card[0]) if card else None
    if not port:
        sys.exit("error: pedal not found (is it connected over USB?)")
    midi = scene_probe.open_link(port)
    try:
        link = Link(midi)
        if a.cmd == "gui":
            gui(link, not a.no_browser)
        elif a.cmd == "status":
            status(link)
        elif a.cmd == "backup":
            backup(link, a.folder)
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
        midi.close()


if __name__ == "__main__":
    main()
