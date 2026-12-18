#!/usr/bin/env python3
"""ARM parameter tables: count, default values and, for the Wave Shaper,
the FX Sound Clone 5 slot (FX1 90 and FX2 90) with 7 parameters.

Tables (ARM block 2, uncompressed; they are only read):
- Parameter count per algorithm (GetPareNum, FUN_00018954): one byte per
  algorithm, FX1 at 0x80366374 and FX2 at 0x803663CF.
- Default values (FUN_00016790): 0x80368CA0 has one pointer per block type
  to a table of pointers per algorithm, and each one points to an array of
  16-bit values (0-100), one per parameter.
- FX1 names: per-algorithm index at 0x80366208 (GetParaName) into the
  table of string pointers (arm_names.py).
- Linked parameters (SyncTab.c, FUN_0001B3F8, called when a parameter is
  moved): per algorithm, one byte per parameter; 0 = no link, n = linked
  to parameter n - 1. The pointers are in the DTCM (compressed,
  0x200080D8 for FX1 and 0x200083B0 for FX2), but the arrays are here.
  Sound Clone 5's has 5 bytes: with 7 parameters, bytes 6 and 7 are the
  ones that follow, and the 7th (0x64, the first byte of the link value
  array of algorithm 0) linked parameter 7 to 99: when moving it, the
  assertion "ParaNum <= GetPareNum" (line 80 of
  algorithmParaNameConstData.c). They are set to 0. That value array is
  only read if algorithm 0 has links, and it has none.

When an effect is chosen, the ARM walks the parameters according to the
count, has room for 15 per block and always sends 15 to the DSP; the range
(0-100) and the conversion to 0-255 of parameters 6 and 7 of slot 90 are
the usual ones (verified by emulating FUN_000168CC and FUN_000201EC with
the count at 7). See effects/wave-shaper/description.md.

Space: Sound Clone 1-5 each have their own copy, identical and contiguous,
of the names (Gain, VOL, Bass, Middle, Treble) and of the default values
(all 50). Sound Clone 1-4 start sharing Sound Clone 1's copy and what the
copies of 2-5 took is left for the 7 names and values of slot 90. Those
copies are only read through their indices (checked by looking for
references in Ghidra).
"""

import struct

import arm_names as an
import sharc_patch as patch
from sharc_encode import AsmError

COUNTS = {0: an.FX1_COUNTS, 1: 0x803663CF}      # block type -> table
DEFAULTS = 0x80368CA0           # pointer per type -> pointers per algorithm
FX1_INDEX = an.FX1_INDEX
SOUND_CLONE = range(86, 91)     # Sound Clone 1-5 of FX1 and FX2
# Link arrays of Sound Clone 5 (DTCM pointers, verified in the tests) and
# their contents: 5 bytes of Sound Clone 5 and the 2 that follow.
SYNC_CLONE5 = {0: 0x80366A08, 1: 0x80366E3E}
SYNC_ORIGINAL = bytes(6) + b"\x64"
MAX_PARAMS = len(SYNC_ORIGINAL)
PARAM_MAX = 100
CLONE_DEFAULT = 50
FX1, FX2 = 0, 1


def _u32(fw, addr):
    return struct.unpack_from("<I", fw, an.file_offset(fw, addr))[0]


def count(fw, block, algorithm):
    return fw[an.file_offset(fw, COUNTS[block] + algorithm)]


def defaults_addr(fw, block, algorithm):
    table = _u32(fw, DEFAULTS + 4 * block)
    return _u32(fw, table + 4 * algorithm)


def defaults(fw, block, algorithm):
    """Default values (0-100) of an effect."""
    n = count(fw, block, algorithm)
    o = an.file_offset(fw, defaults_addr(fw, block, algorithm))
    return list(struct.unpack_from(f"<{n}H", fw, o))


def _check_values(values):
    for v in values:
        if not 0 <= v <= PARAM_MAX:
            raise AsmError(f"default value outside 0-{PARAM_MAX}: {v}")


def set_default(fw, block, algorithm, param, value, expected):
    """New firmware with one default value changed (it checks that the
    current one is `expected`)."""
    _check_values([value])
    if defaults(fw, block, algorithm)[param] != expected:
        raise AsmError(f"default value {param} of algorithm "
                       f"{algorithm} is not {expected} (already patched?)")
    out = bytearray(fw)
    o = an.file_offset(fw, defaults_addr(fw, block, algorithm) + 2 * param)
    struct.pack_into("<H", out, o, value)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def set_count(fw, block, algorithm, n, expected):
    """New firmware with another count of visible parameters (it checks
    that the current one is `expected` and that n does not exceed it: the
    names and default values of the first n already exist)."""
    if count(fw, block, algorithm) != expected:
        raise AsmError(f"algorithm {algorithm} of block {block} does not "
                       f"have {expected} parameters (already patched?)")
    if not 1 <= n <= expected:
        raise AsmError(f"invalid count: {n}")
    out = bytearray(fw)
    out[an.file_offset(fw, COUNTS[block] + algorithm)] = n
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


CLONE2 = 87
CLONE2_DEFAULTS_AT = 24         # after the 7 values of the Wave Shaper


def set_clone2_defaults(fw, values):
    """New firmware with custom default values for Sound Clone 2
    (algorithm 87) in FX1 and FX2, without touching those of Sound Clone 1,
    3 and 4. If 87 shares Sound Clone 1's array (install_slot), its own goes
    in the free space install_slot left (first_d + 24, 5 values);
    otherwise, it is written to its own array."""
    _check_values(values)
    if len(values) != 5:
        raise AsmError("5 values expected")
    out = bytearray(fw)
    for block in (FX1, FX2):
        table = _u32(fw, DEFAULTS + 4 * block)
        first_d = defaults_addr(fw, block, SOUND_CLONE[0])
        own = defaults_addr(fw, block, CLONE2)
        if own == first_d:
            own = first_d + CLONE2_DEFAULTS_AT
            o = an.file_offset(fw, own)
            if any(fw[o:o + 10]):
                raise AsmError("the space for the Sound Clone 2 values "
                               f"of block {block} is not free")
            _put32(out, fw, table + 4 * CLONE2, own)
        elif defaults(fw, block, CLONE2) != [CLONE_DEFAULT] * 5:
            raise AsmError(f"the Sound Clone 2 values of block {block} "
                           "are not the original ones")
        o = an.file_offset(fw, own)
        out[o:o + 10] = struct.pack("<5H", *values)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


# Sound Clone 2 switches: GetParaMaxVal (FUN_000168CC) dispatches by block
# type to a switch on (effect << 8 | parameter), compiled as a comparison
# tree (maximum 100 by default). The entry of the FX1 (0x16DBA) and FX2
# (0x17036) cases is detoured to a routine that returns 1 for the
# requested parameters of algorithm 87 and otherwise does the 2
# overwritten instructions and returns. The routines go over two assertion
# messages of FUN_000168CC (only passed to the assertion handler, 0x42884).
MAXVAL_ENTRIES = {FX1: 0x16DBA, FX2: 0x17036}
MAXVAL_ENTRY_ORIGINAL = bytes.fromhex("f8b50c46")  # push {r3-r7,lr}; mov r4,r1
MAXVAL_CAVES = {FX1: (0x1697C, b"algor < algorithmParaAlgorCun[algorType]\0"),
                FX2: (0x169A8, b"ParaNum <= GetPareNum(algorType, algor)\0")}


def _thumb_b_w(addr, target):
    """b.w (T4) de addr a target."""
    off = target - (addr + 4)
    if off % 2 or not -(1 << 24) <= off < (1 << 24):
        raise AsmError(f"b.w out of range: 0x{addr:X} -> 0x{target:X}")
    v = off & 0x1FFFFFF
    s, i1, i2 = v >> 24, (v >> 23) & 1, (v >> 22) & 1
    imm10, imm11 = (v >> 12) & 0x3FF, (v >> 1) & 0x7FF
    j1, j2 = (~(i1 ^ s)) & 1, (~(i2 ^ s)) & 1
    hi = 0xF000 | (s << 10) | imm10
    lo = 0x9000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hi, lo)


def switch_stub(cave, entry, algorithm, params):
    """Routine (24 bytes) for two parameters: if r1 == algorithm and r2 is
    one of params, r0 = 1 and it returns; otherwise, the original push/mov
    and b.w to entry + 4."""
    p0, p1 = params
    code = struct.pack("<8H",
                       0x2900 | algorithm,      # cmp r1,#alg
                       0xD105,                  # bne orig (+16)
                       0x2A00 | p0,             # cmp r2,#p0
                       0xD001,                  # beq ret (+12)
                       0x2A00 | p1,             # cmp r2,#p1
                       0xD101,                  # bne orig (+16)
                       0x2001,                  # movs r0,#1
                       0x4770)                  # bx lr
    code += MAXVAL_ENTRY_ORIGINAL
    return code + _thumb_b_w(cave + len(code), entry + 4)


def set_clone2_switches(fw, params=(2, 3)):
    """New firmware in which parameters `params` of Sound Clone 2
    (algorithm 87) of FX1 and FX2 have maximum 1 (switches, like
    Screamood's Fat and Air: the DSP receives 0 or 1)."""
    out = bytearray(fw)
    for block in (FX1, FX2):
        entry = MAXVAL_ENTRIES[block]
        cave, original = MAXVAL_CAVES[block]
        o = an.file_offset(fw, entry)
        if fw[o:o + 4] != MAXVAL_ENTRY_ORIGINAL:
            raise AsmError(f"the GetParaMaxVal entry of block {block} "
                           "is not the expected one (already patched?)")
        c = an.file_offset(fw, cave)
        if fw[c:c + len(original)] != original:
            raise AsmError(f"the space at 0x{cave:X} is not the expected "
                           "message (already patched?)")
        stub = switch_stub(cave, entry, CLONE2, params)
        out[c:c + len(original)] = stub.ljust(len(original), b"\0")
        out[o:o + 4] = _thumb_b_w(entry, cave)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


# Sound Clone 2 names: what is left free of the two messages after the
# set_clone2_switches routines. The (aligned) pointer array goes at the end
# of the FX2 one and the new strings at the end of the FX1 one; those that
# already exist in the FX1 name table are reused. FX1's GetParaName reads
# the array through FX1_INDEX[87]; FX2 takes it from there with the
# arm_names.rename routine (fx2_also).
CLONE2_STUB = 24                # bytes of each switch routine
CLONE2_ARRAY = (MAXVAL_CAVES[FX2][0] + CLONE2_STUB,
                len(MAXVAL_CAVES[FX2][1]) - CLONE2_STUB)
CLONE2_STRINGS = (MAXVAL_CAVES[FX1][0] + CLONE2_STUB,
                  len(MAXVAL_CAVES[FX1][1]) - CLONE2_STUB)


def _existing_name(fw, name):
    """Address of a string of the FX1 name table equal to name (None if
    there is none)."""
    for alg in range(an.FX1_ALGORITHMS):
        for e in an.param_entries(fw, alg):
            if an._string(fw, _u32(fw, e)) == name:
                return _u32(fw, e)
    return None


def set_clone2_names(fw, names):
    """New firmware with the parameter names of Sound Clone 2 (algorithm
    87) of FX1 changed (as many as its parameter count). Requires
    set_clone2_switches."""
    if len(names) != count(fw, FX1, CLONE2):
        raise AsmError(f"Sound Clone 2 has {count(fw, FX1, CLONE2)} "
                       f"parameters and {len(names)} names were given")
    an.check_name_list(names)
    array, array_space = CLONE2_ARRAY
    strings, strings_space = CLONE2_STRINGS
    if 4 * len(names) > array_space:
        raise AsmError("the name pointers do not fit")
    for addr, n in (CLONE2_ARRAY, CLONE2_STRINGS):
        o = an.file_offset(fw, addr)
        if any(fw[o:o + n]):
            raise AsmError(f"the space at 0x{addr:X} is not free "
                           "(missing set_clone2_switches or already patched?)")
    out = bytearray(fw)
    blob, ptrs = b"", []
    for name in names:
        addr = _existing_name(fw, name)
        if addr is None:
            addr = strings + len(blob)
            blob += name.encode() + b"\0"
        ptrs.append(addr)
    if len(blob) > strings_space:
        raise AsmError(f"the new strings take {len(blob)} bytes and the room is "
                       f"{strings_space}")
    o = an.file_offset(fw, strings)
    out[o:o + len(blob)] = blob
    struct.pack_into(f"<{len(ptrs)}I", out, an.file_offset(fw, array), *ptrs)
    _put32(out, fw, FX1_INDEX + 4 * CLONE2, array)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def _check_sound_clone(fw):
    """What is taken for granted about the Sound Clone 1-5 tables."""
    first = _u32(fw, FX1_INDEX + 4 * SOUND_CLONE[0])
    for k, alg in enumerate(SOUND_CLONE):
        if an.param_names(fw, alg) != list(an.SOUND_CLONE_PARAMS) or \
                _u32(fw, FX1_INDEX + 4 * alg) != first + 20 * k:
            raise AsmError(f"the names of FX1 {alg} are not the expected "
                           "Sound Clone ones (another version or already patched?)")
        for block in (FX1, FX2):
            first_d = defaults_addr(fw, block, SOUND_CLONE[0])
            if count(fw, block, alg) != 5 or \
                    defaults(fw, block, alg) != [CLONE_DEFAULT] * 5 or \
                    defaults_addr(fw, block, alg) != first_d + 10 * k:
                raise AsmError(f"the table of block {block}, algorithm "
                               f"{alg} is not the expected Sound Clone one")
    if an.FX1_INDEX != first + 20 * len(SOUND_CLONE):
        raise AsmError("the Sound Clone names do not end at the index")


def _put32(out, fw, addr, value):
    struct.pack_into("<I", out, an.file_offset(fw, addr), value)


def install_slot(fw, names, values, effect):
    """New firmware with the Sound Clone 5 slot of FX1 and FX2 turned into
    an effect of len(names) parameters (6 to 7), with those names, default
    values and effect name."""
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("invalid input firmware: " + "; ".join(problems))
    _check_sound_clone(fw)
    n = len(names)
    if not 5 < n <= MAX_PARAMS or len(values) != n:
        raise AsmError("6 or 7 names and as many values expected")
    _check_values(values)
    blob = an.check_name_list(names)
    clone1, clone5 = SOUND_CLONE[0], SOUND_CLONE[-1]
    out = bytearray(fw)
    # Names: 2-4 share 1's copy; in the place of 2-5 go the pointer array
    # of slot 90 and its strings.
    first = _u32(fw, FX1_INDEX + 4 * clone1)
    free, space = first + 20, 20 * (len(SOUND_CLONE) - 1)
    strings = free + 4 * n
    if 4 * n + len(blob) > space:
        raise AsmError(f"the names take {4 * n + len(blob)} bytes and the "
                       f"room is {space}")
    o = an.file_offset(fw, free)
    out[o:o + space] = b"\0" * space
    out[o + 4 * n:o + 4 * n + len(blob)] = blob
    offsets = [sum(len(x) + 1 for x in names[:k]) for k in range(n)]
    struct.pack_into(f"<{n}I", out, o, *(strings + k for k in offsets))
    for alg in SOUND_CLONE[1:-1]:
        _put32(out, fw, FX1_INDEX + 4 * alg, first)
    _put32(out, fw, FX1_INDEX + 4 * clone5, free)
    # Default values and count, in FX1 and FX2.
    for block in (FX1, FX2):
        table = _u32(fw, DEFAULTS + 4 * block)
        first_d = defaults_addr(fw, block, clone1)
        o = an.file_offset(fw, first_d + 10)
        out[o:o + 40] = struct.pack(f"<{n}H", *values).ljust(40, b"\0")
        for alg in SOUND_CLONE[1:-1]:
            _put32(out, fw, table + 4 * alg, first_d)
        _put32(out, fw, table + 4 * clone5, first_d + 10)
        out[an.file_offset(fw, COUNTS[block] + clone5)] = n
        o = an.file_offset(fw, SYNC_CLONE5[block])
        if fw[o:o + len(SYNC_ORIGINAL)] != SYNC_ORIGINAL:
            raise AsmError(f"the Sound Clone 5 links of block {block} "
                           "are not the expected ones")
        out[o:o + n] = bytes(n)
    for addr in an.CLONE5_NAMES:
        an.replace_text(fw, out, addr, an.CLONE5_ORIGINAL, effect,
                        "the Sound Clone 5 name")
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def _known_strings(fw):
    """String -> address, of the FX1 parameter names."""
    found = {}
    for alg in range(an.FX1_ALGORITHMS):
        for e in an.param_entries(fw, alg):
            p = _u32(fw, e)
            found.setdefault(an._string(fw, p), p)
    return found


# Reserve space for name_clone, only if it does not fit in what install_slot
# left free (with the Bazz Fuss, which takes part of it): the assertion
# message "algorType < MAX_ALGOR_NUM" of GetParaMaxVal (FUN_000168CC), only
# passed to the assertion handler (0x42884), with its padding. It is
# followed by a literal (0x16978) that is not touched.
SPARE_CAVE = (0x1695C, b"algorType < MAX_ALGOR_NUM\0\0\0")


def _free_regions(fw):
    """Free space for name_clone: what install_slot left after the default
    values of slot 90 (40 bytes per block), without the value arrays of
    other Sound Clones already there (Sound Clone 2's with the Bazz Fuss),
    and at the end the SPARE_CAVE message.
    Returns [[address, end], ...]."""
    regions = []
    for block in (FX1, FX2):
        start = defaults_addr(fw, block, SOUND_CLONE[-1])
        end = start + 40
        start += 2 * count(fw, block, SOUND_CLONE[-1])
        for alg in SOUND_CLONE[:-1]:
            own = defaults_addr(fw, block, alg)
            if start <= own < end:
                start = max(start, own + 2 * 5)     # 5 Sound Clone values
        o = an.file_offset(fw, start)
        if any(fw[o:o + end - start]):
            raise AsmError(f"the free space of block {block} is not "
                           "empty (already patched?)")
        regions.append([start, end])
    cave, original = SPARE_CAVE
    o = an.file_offset(fw, cave)
    if fw[o:o + len(original)] == original:
        regions.append([cave, cave + len(original)])
    return regions


def _alloc(regions, size, align):
    for r in regions:
        at = -(-r[0] // align) * align
        if at + size <= r[1]:
            r[0] = at + size
            return at
    raise AsmError(f"{size} more bytes do not fit in the free space")


# Sound Clone algorithm -> (effect name strings, original).
CLONE_NAMES = {an.SOUND_CLONE3: (an.CLONE3_NAMES, an.CLONE3_ORIGINAL),
               an.SOUND_CLONE4: (an.CLONE4_NAMES, an.CLONE4_ORIGINAL)}


def _find_names(fw, names):
    """Address of len(names) consecutive pointers to those names that are
    already in the FX1 arrays, without those of Sound Clone or
    Screamood/gate (which the patches change); None if there are none."""
    known = _known_strings(fw)
    if any(n not in known for n in names):
        return None
    owned = set()
    for alg in range(an.FX1_ALGORITHMS):
        if alg not in SOUND_CLONE and alg != an.SCREAMOOD["FX1"]:
            owned.update(an.param_entries(fw, alg))
    want = [known[n] for n in names]
    for at in sorted(owned):
        span = [at + 4 * k for k in range(len(names))]
        if all(a in owned for a in span) and \
                [_u32(fw, a) for a in span] == want:
            return at
    return None


def _find_values(fw, values, regions):
    """Address of an existing default value array that starts with values
    (FX1 or FX2, without Sound Clone or Screamood/gate, which the patches
    change), outside the free space; None if there is none."""
    skip = {FX1: set(SOUND_CLONE) | {an.SCREAMOOD["FX1"]},
            FX2: set(SOUND_CLONE) | {an.SCREAMOOD["FX2"]}}
    want = list(values)
    for block in (FX1, FX2):
        for alg in range(an.FX1_ALGORITHMS):
            if alg in skip[block]:
                continue
            try:
                have = defaults(fw, block, alg)
                base = defaults_addr(fw, block, alg)
            except (AsmError, IndexError, struct.error):
                continue
            for i in range(len(have) - len(want) + 1):
                at = base + 2 * i
                if have[i:i + len(want)] == want and \
                        not any(a <= at < b for a, b in regions):
                    return at
    return None


def name_clone(fw, names, values, effect, algorithm=an.SOUND_CLONE4):
    """name_clones with a single Sound Clone."""
    return name_clones(fw, [(algorithm, names, values, effect)])


def name_clones(fw, clones):
    """New firmware with Sound Clone 3 and/or 4 of FX1 and FX2 with custom
    names, default values and effect name. clones: [(algorithm, names,
    values, effect)], 1 to 5 names (with fewer than 5 the count of visible
    parameters in FX1 and FX2 is reduced). Requires install_slot: it uses
    the space left free after the default values of slot 90 (and
    SPARE_CAVE if that is not enough, with the Bazz Fuss); that is why all
    of them go in a single call. The names that already exist in the FX1
    table are reused, and so are the name pointers and the equal default
    values of another algorithm (_find_names, _find_values). The FX2 names
    come from the FX1 ones with arm_names.rename(..., fx2_also=(...))."""
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("invalid input firmware: " + "; ".join(problems))
    clone1 = SOUND_CLONE[0]
    algs = [c[0] for c in clones]
    if len(set(algs)) != len(algs):
        raise AsmError("a Sound Clone appears twice")
    for algorithm, names, values, _ in clones:
        if algorithm not in CLONE_NAMES or \
                _u32(fw, FX1_INDEX + 4 * algorithm) != \
                _u32(fw, FX1_INDEX + 4 * clone1) or \
                any(defaults_addr(fw, b, algorithm) !=
                    defaults_addr(fw, b, clone1) for b in (FX1, FX2)):
            raise AsmError(f"FX1/FX2 {algorithm} does not share the Sound "
                           "Clone 1 tables (missing install_slot or already "
                           "patched?)")
        if not 1 <= len(names) <= 5 or len(values) != len(names):
            raise AsmError("1 to 5 names and as many values expected")
        an.check_name_list(names)
        _check_values(values)
    regions = _free_regions(fw)
    known = _known_strings(fw)
    writes = []
    for algorithm, names, values, _ in clones:
        n = len(names)
        array = _find_names(fw, names)
        if array is None:
            array = _alloc(regions, 4 * n, 4)
            addrs = []
            for name in names:
                if name not in known:
                    known[name] = _alloc(regions, len(name) + 1, 1)
                    writes.append((known[name], name.encode() + b"\0"))
                addrs.append(known[name])
            writes.append((array, struct.pack(f"<{n}I", *addrs)))
        vals = _find_values(fw, values, regions)
        if vals is None:
            vals = _alloc(regions, 2 * n, 2)
            writes.append((vals, struct.pack(f"<{n}H", *values)))
        writes.append((FX1_INDEX + 4 * algorithm, struct.pack("<I", array)))
        for block in (FX1, FX2):
            table = _u32(fw, DEFAULTS + 4 * block)
            writes.append((table + 4 * algorithm, struct.pack("<I", vals)))
    cave, original = SPARE_CAVE
    if len(regions) > 2 and regions[2][0] != cave:
        writes.insert(0, (cave, bytes(len(original))))  # it is used: without
    out = bytearray(fw)                                 # the message
    for addr, data in writes:
        o = an.file_offset(fw, addr)
        out[o:o + len(data)] = data
    for algorithm, names, _, effect in clones:
        for block in (FX1, FX2):
            if count(fw, block, algorithm) != 5:
                raise AsmError(f"algorithm {algorithm} of block {block}"
                               " does not have 5 parameters (already patched?)")
            out[an.file_offset(fw, COUNTS[block] + algorithm)] = len(names)
        addrs, text = CLONE_NAMES[algorithm]
        for addr in addrs:
            an.replace_text(fw, out, addr, text, effect,
                            f"the Sound Clone {algorithm - 85} name")
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)
