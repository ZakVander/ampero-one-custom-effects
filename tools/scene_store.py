#!/usr/bin/env python3
"""Data of the scene mode as the pedal stores it (arm/scenes/scenes.c), and
conversion of audio files to Opus. Used by scenes.py.

The free gaps of the flash are seen as one space of 4 KB sectors: sector 25
has the directory of audio files, 188-190 the copy that makes SAVE safe and
its notes, 191-240 the scenes of the user patches (2 KB each), and the rest
the files."""

import array
import math
import os
import re
import struct
import subprocess
import tempfile
import zlib
from dataclasses import dataclass, field, replace

SECTOR = 4096
GAPS = ((0x56F000, 241), (0x70E000, 106))
SECTORS = sum(n for _, n in GAPS)
DIRECTORY = 25
COPY, MARKS, FAULTS = 188, 189, 190     # scenes.c
CONFIGS, CONFIG_SECTORS = 191, 50       # scenes, 2 patches per sector
# The second gap is inside a section of the firmware file: updating the
# firmware may erase it. It is the last one to be filled.
UNSAFE = GAPS[0][1]
FILE_RUNS = ((0, DIRECTORY), (DIRECTORY + 1, COPY - DIRECTORY - 1),
             (UNSAFE, SECTORS - UNSAFE))
# Version 5 used another gap too, after the user patches: a factory reset
# erases it. The pedal only lets it be erased.
OLD_GAP = (0x786000, 106)
OLD_CONFIGS, OLD_SECTORS = 403, 453
FILE_SECTORS = sum(n for _, n in FILE_RUNS)
USER_PATCHES = 99

FILE = struct.Struct("<4s3IHBB40s")
FILE_MAGIC, FILE_SIZE, FILES = b"ASCF", 64, 64

FAULT = struct.Struct("<4s8I")
FAULT_STEPS = ("", "read", "write enable", "erase", "wait for erase",
               "program", "wait for program", "read back", "power cut")

CONFIG_MAGIC, CONFIG_SIZE = b"ASC3", 2048
PER_SECTOR = SECTOR // CONFIG_SIZE
SCENES, VALUES = 16, 1876
THE_EFFECT = 15                 # in a value, instead of a parameter
USED, MONO = 1, 2
MODULES = ("FX1", "FX2", "AMP", "NR", "CAB", "EQ", "FX3", "DLY", "RVB")

RATE = 44100
FRAME = 960
MAX_PACKET = 1275
MAX_SECONDS = 120
KBPS = {1: 24, 2: 40}           # default bit rate: mono, stereo
LOUDNESS = -23.0                # LUFS all the files are brought to
PEAK = -1.0                     # dBFS, not exceeded
VOLUME = 70                     # 70 and 70 play the file as it is
MOST_TIMES = 32                 # an audio sounds, at most


class StoreError(Exception):
    """Something the user can solve; the text is shown to them."""


def physical(sector):
    """Flash address of a sector of the store."""
    for start, n in (*GAPS, OLD_GAP):
        if 0 <= sector < n:
            return start + sector * SECTOR
        sector -= n
    raise ValueError("sector out of the store")


@dataclass
class File:
    name: str
    sector: int
    size: int                   # bytes
    samples: int
    skip: int
    channels: int

    @property
    def sectors(self):
        return -(-self.size // SECTOR)

    @property
    def seconds(self):
        return self.samples / RATE

    def pack(self):
        name = self.name.encode()[:39].decode(errors="ignore").encode()
        data = FILE.pack(FILE_MAGIC, self.sector, self.size, self.samples,
                         self.skip, self.channels, 0, name)
        return data + struct.pack("<I", zlib.crc32(data))


def unpack_file(data):
    """File, or None if the entry is empty or damaged."""
    magic, sector, size, samples, skip, channels, _, name = \
        FILE.unpack_from(data)
    if magic != FILE_MAGIC or \
            struct.unpack_from("<I", data, 60)[0] != zlib.crc32(data[:60]):
        return None
    return File(name.split(b"\0")[0].decode(errors="replace"), sector, size,
                samples, skip, channels)


@dataclass
class Scene:
    used: bool = False
    file: int | None = None     # index in the directory
    mono: bool = False
    volume: int = VOLUME
    power_mask: int = 0         # modules with their own state in the scene
    power: int = 0
    values: bytes = b""         # what is not as in the patch (scenes.c)
    times: int = 1              # the audio sounds; 0: it does not

    def places(self):
        """[(module, parameter or THE_EFFECT)] of its values."""
        out, start = [], True
        for b in self.values:
            if start:
                out.append((b >> 4, b & 15))
                start = False
            else:
                start = b < 0x80
        return out


@dataclass
class Config:
    volume: int = VOLUME
    scenes: list = field(
        default_factory=lambda: [Scene() for _ in range(SCENES)])

    def pack(self):
        data = struct.pack("<4sBBH", CONFIG_MAGIC, self.volume, 0, 0)
        for s in self.scenes:
            data += struct.pack(
                "<4B3H", s.used * USED | s.mono * MONO,
                0 if s.file is None else s.file + 1, s.volume,
                0 if s.times == 1 else s.times + 1,     # 0: as before 22
                s.power_mask, s.power, len(s.values))
        data += b"".join(s.values for s in self.scenes)
        if len(data) > CONFIG_SIZE - 4:
            raise ValueError("the scenes do not fit")
        data = data.ljust(CONFIG_SIZE - 4, b"\0")
        return data + struct.pack("<I", zlib.crc32(data))


def unpack_config(data):
    """Config, or None if the patch has no scenes."""
    magic, volume = struct.unpack_from("<4sB", data)
    if magic != CONFIG_MAGIC or zlib.crc32(data[:-4]) != \
            struct.unpack_from("<I", data, CONFIG_SIZE - 4)[0]:
        return None
    scenes, at = [], 8 + 10 * SCENES
    for i in range(SCENES):
        flags, file, level, times, mask, power, n = struct.unpack_from(
            "<4B3H", data, 8 + 10 * i)
        scenes.append(Scene(bool(flags & USED), file - 1 if file else None,
                            bool(flags & MONO), level, mask, power,
                            data[at:at + n], times - 1 if times else 1))
        at += n
    return Config(volume, scenes)


class Store:
    """Scenes and files of a pedal. The link gives read_sector(sector),
    write_sector(sector, data) and reload()."""

    def __init__(self, link):
        self.link = link
        self.refresh()

    def refresh(self):
        data = self.link.read_sector(DIRECTORY)
        self.files = [unpack_file(data[i:i + FILE_SIZE])
                      for i in range(0, SECTOR, FILE_SIZE)]

    def upgrade(self):
        """Moves what version 5 stored elsewhere; True if there was any. A
        cut leaves everything in one of the two places."""
        moved = False
        for i, f in enumerate(self.files):
            if f and not any(a <= f.sector and f.sector + f.sectors <= a + n
                             for a, n in FILE_RUNS):
                data = b"".join(self.link.read_sector(f.sector + k)
                                for k in range(f.sectors))
                self.files[i] = None
                try:
                    to = self._room(f.sectors)
                finally:
                    self.files[i] = f
                for k in range(f.sectors):
                    self.link.write_sector(
                        to + k, data[k * SECTOR:(k + 1) * SECTOR])
                self.files[i] = replace(f, sector=to)
                self._write_directory()
                moved = True
        for sector in range(OLD_CONFIGS, OLD_SECTORS):
            data = self.link.read_sector(sector)
            if data == b"\xff" * SECTOR:
                continue
            for k, a in enumerate(range(0, SECTOR, CONFIG_SIZE)):
                slot = (sector - OLD_CONFIGS) * PER_SECTOR + k
                old = data[a:a + CONFIG_SIZE]
                if slot < USER_PATCHES and unpack_config(old) and \
                        self.config(slot) is None:
                    self._write_config(slot, old)
                    moved = True
            # After storing them in the new place.
            self.link.write_sector(sector, b"\xff" * SECTOR)
        if moved:
            self.link.reload()
        return moved

    def lost(self, index):
        """The firmware update has erased the file."""
        f = self.files[index]
        return f.sector >= UNSAFE and \
            self.link.read_sector(f.sector) == b"\xff" * SECTOR

    def hangs(self):
        """[(stage, sp, frame, state, stack)] noted by the watchdog."""
        data, out = self.link.read_sector(FAULTS), []
        for a in range(0, SECTOR, 256):
            v = struct.unpack_from("<64I", data, a)
            if v[0] == 0x32484353 and v[63] == zlib.crc32(data[a:a + 252]):
                out.append((v[1], v[2], v[3:11], v[11:21], v[21:63]))
        return out

    def faults(self):
        """Failures of the flash the pedal has noted, from the oldest."""
        data, out = self.link.read_sector(FAULTS), []
        for a in range(0, SECTOR, 256):
            f = FAULT.unpack_from(data, a)
            if f[0] == b"SCF2" and f[-1] == zlib.crc32(data[a:a + 32]):
                out.append(dict(zip(("addr", "step", "tries", "intr", "sts0",
                                     "status", "time"), f[1:-1])))
        return out

    def config(self, slot):
        """Scenes of a user patch (0-98) as they are in the pedal now."""
        data = self.link.read_sector(CONFIGS + slot // PER_SECTOR)
        at = slot % PER_SECTOR * CONFIG_SIZE
        return unpack_config(data[at:at + CONFIG_SIZE])

    def mark(self, slot):
        """Changes when the stored scenes of the patch do; quick to read.
        It is their own CRC-32: with it inside, that of the sector is
        always the same."""
        end = (slot % PER_SECTOR + 1) * CONFIG_SIZE
        return self.link.read_end(CONFIGS + slot // PER_SECTOR, end)[-4:].hex()

    def _write_config(self, slot, new):
        sector = CONFIGS + slot // PER_SECTOR
        at = slot % PER_SECTOR * CONFIG_SIZE
        data = bytearray(self.link.read_sector(sector))
        data[at:at + CONFIG_SIZE] = new
        self.link.write_sector(sector, bytes(data))

    def configs(self):
        out = []
        for sector in range(CONFIGS, CONFIGS + CONFIG_SECTORS):
            data = self.link.read_sector(sector)
            out += [unpack_config(data[a:a + CONFIG_SIZE])
                    for a in range(0, SECTOR, CONFIG_SIZE)]
        return out[:USER_PATCHES]

    def set_config(self, slot, volume, scenes):
        """Changes what is chosen on the PC; what SAVE stored on the pedal
        (modules and parameters) stays. scenes: [(used, file, mono,
        volume[, times])], or None to remove the scenes of the patch."""
        if not 0 <= slot < USER_PATCHES:
            raise StoreError("Ese patch no existe")
        if scenes is None:
            new = b"\xff" * CONFIG_SIZE
        else:
            old = self.config(slot) or Config()
            for used, file, _, level, *times in scenes:
                if file is not None and not (0 <= file < FILES and
                                             self.files[file]):
                    raise StoreError("Ese audio ya no está en la pedalera")
                if not 0 <= level <= 100:
                    raise StoreError("El volumen va de 0 a 100")
                if times and not 0 <= times[0] <= MOST_TIMES:
                    raise StoreError("El audio puede sonar de 0 a "
                                     f"{MOST_TIMES} veces")
            if len(scenes) != SCENES or not 0 <= volume <= 100:
                raise StoreError("Datos de escenas incorrectos")
            new = replace(old, volume=volume, scenes=[
                replace(s, used=used, file=file, mono=mono, volume=level,
                        times=times[0] if times else s.times)
                for s, (used, file, mono, level, *times) in zip(old.scenes, scenes)
            ]).pack()
        self._write_config(slot, new)
        self.link.reload()

    def copy_patch(self, slot, scene):
        """Gives a scene (1-16) the effects of the stored patch, scene 0."""
        c = self.config(slot) if 0 <= slot < USER_PATCHES else None
        if c is None or not 1 <= scene <= SCENES:
            raise StoreError("Ese patch no tiene esa escena")
        c.scenes[scene - 1] = replace(c.scenes[scene - 1], power_mask=0,
                                      power=0, values=b"")
        self._write_config(slot, c.pack())
        self.link.reload()

    def free_runs(self):
        """[(first sector, sectors)] without files."""
        out = []
        files = sorted((f for f in self.files if f), key=lambda f: f.sector)
        for at, n in FILE_RUNS:
            end = at + n
            for f in files:
                if at <= f.sector < end:
                    if f.sector > at:
                        out.append((at, f.sector - at))
                    at = f.sector + f.sectors
            if at < end:
                out.append((at, end - at))
        return out

    def _room(self, sectors):
        """First sector of the best place: safe, and the smallest."""
        runs = [r for r in self.free_runs() if r[1] >= sectors]
        if not runs:
            raise StoreError("No queda un hueco suficiente para este audio")
        return min(runs, key=lambda r: (r[0] >= UNSAFE, r[1]))[0]

    def _write_directory(self):
        data = b"".join(f.pack() if f else b"\xff" * FILE_SIZE
                        for f in self.files)
        self.link.write_sector(DIRECTORY, data)

    def add(self, name, audio, progress=lambda done, total: None):
        """Stores an encoded file and returns its index."""
        self.refresh()
        if None not in self.files:
            raise StoreError("Ya hay 64 audios: borra alguno")
        file = File(name, 0, len(audio.data), audio.samples, audio.skip,
                    audio.channels)
        file.sector = self._room(file.sectors)
        for i in range(file.sectors):
            part = audio.data[i * SECTOR:(i + 1) * SECTOR]
            self.link.write_sector(file.sector + i,
                                   part.ljust(SECTOR, b"\xff"))
            progress(i + 1, file.sectors)
        # Last, so that a cut leaves no file that points nowhere.
        index = self.files.index(None)
        self.files[index] = file
        self._write_directory()
        return index

    def users(self, index):
        """Patches with a scene that plays the file."""
        return [n for n, c in enumerate(self.configs())
                if c and any(s.file == index for s in c.scenes)]

    def delete(self, index):
        self.refresh()
        if not (0 <= index < FILES and self.files[index]):
            raise StoreError("Ese audio ya no está en la pedalera")
        if users := self.users(index):
            raise StoreError("Lo usan escenas del patch " + ", ".join(
                str(n + 1) for n in users))
        self.files[index] = None
        self._write_directory()


# --- Conversion ---

@dataclass
class Audio:
    data: bytes                 # packets, each after its 16-bit length
    samples: int
    skip: int
    channels: int
    gain: float                 # dB applied
    side: float | None          # dB of the side below the mid


def ogg_packets(data):
    out, packet, i = [], b"", 0
    while i < len(data):
        if data[i:i + 4] != b"OggS":
            raise ValueError("not an Ogg stream")
        n = data[i + 26]
        j = i + 27 + n
        for size in data[i + 27:j]:
            packet += data[j:j + size]
            j += size
            if size < 255:
                out.append(packet)
                packet = b""
        i = j
    return out


def _ffmpeg(*args, stdin=None):
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args],
                           input=stdin, capture_output=True)
    except FileNotFoundError:
        raise StoreError("Falta el programa ffmpeg") from None
    if r.returncode:
        raise StoreError("ffmpeg no pudo convertir el audio: " +
                         r.stderr.decode(errors="replace").strip()[-200:])
    return r


def _level(samples):
    return 10 * math.log10(sum(v * v for v in samples) /
                           max(len(samples), 1) + 1e-9)


def convert(path, mono=False, kbps=None):
    """Audio of any file ffmpeg reads. The 44.1 kHz samples are encoded as
    if they were 48 kHz: the pedal plays them back at 44.1 kHz."""
    def decode(channels):
        # The encoder delay of the file is dropped; -t: one more second, to
        # know that it is too long.
        return _ffmpeg("-i", path, "-vn", "-t", str(MAX_SECONDS + 1), "-ac",
                       str(channels), "-ar", str(RATE), "-f", "s16le",
                       "-").stdout

    pcm = decode(2)
    v = array.array("h", pcm)
    if not v:
        raise StoreError("El archivo no tiene audio")
    if len(v) // 2 > MAX_SECONDS * RATE:
        raise StoreError("El audio dura más de 2 minutos")
    mid = _level([(a + b) / 2 for a, b in zip(v[::2], v[1::2])])
    side = _level([(a - b) / 2 for a, b in zip(v[::2], v[1::2])])
    channels = 1 if mono or side - mid < -50 else 2
    if channels == 1:
        pcm = array.array("h", ((a + b) // 2 for a, b in
                                zip(v[::2], v[1::2]))).tobytes()
    raw = ("-f", "s16le", "-ar", str(RATE), "-ac", str(channels), "-i", "-")
    text = _ffmpeg(*raw, "-af", "ebur128=peak=true", "-f", "null", "-",
                   stdin=pcm).stderr.decode(errors="replace")
    text = text[text.rindex("Summary:"):]
    loudness, peak = (float(re.search(rf"{k}:\s+(-?[\d.]+|-inf)", text)[1])
                      for k in ("I", "Peak"))
    if channels == 1:
        loudness += 3.0         # it sounds through both outputs
    gain = 0.0 if loudness <= -69 else min(LOUDNESS - loudness, PEAK - peak)
    raw = ("-f", "s16le", "-ar", "48000", "-ac", str(channels), "-i", "-")
    ogg = _ffmpeg(*raw, "-af", f"volume={gain:.2f}dB", "-c:a", "libopus",
                  "-b:a", f"{kbps or KBPS[channels]}k", "-vbr", "on",
                  "-application", "audio", "-frame_duration", "20",
                  "-f", "ogg", "-", stdin=pcm).stdout
    head, _, *packets = ogg_packets(ogg)
    if head[:8] != b"OpusHead" or any(not 0 < len(p) <= MAX_PACKET
                                      for p in packets):
        raise StoreError("ffmpeg devolvió un Opus inesperado")
    skip, = struct.unpack_from("<H", head, 10)
    samples = min(len(pcm) // 2 // channels, len(packets) * FRAME - skip)
    return Audio(b"".join(struct.pack("<H", len(p)) + p for p in packets),
                 samples, skip, channels, gain, side - mid)
