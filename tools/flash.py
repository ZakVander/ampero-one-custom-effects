#!/usr/bin/env python3
"""Installs a firmware in an Ampero One from Linux, without the editor.

Usage:
  flash.py check             only greets the pedal: nothing is written
  flash.py install FILE      installs the firmware, after asking

The pedal has to be in update mode: hold footswitches 2 and CTRL and the
MENU/VALUE knob, connect the power and then the USB cable. Close the Ampero
Editor and scenes.py. If it is cut halfway the pedal stays in update mode:
run it again.

The pedal asks for a key that is in the Ampero Editor: it is read from the
one installed here (--editor, by default the one in Wine).

Protocol: docs/update-protocol.md.
"""

import argparse
import fcntl
import glob
import hashlib
import os
import re
import select
import struct
import sys
import time

import fwtool

VENDOR, UPDATE, NORMAL = "84ef", "0020", "001f"
EDITOR = "~/.wine/drive_c/Program Files/Hotone/Ampero Editor/" \
    "Ampero Editor.exe"
# The pedal takes 256 bytes per USB packet: 64 events of 3 MIDI bytes. The
# kernel puts more in each one if they are written together.
CHUNK = 192
DRAIN = 0x40045731              # SNDRV_RAWMIDI_IOCTL_DRAIN
TRIES = 3
# Section of the file and number the pedal knows it by, in order.
SECTIONS = (("arm", 0), ("models", 1), ("presets", 2), ("sharc", 0x10))
KEY_HASH = "d96fb3f8b27fd68b0a9b2f59d61d34991f855dfc33c923e16e8a7993fdcdb478"
ORDER_HASH = "ccd2e1ddeb30a7b5b31cbd65cb35e3695fde51638d295d9d1338cd3bba1e4dbe"
END = bytes.fromhex("21257f4d502d501200000502")


class FlashError(Exception):
    """The text is shown to the user."""


# --- Messages, without F0 and F7 ---

def nibbles(data):
    out = bytearray(2 * len(data))
    out[::2] = bytes(b >> 4 for b in data)
    out[1::2] = bytes(b & 15 for b in data)
    return bytes(out)


def hello():
    return b"\x7e\x48\x01"


def describe(fw):
    """Version of the file."""
    kind = b"V" if struct.unpack_from("<H", fw, 8)[0] == 3 else b"B"
    return b"\x7e\x48\x0b\x01" + kind + bytes(
        fw[i] + 0x30 for i in (0x0B, 0x0A, 0x21))


def open_section(number):
    return b"\x7e\x48\x7f" + bytes((number,))


def start(size, packets):
    return b"\x7e\x48\x02" + nibbles(struct.pack(">2I", size, packets))


def packet(data, size, n):
    """Packet n (from 0) of a section; size: data bytes in each one."""
    part = nibbles(data[n * size:(n + 1) * size]).ljust(2 * size, b"\x0f")
    return b"\x7e\x48\x04" + bytes((n % 128,)) + part + nibbles(
        bytes((sum(part) & 0xFF,)))


def close_section():
    return b"\x7e\x48\x05\x7b"


def ask_challenge():
    return b"\x7e\x48\x07"


def answer(challenge, order, key):
    if len(challenge) != 8:
        raise FlashError("La pedalera pidió una clave de otro tipo")
    out = bytearray()
    for i, b in enumerate(challenge):
        b ^= 0xFF
        for k in range(8):
            b ^= key[order[k * i]] ^ 0xFF
        out.append(b)
    return b"\x7e\x48\x08" + nibbles(out) + key


# --- File, key and port ---

def load(path):
    """The firmware, once checked as the editor does, and more."""
    with open(path, "rb") as f:
        fw = f.read()
    if len(fw) < 0x50 or fw[:4] != b"FRMW":
        raise FlashError("Ese archivo no es un firmware de Hotone")
    if fw[0x10:0x20].rstrip(b"\0") != b"Ampero One":
        raise FlashError("Ese firmware es de otro modelo")
    if struct.unpack_from("<I", fw, 4)[0] != len(fw) - 0x30:
        raise FlashError("El archivo está incompleto")
    if fw[0x0E] != fwtool.compute_checksum(fw):
        raise FlashError("El archivo está dañado")
    at = 0x50
    for _, offset, size in fwtool.sections(fw):
        if offset != at or not size:
            raise FlashError("Las partes del archivo no son las esperadas")
        at += size
    if at != len(fw):
        raise FlashError("Las partes del archivo no son las esperadas")
    return fw


def parts(fw):
    """[(number, name, data)] in the order in which they are sent."""
    found = {n: fw[o:o + s] for n, o, s in fwtool.sections(fw)}
    return [(number, name, found[name]) for name, number in SECTIONS]


def read_key(path):
    """(order, key) from the program of the editor."""
    try:
        with open(os.path.expanduser(path), "rb") as f:
            data = f.read()
    except OSError:
        raise FlashError("No encuentro el Ampero Editor instalado: indica "
                         "dónde está su .exe con --editor") from None
    for m in re.finditer(rb"[0-9A-Za-z]{128}(?=\0)", data):
        order = data[m.start() - 0x70:m.start() - 0x30]
        if hashlib.sha256(m[0]).hexdigest() == KEY_HASH and \
                hashlib.sha256(order).hexdigest() == ORDER_HASH:
            return order, m[0]
    raise FlashError("Ese Ampero Editor es de otra versión: no encuentro "
                     "la clave")


def find(root="/sys/bus/usb/devices"):
    """MIDI device of the pedal in update mode."""
    normal = False
    for d in glob.glob(os.path.join(root, "*")):
        try:
            with open(os.path.join(d, "idVendor")) as f, \
                    open(os.path.join(d, "idProduct")) as g:
                ids = f.read().strip(), g.read().strip()
        except OSError:
            continue
        if ids == (VENDOR, UPDATE):
            midi = glob.glob(os.path.join(d, "*", "sound", "card*",
                                          "midiC*D*"))
            if not midi:
                raise FlashError("Linux ve la pedalera en modo de "
                                 "actualización, pero sin puerto MIDI")
            return "/dev/snd/" + os.path.basename(min(midi))
        normal |= ids == (VENDOR, NORMAL)
    if normal:
        raise FlashError("La pedalera está encendida en modo normal. "
                         "Apágala, mantén 2 + CTRL + MENU/VALUE y conéctala")
    raise FlashError("No encuentro la pedalera en modo de actualización")


class Port:
    """Raw MIDI, in pieces that the pedal can take."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR)
        self.pending = bytearray()

    def send(self, message):
        for i in range(0, len(message), CHUNK):
            part = message[i:i + CHUNK]
            while part:
                part = part[os.write(self.fd, part):]
            fcntl.ioctl(self.fd, DRAIN, struct.pack("i", 0))

    def receive(self, seconds):
        """A whole message, or None."""
        limit = time.monotonic() + seconds
        while True:
            end = self.pending.find(0xF7)
            if end >= 0:
                m = bytes(self.pending[:end + 1])
                del self.pending[:end + 1]
                at = m.rfind(0xF0)
                if at >= 0:
                    return m[at:]
                continue
            left = limit - time.monotonic()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                return None
            data = os.read(self.fd, 4096)
            if not data:
                raise FlashError("La pedalera se desconectó")
            # Real time messages can be anywhere.
            self.pending += bytes(b for b in data if b < 0xF8)

    def close(self):
        os.close(self.fd)


# --- Steps ---

class Flasher:
    def __init__(self, port, timeout=5.0, slow=60.0, pause=0.2):
        self.port = port
        self.timeout, self.slow, self.pause = timeout, slow, pause
        self.repeated = 0

    def ask(self, message, timeout=None):
        """Sends a message; the reply without F0 and F7, or None."""
        while self.port.receive(0):             # late replies
            pass
        self.port.send(b"\xf0" + message + b"\xf7")
        limit = time.monotonic() + (timeout or self.timeout)
        while (left := limit - time.monotonic()) > 0:
            r = self.port.receive(left)
            if r and r[1:3] == b"\x7e\x48":
                return r[1:-1]
        return None

    def confirm(self, message, what, timeout=None):
        if self.ask(message, timeout) != b"\x7e\x48\x03\x7f":
            raise FlashError(f"La pedalera no aceptó {what}")

    def hello(self):
        """dict(name, version, size): size, data bytes per packet."""
        for _ in range(TRIES):
            r = self.ask(hello())
            if r:
                break
        else:
            raise FlashError("La pedalera no responde")
        if len(r) < 0x17 or any(b > 15 for b in r[0x15:0x17]):
            raise FlashError("Respuesta desconocida: " + r.hex(" "))
        size = r[0x15] << 4 | r[0x16]
        if not size:
            raise FlashError("Respuesta desconocida: " + r.hex(" "))
        return dict(name=r[3:0x13].split(b"\0")[0].decode("latin1"),
                    version=(r[0x13], r[0x14]), size=size, raw=r)

    def send_packet(self, message, where):
        for k in range(TRIES + 1):
            r = self.ask(message)
            if r == b"\x7e\x48\x03\x7f":
                return
            self.repeated += 1
        raise FlashError(f"La pedalera dejó de aceptar datos en {where}")

    def install(self, fw, key, progress=lambda done, total, name: None):
        size = self.hello()["size"]
        sections = parts(fw)
        counts = [-(-len(data) // size) for _, _, data in sections]
        done = 0
        for (number, name, data), count in zip(sections, counts):
            self.port.send(b"\xf0" + describe(fw) + b"\xf7")
            time.sleep(self.pause)
            r = self.ask(open_section(number), self.slow)
            if not r or r[2] != 0x7F:
                raise FlashError(f"La pedalera no abrió la parte {name}")
            self.confirm(start(len(data), count), f"la parte {name}",
                         self.slow)
            for n in range(count):
                self.send_packet(packet(data, size, n),
                                 f"{name}, paquete {n + 1} de {count}")
                done += 1
                progress(done, sum(counts), name)
            self.confirm(close_section(), f"el final de la parte {name}",
                         self.slow)
        r = self.ask(ask_challenge(), self.slow)
        if not r or r[2] != 7 or any(b > 15 for b in r[3:]):
            raise FlashError("La pedalera no pidió la clave final")
        n = r[3:]
        challenge = bytes(a << 4 | b for a, b in zip(n[::2], n[1::2]))
        self.confirm(answer(challenge, *key), "la clave final", self.slow)
        for _ in range(2):              # as the editor does
            self.port.send(b"\xf0" + END + b"\xf7")
            time.sleep(self.pause)


BAR = 40
PARTS = {"arm": "programa", "models": "modelos", "presets": "presets",
         "sharc": "sonido"}


def show(done, total, name, state={}):
    now = time.monotonic()
    if done == 1:
        state["start"] = state["last"] = now
    if now - state["last"] < 0.5 and done != total:
        return
    state["last"] = now
    left = (now - state["start"]) / done * (total - done)
    full = BAR * done // total
    print(f"\r[{'█' * full}{'░' * (BAR - full)}] {100 * done / total:5.1f} %  "
          f"{PARTS[name]:8}  quedan {left // 60:.0f}:{left % 60:02.0f} ",
          end="", flush=True)


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    i = sub.add_parser("install")
    i.add_argument("file")
    i.add_argument("--editor", default=EDITOR, metavar="EXE")
    a = p.parse_args()
    port = None
    try:
        if a.cmd == "install":          # all of it before touching the pedal
            fw, key = load(a.file), read_key(a.editor)
        port = Port(find())
        flasher = Flasher(port)
        info = flasher.hello()
        print(f"{info['name']}: versión {info['version']}, paquetes de "
              f"{info['size']} bytes")
        if a.cmd == "check":
            print("respuesta:", info["raw"].hex(" "))
            print("No se escribió nada.")
            return
        print(f"Archivo: {a.file}\nSHA-256: {hashlib.sha256(fw).hexdigest()}")
        print("Guarda antes tus patches con el editor. No desconectes nada "
              "hasta que termine.")
        if input("Escribe SI para instalarlo: ").strip().upper() not in (
                "SI", "SÍ"):
            print("No se instaló nada.")
            return
        flasher.install(fw, key, show)
        print(f"\nListo ({flasher.repeated} paquetes repetidos). Apaga la "
              "pedalera y vuelve a encenderla.")
    except (FlashError, OSError) as e:
        sys.exit(f"\nerror: {e}")
    except KeyboardInterrupt:
        sys.exit("\nInterrumpido. Si ya había empezado, la pedalera sigue en "
                 "modo de actualización: instálalo otra vez.")
    finally:
        if port:
            port.close()


if __name__ == "__main__":
    main()
