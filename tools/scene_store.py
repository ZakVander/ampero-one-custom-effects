#!/usr/bin/env python3
"""Data of the scene mode as the pedal stores it (arm/scenes/scenes.c), and
conversion of audio files to Opus, and the file with a copy of all.
Used by scenes.py.

The free gaps of the flash are seen as one space of 4 KB sectors: sector 25
has the directory of audio files, 188-190 the copy that makes SAVE safe and
its notes, 191-240 the scenes of the user patches (2 KB each), and the rest
the files."""

import array
import base64
import json
import math
import os
import re
import struct
import subprocess
import tempfile
import zipfile
import zlib
from dataclasses import dataclass, field, replace

SECTOR = 4096
GAPS = ((0x56F000, 241), (0x70E000, 106), (0x45C000, 244), (0x786000, 106))
SECTORS = sum(n for _, n in GAPS)
DIRECTORY = 25
COPY, MARKS, FAULTS = 188, 189, 190     # scenes.c
CONFIGS, CONFIG_SECTORS = 191, 50       # scenes, 2 patches per sector
# Where there can be files, in the order they are filled: (first sector,
# sectors, what erases them). The second gap is inside a section of the
# firmware file; the third one are sounds of the firmware that nothing plays.
SAFE, FACTORY, UPDATE = "", "factory", "update"
FILE_RUNS = ((0, DIRECTORY, SAFE), (DIRECTORY + 1, COPY - DIRECTORY - 1, SAFE),
             (591, 106, FACTORY), (241, 106, UPDATE), (347, 244, UPDATE))
FILE_SECTORS = sum(n for _, n, _ in FILE_RUNS)
PIECES = 4                              # of a file, at most
USER_PATCHES = 99

FILE = struct.Struct("<4s4sIIHBB8H24s")
FILE_MAGIC, FILE_SIZE, FILES = b"ASCG", 64, 64
OLD_FILE = struct.Struct("<4s3IHBB40s")         # up to version 22
OLD_MAGIC = b"ASCF"
NAME = 24                               # bytes of a name

FAULT = struct.Struct("<4s8I")
FAULT_STEPS = ("", "read", "write enable", "erase", "wait for erase",
               "program", "wait for program", "read back", "power cut")

CONFIG_MAGIC, CONFIG_SIZE = b"ASC3", 2048
PER_SECTOR = SECTOR // CONFIG_SIZE
SCENES, VALUES = 16, 1808      # bytes of values: 1876 up to version 23,
#                                1844 up to 28
THE_EFFECT = 15                 # in a value, instead of a parameter
THE_ORDER = 9, 0                # after the modules: order of the chain
THE_VOLUME = 9, 1               # Patch Volume, 0-255
THE_PEDAL = 10                  # to 13: the expression pedals
THE_QUICK = 14                  # the parameters on the home screen
USED, MONO, LOWPASS, HIGHPASS = 1, 2, 4, 8
ONE_VOLUME = 32                 # of the patch: the Patch Volume of scene 0 for all
TARGETS = 64                    # of the patch: some footswitch has targets
NEXT = 16                       # of a scene: a sequence goes on to the next one
LOWEST, HIGHEST = 20, 20000     # of the filters, Hz
CUTOFF, HIGH_CUTOFF = 5000, 100 # if not chosen: low-pass, high-pass
MODULES = ("FX1", "FX2", "AMP", "NR", "CAB", "EQ", "FX3", "DLY", "RVB")

# Modules the external footswitches 4 and 5 turn on and off in each scene, 0
# included: at the end of the values, if there are any (arm/scenes/scenes.c).
TARGET_BYTES = 3 * (SCENES + 1)
NO_TARGETS = 0, 0               # of FS4 and FS5: a bit for each module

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
    for start, n in GAPS:
        if 0 <= sector < n:
            return start + sector * SECTOR
        sector -= n
    raise ValueError("sector out of the store")


def check_of(crcs):
    """Tells if the pieces of a file are still there: CRC-32 of the CRC-32
    of the first sector of each one."""
    return zlib.crc32(b"".join(struct.pack("<I", c) for c in crcs))


def cut(name, size):
    return name.encode()[:size].decode(errors="ignore")


@dataclass
class File:
    name: str
    pieces: tuple               # ((first sector, sectors), ...)
    size: int                   # bytes
    samples: int
    skip: int
    channels: int
    check: int | None = None    # check_of; None: stored before version 23

    @property
    def sectors(self):
        return -(-self.size // SECTOR)

    @property
    def seconds(self):
        return self.samples / RATE

    @property
    def numbers(self):
        """Its sectors, in order."""
        return [s + k for s, n in self.pieces for k in range(n)]

    @property
    def erased_by(self):
        """What would erase it, or part of it."""
        return sorted({why for s, _ in self.pieces
                       for a, n, why in FILE_RUNS if a <= s < a + n and why})

    def pack(self):
        if self.check is None:
            data = OLD_FILE.pack(
                OLD_MAGIC, self.pieces[0][0], self.size, self.samples,
                self.skip, self.channels, 0, cut(self.name, 39).encode())
        else:
            at = [v for p in self.pieces for v in p]
            data = FILE.pack(
                FILE_MAGIC, struct.pack("<I", self.check), self.size,
                self.samples, self.skip, self.channels, len(self.pieces),
                *at, *(0,) * (2 * PIECES - len(at)),
                cut(self.name, NAME).encode())
        return data + struct.pack("<I", zlib.crc32(data))


def unpack_file(data):
    """File, or None if the entry is empty or damaged."""
    if struct.unpack_from("<I", data, 60)[0] != zlib.crc32(data[:60]):
        return None
    if data[:4] == OLD_MAGIC:
        _, sector, size, samples, skip, channels, _, name = \
            OLD_FILE.unpack_from(data)
        pieces, check = ((sector, -(-size // SECTOR)),), None
    elif data[:4] == FILE_MAGIC:
        _, check, size, samples, skip, channels, n, *at, name = \
            FILE.unpack_from(data)
        pieces = tuple(zip(at[::2], at[1::2]))[:n]
        check, = struct.unpack("<I", check)
    else:
        return None
    return File(name.split(b"\0")[0].decode(errors="replace"), pieces, size,
                samples, skip, channels, check)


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
    lowpass: bool = False       # second order, only for the audio
    cutoff: int = CUTOFF        # Hz
    highpass: bool = False      # the same, before the low-pass
    high_cutoff: int = HIGH_CUTOFF
    goes_on: bool = False       # to the next number, when its audio ends
    targets: tuple = NO_TARGETS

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

    @property
    def own_order(self):
        """It has the modules in another order than the patch."""
        return THE_ORDER in self.places()

    @property
    def own_volume(self):
        """It has another Patch Volume."""
        return THE_VOLUME in self.places()

    @property
    def own_pedal(self):
        """Bytes of the expression pedals that are not as in the patch."""
        return sum(THE_PEDAL <= m < THE_QUICK for m, _ in self.places())

    @property
    def own_quick(self):
        """Numbers of the parameters on the home screen, as own_pedal."""
        return sum(m == THE_QUICK for m, _ in self.places())


@dataclass
class Master:
    """For all the scenes: filters, after their own, and then mono; and if
    they have one Patch Volume (GLOBAL) or each its own (INDIVIDUAL)."""
    highpass: bool = False
    high_cutoff: int = HIGH_CUTOFF
    lowpass: bool = False
    cutoff: int = CUTOFF
    mono: bool = False
    one_volume: bool = False    # Patch Volume: that of scene 0 in all of them


def chosen(cutoff, default):
    """0 is not chosen. Versions 24 to 28 had values where the high-pass is,
    if they were almost full: they may not be cutoffs."""
    return cutoff if LOWEST <= cutoff <= HIGHEST else default


def whole_values(data):
    """Without a last value that is cut: a value ends below 0x80, and its
    first byte is not the end."""
    out, start, i = 0, True, 0
    for i, b in enumerate(data, 1):
        if start:
            start = False
        elif b < 0x80:
            start, out = True, i
    return data[:out]


def stored(cutoff, on, default):
    """As earlier versions left it, zeros, if nothing has been chosen."""
    return 0 if cutoff == default and not on else cutoff


@dataclass
class Config:
    volume: int = VOLUME
    balance: int = 0            # -100: only left, 100: only right
    master: Master = field(default_factory=Master)
    scenes: list = field(
        default_factory=lambda: [Scene() for _ in range(SCENES)])
    targets: tuple = NO_TARGETS     # those of scene 0

    def pack(self):
        m = self.master
        targets = b"".join((a | b << 9).to_bytes(3, "little") for a, b in (
            self.targets, *(s.targets for s in self.scenes)))
        if not any(targets):
            targets = b""
        data = struct.pack("<4sBbH", CONFIG_MAGIC, self.volume, self.balance,
                           m.lowpass * LOWPASS | m.highpass * HIGHPASS |
                           m.mono * MONO | m.one_volume * ONE_VOLUME |
                           bool(targets) * TARGETS)
        for s in self.scenes:
            data += struct.pack(
                "<4B3H",
                s.used * USED | s.mono * MONO | s.lowpass * LOWPASS |
                s.highpass * HIGHPASS | s.goes_on * NEXT,
                0 if s.file is None else s.file + 1, s.volume,
                0 if s.times == 1 else s.times + 1,     # 0: as before 22
                s.power_mask, s.power, len(s.values))
        data += b"".join(s.values for s in self.scenes)
        end = 8 + 10 * SCENES + VALUES - len(targets)
        if len(data) > end:
            raise ValueError("the scenes do not fit")
        data = data.ljust(end, b"\0") + targets + struct.pack(
            f"<{2 + 2 * SCENES}H",
            stored(m.high_cutoff, m.highpass, HIGH_CUTOFF),
            stored(m.cutoff, m.lowpass, CUTOFF),
            *(stored(s.high_cutoff, s.highpass, HIGH_CUTOFF)
              for s in self.scenes),
            *(stored(s.cutoff, s.lowpass, CUTOFF) for s in self.scenes))
        return data + struct.pack("<I", zlib.crc32(data))


def unpack_config(data):
    """Config, or None if the patch has no scenes."""
    magic, volume, balance, all_ = struct.unpack_from("<4sBbH", data)
    if magic != CONFIG_MAGIC or zlib.crc32(data[:-4]) != \
            struct.unpack_from("<I", data, CONFIG_SIZE - 4)[0]:
        return None
    scenes, at = [], 8 + 10 * SCENES
    high, low, *cutoffs = struct.unpack_from(f"<{2 + 2 * SCENES}H", data,
                                             at + VALUES)
    if sum(struct.unpack_from("<H", data, 8 + 10 * i + 8)[0]
           for i in range(SCENES)) > VALUES:    # of versions 24 to 28
        high, low, cutoffs[:SCENES] = 0, 0, [0] * SCENES
    master = Master(bool(all_ & HIGHPASS), chosen(high, HIGH_CUTOFF),
                    bool(all_ & LOWPASS), chosen(low, CUTOFF),
                    bool(all_ & MONO), bool(all_ & ONE_VOLUME))
    end, targets = at + VALUES, [NO_TARGETS] * (SCENES + 1)
    if all_ & TARGETS:
        end -= TARGET_BYTES
        both = [int.from_bytes(data[end + i:end + i + 3], "little")
                for i in range(0, TARGET_BYTES, 3)]
        targets = [(v & 0x1ff, v >> 9 & 0x1ff) for v in both]
    for i in range(SCENES):
        flags, file, level, times, mask, power, n = struct.unpack_from(
            "<4B3H", data, 8 + 10 * i)
        scenes.append(Scene(bool(flags & USED), file - 1 if file else None,
                            bool(flags & MONO), level, mask, power,
                            whole_values(data[at:min(at + n, end)]),
                            times - 1 if times else 1,
                            bool(flags & LOWPASS),
                            chosen(cutoffs[SCENES + i], CUTOFF),
                            bool(flags & HIGHPASS),
                            chosen(cutoffs[i], HIGH_CUTOFF),
                            bool(flags & NEXT), targets[i + 1]))
        at = min(at + n, end)
    return Config(volume, balance, master, scenes, targets[0])


def sequences(scenes):
    """[(first, last)] of the scenes that go on by themselves, from 1."""
    out, first = [], None
    for n, s in enumerate(scenes, 1):
        if s.goes_on:
            first = first or n
        elif first:
            out.append((first, n))
            first = None
    return out + [(first, len(scenes))] * bool(first)


def check_sequences(scenes):
    """All the scenes of a sequence are on and have an audio that sounds."""
    if scenes[-1].goes_on:
        raise StoreError("The last scene cannot go on to another one")
    for k, (first, last) in enumerate(sequences(scenes), 1):
        for n in range(first, last + 1):
            s = scenes[n - 1]
            if not s.used or s.file is None or not s.times:
                raise StoreError(f"Scene {n} is in sequence {k}: it has to be "
                                 "on and with audio. Shorten or remove the "
                                 "sequence first")


def check_cutoffs(*hz):
    if not all(LOWEST <= n <= HIGHEST for n in hz):
        raise StoreError("The cutoff of the filters goes from "
                         f"{LOWEST} to {HIGHEST} Hz")


def check_targets(*of_scenes):
    for t in of_scenes:
        if len(t) != 2 or not all(type(v) is int and 0 <= v < 1 << len(MODULES)
                                  for v in t):
            raise StoreError("Wrong targets of the footswitches")


class Store:
    """Scenes and files of a pedal. The link gives read_sector(sector),
    write_sector(sector, data), sector_crc(sector), patch(slot) and
    reload()."""

    def __init__(self, link):
        self.link = link
        self.refresh()

    def refresh(self):
        data = self.link.read_sector(DIRECTORY)
        self.files = [unpack_file(data[i:i + FILE_SIZE])
                      for i in range(0, SECTOR, FILE_SIZE)]

    def lost(self, index):
        """The file, or part of it, has been erased."""
        f = self.files[index]
        crcs = [self.link.sector_crc(s) for s, _ in f.pieces]
        if f.check is None:
            return bool(f.erased_by) and crcs[0] == zlib.crc32(b"\xff" * SECTOR)
        return check_of(crcs) != f.check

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

    def write_configs(self, changes):
        """{slot: Config, or None for no scenes}: each sector once."""
        for n in sorted({slot // PER_SECTOR for slot in changes}):
            data = bytearray(self.link.read_sector(CONFIGS + n))
            for slot, c in changes.items():
                if slot // PER_SECTOR == n:
                    at = slot % PER_SECTOR * CONFIG_SIZE
                    data[at:at + CONFIG_SIZE] = \
                        c.pack() if c else b"\xff" * CONFIG_SIZE
            self.link.write_sector(CONFIGS + n, bytes(data))

    def configs(self):
        out = []
        for sector in range(CONFIGS, CONFIGS + CONFIG_SECTORS):
            data = self.link.read_sector(sector)
            out += [unpack_config(data[a:a + CONFIG_SIZE])
                    for a in range(0, SECTOR, CONFIG_SIZE)]
        return out[:USER_PATCHES]

    def set_config(self, slot, volume, scenes, balance=None, master=None,
                   targets=None):
        """Changes what is chosen on the PC; what SAVE stored on the pedal
        (modules and parameters) stays. scenes: [(used, file, mono,
        volume[, times[, lowpass, cutoff[, highpass, cutoff[, goes on[,
        targets]]]]])], or None to remove the scenes of the patch. balance,
        master, targets (of scene 0): None leaves them as they are."""
        if not 0 <= slot < USER_PATCHES:
            raise StoreError("That patch does not exist")
        if scenes is None:
            new = b"\xff" * CONFIG_SIZE
        else:
            old = self.config(slot) or Config()
            for used, file, _, level, *times in scenes:
                if file is not None and not (0 <= file < FILES and
                                             self.files[file]):
                    raise StoreError("That audio file is no longer in the pedal")
                if not 0 <= level <= 100:
                    raise StoreError("The volume goes from 0 to 100")
                check_cutoffs(*times[2:5:2])
                if times[6:] not in ([], [None]):
                    check_targets(times[6])
                if times and not 0 <= times[0] <= MOST_TIMES:
                    raise StoreError("The audio can play from 0 to "
                                     f"{MOST_TIMES} times")
            if len(scenes) != SCENES or not 0 <= volume <= 100:
                raise StoreError("Wrong scene data")
            if balance is None:
                balance = old.balance
            if not -100 <= balance <= 100:
                raise StoreError("The balance goes from -100 to 100")
            master = master or old.master
            check_cutoffs(master.high_cutoff, master.cutoff)
            targets = old.targets if targets is None else targets
            check_targets(targets)
            names = ("times", "lowpass", "cutoff", "highpass", "high_cutoff",
                     "goes_on", "targets")
            scenes = [
                replace(s, used=used, file=file, mono=mono, volume=level,
                        **{k: v for k, v in zip(names, times)
                           if v is not None})
                for s, (used, file, mono, level, *times)
                in zip(old.scenes, scenes)]
            check_sequences(scenes)
            try:
                new = replace(old, volume=volume, balance=balance,
                              master=master, scenes=scenes,
                              targets=targets).pack()
            except ValueError:
                raise StoreError(
                    "The scenes of this patch have so many different effects "
                    "that the targets of the footswitches do not fit") from None
        self._write_config(slot, new)
        self.link.reload()

    def copy_effects(self, slot, scene, source=0):
        """Gives a scene (1-16) the stored effects of another one; 0 is the
        patch."""
        c = self.config(slot) if 0 <= slot < USER_PATCHES else None
        if c is None or not 1 <= scene <= SCENES or \
                not 0 <= source <= SCENES or source == scene:
            raise StoreError("That patch does not have that scene")
        of = c.scenes[source - 1] if source else Scene(targets=c.targets)
        c.scenes[scene - 1] = replace(
            c.scenes[scene - 1], power_mask=of.power_mask, power=of.power,
            values=of.values, targets=of.targets)
        try:
            data = c.pack()
        except ValueError:
            raise StoreError("So many different effects do not fit in the "
                             "scenes of this patch") from None
        self._write_config(slot, data)
        self.link.reload()

    def free_runs(self):
        """[(first sector, sectors, what erases it)] without files, in the
        order they are filled."""
        taken = {n for f in self.files if f for n in f.numbers}
        out = []
        for first, n, why in FILE_RUNS:
            start = None
            for s in range(first, first + n + 1):
                free = s < first + n and s not in taken
                if free and start is None:
                    start = s
                elif not free and start is not None:
                    out.append((start, s - start, why))
                    start = None
        return out

    def _room(self, sectors):
        """Pieces for a file: in the safe gap, even split, if it fits there;
        if not, whole in another one; if not, split among all."""
        def whole(runs):
            runs = [r for r in runs if r[1] >= sectors]
            return runs and ((min(runs, key=lambda r: r[1])[0], sectors),)

        def split(runs):
            out, left = [], sectors
            for start, n, _ in runs[:PIECES]:
                if left:
                    out.append((start, min(n, left)))
                    left -= out[-1][1]
            return not left and tuple(out)

        runs = self.free_runs()
        safe = [r for r in runs if r[2] == SAFE]
        by_size = sorted(runs, key=lambda r: -r[1])
        found = whole(safe) or \
            split(sorted(safe, key=lambda r: -r[1]))
        for a, n, _ in FILE_RUNS:
            found = found or whole([r for r in runs if a <= r[0] < a + n])
        found = found or split(by_size)
        if not found:
            if sum(n for _, n, _ in runs) >= sectors:
                raise StoreError("The free space is in too many small pieces "
                                 "for this audio file: delete one")
            raise StoreError("No space left for this audio file")
        return found

    def _write_directory(self):
        data = b"".join(f.pack() if f else b"\xff" * FILE_SIZE
                        for f in self.files)
        self.link.write_sector(DIRECTORY, data)

    def _write_file(self, file, data, progress):
        """Writes it in its pieces and returns its check."""
        starts, crcs = {s for s, _ in file.pieces}, []
        for i, sector in enumerate(file.numbers):
            part = data[i * SECTOR:(i + 1) * SECTOR].ljust(SECTOR, b"\xff")
            self.link.write_sector(sector, part)
            if sector in starts:
                crcs.append(zlib.crc32(part))
            progress(i + 1, file.sectors)
        return check_of(crcs)

    def add(self, name, audio, progress=lambda done, total: None):
        """Stores an encoded file and returns its index."""
        self.refresh()
        if None not in self.files:
            raise StoreError("There are already 64 audio files: delete one")
        file = File(cut(name, NAME), (), len(audio.data), audio.samples,
                    audio.skip, audio.channels)
        file.pieces = self._room(file.sectors)
        file.check = self._write_file(file, audio.data, progress)
        # Last, so that a cut leaves no file that points nowhere.
        index = self.files.index(None)
        self.files[index] = file
        self._write_directory()
        return index

    def read_file(self, index):
        f = self.files[index]
        return b"".join(map(self.link.read_sector, f.numbers))[:f.size]

    def users(self, index):
        """Patches with a scene that plays the file."""
        return [n for n, c in enumerate(self.configs())
                if c and any(s.file == index for s in c.scenes)]

    def delete(self, index):
        self.refresh()
        if not (0 <= index < FILES and self.files[index]):
            raise StoreError("That audio file is no longer in the pedal")
        if users := self.users(index):
            raise StoreError("Scenes of these patches use it: " + ", ".join(
                str(n + 1) for n in users))
        self.files[index] = None
        self._write_directory()


# --- Copy in a file ---
# A zip: scenes.json and the audio files as they are in the pedal. A scene
# only has its differences with its patch, so the patch goes too, to know if
# it is still the same; the pedal does not let it be written.

COPY_FORMAT, COPY_VERSION = "ampero-one-scenes", 2     # 1: without scenes,
#                                         the patches are not in the copy
COPY_INDEX, OLD_COPY_INDEX = "scenes.json", "escenas.json"  # the old: read
RECORD, PATCH_SECTORS = 556, 14         # a user patch, and all of them
MOST_COPY = 64 << 20                    # bytes, unpacked


def save_copy(store, path, progress=lambda done, total: None):
    """All the patches, with their scenes, and the audio. Returns (patches,
    files, [names of the lost files])."""
    store.refresh()
    files, patches, lost = [], [], []
    total = sum(f.size for f in store.files if f) or 1
    done = 0
    configs, area = store.configs(), store.link.patch_area()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for i, f in enumerate(store.files):
            if f is None:
                continue
            if store.lost(i):
                lost.append(f.name)
                continue
            data = store.read_file(i)
            z.writestr(f"audio/{i:02d}.bin", data)
            files.append(dict(id=i, name=f.name, samples=f.samples,
                              skip=f.skip, channels=f.channels,
                              crc=zlib.crc32(data)))
            done += f.size
            progress(done, total)
        for slot, c in enumerate(configs):
            record = area[slot * RECORD:][:RECORD]
            patches.append(dict(
                slot=slot, name=patch_name(record),
                patch=base64.b64encode(record).decode(),
                scenes=c and base64.b64encode(c.pack()).decode()))
        z.writestr(COPY_INDEX, json.dumps(dict(
            format=COPY_FORMAT, version=COPY_VERSION, files=files,
            patches=patches), indent=1, ensure_ascii=False))
    return len(patches), len(files), lost


def patch_name(record):
    return record[:16].split(b"\0")[0].split(b"\xff")[0].decode(
        "latin1").strip()


def read_copy(path):
    """({number: (name, Audio)}, [(slot, name, patch, Config or None)])."""
    try:
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > MOST_COPY:
                raise ValueError("too big")
            info = json.loads(z.read(next(
                n for n in (COPY_INDEX, OLD_COPY_INDEX) if n in z.namelist())))
            if info["format"] != COPY_FORMAT:
                raise ValueError("format")
            if info["version"] not in (1, COPY_VERSION):
                raise StoreError("The copy is from a newer version of "
                                 "this program")
            files, patches = {}, []
            for f in info["files"]:
                i, data = int(f["id"]), z.read(f"audio/{int(f['id']):02d}.bin")
                audio = Audio(data, int(f["samples"]), int(f["skip"]),
                              int(f["channels"]), 0.0, None)
                if zlib.crc32(data) != f["crc"] or not data or \
                        audio.channels not in (1, 2) or \
                        not 0 < audio.samples <= (MAX_SECONDS + 1) * RATE or \
                        not 0 <= audio.skip < 1 << 16:
                    raise ValueError("audio")
                files[i] = str(f["name"]), audio
            for p in info["patches"]:
                slot, c = int(p["slot"]), None
                if p["scenes"] is not None or info["version"] == 1:
                    data = base64.b64decode(p["scenes"], validate=True)
                    c = unpack_config(data) if len(data) == CONFIG_SIZE \
                        else None
                    if c is None:
                        raise ValueError("scenes")
                record = base64.b64decode(p["patch"], validate=True)
                if not 0 <= slot < USER_PATCHES or len(record) != RECORD or \
                        slot in [x[0] for x in patches]:
                    raise ValueError("patch")
                patches.append((slot, str(p["name"]), record, c))
            return files, patches
    except StoreError:
        raise
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError,
            NotImplementedError, RuntimeError, zlib.error, EOFError,
            StopIteration):
        raise StoreError("That file is not a copy of the scenes, or it is "
                         "damaged") from None


def restore_copy(store, path, scenes=True,
                 progress=lambda done, total: None):
    """Puts back the files that are missing and, with scenes, the patches of
    the copy as they were, with their scenes or without any. Returns a dict
    with the names of the files written, of the patches that were not the same
    and of those that have scenes."""
    files, patches = read_copy(path)
    store.refresh()
    at, again, new = {}, {}, []
    for i, (name, audio) in files.items():
        same = [k for k, f in enumerate(store.files) if f and
                (f.name[:NAME // 2], f.size, f.samples, f.channels) ==
                (name[:NAME // 2], len(audio.data), audio.samples,
                 audio.channels) and k not in at.values()]
        first = zlib.crc32(audio.data[:SECTOR].ljust(SECTOR, b"\xff"))
        whole = [k for k in same if not store.lost(k) and
                 store.link.sector_crc(store.files[k].pieces[0][0]) == first]
        gone = [k for k in same if store.lost(k)]
        if whole:
            at[i] = whole[0]
        elif gone:
            at[i] = again[i] = gone[0]
        elif scenes:
            new.append(i)
    need = sum(-(-len(files[i][1].data) // SECTOR) for i in new)
    if need > sum(n for _, n, _ in store.free_runs()) or \
            len(new) > store.files.count(None):
        raise StoreError("There is no space for the audio files of the copy: "
                         "delete some. Nothing has been changed")
    total = need + sum(store.files[k].sectors for k in again.values()) or 1
    done = 0

    def part(i, _):
        progress(done + i, total)

    for i, k in again.items():          # in its place: the scenes have it
        f, data = store.files[k], files[i][1].data
        store.files[k] = replace(f, check=store._write_file(f, data, part))
        store._write_directory()
        done += f.sectors
    for i in new:
        at[i] = store.add(*files[i], part)
        done += store.files[at[i]].sectors
    done_files = [files[i][0] for i in (*again, *new)]
    if not scenes:
        if again:
            store.link.reload()
        return dict(files=done_files, patches=[], scenes=[])
    old = store.link.patch_area()
    area, now, want, other = bytearray(old), store.configs(), {}, []
    for slot, name, record, c in patches:
        at_ = slot * RECORD
        if area[at_:at_ + RECORD] != record:
            other.append((slot, name))
            area[at_:at_ + RECORD] = record
        if c:
            c.scenes = [replace(s, file=at.get(s.file)) for s in c.scenes]
        want[slot] = c
    # Scenes are differences with their patch: if this is cut, no patch is
    # left with those of another one. Doing it again ends it.
    store.write_configs({slot: None for slot, _ in other if now[slot]})
    for slot, _ in other:
        now[slot] = None
    for n in range(PATCH_SECTORS):
        piece = bytes(area[n * SECTOR:(n + 1) * SECTOR])
        if piece != old[n * SECTOR:(n + 1) * SECTOR]:
            store.link.write_patch_sector(n, piece)
    store.write_configs({slot: c for slot, c in want.items()
                         if c != now[slot]})
    store.link.load_patch()
    return dict(files=done_files,
                patches=[f"{slot + 1} {name}" for slot, name in other],
                scenes=[f"{slot + 1} {name}" for slot, name, _, c in patches
                        if c])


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
        raise StoreError("The program ffmpeg is missing") from None
    if r.returncode:
        raise StoreError("ffmpeg could not convert the audio: " +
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
        raise StoreError("The file has no audio")
    if len(v) // 2 > MAX_SECONDS * RATE:
        raise StoreError("The audio is longer than 2 minutes")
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
        raise StoreError("ffmpeg returned an unexpected Opus")
    skip, = struct.unpack_from("<H", head, 10)
    samples = min(len(pcm) // 2 // channels, len(packets) * FRAME - skip)
    return Audio(b"".join(struct.pack("<H", len(p)) + p for p in packets),
                 samples, skip, channels, gain, side - mid)
