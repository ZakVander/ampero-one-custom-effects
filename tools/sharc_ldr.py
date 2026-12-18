#!/usr/bin/env python3
"""Minimal SHARC assembler, layer 3: .ldr image of a module.

Turns the sharc_asm program into the boot image that the base program
loads into a block of the chain (FX1, FX2, ...). From the original module
being replaced it takes the boot kernel, the "eh_ges" header (7 words at
the start of the code window) and the FINAL_INIT, which the base program's
loader does not use but which are part of the format.

It checks the same as the loader (area table at 0x985F8 of the base
program) and a bit more, because the loader silently drops the blocks
whose start address does not fall in an area:
- each block, entirely, inside an area of its block;
- the code does not overwrite the header;
- words 0 and 1 of the internal data area are the pointers to init and
  process, and they point to the program's code.

Usage:
  sharc_ldr.py firmware.bin FX1 33 source.asm -o module.ldr
"""

import argparse
import collections
import struct
import sys

import sharc_asm as asm
import sharc_disasm as sd
from sharc_encode import AsmError

LdrBlock = collections.namedtuple("LdrBlock", "tag count addr payload")
Zones = collections.namedtuple("Zones", "code data")  # lists of (start, n)

ZONE_TABLE = 0x985F8  # in the base program: 9 rows of 10 columns
INTERNAL_DATA_SIZE = 0x10  # constant in the loader (R14 = 0x10)
TAG_FINAL, TAG_ZERO, TAG_L32, TAG_L48 = 0, 1, 4, 5


# --- Format ---------------------------------------------------------------

def parse_blocks(img, start, size):
    """Blocks of an image, with the header and the data as they are."""
    out = []
    for tag, _, _, pos, length in sd.ldr_blocks(img, start, size):
        _, count, addr = struct.unpack_from("<3I", img, pos - 12)
        out.append(LdrBlock(tag, count, addr, img[pos:pos + length]))
    return out


def encode_block(b):
    return struct.pack("<3I", b.tag, b.count, b.addr) + b.payload


def build_image(kernel, blocks):
    return kernel + b"".join(encode_block(b) for b in blocks)


def l48_block(addr, words):
    data = b"".join(w.to_bytes(6, "little") for w in words)
    return LdrBlock(TAG_L48, len(words), addr,
                    data + bytes(6 * (len(words) % 2)))


def l32_block(addr, words):
    return LdrBlock(TAG_L32, len(words), addr,
                    struct.pack(f"<{len(words)}I", *words))


# --- Areas of each block --------------------------------------------------

def read_zones(fw, slot):
    """Areas of the block (index in sd.TYPES) according to the base program."""
    core = sd.core_image(fw)
    for b in parse_blocks(core, 0, len(core)):
        if b.tag == TAG_L32 and b.addr <= ZONE_TABLE < b.addr + b.count:
            words = struct.unpack_from(f"<{b.count}I", b.payload)
            base = ZONE_TABLE - b.addr
            row = [words[base + 10 * r + slot] for r in range(9)]
            break
    else:
        raise AsmError("the base program's area table was not found")
    internal, _, _, c0, cn, d0, dn, s0, sn = row
    return Zones(code=[(c0, cn)],
                 data=[(internal, INTERNAL_DATA_SIZE), (d0, dn), (s0, sn)])


def _inside(addr, n, zones):
    return any(z0 <= addr and addr + n <= z0 + zn for z0, zn in zones)


def check_program(prog, zones, header):
    """Placement and entry pointer errors of the program."""
    code = [(b.addr, len(b.words)) for b in prog.blocks if b.kind == "code"]
    for b in prog.blocks:
        n, space = len(b.words), (zones.code if b.kind == "code"
                                  else zones.data)
        if not _inside(b.addr, n, space):
            raise AsmError(f"{b.kind} block 0x{b.addr:X}+{n} outside the "
                           f"block's areas: {_fmt(space)}")
        if b.kind == "code" and b.addr < header.addr + header.count and \
                header.addr < b.addr + n:
            raise AsmError(f"the code at 0x{b.addr:X} overwrites the header "
                           f"(0x{header.addr:X}+{header.count})")
    _check_entries(prog, zones.data[0][0], code)


def _check_entries(prog, base, code):
    data = {b.addr + k: w for b in prog.blocks if b.kind == "data"
            for k, w in enumerate(b.words)}
    for k, name in enumerate(("init", "process")):
        ptr = data.get(base + k)
        if ptr is None:
            raise AsmError(f"missing pointer to {name} at 0x{base + k:X} "
                           f"(.data 0x{base:X} / .word init, process)")
        if not any(a <= ptr < a + n for a, n in code):
            raise AsmError(f"the pointer to {name} (0x{ptr:X}) does not point "
                           "to the program's code")


def _fmt(zones):
    return ", ".join(f"0x{z0:X}-0x{z0 + zn - 1:X}" for z0, zn in zones)


# --- Module -----------------------------------------------------------------

def module_image(prog, template, zones):
    """.ldr image of the program using the original module as a template
    (bytes of the complete original image)."""
    tb = parse_blocks(template, 0, len(template))
    header, final = tb[0], tb[-1]
    if header.tag != TAG_L48 or header.count != 7 or final.tag != TAG_FINAL:
        raise AsmError("the template does not have the expected structure")
    check_program(prog, zones, header)
    blocks = [header]
    blocks += [l48_block(b.addr, b.words) for b in prog.blocks
               if b.kind == "code"]
    for b in prog.blocks:
        if b.kind == "data":
            blocks.append(l32_block(b.addr, b.words))
        elif b.kind == "zero":
            blocks.append(LdrBlock(TAG_ZERO, len(b.words), b.addr, b""))
    return build_image(template[:sd.KERNEL_SIZE], blocks + [final])


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("firmware")
    ap.add_argument("slot", help="block: FX1, FX2, AMP, ...")
    ap.add_argument("number", type=int, help="module being replaced")
    ap.add_argument("source")
    ap.add_argument("-o", "--output", required=True)
    a = ap.parse_args()
    with open(a.firmware, "rb") as f:
        fw = f.read()
    slot = sd.TYPES.index(a.slot.upper())
    start, size = sd.module_table(fw)[slot][a.number]
    try:
        with open(a.source, encoding="utf-8") as f:
            prog = asm.assemble(f.read(), a.source)
        img = module_image(prog, fw[start:start + size], read_zones(fw, slot))
    except AsmError as e:
        sys.exit(f"error: {e}")
    with open(a.output, "wb") as f:
        f.write(img)
    print(f"{a.output}: {len(img)} bytes (the original takes {size})")


if __name__ == "__main__":
    main()
