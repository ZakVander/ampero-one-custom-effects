#!/usr/bin/env python3
"""Minimal SHARC assembler, layer 4: firmware patch.

Replaces a module of the SHARC section's library with a new .ldr image,
without moving anything: the image is written in the place of the original
module (it has to fit), its size is updated in the module table and the
leftover is filled with zeros. Then the two checksums are recomputed, in
this order:

1. The first word of the library: 32-bit sum of its bytes. The SHARC base
   program checks it at boot; if it does not match, the DSP does not boot
   (it retries the load forever).
2. The file checksum (byte 0x0E = 8-bit sum of
   file[0x30:0x30+size]), checked by the editor.

Usage:
  sharc_patch.py firmware.bin FX1 33 source.asm -o output.bin
  sharc_patch.py --check firmware.bin
"""

import argparse
import struct
import sys

import sharc_asm as asm
import sharc_disasm as sd
import sharc_ldr as ldr
from sharc_encode import AsmError

MAGIC, MODEL = b"FRMW", b"Ampero One"
SIZE_OFFSET, CHECKSUM_OFFSET, DATA_START = 0x04, 0x0E, 0x30


def checksum(fw):
    size = struct.unpack_from("<I", fw, SIZE_OFFSET)[0]
    return sum(fw[DATA_START:DATA_START + size]) & 0xFF


def check_firmware(fw):
    """List of header problems (empty if the file is valid)."""
    problems = []
    if fw[:4] != MAGIC:
        problems.append("magic other than FRMW")
    if fw[0x10:0x10 + len(MODEL)] != MODEL:
        problems.append("the model is not Ampero One")
    size = struct.unpack_from("<I", fw, SIZE_OFFSET)[0]
    if DATA_START + size != len(fw):
        problems.append(f"declared size 0x{size:X} does not match the "
                        f"file (0x{len(fw) - DATA_START:X})")
    lib_start, _ = sd.library_span(fw)
    stored = struct.unpack_from("<I", fw, lib_start)[0]
    if stored != sd.library_sum(fw):
        problems.append(f"SHARC library sum 0x{stored:08X}, "
                        f"expected 0x{sd.library_sum(fw):08X}")
    if fw[CHECKSUM_OFFSET] != checksum(fw):
        problems.append(f"checksum 0x{fw[CHECKSUM_OFFSET]:02X}, expected "
                        f"0x{checksum(fw):02X}")
    return problems


def replace_module(fw, slot, number, img):
    """New firmware with module (slot, number) replaced by img."""
    problems = check_firmware(fw)
    if problems:
        raise AsmError("invalid input firmware: " + "; ".join(problems))
    entry, start, size = sd.module_entries(fw)[slot][number]
    if len(img) > size:
        raise AsmError(f"the image takes {len(img)} bytes and the original "
                       f"module {size}: it does not fit in its place")
    if len(img) % 4:
        raise AsmError("the image size is not a multiple of 4")
    out = bytearray(fw)
    out[start:start + size] = img + bytes(size - len(img))
    struct.pack_into("<I", out, entry + 4, len(img))
    lib_start, _ = sd.library_span(out)
    struct.pack_into("<I", out, lib_start, sd.library_sum(out))
    out[CHECKSUM_OFFSET] = checksum(out)
    return bytes(out)


def merge_slots(fw, slot_name, number):
    """New firmware in which module `number` also takes the place of the
    previous one (number - 1), which starts using the bytes of another
    identical module: that of number - 2 if it still is (so the fine fuzz
    firmware did not change) and otherwise, the first identical one in the
    table (Sound Clone 1 when the Bazz Fuss takes Sound Clone 2). Only if
    number - 1 and number are identical and consecutive (the Sound Clone
    slots): this way the previous one keeps working the same. The library
    does not change size; it was never tested whether the loader accepts a
    module larger than the originals."""
    problems = check_firmware(fw)
    if problems:
        raise AsmError("invalid input firmware: " + "; ".join(problems))
    slot = sd.TYPES.index(slot_name.upper())
    table = sd.module_entries(fw)[slot]
    (e1, o1, s1), (e0, o0, s0) = table[number - 1:number + 1]
    if fw[o1:o1 + s1] != fw[o0:o0 + s0] or o1 + s1 != o0:
        raise AsmError(f"{slot_name} {number - 1} and {number} are not "
                       "identical consecutive modules (already patched?)")
    order = [number - 2] + [k for k in range(len(table))
                            if k not in (number - 2, number - 1, number)]
    donors = [(o, sz) for _, o, sz in (table[k] for k in order)
              if sz == s1 and o not in (o1, o0) and
              fw[o:o + sz] == fw[o1:o1 + s1]]
    if not donors:
        raise AsmError(f"there is no other {slot_name} module identical to "
                       f"{number - 1}")
    o2, s2 = donors[0]
    base, _ = sd.library_span(fw)
    out = bytearray(fw)
    struct.pack_into("<2I", out, e1, o2 - base, s2)
    struct.pack_into("<2I", out, e0, o1 - base, s1 + s0)
    # The merged place starts with the (identical) module and continues at zero.
    out[o1 + s1:o0 + s0] = bytes(s0)
    lib_start, _ = sd.library_span(out)
    struct.pack_into("<I", out, lib_start, sd.library_sum(out))
    out[CHECKSUM_OFFSET] = checksum(out)
    return bytes(out)


SOUND_CLONES = range(86, 91)    # Sound Clone 1-5 of FX1 and FX2


def _finish(out):
    lib_start, _ = sd.library_span(out)
    struct.pack_into("<I", out, lib_start, sd.library_sum(out))
    out[CHECKSUM_OFFSET] = checksum(out)
    return bytes(out)


def share_clones(fw, slot_name):
    """(new firmware, (start, end)): Sound Clone 2-5 of the block start
    using Sound Clone 1's bytes (the five modules are identical, so they
    work the same) and the place they took, contiguous, is left at zero
    for other modules."""
    problems = check_firmware(fw)
    if problems:
        raise AsmError("invalid input firmware: " + "; ".join(problems))
    slot = sd.TYPES.index(slot_name.upper())
    table = sd.module_entries(fw)[slot]
    _, o1, s1 = table[SOUND_CLONES[0]]
    end = o1 + s1
    for k in SOUND_CLONES[1:]:
        _, o, sz = table[k]
        if o != end or fw[o:o + sz] != fw[o1:o1 + s1]:
            raise AsmError(f"{slot_name} {k} is not a copy of Sound Clone 1"
                           " right after the previous one (already patched?)")
        end = o + sz
    base, _ = sd.library_span(fw)
    out = bytearray(fw)
    for k in SOUND_CLONES[1:]:
        struct.pack_into("<2I", out, table[k][0], o1 - base, s1)
    start = o1 + s1
    out[start:end] = bytes(end - start)
    return _finish(out), (start, end)


def place_module(fw, slot_name, number, img, at):
    """New firmware with module (slot, number) at the absolute offset `at`
    of the library (a free place, at zero): the original module stays
    where it was, unused."""
    if len(img) % 4 or at % 4:
        raise AsmError("the image and its place must be multiples of 4")
    slot = sd.TYPES.index(slot_name.upper())
    entry, _, _ = sd.module_entries(fw)[slot][number]
    base, size = sd.library_span(fw)
    if not base + 4 <= at <= base + size - len(img) or \
            any(fw[at:at + len(img)]):
        raise AsmError("the module's place is not free")
    out = bytearray(fw)
    out[at:at + len(img)] = img
    struct.pack_into("<2I", out, entry, at - base, len(img))
    return _finish(out)


def relocate(fw, modules, hosts=None):
    """New firmware with the modules [(block, number, source text, name)]
    assembled and placed in the space freed by the Sound Clones of their
    block (share_clones); each one takes the kernel and the header of its
    original module. hosts: {block: other block} for blocks without Sound
    Clones (FX3): their modules go in the space freed in the other block
    (the library is one; only the table entry says where a module is).
    Returns (firmware, {block: free bytes left})."""
    free = {}
    hosts = hosts or {}
    for slot_name, number, text, name in modules:
        slot_name = slot_name.upper()
        host = hosts.get(slot_name, slot_name).upper()
        if host not in free:
            fw, span = share_clones(fw, host)
            free[host] = list(span)
        slot = sd.TYPES.index(slot_name)
        start, size = sd.module_table(fw)[slot][number]
        prog = asm.assemble(text, name)
        img = ldr.module_image(prog, fw[start:start + size],
                               ldr.read_zones(fw, slot))
        at, end = free[host]
        if at + len(img) > end:
            raise AsmError(f"{name}: does not fit in the free space of "
                           f"{host} ({end - at} bytes)")
        fw = place_module(fw, slot_name, number, img, at)
        free[host][0] = at + len(img)
    return fw, {k: e - s for k, (s, e) in free.items()}


def build(fw, slot_name, number, source_text, source_name):
    """Layers 2 to 4: from the source text to the patched firmware."""
    slot = sd.TYPES.index(slot_name.upper())
    start, size = sd.module_table(fw)[slot][number]
    prog = asm.assemble(source_text, source_name)
    img = ldr.module_image(prog, fw[start:start + size],
                           ldr.read_zones(fw, slot))
    return replace_module(fw, slot, number, img), len(img), size


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("firmware")
    ap.add_argument("slot", nargs="?", help="slot: FX1, FX2, AMP, ...")
    ap.add_argument("number", nargs="?", type=int,
                    help="module being replaced")
    ap.add_argument("source", nargs="?")
    ap.add_argument("-o", "--output")
    ap.add_argument("--check", action="store_true",
                    help="only checks the header and the sums")
    a = ap.parse_args()
    with open(a.firmware, "rb") as f:
        fw = f.read()
    if a.check:
        problems = check_firmware(fw)
        print("\n".join(problems) or f"correct (checksum 0x{fw[0x0E]:02X})")
        sys.exit(1 if problems else 0)
    if not (a.slot and a.number is not None and a.source and a.output):
        ap.error("missing block, number, source or -o")
    try:
        with open(a.source, encoding="utf-8") as f:
            new, used, size = build(fw, a.slot, a.number, f.read(), a.source)
    except AsmError as e:
        sys.exit(f"error: {e}")
    with open(a.output, "wb") as f:
        f.write(new)
    print(f"{a.output}: module {a.slot.upper()} {a.number} replaced "
          f"({used} of {size} bytes), checksum 0x{new[0x0E]:02X}")


if __name__ == "__main__":
    main()
