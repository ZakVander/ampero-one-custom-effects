#!/usr/bin/env python3
"""Minimal SHARC assembler (ADSP-214xx), layer 1: encoder.

encode(text, pc) returns the 48-bit word (ISA) of an instruction written
with the same syntax that sharc_disasm.py prints. It does not generate
VISA. The mnemonic tables are taken from the disassembler (a single source).

When a text admits several encodings:
- "JUMP/CALL 0xADDR" without a compute uses the 24-bit absolute form (type
  8); with a compute, the 6-bit relative one (type 9).
- "DM(n,Ii)" with a decimal n uses the 6-bit modifier (type 4); with n in
  hexadecimal or out of range, the 32-bit offset (type 15).
- "F" is accepted as an alias of "R" in moves (DM(I0,M0) = F2).
"""

import collections
import functools
import re

import sharc_disasm as sd


class AsmError(ValueError):
    """Instruction that cannot be encoded."""


# --- Canonical text ----------------------------------------------------------

_PUNCT = re.compile(r"\s*([,()=+\-*/:<>])\s*")
_NUM = r"[+-]?(?:0X[0-9A-F]+|\d+)"


def canon(text, upper=True):
    """Upper case, single spaces and no spaces next to punctuation."""
    s = " ".join(text.split())
    return _PUNCT.sub(r"\1", s.upper() if upper else s)


def num(text, lo, hi):
    try:
        v = int(text, 0)
    except ValueError:
        raise AsmError(f"invalid number: {text}") from None
    if not lo <= v <= hi:
        raise AsmError(f"{text} out of range [{lo}, {hi}]")
    return v


def _u32(text):
    return num(text, -(1 << 31), (1 << 32) - 1) & 0xFFFFFFFF


def _split_top(s):
    """Splits at commas that are not inside parentheses."""
    parts, depth, cur = [], 0, ""
    for ch in s:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return parts + [cur]


# --- Registers ---------------------------------------------------------------

_UREG = {sd.ureg(c): c for c in range(128) if not sd.ureg(c).startswith("?")}


def ureg_code(name):
    if re.fullmatch(r"F\d+", name):
        name = "R" + name[1:]
    if name not in _UREG:
        raise AsmError(f"unknown register: {name}")
    return _UREG[name]


def _regnum(name, letters, lo=0, hi=15):
    m = re.fullmatch(f"[{letters}](\\d+)", name)
    if not m or not lo <= int(m[1]) <= hi:
        raise AsmError(f"expected {letters[0]}{lo}-{letters[0]}{hi}: "
                       f"{name}")
    return int(m[1]) - lo


def _dreg(name):
    return _regnum(name, "RF")


def _idx(space, iname, mname=None):
    """(g, i, m) of a DM access (I0-I7, M0-M7) or PM (I8-I15, M8-M15)."""
    g = int(space == "PM")
    lo = 8 * g
    i = _regnum(iname, "I", lo, lo + 7)
    if mname is None:
        return g, i
    return g, i, _regnum(mname, "M", lo, lo + 7)


# --- Compute field (23 bits) -------------------------------------------------

def _template(t, pats=None):
    """Regex of a disassembler template ("R{n} = R{x} + R{y}")."""
    t = canon(t, upper=False)
    out, seen, pos = [], set(), 0
    for m in re.finditer(r"\{(\w+)\}", t):
        name = m.group(1)
        lit = re.escape(t[pos:m.start()])
        out.append(lit[:-2] + "\\ ?" if lit.endswith("\\ ") else lit)
        if name in seen:
            out.append(f"(?P={name})")
        else:
            out.append(f"(?P<{name}>{(pats or {}).get(name, '[0-9]+')})")
        seen.add(name)
        pos = m.end()
    out.append(re.escape(t[pos:]))
    return re.compile("".join(out))


def _val(g, name, lo=0, hi=15):
    if g.get(name) is None:
        return 0
    v = int(g[name])
    if not lo <= v <= hi:
        raise AsmError(f"register {v} out of range ({lo}-{hi}) in {name}")
    return v - lo


def _std(cu, op):
    return lambda g: ((cu << 20) | (op << 12) | (_val(g, "n") << 8) |
                      (_val(g, "x") << 4) | _val(g, "y"))


def _dual_alu(base):
    return lambda g: (((base | _val(g, "s")) << 12) | (_val(g, "n") << 8) |
                      (_val(g, "x") << 4) | _val(g, "y"))


def _mf_operands(g):
    return ((_val(g, "xm", 0, 3) << 6) | (_val(g, "ym", 4, 7) << 4) |
            (_val(g, "xa", 8, 11) << 2) | _val(g, "ya", 12, 15))


def _mf(op):
    return lambda g: ((1 << 22) | (op << 16) | (_val(g, "m") << 12) |
                      (_val(g, "a") << 8) | _mf_operands(g))


def _mf_dual(sel):
    return lambda g: ((1 << 22) | (sel << 20) | (_val(g, "s") << 16) |
                      (_val(g, "m") << 12) | (_val(g, "a") << 8) |
                      _mf_operands(g))


def _mr(code, d):
    return lambda g: (1 << 22) | (d << 16) | (code << 12) | (_val(g, "r") << 8)


def _compute_table():
    tab, seen = [], set()

    def add(t, build):
        key = canon(t, upper=False)
        if key not in seen:  # if two opcodes print the same, the first wins
            seen.add(key)
            tab.append((_template(t), build))

    for op, t in sd._ALU.items():
        add(t, _std(0, op))
    for r, base in (("R", 0x70), ("F", 0xF0)):
        add(f"{r}{{n}} = {r}{{x}} + {r}{{y}}, {r}{{s}} = {r}{{x}} - {r}{{y}}",
            _dual_alu(base))
    for op in range(256):
        t = sd._mul(op, "{n}", "{x}", "{y}")
        if not t.startswith("?"):
            add(t, _std(1, op))
    for op, t in sd._SHIFT.items():
        add(t.replace("{y}", "R{y}"), _std(2, op))
    for op, (tm, ta) in sd._MF.items():
        add(f"{tm}, {ta}", _mf(op))
    for sel, r in ((2, "R"), (3, "F")):
        mul = f"{r}{{m}} = {r}{{xm}} * {r}{{ym}}" + (" (SSFR)" * (r == "R"))
        add(f"{mul}, {r}{{a}} = {r}{{xa}} + {r}{{ya}}, "
            f"{r}{{s}} = {r}{{xa}} - {r}{{ya}}", _mf_dual(sel))
    for code, name in sd._MR.items():
        add(f"{name} = R{{r}}", _mr(code, 1))
        add(f"R{{r}} = {name}", _mr(code, 0))
    return tab


def _shiftim_table():
    tab = []
    for op, t in sd._SHIFT.items():
        if "{y}" not in t:
            continue
        kind = ("field" if op in sd.SHIFT_FIELD_OPS else
                "wide" if op in sd.SHIFT_WIDE_OPS else "small")
        pat = {"field": r"\d+:\d+", "wide": r"\d+", "small": r"[+-]?\d+"}
        tab.append((_template(t, {"y": pat[kind]}), op, kind))
    return tab


_COMPUTE = _compute_table()
_SHIFTIM = _shiftim_table()


@functools.lru_cache(maxsize=None)
def encode_compute(s):
    """23-bit compute field from its canonical text."""
    if s in ("", "NOP"):
        return 0
    for rx, build in _COMPUTE:
        m = rx.fullmatch(s)
        if m:
            return build(m.groupdict())
    raise AsmError(f"unrecognized compute: {s}")


def _shiftim_data(kind, y):
    if kind == "field":
        pos, length = (num(v, 0, 63) for v in y.split(":"))
        return pos | (length << 6)
    if kind == "wide":
        return num(y, 0, 4095)
    return num(y, -128, 127) & 0xFFF  # DATAEX carries the sign extension


@functools.lru_cache(maxsize=None)
def encode_shiftim(s):
    """(23-bit SHIFTIM field, 4-bit DATAEX) of an immediate shift."""
    for rx, op, kind in _SHIFTIM:
        m = rx.fullmatch(s)
        if m:
            d12, g = _shiftim_data(kind, m["y"]), m.groupdict()
            c = (((op >> 2) << 16) | ((d12 & 0xFF) << 8) |
                 (_val(g, "n") << 4) | _val(g, "x"))
            return c, d12 >> 8
    raise AsmError(f"unrecognized compute: {s}")


# --- Fixed forms (no condition or compute) -----------------------------------

_FIXED = {"NOP": 0, "IDLE": 1 << 39, "EMUIDLE": 1 << 38, "RFRAME": 0x19 << 40}
_BIT_RX = re.compile(rf"({'|'.join(sd.BOP.values())}) (\w+) ({_NUM})")
_CJUMP_RX = re.compile(r"CJUMP ?(\+)?(0X[0-9A-F]+|\d+)\(DB\)")
_MODIMM_RX = re.compile(rf"(MODIFY|BITREV)\((I\d+),({_NUM})\)")
_LCNTR_RX = re.compile(rf"LCNTR=({_NUM}|\w+),DO ({_NUM}) UNTIL LCE")
_DO_RX = re.compile(rf"DO ({_NUM}) UNTIL (.+)")
_UIMM_RX = re.compile(rf"(\w+)=({_NUM})")


def _rel24(text, pc):
    return (num(text, 0, 0xFFFFFF) - pc) & 0xFFFFFF


def _bit_or_stack(s):
    m = _BIT_RX.fullmatch(s)
    if m:
        bop = {v: k for k, v in sd.BOP.items()}[m[1]]
        if m[2] not in sd._SREG:
            raise AsmError(f"unknown system register: {m[2]}")
        return ((0x14 << 40) | (bop << 37) | (sd._SREG.index(m[2]) << 32) |
                _u32(m[3]))
    ops = s.split(",")
    if all(o in sd.STACK_OPS for o in ops):
        return (0x17 << 40) | sum(1 << (39 - sd.STACK_OPS.index(o))
                                  for o in ops)
    return None


def _special(s, pc):
    """Fixed-form instructions; None if s is not one of them."""
    if s in _FIXED:
        return _FIXED[s]
    m = _CJUMP_RX.fullmatch(s)
    if m:  # bit 34 is set in every CJUMP of the firmware
        return ((0x18 << 40) | (bool(m[1]) << 38) | (1 << 34) |
                num(m[2], 0, 0xFFFFFF))
    m = _MODIMM_RX.fullmatch(s)
    if m:
        g, i = _idx("PM" if _regnum(m[2], "I") >= 8 else "DM", m[2])
        return ((0x16 << 40) | ((m[1] == "BITREV") << 39) | (g << 38) |
                (i << 32) | _u32(m[3]))
    m = _LCNTR_RX.fullmatch(s)
    if m:
        if re.fullmatch(_NUM, m[1]):
            return ((0x0C << 40) | (num(m[1], 0, 0xFFFF) << 24) |
                    _rel24(m[2], pc))
        return (0x0D << 40) | (ureg_code(m[1]) << 32) | _rel24(m[2], pc)
    m = _DO_RX.fullmatch(s)
    if m:
        if m[2] not in sd.TERM:
            raise AsmError(f"unknown termination condition: {m[2]}")
        return (0x0E << 40) | (sd.TERM.index(m[2]) << 33) | _rel24(m[1], pc)
    m = _UIMM_RX.fullmatch(s)
    if m:
        return (0x0F << 40) | (ureg_code(m[1]) << 32) | _u32(m[2])
    return _bit_or_stack(s)


# --- Jumps and returns -------------------------------------------------------

_COND_RX = re.compile(
    "IF (" + "|".join(re.escape(c) for c in
                      sorted(sd.COND, key=len, reverse=True)) + ") (.+)")
_JUMP_RX = re.compile(
    rf"(?P<op>JUMP|CALL)(?: (?P<num>{_NUM})|\((?P<mi>M\d+,I\d+)\))"
    r"(?:\((?P<mods>[A-Z,]+)\))?(?:,(?P<els>ELSE )?(?P<rest>.+))?")
_RET_RX = re.compile(r"(?P<op>RTS|RTI)(?:\((?P<mods>[A-Z,]+)\))?"
                     r"(?:,(?P<els>ELSE )?(?P<rest>.+))?")
_T10_MOVE_RX = re.compile(
    r"DM\((I\d+),(M\d+)\)=(\w+)|(\w+)=DM\((I\d+),(M\d+)\)")


def _split_cond(s):
    m = _COND_RX.fullmatch(s)
    return (sd.COND.index(m[1]), m[2]) if m else (31, s)


def _mods(text, allowed):
    names = text.split(",") if text else []
    bad = [n for n in names if n not in allowed]
    if bad:
        raise AsmError(f"modifier not valid here: {', '.join(bad)}")
    return {n: int(n in names) for n in allowed}


def _target6(m, pc):
    """(6-bit field, is_relative) of a (Mx,Iy) or PC+offset target."""
    if m["mi"]:
        mm, ii = m["mi"].split(",")
        return (_regnum(ii, "I", 8, 15) << 3) | _regnum(mm, "M", 8, 15), False
    off = num(m["num"], 0, 0xFFFFFF) - pc
    if not -32 <= off <= 31:
        raise AsmError(f"target {off} words away: outside the 6-bit "
                       "relative jump (use the form without a compute)")
    return off & 0x3F, True


def _jump_move(cond, m, mods, tgt, rel):
    """Type 10: IF c JUMP target, ELSE compute, DM move."""
    parts = _split_top(m["rest"])
    mv = _T10_MOVE_RX.fullmatch(parts[-1])
    if not mv:
        return None
    if m["op"] == "CALL" or any(mods.values()):
        raise AsmError("the form with ELSE and a move only admits JUMP "
                       "without modifiers")
    d = int(mv[1] is not None)
    i, mm, r = (mv[1], mv[2], mv[3]) if d else (mv[5], mv[6], mv[4])
    _, i, mm = _idx("DM", i, mm)
    return (((7 if rel else 6) << 45) | (d << 44) | (i << 41) | (mm << 38) |
            (cond << 33) | (tgt << 27) | (_dreg(r) << 23) |
            encode_compute(",".join(parts[:-1])))


def _jump(cond, m, pc):
    call, rest, els = m["op"] == "CALL", m["rest"], int(bool(m["els"]))
    mods = _mods(m["mods"], ("DB", "LA", "CI"))
    flags = (call << 39) | (mods["LA"] << 38) | (cond << 33) | \
        (mods["DB"] << 26) | (mods["CI"] << 24)
    if m["num"] is not None and not rest:  # type 8, absolute
        return (0x06 << 40) | flags | num(m["num"], 0, 0xFFFFFF)
    tgt, rel = _target6(m, pc)
    if rest and els:
        w = _jump_move(cond, m, mods, tgt, rel)
        if w is not None:
            return w
    return (((0x09 if rel else 0x08) << 40) | flags | (tgt << 27) |
            (els << 25) | encode_compute(rest or ""))


def _branch(cond, body, pc):
    m = _JUMP_RX.fullmatch(body)
    if m:
        return _jump(cond, m, pc)
    m = _RET_RX.fullmatch(body)
    if m:
        mods = _mods(m["mods"], ("DB", "LR"))
        return (((0x0B if m["op"] == "RTI" else 0x0A) << 40) | (cond << 33) |
                (mods["DB"] << 26) | (bool(m["els"]) << 25) |
                (mods["LR"] << 24) | encode_compute(m["rest"] or ""))
    return None


# --- Moves ------------------------------------------------------------------

_MEM_FORMS = [
    (re.compile(r"(DM|PM)\((I\d+),(M\d+)\)"), "im"),
    (re.compile(r"(DM|PM)\((M\d+),(I\d+)\)"), "mi"),
    (re.compile(rf"(DM|PM)\((I\d+),({_NUM})\)"), "in"),
    (re.compile(rf"(DM|PM)\(({_NUM}),(I\d+)\)"), "ni"),
    (re.compile(rf"(DM|PM)\(({_NUM})\)"), "abs"),
]
_MODIFY_RX = re.compile(r"MODIFY\((I\d+),(M\d+)\)")
# 214xx: the destination in bits 26-24, as destination XOR source.
_MODIFY_TO_RX = re.compile(r"(I\d+)=MODIFY\((I\d+),(M\d+)\)")
Move = collections.namedtuple(
    "Move", "kind space mode a b d other lw", defaults=(None,) * 8)


def _parse_mem(text):
    for rx, mode in _MEM_FORMS:
        m = rx.fullmatch(text)
        if m:
            return m[1], mode, m[2], (m[3] if m.lastindex > 2 else None)
    return None


def parse_move(p):
    lw = p.endswith("(LW)")
    p = p[:-4] if lw else p
    m = _MODIFY_RX.fullmatch(p)
    if m:
        return Move("modify", a=m[1], b=m[2])
    m = _MODIFY_TO_RX.fullmatch(p.replace(" ", ""))
    if m:
        return Move("modify", a=m[2], b=m[3], d=m[1])
    if "<->" in p:
        r, s = p.split("<->")
        return Move("swap", a=r, b=s)
    if "=" not in p:
        raise AsmError(f"unrecognized move: {p}")
    lhs, rhs = p.split("=", 1)
    for mem, other, d in ((lhs, rhs, 1), (rhs, lhs, 0)):
        pm = _parse_mem(mem)
        if pm:
            space, mode, a, b = pm
            return Move("mem", space, mode, a, b, d, other, int(lw))
    if lw:
        raise AsmError("(LW) only applies to memory accesses")
    return Move("copy", a=lhs, b=rhs)


def _plain(cond, comp, what):
    if cond != 31 or comp:
        raise AsmError(f"{what} admits neither a condition nor a compute")


def _type5(cond, comp, mv):
    c = (3 << 45) | (1 << 44) | (cond << 33) | encode_compute(comp)
    if mv.kind == "swap":
        return c | (1 << 43) | (_regnum(mv.b, "S") << 38) | (_dreg(mv.a) << 23)
    dst, src = ureg_code(mv.a), ureg_code(mv.b)
    return c | ((src >> 2) << 38) | ((src & 3) << 31) | (dst << 23)


def _type4(cond, comp, mv):
    if mv.lw:
        raise AsmError("(LW) does not exist with an immediate modifier")
    off_text, i_name = (mv.b, mv.a) if mv.mode == "in" else (mv.a, mv.b)
    g, i = _idx(mv.space, i_name)
    data = num(off_text, -32, 31)
    return ((3 << 45) | (i << 41) | (g << 40) | (mv.d << 39) |
            ((mv.mode == "in") << 38) | (cond << 33) | ((data & 0x3F) << 27) |
            (_dreg(mv.other) << 23) | encode_compute(comp))


def _type14_15(cond, comp, mv):
    _plain(cond, comp, "the access with a 32-bit address")
    reg = ureg_code(mv.other) << 32
    if mv.mode == "abs":
        return ((0b100 << 42) | ((mv.space == "PM") << 41) | (mv.d << 40) |
                (mv.lw << 39) | reg | _u32(mv.a))
    g, i = _idx(mv.space, mv.b)
    return ((5 << 45) | (g << 44) | (i << 41) | (mv.d << 40) |
            (mv.lw << 39) | reg | _u32(mv.a))


def _mem_im(cond, comp, mv):
    """Types 3, 6 and 16: access with I and M registers."""
    i_name, m_name = (mv.a, mv.b) if mv.mode == "im" else (mv.b, mv.a)
    g, i, m = _idx(mv.space, i_name, m_name)
    u = int(mv.mode == "im")
    if re.fullmatch(_NUM, mv.other):  # type 16: DM(Ii,Mm) = data
        _plain(cond, comp, "DM(Ii,Mm) = data")
        if not (u and mv.d and not mv.lw):
            raise AsmError("only DM(Ii,Mm) = 32-bit data exists")
        return ((4 << 45) | (1 << 44) | (i << 41) | (m << 38) | (g << 37) |
                _u32(mv.other))
    loc = (i << 41) | (m << 38) | (cond << 33) | (g << 32) | (mv.d << 31)
    try:
        c = encode_compute(comp)
    except AsmError:
        if not u or mv.lw:
            raise
        c, dataex = encode_shiftim(comp)  # type 6
        return (4 << 45) | loc | (dataex << 27) | (_dreg(mv.other) << 23) | c
    return ((2 << 45) | (u << 44) | loc | (mv.lw << 30) |
            (ureg_code(mv.other) << 23) | c)


def _single(cond, comp, mv):
    if mv.kind == "modify":
        g, i, m = _idx("PM" if _regnum(mv.a, "I") >= 8 else "DM", mv.a, mv.b)
        d = i
        if mv.d:
            d = _regnum(mv.d, "I")
            if d // 8 != g:
                raise AsmError(f"{mv.d} and {mv.a} are of other DAGs")
            d %= 8
        return ((0x04 << 40) | (g << 38) | (cond << 33) | (i << 30) |
                (m << 27) | ((d ^ i) << 24) | encode_compute(comp))
    if mv.kind in ("copy", "swap"):
        return _type5(cond, comp, mv)
    if mv.mode in ("im", "mi"):
        return _mem_im(cond, comp, mv)
    if mv.mode == "in" or (mv.mode == "ni" and "0X" not in mv.a):
        try:
            return _type4(cond, comp, mv)
        except AsmError:
            if mv.mode == "in" or comp or cond != 31:
                raise
    return _type14_15(cond, comp, mv)


def _dual(cond, comp, moves):
    """Type 1: compute + DM(Ii,Mm) and PM(Ii,Mm) with R registers."""
    if cond != 31:
        raise AsmError("the double move does not admit a condition")
    by_space = {mv.space: mv for mv in moves if mv.kind == "mem"}
    if set(by_space) != {"DM", "PM"} or any(
            mv.mode != "im" or mv.lw or not re.fullmatch("[RF]\\d+", mv.other)
            for mv in by_space.values()):
        raise AsmError("double move: expected a DM(Ii,Mm) and a "
                       "PM(Ii,Mm) with R registers")
    dm, pm = by_space["DM"], by_space["PM"]
    _, dmi, dmm = _idx("DM", dm.a, dm.b)
    _, pmi, pmm = _idx("PM", pm.a, pm.b)
    return ((1 << 45) | (dm.d << 44) | (dmi << 41) | (dmm << 38) |
            (pm.d << 37) | (_dreg(dm.other) << 33) | (pmi << 30) |
            (pmm << 27) | (_dreg(pm.other) << 23) | encode_compute(comp))


def _with_moves(cond, comp, moves):
    if not moves:
        try:
            return (0x01 << 40) | (cond << 33) | encode_compute(comp)
        except AsmError:
            c, dataex = encode_shiftim(comp)
            return (0x02 << 40) | (cond << 33) | (dataex << 27) | c
    if len(moves) == 1:
        return _single(cond, comp, moves[0])
    if len(moves) == 2:
        return _dual(cond, comp, moves)
    raise AsmError("too many moves")


def _is_compute(comp):
    for enc in (encode_compute, encode_shiftim):
        try:
            enc(comp)
            return True
        except AsmError:
            pass
    return False


def _general(cond, body):
    """Compute followed by 0, 1 or 2 moves. If nothing fits, it reports the
    error of the split with the longest valid compute."""
    parts, err = _split_top(body), None
    for k in range(len(parts), -1, -1):
        comp = ",".join(parts[:k])
        try:
            moves = [parse_move(p) for p in parts[k:]]
            return _with_moves(cond, comp, moves)
        except AsmError as e:
            if err is None and _is_compute(comp):
                err = e
    raise AsmError(f"unrecognized instruction: {body}"
                   + (f" ({err})" if err else ""))


def encode(text, pc=0):
    """48-bit word of an instruction (pc: its address)."""
    s = canon(text)
    if not s:
        raise AsmError("empty instruction")
    w = _special(s, pc)
    if w is not None:
        return w
    cond, body = _split_cond(s)
    w = _branch(cond, body, pc)
    return w if w is not None else _general(cond, body)


# --- Round-trip test with the firmware ---------------------------------------

def isa_words(fw):
    """Set of (pc, word) of all the firmware's ISA code."""
    core = sd.core_image(fw)
    images = [(core, 0, len(core))]
    images += [(fw, o, s) for tab in sd.module_table(fw) for o, s in tab]
    out = set()
    for img, start, size in images:
        blocks = [(0x8C000, start, 256)]
        blocks += [(addr, pos, cnt) for tag, cnt, addr, pos, _ in
                   sd.ldr_blocks(img, start, size) if tag in (0, 5)]
        for addr, pos, cnt in blocks:
            for k in range(cnt):
                p = pos + 6 * k
                out.add((addr + k, int.from_bytes(img[p:p + 6], "little")))
    return out


def roundtrip(fw):
    """(total, unknown, exact, [(pc, w, text, w2 or error)])."""
    total = unknown = exact = 0
    fails = []
    for pc, w in sorted(isa_words(fw)):
        total += 1
        text = sd.decode(w, pc)
        if "?" in text:
            unknown += 1
            continue
        try:
            w2 = encode(text, pc)
        except AsmError as e:
            fails.append((pc, w, text, str(e)))
            continue
        if w2 == w:
            exact += 1
        elif sd.decode(w2, pc) != text:
            fails.append((pc, w, text, f"0x{w2:012X} -> {sd.decode(w2, pc)}"))
    return total, unknown, exact, fails
