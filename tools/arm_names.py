#!/usr/bin/env python3
"""Changes Screamood's names (effect and parameters) in the ARM, in FX1
and in FX2.

- FX1 parameters: the FX1 table (0x80365C6C, in ARM block 2,
  uncompressed) has one string pointer per parameter, in the internal
  order of the algorithms (count per algorithm at 0x80366374). The strings
  are shared between effects ("Gain" is used by 36 parameters): new
  strings are written and Screamood's pointers are changed.
- FX2 parameters: their table is in the DTCM, compressed, and cannot be
  edited. The jump of the FX2 case of GetParaName (0x176FA) is detoured to
  a routine: if the algorithm is 4 (Screamood in FX2) it returns the name
  from the FX1 33 array (the same names); otherwise, it continues along
  the original path. With fx2_also, other FX2 algorithms also take the
  names of the same algorithm in FX1 (slots 90 of the Wave Shaper, 89 of
  the fuzz and 87 of the Bazz Fuss); see choose_fx2_stub.
- Effect name: the FX1 and FX2 tables point to the same "Screamood"
  string (only those two references), so the text is edited.

The new strings and the routine go in the space of the two assertion
messages of GetParaName (0x1763C-0x1768F, in the ITCM): the assertion
handler only shows them on a fatal error screen. Before writing, it
checks that every byte to change is the one of firmware V3.1.

Usage:
  arm_names.py input.bin Upper Lower Pre-LP "Octave up" Aggressive \\
      --effect "Asym Gate" -o output.bin
"""

import argparse
import struct
import sys

import sharc_patch as patch
from sharc_encode import AsmError

# Blocks of the ARM section (subheader at 0x50): block 1 in the ITCM
# (address 0) and block 2 in SDRAM (0x80000000).
ARM_SECTION, SUBHEADER = 0x50, 0x1C
FX1_NAMES = 0x80365C6C          # table of pointers to FX1 names
FX1_INDEX = 0x80366208          # per algorithm: its first entry
FX1_COUNTS = 0x80366374         # parameters per FX1 algorithm (bytes)
FX1_ALGORITHMS = 91
NAME_MAX = 12                   # the longest name in the firmware
# Space for the strings: the assertion messages of GetParaName.
CAVE, CAVE_ORIGINAL = 0x1763C, (
    b"algor < algorithmParaAlgorCun[algorType]\0\0\0\0"
    b"ParaNum <= GetPareNum(algorType, algor)\0")
NAMES_SPACE = 44                # the first message; the second: the routine
# FX2 case of GetParaName: "cmp r0,#1; beq 0x17700" and at 0x17700 the path
# through the DTCM table (literal 0x20006984 at 0x1770C).
FX2_BRANCH, FX2_BRANCH_ORIGINAL = 0x176FA, bytes.fromhex("01d0")
FX2_PATH, FX2_PATH_ORIGINAL = 0x17700, bytes.fromhex(
    "024850f8210050f822007047" "8469" "0020")
STUB = CAVE + NAMES_SPACE       # 0x17668, 4-aligned
EFFECT_NAME = 0x8049876C        # "Screamood", shared by FX1 and FX2
EFFECT_ORIGINAL = b"Screamood\0\0\0"
SCREAMOOD = {"FX1": 33, "FX2": 4}
SCREAMOOD_PARAMS = ("Gain", "Tone", "Volume", "Fat", "Air")
# FX Sound Clone 5: algorithm 90 in FX1 and in FX2 (clone position 5,
# shared by both blocks). See docs/sound-clone.md.
SOUND_CLONE5 = 90
SOUND_CLONE_PARAMS = ("Gain", "VOL", "Bass", "Middle", "Treble")
# "Sound Clone 5" strings of the effect name (FX1 and FX2 cases of
# FUN_00015a68), shown while the clone position is empty.
CLONE5_NAMES = (0x15CD8, 0x15D9C)
CLONE5_ORIGINAL = b"Sound Clone 5\0\0\0"
SOUND_CLONE4 = 89
CLONE4_NAMES = (0x15CC8, 0x15D8C)           # the same for Sound Clone 4
CLONE4_ORIGINAL = b"Sound Clone 4\0\0\0"
SOUND_CLONE3 = 88
CLONE3_NAMES = (0x15CB8, 0x15D7C)           # and for Sound Clone 3
CLONE3_ORIGINAL = b"Sound Clone 3\0\0\0"
# The same for Sound Clone 2 (algorithm 87), 16 bytes before each one.
SOUND_CLONE2 = 87
CLONE2_NAMES = (0x15CA8, 0x15D6C)
CLONE2_ORIGINAL = b"Sound Clone 2\0\0\0"


def rename_clone2(fw, effect):
    """New firmware with Sound Clone 2's effect name changed in FX1 and
    FX2."""
    out = bytearray(fw)
    for addr in CLONE2_NAMES:
        replace_text(fw, out, addr, CLONE2_ORIGINAL, effect,
                     "the Sound Clone 2 name")
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def file_offset(fw, addr):
    """File position of an ARM address."""
    block1 = struct.unpack_from("<I", fw, ARM_SECTION + 4)[0]
    base = ARM_SECTION + SUBHEADER
    if addr < block1:
        return base + addr
    if 0x80000000 <= addr:
        return base + block1 + (addr - 0x80000000)
    raise AsmError(f"address outside the ARM section: 0x{addr:X}")


def _u32(fw, addr):
    return struct.unpack_from("<I", fw, file_offset(fw, addr))[0]


def _string(fw, addr):
    o = file_offset(fw, addr)
    return fw[o:fw.index(b"\0", o)].decode("latin1")


def param_entries(fw, algorithm):
    """Addresses of the FX1 table entries of an algorithm (through the
    index, like GetParaName)."""
    if not 0 <= algorithm < FX1_ALGORITHMS:
        raise AsmError(f"invalid FX1 algorithm: {algorithm}")
    first = _u32(fw, FX1_INDEX + 4 * algorithm)
    n = fw[file_offset(fw, FX1_COUNTS + algorithm)]
    return [first + 4 * k for k in range(n)]


def param_names(fw, algorithm):
    return [_string(fw, _u32(fw, e)) for e in param_entries(fw, algorithm)]


def _check_names(names, count):
    if len(names) != count:
        raise AsmError(f"the effect has {count} parameters and {len(names)} "
                       "names were given")
    blob = check_name_list(names)
    if len(blob) > NAMES_SPACE:
        raise AsmError(f"the names take {len(blob)} bytes and the room is "
                       f"{NAMES_SPACE}")
    return blob


def check_name_list(names):
    """Validates parameter names; returns their strings back to back."""
    for n in names:
        if not n or len(n) > NAME_MAX or not n.isascii() or \
                not n.isprintable():
            raise AsmError(f"invalid name (ASCII, 1 to {NAME_MAX} "
                           f"characters): {n!r}")
    return b"".join(n.encode() + b"\0" for n in names)


def _thumb_branch(cond, at, target):
    """16-bit B<cond> (T1): range from -256 to +254 bytes."""
    off = target - (at + 4)
    if off % 2 or not -256 <= off <= 254:
        raise AsmError(f"branch out of range: 0x{at:X} -> 0x{target:X}")
    return struct.pack("<H", 0xD000 | cond << 8 | (off >> 1) & 0xFF)


EQ, NE, CC, HI = 0, 1, 3, 8


def _ldr_literal(at, literal):
    """LDR r0,[pc,#imm] de 16 bits (T1)."""
    off = literal - ((at + 4) & ~3)
    if off % 4 or not 0 <= off <= 1020:
        raise AsmError(f"literal out of range: 0x{at:X} -> 0x{literal:X}")
    return struct.pack("<H", 0x4800 | off // 4)


def _branch(at, target):
    """16-bit B (T2): range from -2048 to +2046 bytes."""
    off = target - (at + 4)
    if off % 2 or not -2048 <= off <= 2046:
        raise AsmError(f"branch out of range: 0x{at:X} -> 0x{target:X}")
    return struct.pack("<H", 0xE000 | (off >> 1) & 0x7FF)


def fx2_stub_tables(tables):
    """FX2 case routine with explicit arrays, one literal per algorithm
    (the one of the firmware tested with the Wave Shaper; with 3
    algorithms it does not fit). tables:
    [(FX2 algorithm, address of its array of name pointers)].
    If r1 is one of those algorithms it returns array[r2]; otherwise, it
    continues along the original path:

        cmp r1,#a0 ; beq L0 ; ... ; b original
        L0: ldr r0,=array0 ; b lookup ; ... ; Ln: ldr r0,=array_n
        lookup: ldr.w r0,[r0,r2,lsl #2] ; bx lr ; literals
    """
    n = len(tables)
    loads = STUB + 4 * n + 2                   # first "ldr r0,=..."
    lookup = loads + 4 * n - 2
    literals = (lookup + 6 + 3) & ~3
    code = b""
    for k, (alg, _) in enumerate(tables):
        code += struct.pack("<H", 0x2900 | alg)                  # cmp r1,#
        code += _thumb_branch(EQ, STUB + len(code), loads + 4 * k)
    code += _branch(STUB + len(code), FX2_PATH)
    for k in range(n):
        code += _ldr_literal(STUB + len(code), literals + 4 * k)
        if k < n - 1:
            code += _branch(STUB + len(code), lookup)
    code += bytes.fromhex("50f82200")             # ldr.w r0,[r0,r2,lsl #2]
    code += bytes.fromhex("7047")                 # bx lr
    code = code.ljust(literals - STUB, b"\0")
    return code + struct.pack(f"<{n}I", *(addr for _, addr in tables))


def fx2_stub_range(screamood, clones):
    """FX2 case routine (r1 = algorithm, r2 = parameter). screamood: array
    of name pointers for FX2 4. clones: consecutive FX2 algorithms (Sound
    Clone) that take the names of the same algorithm in FX1, reading the
    FX1 index (FX1_INDEX). Otherwise, it continues along the original path:

        cmp r1,#4 ; beq L0
        [cmp r1,#lo ; blo original ; cmp r1,#hi ; bhi original
         ldr r0,=FX1_INDEX ; ldr.w r0,[r0,r1,lsl #2] ; b lookup]
        b original                   (without clones)
        L0: ldr r0,=screamood
        lookup: ldr.w r0,[r0,r2,lsl #2] ; bx lr ; literals
    """
    lo, hi = (min(clones), max(clones)) if clones else (0, -1)
    if clones and sorted(clones) != list(range(lo, hi + 1)):
        raise AsmError(f"the FX2 algorithms {clones} are not consecutive")
    head = 16 if clones else 2          # what follows "cmp; beq"
    l0 = STUB + 4 + head
    lookup = l0 + 2
    literals = (lookup + 6 + 3) & ~3
    code = struct.pack("<H", 0x2900 | SCREAMOOD["FX2"])
    code += _thumb_branch(EQ, STUB + 2, l0)
    if clones:
        code += struct.pack("<H", 0x2900 | lo)
        code += _thumb_branch(CC, STUB + len(code), FX2_PATH)
        code += struct.pack("<H", 0x2900 | hi)
        code += _thumb_branch(HI, STUB + len(code), FX2_PATH)
        code += _ldr_literal(STUB + len(code), literals)
        code += bytes.fromhex("50f82100")         # ldr.w r0,[r0,r1,lsl #2]
        code += _branch(STUB + len(code), lookup)
    else:
        code += _branch(STUB + len(code), FX2_PATH)
    code += _ldr_literal(STUB + len(code), literals + 4 * bool(clones))
    code += bytes.fromhex("50f82200")             # ldr.w r0,[r0,r2,lsl #2]
    code += bytes.fromhex("7047")                 # bx lr
    code = code.ljust(literals - STUB, b"\0")
    if clones:
        code += struct.pack("<I", FX1_INDEX)
    return code + struct.pack("<I", screamood)


def fx2_stub(screamood, fx1_algs=()):
    """FX2 case routine with one comparison per algorithm, for when the
    fx2_stub_tables one does not fit and the algorithms are not
    consecutive (gate, Wave Shaper and Bazz Fuss). If r1 is 4 it returns
    screamood[r2] (the FX1 33 array); if it is one of fx1_algs, it returns
    the name of that same algorithm in FX1 (FX1_INDEX[r1][r2]); otherwise,
    it continues along the original path:

        cmp r1,#4 ; beq S ; cmp r1,#a ; beq F ; ... ; b original
        [F: ldr r0,=FX1_INDEX ; ldr.w r0,[r0,r1,lsl #2] ; b lookup]
        S: ldr r0,=screamood
        lookup: ldr.w r0,[r0,r2,lsl #2] ; bx lr ; literals
    """
    algs = list(fx1_algs)
    cmps = 4 * (1 + len(algs)) + 2
    fx1 = STUB + cmps                           # F
    s = fx1 + (8 if algs else 0)                # S
    lookup = s + 2
    literals = (lookup + 6 + 3) & ~3
    code = struct.pack("<H", 0x2900 | SCREAMOOD["FX2"])
    code += _thumb_branch(EQ, STUB + len(code), s)
    for alg in algs:
        code += struct.pack("<H", 0x2900 | alg)                  # cmp r1,#
        code += _thumb_branch(EQ, STUB + len(code), fx1)
    code += _branch(STUB + len(code), FX2_PATH)
    lits = [screamood]
    if algs:
        lits = [FX1_INDEX, screamood]
        code += _ldr_literal(STUB + len(code), literals)
        code += bytes.fromhex("50f82100")         # ldr.w r0,[r0,r1,lsl #2]
        code += _branch(STUB + len(code), lookup)
    code += _ldr_literal(STUB + len(code), literals + 4 * (len(lits) - 1))
    code += bytes.fromhex("50f82200")             # ldr.w r0,[r0,r2,lsl #2]
    code += bytes.fromhex("7047")                 # bx lr
    code = code.ljust(literals - STUB, b"\0")
    return code + struct.pack(f"<{len(lits)}I", *lits)


def _clone_gap_ok(fw, algs):
    """Whether the range min(algs)..max(algs) only adds Sound Clones with
    their original names (in FX2 they are the same as in FX1: verified in
    the emulator), which are the same when read from FX1."""
    gap = set(range(min(algs), max(algs) + 1)) - set(algs)
    return all(86 <= alg <= 90 and
               param_names(fw, alg) == list(SOUND_CLONE_PARAMS)
               for alg in gap)


def choose_fx2_stub(fw, screamood, algs=()):
    """FX2 case routine for the algorithms algs (which take the names of
    the same algorithm in FX1). The first form that fits is used, in the
    order they were tested, so the already tested firmwares do not change:
    one literal per algorithm (gate and Wave Shaper), the Sound Clone range
    if they are consecutive (Fuzz Factory), the list of comparisons (Bazz
    Fuss) and, if that does not fit either, the range with the Sound Clones
    in between unchanged (Fuzz Factory and Bazz Fuss: 87-90 with 88)."""
    space = len(CAVE_ORIGINAL) - NAMES_SPACE
    tables = [(SCREAMOOD["FX2"], screamood)]
    tables += [(alg, _u32(fw, FX1_INDEX + 4 * alg)) for alg in algs]
    stub = fx2_stub_tables(tables)
    if len(stub) <= space:
        return stub
    lo, hi = min(algs), max(algs)
    if sorted(algs) == list(range(lo, hi + 1)):
        stub = fx2_stub_range(screamood, tuple(algs))
        if len(stub) <= space:
            return stub
    stub = fx2_stub(screamood, algs)
    if len(stub) <= space or not _clone_gap_ok(fw, algs):
        return stub
    return fx2_stub_range(screamood, tuple(range(lo, hi + 1)))


def _expect(fw, addr, original, what):
    o = file_offset(fw, addr)
    if fw[o:o + len(original)] != original:
        raise AsmError(f"{what} does not have the expected contents "
                       "(another version or already patched?)")
    return o


def _check_current(fw, algorithm, expected):
    old = param_names(fw, algorithm)
    if old != list(expected):
        raise AsmError(f"the current names of FX1 {algorithm} are {old}, "
                       f"expected {list(expected)}")


def rename(fw, names, effect=None, fx2_also=()):
    """New firmware with Screamood's names changed in FX1 and FX2.
    effect: new effect name (None leaves it as it is).
    fx2_also: FX2 algorithms that take the names of the same algorithm in
    FX1 (slot 90 after arm_params.install_slot, Sound Clone 4 after
    arm_params.name_clone and Sound Clone 2 after
    arm_params.set_clone2_names)."""
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("invalid input firmware: " + "; ".join(problems))
    entries = param_entries(fw, SCREAMOOD["FX1"])
    blob = _check_names(names, len(entries))
    _check_current(fw, SCREAMOOD["FX1"], SCREAMOOD_PARAMS)
    cave = _expect(fw, CAVE, CAVE_ORIGINAL, "the assertion space")
    branch = _expect(fw, FX2_BRANCH, FX2_BRANCH_ORIGINAL, "the FX2 case")
    _expect(fw, FX2_PATH, FX2_PATH_ORIGINAL, "the FX2 path")
    stub = choose_fx2_stub(fw, entries[0], tuple(fx2_also))
    space = len(CAVE_ORIGINAL) - NAMES_SPACE
    if len(stub) > space:
        raise AsmError(f"the FX2 routine takes {len(stub)} bytes and the room is "
                       f"{space}")
    out = bytearray(fw)
    out[cave:cave + len(CAVE_ORIGINAL)] = (blob.ljust(NAMES_SPACE, b"\0")
                                           + stub).ljust(
                                               len(CAVE_ORIGINAL), b"\0")
    addrs = [CAVE + sum(len(n) + 1 for n in names[:k])
             for k in range(len(names))]
    for entry, addr in zip(entries, addrs):
        struct.pack_into("<I", out, file_offset(fw, entry), addr)
    out[branch:branch + 2] = _thumb_branch(EQ, FX2_BRANCH, STUB)
    if effect is not None:
        replace_text(fw, out, EFFECT_NAME, EFFECT_ORIGINAL, effect,
                     "the effect name")
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def replace_text(fw, out, addr, original, text, what):
    """Changes a string in place (what fit before fits, with its final 0)."""
    if not text or len(text) >= len(original) or \
            not text.isascii() or not text.isprintable():
        raise AsmError(f"{what}: invalid name (ASCII, 1 to "
                       f"{len(original) - 1} characters): {text!r}")
    o = _expect(fw, addr, original, what)
    out[o:o + len(original)] = text.encode().ljust(len(original), b"\0")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("firmware")
    ap.add_argument("names", nargs="+", help="names of the 5 parameters")
    ap.add_argument("--effect", help="new effect name")
    ap.add_argument("-o", "--output", required=True)
    a = ap.parse_args()
    with open(a.firmware, "rb") as f:
        fw = f.read()
    try:
        new = rename(fw, a.names, a.effect)
    except AsmError as e:
        sys.exit(f"error: {e}")
    with open(a.output, "wb") as f:
        f.write(new)
    print(f"{a.output}: {param_names(new, SCREAMOOD['FX1'])}, "
          f"checksum 0x{new[patch.CHECKSUM_OFFSET]:02X}")


if __name__ == "__main__":
    main()
