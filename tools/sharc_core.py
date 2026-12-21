#!/usr/bin/env python3
"""Patches of the SHARC base program (block 1 of the SHARC section).

The monitor (docs/direct-monitor.md, core/monitor.asm):

1. Two places of the base program change, each one checked before:
   - 0x125788, ``R2 = DM(0x9905A)`` becomes ``CALL fade``; fade does that
     load again before returning.
   - The entry of message 0x30010020 in the table at 0x9900A, which pointed
     to the code for ids it does not use (0x127A42), points to ``message``.
2. The new code and its two words of data go in new blocks before the
   FINAL_INIT block. Block 1 grows by those bytes: the library and the table
   after it move as much, and the same number of bytes of the zeros at the
   end of the section go away. The base program finds the library with the
   header of the section (0x124C9F: flash 0x10000 + start), and the library
   sum does not change (its bytes are the same).
3. The checksum of the file.

Usage:
  sharc_core.py firmware.bin -o output.bin
"""

import argparse
import os
import struct
import sys

import sharc_asm as asm
import sharc_disasm as sd
import sharc_encode as enc
import sharc_ldr as ldr
from sharc_encode import AsmError

HERE = os.path.dirname(os.path.abspath(__file__))
MONITOR_SOURCE = os.path.join(HERE, "..", "core", "monitor.asm")

CALL_AT, CALL_WAS = 0x125788, 0x10020009905A    # R2 = DM(0x9905A)
TABLE, FIRST_ID, NOTHING = 0x9900A, 0x30010001, 0x127A42
MONITOR_ID = 0x30010020
HEADER = 0x10                   # bytes of the header of the section
TAG_L16 = 3                     # INIT_L16: VISA code


def monitor_program():
    with open(MONITOR_SOURCE) as f:
        return asm.assemble(f.read(), MONITOR_SOURCE)


def _block_with(blocks, tag, addr, unit):
    """Index of the block of that tag that holds addr, and the offset of
    addr in its data."""
    for k, b in enumerate(blocks):
        if b.tag == tag and b.addr <= addr < b.addr + b.count:
            return k, (addr - b.addr) * unit
    raise AsmError(f"no block holds 0x{addr:X}")


def _visa48(payload, at):
    """The 48-bit instruction of a VISA block at a byte offset: three
    16-bit units, the first one with bits 47-32."""
    p = struct.unpack_from("<3H", payload, at)
    return (p[0] << 32) | (p[1] << 16) | p[2]


def _put_visa48(payload, at, w):
    struct.pack_into("<3H", payload, at, w >> 32, (w >> 16) & 0xFFFF,
                     w & 0xFFFF)


def _new_blocks(prog):
    out = []
    for b in prog.blocks:
        if b.kind == "code":
            out.append(ldr.l48_block(b.addr, b.words))
        elif b.kind == "zero":
            out.append(ldr.LdrBlock(ldr.TAG_ZERO, len(b.words), b.addr, b""))
        else:
            out.append(ldr.l32_block(b.addr, b.words))
    return out


def patch_core(core, prog):
    """The image of block 1 (bits in order) with the monitor."""
    kernel = core[:sd.KERNEL_SIZE]
    blocks = ldr.parse_blocks(core, 0, len(core))
    if blocks[-1].tag != ldr.TAG_FINAL:
        raise AsmError("block 1 does not end with FINAL_INIT")
    sym = prog.symbols
    k, at = _block_with(blocks, TAG_L16, CALL_AT, 2)
    data = bytearray(blocks[k].payload)
    if _visa48(data, at) != CALL_WAS:
        raise AsmError(f"0x{CALL_AT:X} is not R2 = DM(0x9905A): is it "
                       "V3.1, or is the monitor already in?")
    _put_visa48(data, at, enc.encode(f"CALL 0x{sym['FADE']:X}", CALL_AT))
    blocks[k] = blocks[k]._replace(payload=bytes(data))
    entry = TABLE + MONITOR_ID - FIRST_ID
    k, at = _block_with(blocks, ldr.TAG_L32, entry, 4)
    data = bytearray(blocks[k].payload)
    if struct.unpack_from("<I", data, at)[0] != NOTHING:
        raise AsmError(f"message 0x{MONITOR_ID:X} is already used")
    struct.pack_into("<I", data, at, sym["MESSAGE"])
    blocks[k] = blocks[k]._replace(payload=bytes(data))
    blocks[-1:-1] = _new_blocks(prog)
    return ldr.build_image(kernel, blocks)


def install_monitor(fw):
    """The firmware with the monitor in the base program."""
    sec = sd.SEC2_OFFSET
    head, size1, start2, size2 = struct.unpack_from("<4I", fw, sec)
    if head != HEADER or start2 != HEADER + size1:
        raise AsmError("unexpected header of the SHARC section")
    core = sd.core_image(fw)
    new = patch_core(core, monitor_program())
    grow = len(new) - len(core)
    rest = fw[sec + start2:sec + sd.SEC2_SIZE]
    if rest[len(rest) - grow:] != bytes(grow):
        raise AsmError("no room at the end of the SHARC section")
    out = bytearray(fw[:sec])
    out += struct.pack("<4I", HEADER, size1 + grow, start2 + grow, size2)
    out += new.translate(sd._BITREV)
    out += rest[:len(rest) - grow]
    out += fw[sec + sd.SEC2_SIZE:]
    if len(out) != len(fw):
        raise AsmError("the size of the file changed")
    lib_start, _ = sd.library_span(out)
    struct.pack_into("<I", out, lib_start, sd.library_sum(out))
    size = struct.unpack_from("<I", out, 0x04)[0]
    out[0x0E] = sum(out[0x30:0x30 + size]) & 0xFF
    return bytes(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("firmware")
    ap.add_argument("-o", "--output", required=True)
    a = ap.parse_args()
    with open(a.firmware, "rb") as f:
        fw = f.read()
    try:
        out = install_monitor(fw)
    except AsmError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    with open(a.output, "wb") as f:
        f.write(out)
    print(f"{a.output}: monitor in the base program")
    return 0


if __name__ == "__main__":
    sys.exit(main())
