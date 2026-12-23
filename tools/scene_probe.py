#!/usr/bin/env python3
"""Scene change probe: simulates scenes on an Ampero One with the OFFICIAL
or the custom firmware, over USB-MIDI and USB audio. Nothing is flashed.

It only sends control changes that the firmware already handles
(FUN_000064ac; docs/scenes.md): CC 48-56 turn the 9 modules on or off and
CC 16-21 move the 3 quick-access knobs. They change the patch being edited,
not the stored one: reload the patch to undo them, and do not press SAVE.

Usage (Linux, pedal connected over USB):
  scene_probe.py list
  scene_probe.py scenes --a FX1,DLY --b AMP,RVB [--times 8] [--every 3]
  scene_probe.py scenes --a FX1 --b FX1,DLY --knob 1:10:80
  scene_probe.py audio [--level -20]
  scene_probe.py flash [--save DIR]

scenes: alternates between scene A and scene B. Every module named in A or
  B is turned on in the scenes that name it and off in the other; the rest
  are not touched. --knob K:a:b also moves quick-access knob K (1-3) to a
  in scene A and to b in scene B. It ends in scene A.
audio: plays a test signal (tones and sweep) through the pedal's USB input,
  the path the scene player would use.

flash: only with the scene firmware (build_firmware.py --scenes).
  Checks that the flash gaps meant for the audio are empty (all 0xFF). It
  only reads. --save DIR writes the sectors that are not empty to DIR.

The pedal does not answer the control changes: it mutes its own messages while it handles one
received over MIDI (FUN_0002b24c), so the result is judged by ear.

--dry-run shows the messages without a pedal.
"""
import argparse
import array
import errno
import glob
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
import zlib

import alsa_midi
import winmm_midi

MODULES = ("FX1", "FX2", "AMP", "NR", "CAB", "EQ", "FX3", "DLY", "RVB")
CC_MODULE = 0x30
CC_KNOB = 0x10                  # knob k: CC 16+2k high part, 17+2k low part
RATE = 44100
CARD = re.compile(r"ampero|hotone|mp80", re.I)


# Flash gaps (docs/scenes.md): name, first and last address + 1.
GAPS = (("A", 0x56F000, 0x660000), ("B", 0x70E000, 0x778000),
        ("C", 0x786000, 0x7F0000))
SECTOR, CHUNK = 4096, 256
FACTORY_PATCHES = 0x700000      # starts with the name of the first one
HEADER = bytes((0xF0, 0x21, 0x25, 0x7F, 0x4D, 0x50, 0x2D, 0x50))
SCENES = bytes((0x7E, 0x53, 0x43))      # arm/scenes/scenes.c


def find_card(path="/proc/asound/cards"):
    """(number, description) of the pedal's sound card, or None."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    for m in re.finditer(r"^ *(\d+) \[.*\n.*$", text, re.M):
        if CARD.search(m[0]):
            return int(m[1]), " ".join(m[0].split())
    return None


def midi_port(card):
    ports = sorted(glob.glob(f"/dev/snd/midiC{card}D*"))
    return ports[0] if ports else None


def modules(text):
    names = [t.strip().upper() for t in text.split(",") if t.strip()]
    bad = [n for n in names if n not in MODULES]
    if bad:
        raise argparse.ArgumentTypeError(
            f"unknown module {', '.join(bad)} (valid: {', '.join(MODULES)})")
    return set(names)


def knob(text):
    m = re.fullmatch(r"([1-3]):(\d+):(\d+)", text)
    if not m or max(int(m[2]), int(m[3])) > 100:
        raise argparse.ArgumentTypeError("expected K:a:b, K 1-3, values 0-100")
    return int(m[1]) - 1, int(m[2]), int(m[3])


def scene_messages(on, touched, knobs, which, channel):
    """Control changes of a scene; which: 0 = A, 1 = B."""
    status = 0xB0 | (channel - 1)
    out = [bytes((status, CC_MODULE + i, 127 if name in on else 0))
           for i, name in enumerate(MODULES) if name in touched]
    for k, *values in knobs:
        v = values[which]
        out.append(bytes((status, CC_KNOB + 2 * k, v >> 7)))
        out.append(bytes((status, CC_KNOB + 2 * k + 1, v & 0x7F)))
    return out


def open_link(port):
    """MIDI port of the pedal, shared with other programs if possible."""
    address = alsa_midi.find_port(CARD)
    if address:
        try:
            return alsa_midi.SeqPort(address)
        except (OSError, AttributeError):       # no libasound, or no access
            pass
    return open_port(port, None)


def open_pedal(pattern=CARD):
    """MIDI port of the pedal, on Linux or Windows; ends if it is not
    there. pattern: the name of the port, on Windows."""
    if sys.platform == "win32":
        address = winmm_midi.find_port(pattern)
        if address is None:
            inputs, outputs = winmm_midi.ports()
            sys.exit("error: pedal not found (is it connected over USB?)\n"
                     f"MIDI inputs: {', '.join(inputs) or 'none'}\n"
                     f"MIDI outputs: {', '.join(outputs) or 'none'}\n"
                     "If one of them is the pedal, give its name with --midi")
        try:
            return winmm_midi.WinPort(address)
        except OSError as e:
            sys.exit(f"error: {e}")
    card = find_card()
    port = midi_port(card[0]) if card else None
    if not port:
        sys.exit("error: pedal not found (is it connected over USB?)")
    return open_link(port)


def open_port(port, flags):
    """Opens it for this program alone; flags None: a RawPort."""
    try:
        return (alsa_midi.RawPort(port) if flags is None else
                os.open(port, flags))
    except OSError as e:
        if e.errno == errno.EBUSY:
            sys.exit(f"error: {port} is in use by another program; close "
                     "the Ampero Editor and try again")
        sys.exit(f"error: cannot open {port}: {e.strerror}")


def unpack7(data):
    """Inverse of pack7 in arm/scenes/scenes.c."""
    out = bytearray()
    for i in range(0, len(data), 8):
        top, *low = data[i:i + 8]
        out += bytes(b | (top >> j & 1) << 7 for j, b in enumerate(low))
    return bytes(out)


class Link:
    """Requests to the test scene firmware over a MIDI port."""

    def __init__(self, port):
        self.port, self.pending = port, b""

    def ask(self, op, addr=None, timeout=1.0):
        """Data of the reply, or None if there is none."""
        return self.send(op, b"" if addr is None else bytes(
            addr >> s & 0x7F for s in (21, 14, 7, 0)), timeout)

    def send(self, op, data, timeout):
        """The same, with any data (7-bit bytes)."""
        tag = SCENES + bytes((op,))
        self.port.send(HEADER + b"\x11" + tag + data + b"\xf7")
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            self.pending += self.port.receive(left)
            while (stop := self.pending.find(b"\xf7")) >= 0:
                message = self.pending[:stop]
                self.pending = self.pending[stop + 1:]
                message = message[max(message.rfind(b"\xf0"), 0):]
                if message.startswith(HEADER + b"\x12" + tag):
                    return message[len(HEADER) + 1 + len(tag):]
        return None

    def read(self, op, addr):
        """Reply of a flash read; a second try if it is lost."""
        for _ in range(2):
            r = self.ask(op, addr)
            if r:
                if r[0] != 1:
                    raise IOError(f"the pedal cannot read 0x{addr:X}")
                return unpack7(r[1:])
        raise IOError(f"no reply when reading 0x{addr:X}")

    def summary(self, addr):
        """(CRC-32, bytes other than 0xFF) of a sector."""
        r = self.read(1, addr)
        return int.from_bytes(r[:4], "little"), int.from_bytes(r[4:], "little")

    def sector(self, addr):
        return b"".join(self.read(2, a)
                        for a in range(addr, addr + SECTOR, CHUNK))


def ranges(sectors):
    """[(first, end)] of consecutive sectors."""
    out = []
    for a in sectors:
        if out and out[-1][1] == a:
            out[-1][1] = a + SECTOR
        else:
            out.append([a, a + SECTOR])
    return out


def check_gaps(link, save=None):
    """Prints the state of the gaps; True if they are all empty."""
    hello = link.ask(0)
    if hello is None:
        sys.exit("error: the pedal does not answer; this needs the firmware "
                 "built with --scenes")
    if hello[0] < 2:
        sys.exit("error: test firmware 1 hangs when reading the flash; "
                 "install a newer one")
    print(f"test firmware {hello[0]}, scene {hello[1]}, scene mode "
          f"{'on' if hello[2] else 'off'} in this patch")
    # Known contents: the reads are real.
    first = link.sector(FACTORY_PATCHES)
    crc, used = link.summary(FACTORY_PATCHES)
    if (crc, used) != (zlib.crc32(first), SECTOR - first.count(0xFF)) or \
            not used:
        sys.exit("error: the two ways of reading the flash do not match")
    print("factory patch 1:", first[:16].split(b"\0")[0].decode("latin1"))
    empty = True
    for name, start, end in GAPS:
        busy = {a: n for a in range(start, end, SECTOR)
                if (n := link.summary(a)[1])}
        total = (end - start) // SECTOR
        print(f"gap {name} 0x{start:X}-0x{end:X}: "
              + ("empty" if not busy else
                 f"{len(busy)} of {total} sectors NOT empty"), flush=True)
        for a, b in ranges(busy):
            n = sum(v for k, v in busy.items() if a <= k < b)
            print(f"  0x{a:X}-0x{b:X}: {n} bytes written; starts with "
                  f"{link.read(2, a)[:16].hex(' ')}")
        if busy and save:
            os.makedirs(save, exist_ok=True)
            for a in busy:
                with open(os.path.join(save, f"{a:06X}.bin"), "wb") as f:
                    f.write(link.sector(a))
        empty &= not busy
    print("result:", "all the gaps are empty" if empty else
          "some gaps are in use")
    return empty


def run_flash(a, port):
    midi = open_link(port)
    try:
        return 0 if check_gaps(Link(midi), a.save) else 1
    except IOError as e:
        sys.exit(f"error: {e}")
    finally:
        midi.close()


def run_scenes(a, port):
    touched = a.a | a.b
    if not touched and not a.knob:
        sys.exit("error: name some module in --a or --b, or use --knob")
    scenes = [scene_messages(on, touched, a.knob, i, a.channel)
              for i, on in enumerate((a.a, a.b))]
    if a.dry_run:
        for name, msgs in zip("AB", scenes):
            print(f"scene {name}:", " | ".join(m.hex(" ") for m in msgs))
        return
    fd = open_port(port, os.O_WRONLY)
    try:
        for n in range(2 * a.times):
            which = (n + 1) % 2             # B, A, B, A...: ends in A
            start = time.monotonic()
            for m in scenes[which]:
                os.write(fd, m)
                time.sleep(a.gap / 1000)
            print(f"{n + 1:3d}  scene {'AB'[which]}", flush=True)
            time.sleep(max(0.0, a.every - (time.monotonic() - start)))
    except KeyboardInterrupt:
        for m in scenes[0]:
            os.write(fd, m)
        print("\nstopped, in scene A")
    finally:
        os.close(fd)
    print("Reload the patch to leave it as it was.")


def test_signal(level_db):
    """16-bit mono: 220, 440 and 1000 Hz tones, and a 60 Hz-15 kHz sweep."""
    amp = 32767 * 10 ** (level_db / 20)
    out = array.array("h")

    def part(seconds, phase):
        n, fade = int(seconds * RATE), RATE // 100
        for i in range(n):
            g = min(1.0, i / fade, (n - 1 - i) / fade)
            out.append(round(amp * g * math.sin(phase(i / RATE))))
        out.extend([0] * (RATE // 2))

    for f in (220, 440, 1000):
        part(1.5, lambda t, f=f: 2 * math.pi * f * t)
    f0, f1, dur = 60.0, 15000.0, 8.0
    k = math.log(f1 / f0)
    part(dur, lambda t: 2 * math.pi * f0 * dur / k *
         (math.exp(t * k / dur) - 1))
    return out


def pipewire_sink():
    """Name of the pedal's output in PipeWire, or None."""
    if not (shutil.which("pw-cli") and shutil.which("pw-play")):
        return None
    out = subprocess.run(["pw-cli", "ls", "Node"], capture_output=True,
                         text=True).stdout
    for name in re.findall(r'node\.name = "(alsa_output[^"]*)"', out):
        if CARD.search(name):
            return name
    return None


def run_audio(a, card):
    mono = test_signal(a.level)
    stereo = array.array("h", [0]) * (2 * len(mono))
    stereo[0::2] = stereo[1::2] = mono
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "probe.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(stereo.tobytes())
        sink = pipewire_sink()
        cmd = (["pw-play", "--target", sink, path] if sink else
               ["aplay", "-q", "-D", f"plughw:{card}", path])
        print(f"{len(mono) / RATE:.1f} s at {a.level} dBFS:", " ".join(cmd))
        if a.dry_run:
            return
        if not shutil.which(cmd[0]):
            sys.exit(f"error: {cmd[0]} is missing")
        if subprocess.run(cmd).returncode:
            sys.exit("error: could not play; if the device is busy, close "
                     "the programs that use the pedal's audio")


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="shows whether the pedal is found")
    s = sub.add_parser("scenes", help="alternates between two scenes")
    s.add_argument("--a", type=modules, default=set(), metavar="MODULES")
    s.add_argument("--b", type=modules, default=set(), metavar="MODULES")
    s.add_argument("--knob", type=knob, action="append", default=[],
                   metavar="K:a:b")
    s.add_argument("--times", type=int, default=8, help="A/B rounds")
    s.add_argument("--every", type=float, default=3.0, help="seconds")
    s.add_argument("--gap", type=float, default=1.0,
                   help="ms between messages")
    s.add_argument("--channel", type=int, default=1, choices=range(1, 17),
                   metavar="1-16")
    p = sub.add_parser("audio", help="plays the test signal")
    p.add_argument("--level", type=float, default=-20.0, help="dBFS")
    f = sub.add_parser("flash", help="checks that the flash gaps are empty")
    f.add_argument("--save", metavar="DIR",
                   help="keep the sectors that are not empty")
    for q in (s, p):
        q.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.cmd == "audio" and a.level > 0:
        ap.error("--level must be 0 or lower")
    card = find_card()
    port = midi_port(card[0]) if card else None
    if a.cmd == "list":
        print(f"card: {card[1]}\nMIDI: {port}" if card else
              "pedal not found")
        return 0 if card and port else 1
    dry_run = getattr(a, "dry_run", False)
    if not dry_run and not card:
        sys.exit("error: pedal not found (is it connected over USB?)")
    if a.cmd == "audio":
        run_audio(a, card[0] if card else "?")
        return 0
    if not dry_run and not port:
        sys.exit("error: the pedal has no MIDI port")
    if a.cmd == "flash":
        return run_flash(a, port)
    run_scenes(a, port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
