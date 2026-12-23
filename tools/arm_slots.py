#!/usr/bin/env python3
"""Custom effects in normal FX1 and FX2 slots (ARM side).

Each effect (Effect) replaces one FX1 algorithm and one FX2 algorithm
(they can have different numbers: the Smart Gate is FX1 9 and FX2 31).
install() changes, for all of them at once:

- Parameter count: one byte per algorithm (COUNTS, FX1 and FX2).
- FX1 names: the per-algorithm index (FX1_INDEX) points to a new array of
  string pointers; the strings already in the FX1 table are reused.
- FX2 names (its table is in the compressed DTCM): the FX2 case of
  GetParaName (beq at 0x176FA) jumps to a routine that, for the effects'
  FX2 algorithms, returns the name of their FX1 algorithm.
- Default values: new arrays (FX1 and FX2).
- Switches: GetParaMaxVal (FX1 entries 0x16DBA and FX2 0x17036) returns 1
  for them, and the value text (FX1 0x17D80, FX2 0x180C8) follows the path
  of the factory switches (Screamood's Fat and Air): "Off"/"On".
- Effect name: the effect name tables are in the DTCM and some strings are
  shared with the NR block ("Smart Gate", "Custom Gate"), so they are not
  edited: the FX1 (0x15C38) and FX2 (0x15CFA) case of FUN_00015a68, the
  only function that reads those tables, jumps to a routine that returns
  the custom name.
- Links (SyncTab): it checks that those of the new parameters are 0.

An FX3 effect (Fx3Effect, the stereo block; the Leslie in place of Dirty
Octa) changes its count byte (COUNTS FX3), its default value array, its
names (the FX3 case of GetParaName, at 0x17718, jumps to a routine: the
table is in the compressed DTCM) and its effect name (the FX3 case at
0x15DB4 of the effect-name function, table 0x20007C10 in the DTCM). FX3
has no switches here; every parameter keeps the maximum of 100 (checked by
emulating GetParaMaxVal).

Everything new (arrays, strings and routines) goes in the assertion
messages of the algorithmParaNameConstData.c functions (file path and
condition texts), which are only passed to the assertion handler
(FUN_00042884), a fatal error screen. Before writing, it checks that every
byte to change is the one of firmware V3.1.
"""

import collections
import struct

import arm_names as an
import arm_params as ap
import fwtool
import sharc_patch as patch
from sharc_encode import AsmError

# fx2 = None: only in FX1 (FX2 keeps its own effect).
Effect = collections.namedtuple(
    "Effect", "name fx1 fx2 params defaults switches")

Fx3Effect = collections.namedtuple("Fx3Effect", "name alg params defaults")

FX1, FX2 = ap.FX1, ap.FX2
FX3 = 6                         # block type of FX3 (sharc_disasm.TYPES)
FX3_COUNTS = 0x803664E2         # parameters per FX3 algorithm (bytes)
FX3_ALGORITHMS = 37
# FX3 case of GetParaName: "ldr r0,=0x20007B7C; ldr.w r0,[r0,r1,lsl #2];
# ldr.w r0,[r0,r2,lsl #2]; bx lr" and the literal.
FX3_NAMES = (0x17718, bytes.fromhex("024850f8210050f8220070477c7b0020"))
FX3_NAME_TABLE = 0x20007B7C
# FX3 case of the effect name: "ldr r0,=0x20007C10; ldr.w r0,[r0,r1,lsl
# #2]; bx lr" (algorithm < 37 already checked), literal at 0x15DC0.
FX3_EFFECT = (0x15DB4, bytes.fromhex("024850f821007047"))
FX3_EFFECT_TABLE = 0x20007C10
FX3_SYNC = 0x20008688           # SyncTab pointers of FX3, in the DTCM
PARAM_MAX = 15                  # the ARM has room for 15 per block

# Assertion messages of algorithmParaNameConstData.c: path and condition
# texts, in the order they appear after each function.
PATH = b"..\\..\\Drivers\\audio\\algorithmParaNameConstData.c"
MESSAGES = (PATH, b"algorType < MAX_ALGOR_NUM",
            b"algor < algorithmParaAlgorCun[algorType]",
            b"ParaNum <= GetPareNum(algorType, algor)")

# Detoured entries: (address, original bytes). Those of GetParaMaxVal and
# of the value text start with "push {r3-r7,lr}; mov rX,r1".
MAXVAL = {FX1: (0x16DBA, bytes.fromhex("f8b50c46")),
          FX2: (0x17036, bytes.fromhex("f8b50c46"))}
TEXT = {FX1: (0x17D80, bytes.fromhex("f8b50d46")),
        FX2: (0x180C8, bytes.fromhex("f8b50d46"))}
# Path of the switches in the value text: "movs r0,#0; uxtb r1,r4; b ..."
# (text list 0, "Off"/"On", with the value in r4).
TEXT_SWITCH = {FX1: (0x17FE4, bytes.fromhex("0020e1b2")),
               FX2: (0x1832A, bytes.fromhex("0020e1b2"))}
# Effect name, algorithm < 86: "ldr r0,=table; ldr.w r0,[r0,r1,lsl #2];
# pop {r4,pc}", with the DTCM table in the literal.
EFFECT_NAME = {FX1: (0x15C38, bytes.fromhex("154850f8210010bd"), 0x2000627C),
               FX2: (0x15CFA, bytes.fromhex("164850f8210010bd"), 0x20006AF0)}
# Tables of pointers to the links (SyncTab), in the DTCM.
SYNC_TABLES = {FX1: 0x200080D8, FX2: 0x200083B0}


# --- Minimal Thumb assembler ----------------------------------------------

class Thumb:
    """Thumb code at a fixed address, with labels and literals."""

    def __init__(self, at):
        self.at, self.code, self.labels = at, bytearray(), {}
        self.fixups, self.literals = [], []

    def pc(self):
        return self.at + len(self.code)

    def h(self, *halfwords):
        for v in halfwords:
            self.code += struct.pack("<H", v)

    def raw(self, data):
        self.code += data

    def label(self, name):
        self.labels[name] = self.pc()

    def cmp(self, reg, imm):
        if not 0 <= imm <= 255:
            raise AsmError(f"cmp out of range: {imm}")
        self.h(0x2800 | reg << 8 | imm)

    def bcond(self, cond, label):
        self.fixups.append(("bcond", len(self.code), cond, label))
        self.h(0)

    def b(self, label):
        self.fixups.append(("b", len(self.code), 0, label))
        self.h(0)

    def b_w(self, target):
        self.code += ap._thumb_b_w(self.pc(), target)

    def ldr_r0(self, value):
        """ldr r0,=value (the literal goes at the end)."""
        self.fixups.append(("ldr", len(self.code), 0, value))
        self.h(0)

    def assemble(self):
        while len(self.code) % 4:
            self.h(0xBF00)                       # nop
        pool, values = self.pc(), []
        for kind, pos, cond, arg in self.fixups:
            at = self.at + pos
            if kind == "ldr":
                if arg not in values:
                    values.append(arg)
                lit = pool + 4 * values.index(arg)
                code = an._ldr_literal(at, lit)
            elif kind == "bcond":
                code = an._thumb_branch(cond, at, self.labels[arg])
            else:
                code = an._branch(at, self.labels[arg])
            self.code[pos:pos + 2] = code
        for v in values:
            self.code += struct.pack("<I", v)
        return bytes(self.code)


EQ, NE = an.EQ, an.NE
R0, R1, R2, R3 = 0, 1, 2, 3


# --- Space ------------------------------------------------------------------

def _blob1(fw):
    _, off, size = fwtool.sections(fw)[0]
    sec = fw[off:off + size]
    w2 = fwtool.u32(sec, 4)
    return sec[0x1C:0x1C + w2]


def caves(fw):
    """Free stretches [start, end) in the ITCM: the assertion messages of
    algorithmParaNameConstData.c, each one up to the next multiple of 4
    (zero padded), joined when they are contiguous."""
    blob = _blob1(fw)
    spans = []
    for msg in MESSAGES:
        at = blob.find(msg + b"\0")
        while at >= 0:
            end = at + len(msg) + 1
            pad = -end % 4
            if blob[end:end + pad] == bytes(pad):
                spans.append([at, end + pad])
            at = blob.find(msg + b"\0", at + 1)
    spans.sort()
    merged = []
    for s, e in spans:
        if merged and merged[-1][1] == s:
            merged[-1][1] = e
        else:
            merged.append([s, e])
    return merged


class Space:
    """Shares out the free stretches (ITCM addresses)."""

    def __init__(self, regions):
        self.regions = sorted(([s, e] for s, e in regions),
                              key=lambda r: r[0])

    def alloc(self, size, align=1, best=True, near=None):
        """Address for size bytes; with best, in the smallest stretch that
        is enough (so the large ones remain for the routines). near: (from,
        to) range the whole block has to stay in."""
        fits = []
        for r in self.regions:
            at = -(-r[0] // align) * align
            if near is not None:
                at = max(at, -(-near[0] // align) * align)
                if at + size > near[1]:
                    continue
            if at + size <= r[1]:
                fits.append((r[1] - r[0], at, r))
        if not fits:
            raise AsmError(f"{size} more bytes do not fit in the free space")
        _, at, r = min(fits, key=lambda f: f[0]) if best else fits[0]
        if at + size < r[1]:           # what is left on each side stays free
            self.regions.append([at + size, r[1]])
        r[1] = at
        return at

    def largest(self):
        return max(e - s for s, e in self.regions)


# --- Routines ---------------------------------------------------------------

def fx2_names_stub(at, pairs):
    """FX2 case of GetParaName (r1 = algorithm, r2 = parameter): for each
    (FX2 algorithm, FX1 algorithm) it returns FX1_INDEX[fx1][r2]; otherwise,
    the original path (0x17700)."""
    t = Thumb(at)
    for k, (a2, a1) in enumerate(pairs):
        t.cmp(R1, a2)
        if a1 == a2:
            t.bcond(EQ, "lookup")
        else:
            t.bcond(NE, f"n{k}")
            t.h(0x2100 | a1)                     # movs r1,#fx1
            t.b("lookup")
            t.label(f"n{k}")
    t.b_w(an.FX2_PATH)
    t.label("lookup")
    t.ldr_r0(an.FX1_INDEX)
    t.raw(bytes.fromhex("50f82100"))             # ldr.w r0,[r0,r1,lsl #2]
    t.raw(bytes.fromhex("50f82200"))             # ldr.w r0,[r0,r2,lsl #2]
    t.h(0x4770)                                  # bx lr
    return t.assemble()


def _switch_test(t, switches, hit):
    """r1 = algorithm, r2 = parameter: jumps to hit if it is a switch."""
    for k, (alg, params) in enumerate(sorted(switches.items())):
        t.cmp(R1, alg)
        t.bcond(NE, f"s{k}")
        for p in params:
            t.cmp(R2, p)
            t.bcond(EQ, hit)
        t.label(f"s{k}")


def maxval_stub(at, block, switches):
    """GetParaMaxVal: 1 for the switches; otherwise, the original
    entry."""
    entry, original = MAXVAL[block]
    t = Thumb(at)
    _switch_test(t, switches, "one")
    t.raw(original)
    t.b_w(entry + 4)
    t.label("one")
    t.h(0x2001, 0x4770)                          # movs r0,#1 ; bx lr
    return t.assemble()


def text_stub(at, block, switches):
    """Value text: "Off"/"On" for the switches (the path of Screamood's Fat
    and Air, with the value in r4); otherwise, the original entry."""
    entry, original = TEXT[block]
    t = Thumb(at)
    _switch_test(t, switches, "sw")
    t.raw(original)
    t.b_w(entry + 4)
    t.label("sw")
    t.raw(original[:2])                          # push {r3-r7,lr}
    t.h(0x461C)                                  # mov r4,r3
    t.b_w(TEXT_SWITCH[block][0])
    return t.assemble()


def effect_name_stub(at, block, names):
    """Effect name, algorithm < 86 (r1): the custom one for the algorithms
    in names ({algorithm: string address}); otherwise, the DTCM table.
    Returns with pop {r4,pc}, like the original."""
    _, _, table = EFFECT_NAME[block]
    t = Thumb(at)
    algs = sorted(names)
    for k, alg in enumerate(algs):
        t.cmp(R1, alg)
        t.bcond(EQ, f"e{k}")
    t.ldr_r0(table)
    t.raw(bytes.fromhex("50f82100"))             # ldr.w r0,[r0,r1,lsl #2]
    t.h(0xBD10)                                  # pop {r4,pc}
    for k, alg in enumerate(algs):
        t.label(f"e{k}")
        t.ldr_r0(names[alg])
        t.h(0xBD10)
    return t.assemble()


# --- Installation -----------------------------------------------------------

def fx3_names_stub(at, alg, array):
    """FX3 case of GetParaName (r1 = algorithm, r2 = parameter): array[r2]
    for alg; otherwise the DTCM table, as the original."""
    t = Thumb(at)
    t.cmp(R1, alg)
    t.bcond(NE, "orig")
    t.ldr_r0(array)
    t.raw(bytes.fromhex("50f82200"))             # ldr.w r0,[r0,r2,lsl #2]
    t.h(0x4770)
    t.label("orig")
    t.ldr_r0(FX3_NAME_TABLE)
    t.raw(bytes.fromhex("50f8210050f82200"))
    t.h(0x4770)
    return t.assemble()


def fx3_effect_stub(at, alg, name):
    """FX3 case of the effect name (r1 = algorithm): name for alg;
    otherwise the DTCM table. Returns with bx lr, like the original."""
    t = Thumb(at)
    t.cmp(R1, alg)
    t.bcond(EQ, "mine")
    t.ldr_r0(FX3_EFFECT_TABLE)
    t.raw(bytes.fromhex("50f82100"))
    t.h(0x4770)
    t.label("mine")
    t.ldr_r0(name)
    t.h(0x4770)
    return t.assemble()


def slots(e):
    """[(block, algorithm)] of an Effect."""
    return [(FX1, e.fx1)] + ([] if e.fx2 is None else [(FX2, e.fx2)])


def _check_effects(fw, effects):
    for block in (FX1, FX2):
        algs = [a for e in effects for b, a in slots(e) if b == block]
        if len(set(algs)) != len(algs):
            raise AsmError("two effects use the same slot")
        for alg in algs:
            if not 0 <= alg < 86:
                raise AsmError(f"slot {alg}: only algorithms < 86 (not "
                               "Sound Clone)")
    for e in effects:
        n = len(e.params)
        if not 1 <= n <= PARAM_MAX or len(e.defaults) != n:
            raise AsmError(f"{e.name}: 1 to {PARAM_MAX} parameters and as "
                           "many values")
        an.check_name_list(e.params)
        ap._check_values(e.defaults)
        if any(not 0 <= p < n for p in e.switches):
            raise AsmError(f"{e.name}: switch out of range")
        if not e.name or len(e.name) > 15 or not e.name.isascii() or \
                not e.name.isprintable():
            raise AsmError(f"invalid effect name: {e.name!r}")


def _dtcm(fw, addr):
    """(base, data) of the decompressed DTCM region that contains addr."""
    _, off, size = fwtool.sections(fw)[0]
    sec = fw[off:off + size]
    w2, w4 = fwtool.u32(sec, 4), fwtool.u32(sec, 12)
    blob1, blob2 = sec[0x1C:0x1C + w2], sec[0x1C + w2:0x1C + w2 + w4]
    for src, dst, n, fn in fwtool.find_region_table(blob1):
        if fn == fwtool.SCATTER_DECOMPRESS and dst <= addr < dst + n:
            data, _ = fwtool.armlink_decompress(blob2,
                                                src - fwtool.BLOB2_BASE, n)
            return dst, data
    raise AsmError(f"DTCM region of 0x{addr:X} not found")


def sync_links(fw, block, alg, n):
    """The n link bytes (SyncTab) of the algorithm."""
    table = SYNC_TABLES[block]
    base, data = _dtcm(fw, table)
    ptr = fwtool.u32(data, table - base + 4 * alg)
    o = an.file_offset(fw, ptr)
    return fw[o:o + n]


def _check_fx3(fw, e):
    n = len(e.params)
    if not 0 <= e.alg < FX3_ALGORITHMS:
        raise AsmError(f"{e.name}: FX3 algorithm out of range")
    if not 1 <= n <= PARAM_MAX or len(e.defaults) != n:
        raise AsmError(f"{e.name}: 1 to {PARAM_MAX} parameters and as "
                       "many values")
    an.check_name_list(e.params)
    ap._check_values(e.defaults)
    if not e.name or len(e.name) > 15 or not e.name.isascii():
        raise AsmError(f"invalid effect name: {e.name!r}")
    for addr, original in (FX3_NAMES, FX3_EFFECT):
        an._expect(fw, addr, original, f"the code at 0x{addr:X}")
    base, data = _dtcm(fw, FX3_SYNC)
    ptr = fwtool.u32(data, FX3_SYNC - base + 4 * e.alg)
    o = an.file_offset(fw, ptr)
    if any(fw[o:o + n]):
        raise AsmError(f"{e.name}: FX3 slot {e.alg} has linked parameters")


def install(fw, effects, fx3=None):
    """New firmware with the effects (list of Effect) in their slots and,
    if given, the Fx3Effect fx3 in FX3."""
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("invalid input firmware: " + "; ".join(problems))
    _check_effects(fw, effects)
    if fx3 is not None:
        _check_fx3(fw, fx3)
    for addr, original in [MAXVAL[b] for b in (FX1, FX2)] + \
            [TEXT[b] for b in (FX1, FX2)] + \
            [TEXT_SWITCH[b] for b in (FX1, FX2)] + \
            [EFFECT_NAME[b][:2] for b in (FX1, FX2)] + \
            [(an.FX2_BRANCH, an.FX2_BRANCH_ORIGINAL),
             (an.FX2_PATH, an.FX2_PATH_ORIGINAL)]:
        an._expect(fw, addr, original, f"the code at 0x{addr:X}")
    for block in (FX1, FX2):
        hook, _, table = EFFECT_NAME[block]
        lit = ((hook + 4) & ~3) + 4 * fw[an.file_offset(fw, hook)]
        if an._u32(fw, lit) != table:
            raise AsmError("the effect name table is not the expected one")
    for e in effects:
        for block, alg in slots(e):
            if any(sync_links(fw, block, alg, len(e.params))):
                raise AsmError(f"{e.name}: slot {alg} of block {block}"
                               " has linked parameters")
    regions = caves(fw)
    space = Space(regions)
    writes = []

    def put(data, align=1):
        at = space.alloc(len(data), align)
        writes.append((at, data))
        return at

    # Routines first (they need long contiguous stretches). Their size does
    # not depend on the address: they are built once to measure them.
    switches = {FX1: {}, FX2: {}}
    for e in effects:
        if e.switches:
            for block, alg in slots(e):
                switches[block][alg] = tuple(e.switches)
    pairs = [(e.fx2, e.fx1) for e in effects if e.fx2 is not None]
    # The beq of the FX2 case reaches from -256 to +254 bytes.
    stubs = [(lambda at: fx2_names_stub(at, pairs), an.FX2_BRANCH, "beq",
              (an.FX2_BRANCH + 4 - 256, an.FX2_BRANCH + 4 + 254))]
    for block in (FX1, FX2):
        if switches[block]:
            stubs.append((lambda at, b=block: maxval_stub(at, b, switches[b]),
                          MAXVAL[block][0], "b.w", None))
            stubs.append((lambda at, b=block: text_stub(at, b, switches[b]),
                          TEXT[block][0], "b.w", None))
    # The effect names are known later: the space is reserved.
    name_size = {b: len(effect_name_stub(0, b, {
        a: k + 1 for k, e in enumerate(effects) for q, a in slots(e)
        if q == b})) for b in (FX1, FX2)}
    stub_at = []
    for make, hook, kind, near in stubs:
        size = len(make(hook & ~3))
        at = space.alloc(size, 4, near=near)
        code = make(at)
        if len(code) != size:
            raise AsmError(f"the routine at 0x{hook:X} changed size")
        writes.append((at, code))
        stub_at.append((hook, kind, at))
    name_at = {b: space.alloc(name_size[b], 4) for b in (FX1, FX2)}
    if fx3 is not None:
        fx3_size = (len(fx3_names_stub(0, 0, 0)),
                    len(fx3_effect_stub(0, 0, 0)))
        fx3_at = [space.alloc(n, 4) for n in fx3_size]
    # Strings: parameter names (reusing FX1's) and effect
    # names.
    known = ap._known_strings(fw)
    for e in effects:
        for p in e.params:
            if p not in known:
                known[p] = put(p.encode() + b"\0")
    effect_str = {e.name: put(e.name.encode() + b"\0") for e in effects}
    if fx3 is not None:
        for p in fx3.params:
            if p not in known:
                known[p] = put(p.encode() + b"\0")
        fx3_str = put(fx3.name.encode() + b"\0")
    for block in (FX1, FX2):
        algs = {alg: effect_str[e.name] for e in effects
                for b, alg in slots(e) if b == block}
        stub = effect_name_stub(name_at[block], block, algs)
        if len(stub) != name_size[block]:
            raise AsmError("the effect name routine changed size")
        writes.append((name_at[block], stub))
    # Name arrays (FX1) and default value arrays (FX1 and FX2).
    out = bytearray(fw)
    for e in effects:
        n = len(e.params)
        array = put(struct.pack(f"<{n}I", *(known[p] for p in e.params)), 4)
        ap._put32(out, fw, an.FX1_INDEX + 4 * e.fx1, array)
        values = put(struct.pack(f"<{n}H", *e.defaults), 2)
        for block, alg in slots(e):
            table = ap._u32(fw, ap.DEFAULTS + 4 * block)
            ap._put32(out, fw, table + 4 * alg, values)
            out[an.file_offset(fw, ap.COUNTS[block] + alg)] = n
    if fx3 is not None:
        n = len(fx3.params)
        array = put(struct.pack(f"<{n}I", *(known[p] for p in fx3.params)),
                    4)
        writes.append((fx3_at[0], fx3_names_stub(fx3_at[0], fx3.alg,
                                                 array)))
        writes.append((fx3_at[1], fx3_effect_stub(fx3_at[1], fx3.alg,
                                                  fx3_str)))
        values = put(struct.pack(f"<{n}H", *fx3.defaults), 2)
        table = ap._u32(fw, ap.DEFAULTS + 4 * FX3)
        ap._put32(out, fw, table + 4 * fx3.alg, values)
        out[an.file_offset(fw, FX3_COUNTS + fx3.alg)] = n
    # All the used space starts at zero (no leftovers of the messages).
    for s, e_ in regions:
        o = an.file_offset(fw, s)
        out[o:o + e_ - s] = bytes(e_ - s)
    spans = sorted((at, at + len(d)) for at, d in writes)
    if any(b0 < a1 for (_, a1), (b0, _) in zip(spans, spans[1:])):
        raise AsmError("two writes overlap")
    for at, data in writes:
        o = an.file_offset(fw, at)
        out[o:o + len(data)] = data
    # Detours.
    for hook, kind, at in stub_at:
        o = an.file_offset(fw, hook)
        if kind == "beq":
            out[o:o + 2] = an._thumb_branch(EQ, hook, at)
        else:
            out[o:o + 4] = ap._thumb_b_w(hook, at)
    for block in (FX1, FX2):
        hook = EFFECT_NAME[block][0]
        o = an.file_offset(fw, hook)
        out[o:o + 6] = ap._thumb_b_w(hook, name_at[block]) + \
            struct.pack("<H", 0xBF00)
    if fx3 is not None:
        for (hook, original), at in zip((FX3_NAMES, FX3_EFFECT), fx3_at):
            o = an.file_offset(fw, hook)
            out[o:o + 4] = ap._thumb_b_w(hook, at)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)
