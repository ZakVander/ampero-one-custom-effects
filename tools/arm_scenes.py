#!/usr/bin/env python3
"""Scene mode (ARM side; docs/scenes.md).

install() puts the code of arm/scenes/ with the libopus decoder (compiled in
scenes.bin) in the space of the first sound of the ARM voice, which nothing
in the firmware is known to play, and detours nine functions:

| Function | What for |
|---|---|
| FUN_0000ed28 | Footswitches: CTRL goes to the next scene |
| FUN_00023fb4 | patch load: back to scene 0 |
| FUN_0002bc6c | SysEx read: state, flash and upload |
| FUN_00034e78 | ARM voice, in the audio interrupt: plays the file |
| FUN_00028980 | SAVE: stores the scene instead of the patch |
| FUN_00022f78 | home screen events: the encoder is the volume |
| FUN_0003094c | main loop: decodes the file |
| FUN_0000f8e4 | flash writes: replaced by one that survives a cut |
| FUN_000224dc | home screen: "E1" before the name (only its calls) |

The code is too far for a branch, so each detour goes through an 8-byte
jump in an assertion message (file paths only used by the fatal error
screen of the functions around them).

Usage:
  arm_scenes.py --compile --opus DIR [--cc arm-none-eabi-gcc]

rebuilds scenes.bin; DIR is the source of libopus (OPUS_VERSION).
build_firmware.py --scenes installs it.
"""

import argparse
import os
import re
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import arm_names as an
import arm_params as ap
import sharc_patch as patch
from sharc_encode import AsmError

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arm",
                   "scenes")
BINARY = os.path.join(DIR, "scenes.bin")

# Table of the ARM voice: number of sounds, offsets, lengths << 6... The
# first sound takes 882000 bytes from SOUNDS + 52.
SOUNDS = 0x8036930C
SOUNDS_HEADER = struct.pack("<3I", 6, 52, 882052)
CODE = 0x80370000
CODE_MAX = 0x20000
END = SOUNDS + struct.unpack("<3I", SOUNDS_HEADER)[2]
MAGIC = b"SCN6"
OPUS_VERSION = "1.6.1"

JUMPS = (0x96C8, 0x96D0, 0x96D8, 0x9688, 0x9690, 0x9698, 0xB330, 0xB338,
         0xB340)
JUMPS_TEXT = b"..\\..\\Drivers\\audio\\audio.c\0"
JUMPS_AT = (0x96C8, 0x9688, 0xB330)         # where those texts start
# Detoured functions, in the order of the table in entry.s, with the
# bytes the detour replaces, and the literals the entries repeat.
HOOKS = ((0xED28, bytes.fromhex("2de9ff41")),
         (0x23FB4, bytes.fromhex("2de9f04f")),
         (0x2BC6C, bytes.fromhex("2de9f84f")),
         (0x34E78, bytes.fromhex("2de9f05f")),
         (0x28980, bytes.fromhex("2de9f047")),
         (0x22F78, bytes.fromhex("2de9fc41")),
         (0x3094C, bytes.fromhex("10b5044c")),
         (0xF8E4, bytes.fromhex("2de9f05f")))
# Words with the address of a function, changed to the last entries: two
# interrupts of the USB, what handles the SAVE screen, the faults of the
# processor (an empty loop each), what handles GLOBAL and its update, and
# screen 12, empty: update, enter, exit and event (docs/pedal-scene-menu.md).
VECTORS = ((4 * (16 + 112), 0x306B9), (4 * (16 + 113), 0x306AD),
           (0x28CB0, 0x44A05),
           *((4 * n, 0x5CB + 2 * n) for n in (3, 4, 5, 6)),
           (0x1A1A4, 0x46FAD), (0x80000014 + 4 * 8, 0x19259),
           *((table + 4 * 12, 0) for table in
             (0x80000014, 0x80000060, 0x8000009C, 0x800000D8)))
# Title of that screen: x, width and alignment. "SAVE" was centred in 360 to
# 500; it stays in its place, 401, and a longer text now grows to the right,
# between the symbol (317 to 347) and the OK button (633).
TITLE = ((0x800010B4 + 28 * 38 + 10, struct.pack("<h", 360),
          struct.pack("<h", 401)),
         (0x800010B4 + 28 * 38 + 14, struct.pack("<h", 140),
          struct.pack("<h", 228)),
         (0x44C74, bytes.fromhex("0e21"), bytes.fromhex("0c21")))
# GLOBAL hides its ninth button (0x80A) when it opens and when it writes its
# texts again; it is "Scenes" now: the two calls become nothing (nop.w). The
# tenth (0x80B), "Monitor" (docs/direct-monitor.md), is only hidden when it
# opens.
SHOWN = ((0x47150, bytes.fromhex("ecf71cfb")),
         (0x1962E, bytes.fromhex("1af0adf8")),
         (0x4715E, bytes.fromhex("ecf715fb")))
NOP_W = bytes.fromhex("aff30080")
# Calls to FUN_00015ec8, the name of a patch, changed to the last entry.
NAME_CALLS = ((0x22500, bytes.fromhex("f3f7e2fc")),
              (0x2254E, bytes.fromhex("f3f7bbfc")),
              (0x2257C, bytes.fromhex("f3f7a4fc")))
LITERALS = ((0x30960, struct.pack("<I", 0x20200000)),)

CFLAGS = ("-mcpu=cortex-m7", "-mthumb", "-mfloat-abi=soft", "-O2",
          "-ffunction-sections", "-fdata-sections")
# Small, as there is no more room (CODE_MAX); the audio interrupt is -O2
# (FAST in scenes.c).
OWN_FLAGS = ("-Os", "-Wall", "-Wextra", "-Werror")
OPUS_FLAGS = ("-w", "-DOPUS_BUILD", "-DFIXED_POINT", "-DDISABLE_FLOAT_API",
              "-DVAR_ARRAYS", "-DOPUS_ARM_INLINE_ASM",
              "-DOPUS_ARM_INLINE_EDSP", '-DPACKAGE_VERSION="x"')
OPUS_INCLUDES = ("include", "celt", "silk", "silk/fixed", "src", "")
OPUS_SOURCES = (("celt_sources.mk", "CELT_SOURCES"),
                ("silk_sources.mk", "SILK_SOURCES"),
                ("silk_sources.mk", "SILK_SOURCES_FIXED"),
                ("opus_sources.mk", "OPUS_SOURCES"))
LDFLAGS = ("-nostartfiles", "-nostdlib", "-Wl,--gc-sections",
           "-Wl,--build-id=none", "-Wl,--no-warn-rwx-segments", "-Wl,-e,0")
# .big is not in scenes.bin: buffers that need no initial value.
LINK = """
SECTIONS {
  . = 0x%X;
  .all : { KEEP(*(.entry)) *(.text*) *(.rodata*) *(.data*) *(.bss*)
           *(COMMON) . = ALIGN(8); }
  .big (NOLOAD) : { *(.big) }
  ASSERT(. <= 0x%X, "too big")
  /DISCARD/ : { *(.ARM.*) *(.comment) *(.note*) }
}
""" % (CODE, END)


def opus_sources(opus):
    """C files of the fixed-point libopus, relative to its folder."""
    out = []
    for name, variable in OPUS_SOURCES:
        with open(os.path.join(opus, name)) as f:
            text = f.read().replace("\\\n", " ")
        files = re.search(rf"^{variable}\s*=\s*(.*)$", text, re.M)[1]
        out += [x for x in files.split() if x.endswith(".c")]
    return out


def compile_binary(cc, opus):
    """Contents of scenes.bin built from the sources."""
    includes = [f"-I{os.path.join(opus, i)}" for i in OPUS_INCLUDES]
    with tempfile.TemporaryDirectory() as d:
        elf, ld, out = (os.path.join(d, n) for n in ("s.elf", "s.ld", "s.bin"))
        with open(ld, "w") as f:
            f.write(LINK)
        jobs = [(os.path.join(DIR, "entry.s"), ()),
                (os.path.join(DIR, "scenes.c"),
                 (*OWN_FLAGS, f"-I{opus}/include"))]
        jobs += [(os.path.join(opus, x), (*OPUS_FLAGS, *includes))
                 for x in opus_sources(opus)]

        def run(job):
            i, (source, flags) = job
            o = os.path.join(d, f"{i}.o")
            subprocess.run([cc, *CFLAGS, *flags, "-c", source, "-o", o],
                           check=True)
            return o

        with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
            objects = list(pool.map(run, enumerate(jobs)))
        subprocess.run([cc, *CFLAGS, *LDFLAGS, "-T", ld, "-o", elf, *objects,
                        "-lc", "-lgcc"], check=True)
        subprocess.run([cc[:-3] + "objcopy", "-O", "binary", "-j", ".all",
                        "--set-section-flags", ".all=alloc,load,contents",
                        elf, out], check=True)
        with open(out, "rb") as f:
            return f.read()


def _thumb_bl(addr, target):
    hi, lo = struct.unpack("<HH", ap._thumb_b_w(addr, target))
    return struct.pack("<HH", hi, lo | 0x4000)


def install(fw, binary=None):
    """Firmware with the scene mode."""
    if binary is None:
        with open(BINARY, "rb") as f:
            binary = f.read()
    if binary[:4] != MAGIC or len(binary) > CODE_MAX or len(binary) % 4:
        raise AsmError("scenes.bin is not valid")
    entries = struct.unpack_from(f"<{len(JUMPS) + len(VECTORS)}I", binary, 4)
    if any(not e & 1 or not CODE <= e < CODE + len(binary) for e in entries):
        raise AsmError("scenes.bin was built for another address")
    for addr, data in HOOKS:
        an._expect(fw, addr, data, "function to detour")
    for addr, data in NAME_CALLS:
        an._expect(fw, addr, data, "call for the name of the patch")
    for addr, data in LITERALS:
        an._expect(fw, addr, data, "literal of a detoured function")
    for addr, old in VECTORS:
        an._expect(fw, addr, struct.pack("<I", old), "address of a function")
    for addr, old, _ in TITLE:
        an._expect(fw, addr, old, "title of the SAVE screen")
    for addr, old in SHOWN:
        an._expect(fw, addr, old, "call that hides a button of GLOBAL")
    for addr in JUMPS_AT:
        an._expect(fw, addr, JUMPS_TEXT, "assertion message")
    an._expect(fw, SOUNDS, SOUNDS_HEADER, "table of sounds")
    out = bytearray(fw)

    def put(addr, data):
        o = an.file_offset(fw, addr)
        out[o:o + len(data)] = data

    put(CODE, binary)
    for entry, jump in zip(entries, JUMPS):         # ldr.w pc, [pc]
        put(jump, bytes.fromhex("dff800f0") + struct.pack("<I", entry))
    for (addr, _), jump in zip(HOOKS, JUMPS):
        put(addr, ap._thumb_b_w(addr, jump))
    for entry, (addr, _) in zip(entries[len(JUMPS):], VECTORS):
        put(addr, struct.pack("<I", entry))
    for addr, _, new in TITLE:
        put(addr, new)
    for addr, _ in SHOWN:
        put(addr, NOP_W)
    for addr, _ in NAME_CALLS:
        put(addr, _thumb_bl(addr, JUMPS[-1]))
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--compile", action="store_true", required=True,
                   help="rebuild arm/scenes/scenes.bin")
    p.add_argument("--opus", required=True, help="source of libopus")
    p.add_argument("--cc", default="arm-none-eabi-gcc", help="compiler")
    a = p.parse_args()
    try:
        data = compile_binary(a.cc, a.opus)
    except (OSError, subprocess.CalledProcessError) as e:
        sys.exit(f"error: {e}")
    with open(BINARY, "wb") as f:
        f.write(data)
    print(f"{BINARY}: {len(data)} bytes")


if __name__ == "__main__":
    main()
