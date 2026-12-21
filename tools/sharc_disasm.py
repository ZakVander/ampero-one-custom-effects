#!/usr/bin/env python3
"""Minimal SHARC disassembler (ADSP-214xx: 48-bit ISA and VISA).

Based on the "SHARC Processor Programming Reference" (ADSP-2136x/2137x/
214xx, rev. 2.4), chapters 10 (opcodes) and 12 (compute). The 48-bit words
are read in little-endian (6 bytes per instruction), as they appear in the
Ampero One firmware. The INIT_L16 blocks are decoded as VISA (16-bit
units; 16, 32 or 48-bit instructions).

Usage:
  sharc_disasm.py firmware.bin --module TYPE NUM [--no-kernel]
  sharc_disasm.py firmware.bin --core [--no-kernel]
  sharc_disasm.py file.bin --offset 0x1E --count 100 [--base ...]
"""

import argparse
import struct
import sys

# --- Registers -------------------------------------------------------------

_SREG = ["USTAT1", "USTAT2", "MODE1", "MMASK", "MODE2", "FLAGS", "ASTATX",
         "ASTATY", "STKYX", "STKYY", "IRPTL", "IMASK", "IMASKP", "LRPTL",
         "USTAT3", "USTAT4"]
_G6 = ["FADDR", "DADDR", "?62", "PC", "PCSTK", "PCSTKP", "LADDR",
       "CURLCNTR", "LCNTR", "EMUCLK", "EMUCLK2", "PX", "PX1", "PX2",
       "TPERIOD", "TCOUNT"]
_GROUPS = ["R", "I", "M", "L", "B", "S"]

COND = ["EQ", "LT", "LE", "AC", "AV", "MV", "MS", "SV", "SZ", "FLAG0_IN",
        "FLAG1_IN", "FLAG2_IN", "FLAG3_IN", "TF", "BM", "NOT LCE", "NE", "GE",
        "GT", "NOT AC", "NOT AV", "NOT MV", "NOT MS", "NOT SV", "NOT SZ",
        "NOT FLAG0_IN", "NOT FLAG1_IN", "NOT FLAG2_IN", "NOT FLAG3_IN",
        "NOT TF", "NBM", "TRUE"]
TERM = COND[:15] + ["LCE"] + COND[16:31] + ["FOREVER"]


def ureg(code):
    """Name of a universal register (7-bit code)."""
    grp, n = code >> 4, code & 0xF
    if grp < 6:
        return f"{_GROUPS[grp]}{n}"
    return _G6[n] if grp == 6 else _SREG[n]


def bits(w, hi, lo):
    return (w >> lo) & ((1 << (hi - lo + 1)) - 1)


def sext(v, nbits):
    return v - (1 << nbits) if v & (1 << (nbits - 1)) else v


def cond_prefix(c):
    return "" if c == 31 else f"IF {COND[c]} "


# --- Compute field (23 bits) -----------------------------------------------

_ALU = {
    0x01: "R{n} = R{x} + R{y}", 0x02: "R{n} = R{x} - R{y}",
    0x05: "R{n} = R{x} + R{y} + CI", 0x06: "R{n} = R{x} - R{y} + CI - 1",
    0x09: "R{n} = (R{x} + R{y})/2", 0x0A: "COMP(R{x}, R{y})",
    0x0B: "COMPU(R{x}, R{y})", 0x25: "R{n} = R{x} + CI",
    0x26: "R{n} = R{x} + CI - 1", 0x29: "R{n} = R{x} + 1",
    0x2A: "R{n} = R{x} - 1", 0x22: "R{n} = -R{x}", 0x30: "R{n} = ABS R{x}",
    0x21: "R{n} = PASS R{x}", 0x40: "R{n} = R{x} AND R{y}",
    0x41: "R{n} = R{x} OR R{y}", 0x42: "R{n} = R{x} XOR R{y}",
    0x43: "R{n} = NOT R{x}", 0x61: "R{n} = MIN(R{x}, R{y})",
    0x62: "R{n} = MAX(R{x}, R{y})", 0x63: "R{n} = CLIP R{x} BY R{y}",
    0x81: "F{n} = F{x} + F{y}", 0x82: "F{n} = F{x} - F{y}",
    0x91: "F{n} = ABS (F{x} + F{y})", 0x92: "F{n} = ABS (F{x} - F{y})",
    0x89: "F{n} = (F{x} + F{y})/2", 0x8A: "COMP(F{x}, F{y})",
    0xA2: "F{n} = -F{x}", 0xB0: "F{n} = ABS F{x}", 0xA1: "F{n} = PASS F{x}",
    0xA5: "F{n} = RND F{x}", 0xBD: "F{n} = SCALB F{x} BY R{y}",
    0xAD: "R{n} = MANT F{x}", 0xC1: "R{n} = LOGB F{x}",
    0xD9: "R{n} = FIX F{x} BY R{y}", 0xC9: "R{n} = FIX F{x}",
    0xDD: "R{n} = TRUNC F{x} BY R{y}", 0xCD: "R{n} = TRUNC F{x}",
    0xDA: "F{n} = FLOAT R{x} BY R{y}", 0xCA: "F{n} = FLOAT R{x}",
    0xC4: "F{n} = RECIPS F{x}", 0xC5: "F{n} = RSQRTS F{x}",
    0xE0: "F{n} = F{x} COPYSIGN F{y}", 0xE1: "F{n} = MIN(F{x}, F{y})",
    0xE2: "F{n} = MAX(F{x}, F{y})", 0xE3: "F{n} = CLIP F{x} BY F{y}",
}

_SHIFT = {
    0x00: "R{n} = LSHIFT R{x} BY {y}", 0x20: "R{n} = R{n} OR LSHIFT R{x} BY {y}",
    0x04: "R{n} = ASHIFT R{x} BY {y}", 0x24: "R{n} = R{n} OR ASHIFT R{x} BY {y}",
    0x08: "R{n} = ROT R{x} BY {y}", 0xC4: "R{n} = BCLR R{x} BY {y}",
    0xC0: "R{n} = BSET R{x} BY {y}", 0xC8: "R{n} = BTGL R{x} BY {y}",
    0xCC: "BTST R{x} BY {y}", 0x44: "R{n} = FDEP R{x} BY {y}",
    0x4C: "R{n} = FDEP R{x} BY {y} (SE)",
    0x64: "R{n} = R{n} OR FDEP R{x} BY {y}",
    0x6C: "R{n} = R{n} OR FDEP R{x} BY {y} (SE)",
    0x40: "R{n} = FEXT R{x} BY {y}", 0x48: "R{n} = FEXT R{x} BY {y} (SE)",
    0x80: "R{n} = EXP R{x}", 0x84: "R{n} = EXP R{x} (EX)",
    0x88: "R{n} = LEFTZ R{x}", 0x8C: "R{n} = LEFTO R{x}",
    0x90: "R{n} = FPACK F{x}", 0x94: "F{n} = FUNPACK R{x}",
    0x74: "BITDEP R{x} BY {y}", 0x50: "R{n} = BITEXT R{x}",
    0x58: "R{n} = BITEXT R{x} (NU)", 0x7C: "BFFWRP = R{n}",
    0x70: "R{n} = BFFWRP",
}

_MF = {  # Multiplier + ALU multifunction (bits 21-16)
    0x04: ("R{m} = R{xm} * R{ym} (SSFR)", "R{a} = R{xa} + R{ya}"),
    0x05: ("R{m} = R{xm} * R{ym} (SSFR)", "R{a} = R{xa} - R{ya}"),
    0x06: ("R{m} = R{xm} * R{ym} (SSFR)", "R{a} = (R{xa} + R{ya})/2"),
    0x08: ("MRF = MRF + R{xm} * R{ym} (SSF)", "R{a} = R{xa} + R{ya}"),
    0x09: ("MRF = MRF + R{xm} * R{ym} (SSF)", "R{a} = R{xa} - R{ya}"),
    0x0A: ("MRF = MRF + R{xm} * R{ym} (SSF)", "R{a} = (R{xa} + R{ya})/2"),
    0x0C: ("R{m} = MRF + R{xm} * R{ym} (SSFR)", "R{a} = R{xa} + R{ya}"),
    0x0D: ("R{m} = MRF + R{xm} * R{ym} (SSFR)", "R{a} = R{xa} - R{ya}"),
    0x0E: ("R{m} = MRF + R{xm} * R{ym} (SSFR)", "R{a} = (R{xa} + R{ya})/2"),
    0x10: ("MRF = MRF - R{xm} * R{ym} (SSF)", "R{a} = R{xa} + R{ya}"),
    0x11: ("MRF = MRF - R{xm} * R{ym} (SSF)", "R{a} = R{xa} - R{ya}"),
    0x12: ("MRF = MRF - R{xm} * R{ym} (SSF)", "R{a} = (R{xa} + R{ya})/2"),
    0x14: ("R{m} = MRF - R{xm} * R{ym} (SSFR)", "R{a} = R{xa} + R{ya}"),
    0x15: ("R{m} = MRF - R{xm} * R{ym} (SSFR)", "R{a} = R{xa} - R{ya}"),
    0x16: ("R{m} = MRF - R{xm} * R{ym} (SSFR)", "R{a} = (R{xa} + R{ya})/2"),
    0x18: ("F{m} = F{xm} * F{ym}", "F{a} = F{xa} + F{ya}"),
    0x19: ("F{m} = F{xm} * F{ym}", "F{a} = F{xa} - F{ya}"),
    0x1A: ("F{m} = F{xm} * F{ym}", "F{a} = FLOAT R{xa} BY R{ya}"),
    0x1B: ("F{m} = F{xm} * F{ym}", "R{a} = FIX F{xa} BY R{ya}"),
    0x1C: ("F{m} = F{xm} * F{ym}", "F{a} = (F{xa} + F{ya})/2"),
    0x1D: ("F{m} = F{xm} * F{ym}", "F{a} = ABS F{xa}"),
    0x1E: ("F{m} = F{xm} * F{ym}", "F{a} = MAX(F{xa}, F{ya})"),
    0x1F: ("F{m} = F{xm} * F{ym}", "F{a} = MIN(F{xa}, F{ya})"),
}

_MR = {0: "MR0F", 1: "MR1F", 2: "MR2F", 4: "MR0B", 5: "MR1B", 6: "MR2B"}


def _mul(op, n, x, y):
    """Multiplier operations (CU = 01)."""
    if op == 0x30:
        return f"F{n} = F{x} * F{y}"
    kind, ys, xs, frac = op >> 6, (op >> 5) & 1, (op >> 4) & 1, (op >> 3) & 1
    dst, rnd = (op >> 1) & 3, op & 1
    if kind == 0:  # SAT / RND / clear
        acc = "MRB" if dst & 1 else "MRF"
        out = acc if dst & 2 else f"R{n}"
        if (op >> 4) == 0:
            mod = ("S" if op & 1 else "U") + ("F" if frac else "I")
            return f"{out} = SAT {acc} ({mod})"
        if op in (0x14, 0x16):
            return f"{'MRB' if op == 0x16 else 'MRF'} = 0"
        if (op >> 4) == 1 and frac:
            return f"{out} = RND {acc} ({'S' if op & 1 else 'U'}F)"
        return f"?MUL 0x{op:02X}"
    mod = ("S" if xs else "U") + ("S" if ys else "U") + ("F" if frac else "I")
    mod += "R" if rnd else ""
    prod = f"R{x} * R{y}"
    if kind == 1:
        out = {0: f"R{n}", 2: "MRF", 3: "MRB"}.get(dst, "?")
        return f"{out} = {prod} ({mod})"
    sign = "+" if kind == 2 else "-"
    acc = "MRB" if dst & 1 else "MRF"
    out = acc if dst & 2 else f"R{n}"
    return f"{out} = {acc} {sign} {prod} ({mod})"


def _multifunc(c):
    """Compute with bit 22 = 1 (multifunction or MR move)."""
    if bits(c, 22, 17) == 0b100000:  # Rn <-> MRxF/B
        mr = _MR.get(bits(c, 15, 12), "MR?")
        r = f"R{bits(c, 11, 8)}"
        return f"{mr} = {r}" if bits(c, 16, 16) else f"{r} = {mr}"
    sel = bits(c, 21, 20)
    xm, ym, xa, ya = bits(c, 7, 6), 4 + bits(c, 5, 4), 8 + bits(c, 3, 2), \
        12 + bits(c, 1, 0)
    if sel in (2, 3):  # multiplier + dual ALU
        s, m, a = bits(c, 19, 16), bits(c, 15, 12), bits(c, 11, 8)
        r = "F" if sel == 3 else "R"
        mul = f"{r}{m} = {r}{xm} * {r}{ym}" + ("" if r == "F" else " (SSFR)")
        return (f"{mul}, {r}{a} = {r}{xa} + {r}{ya}, "
                f"{r}{s} = {r}{xa} - {r}{ya}")
    op = bits(c, 21, 16)
    if op not in _MF:
        return f"?MULTI 0x{c:06X}"
    m, a = bits(c, 15, 12), bits(c, 11, 8)
    f = dict(m=m, a=a, xm=xm, ym=ym, xa=xa, ya=ya)
    return _MF[op][0].format(**f) + ", " + _MF[op][1].format(**f)


def compute(c):
    """Text of the 23-bit compute field ('' if it is a NOP)."""
    if c == 0:
        return ""
    if c >> 22:
        return _multifunc(c)
    cu, op = bits(c, 21, 20), bits(c, 19, 12)
    n, x, y = bits(c, 11, 8), bits(c, 7, 4), bits(c, 3, 0)
    if cu == 0 and (op >> 4) in (0x7, 0xF):  # dual ALU
        r = "F" if op >> 7 else "R"
        return (f"{r}{n} = {r}{x} + {r}{y}, "
                f"{r}{bits(c, 15, 12)} = {r}{x} - {r}{y}")
    if cu == 0:
        t = _ALU.get(op)
        return t.format(n=n, x=x, y=y) if t else f"?ALU 0x{op:02X}"
    if cu == 1:
        return _mul(op, n, x, y)
    if cu == 2:
        t = _SHIFT.get(op)
        return t.format(n=n, x=x, y=f"R{y}") if t else f"?SHIFT 0x{op:02X}"
    if bits(c, 22, 17) == 0b100000 or cu == 3:
        return f"?MRMOVE 0x{c:06X}"
    return f"?COMP 0x{c:06X}"


SHIFT_FIELD_OPS = (0x44, 0x4C, 0x64, 0x6C, 0x40, 0x48)  # pos:len immediate
SHIFT_WIDE_OPS = (0x74, 0x50, 0x58)  # unsigned 12-bit immediate


def shift_imm(c, dataex):
    """SHIFTIM field of type 6 (immediate shift)."""
    op = bits(c, 21, 16) << 2
    data, n, x = bits(c, 15, 8), bits(c, 7, 4), bits(c, 3, 0)
    t = _SHIFT.get(op)
    if not t:
        return f"?SHIFTIM 0x{c:06X}"
    if op in SHIFT_FIELD_OPS:
        d12 = (dataex << 8) | data
        y = f"{d12 & 0x3F}:{d12 >> 6}"
    elif op in SHIFT_WIDE_OPS:
        y = str((dataex << 8) | data)
    else:
        y = str(sext(data, 8))
    return t.format(n=n, x=x, y=y)


# --- Instruction types -----------------------------------------------------

def _join(*parts):
    return ", ".join(p for p in parts if p)


def _mem(g, i, m, u):
    space = "PM" if g else "DM"
    return f"{space}(I{i},M{m})" if u else f"{space}(M{m},I{i})"


def _t1(w):  # compute + double move
    dmd, dmi, dmm = bits(w, 44, 44), bits(w, 43, 41), bits(w, 40, 38)
    pmd, dmr = bits(w, 37, 37), bits(w, 36, 33)
    pmi, pmm, pmr = 8 + bits(w, 32, 30), 8 + bits(w, 29, 27), bits(w, 26, 23)
    dm = (f"DM(I{dmi},M{dmm}) = R{dmr}" if dmd else
          f"R{dmr} = DM(I{dmi},M{dmm})")
    pm = (f"PM(I{pmi},M{pmm}) = R{pmr}" if pmd else
          f"R{pmr} = PM(I{pmi},M{pmm})")
    return _join(compute(bits(w, 22, 0)), dm, pm)


def _t3(w):  # compute + ureg <-> memory move
    u, i, m, c = bits(w, 44, 44), bits(w, 43, 41), bits(w, 40, 38), \
        bits(w, 37, 33)
    g, d, lw, r = bits(w, 32, 32), bits(w, 31, 31), bits(w, 30, 30), \
        bits(w, 29, 23)
    mem = _mem(g, i + 8 * g, m + 8 * g, u)
    lws = " (LW)" if lw else ""
    mv = f"{mem} = {ureg(r)}{lws}" if d else f"{ureg(r)} = {mem}{lws}"
    return cond_prefix(c) + _join(compute(bits(w, 22, 0)), mv)


def _t4(w):  # compute + move with a 6-bit immediate modifier
    i, g, d, u = bits(w, 43, 41), bits(w, 40, 40), bits(w, 39, 39), \
        bits(w, 38, 38)
    c, data, r = bits(w, 37, 33), sext(bits(w, 32, 27), 6), bits(w, 26, 23)
    space, idx = ("PM" if g else "DM"), i + 8 * g
    mem = f"{space}(I{idx},{data})" if u else f"{space}({data},I{idx})"
    mv = f"{mem} = R{r}" if d else f"R{r} = {mem}"
    return cond_prefix(c) + _join(compute(bits(w, 22, 0)), mv)


def _t5(w):  # ureg = ureg
    c = bits(w, 37, 33)
    if bits(w, 43, 43):
        mv = f"R{bits(w, 26, 23)} <-> S{bits(w, 41, 38)}"
    else:
        src = (bits(w, 42, 38) << 2) | bits(w, 32, 31)
        mv = f"{ureg(bits(w, 29, 23))} = {ureg(src)}"
    return cond_prefix(c) + _join(compute(bits(w, 22, 0)), mv)


def _t6(w):  # immediate shift + move
    i, m, c = bits(w, 43, 41), bits(w, 40, 38), bits(w, 37, 33)
    g, d, dataex, r = bits(w, 32, 32), bits(w, 31, 31), bits(w, 30, 27), \
        bits(w, 26, 23)
    mem = _mem(g, i + 8 * g, m + 8 * g, 1)
    mv = f"{mem} = R{r}" if d else f"R{r} = {mem}"
    return cond_prefix(c) + _join(shift_imm(bits(w, 22, 0), dataex), mv)


def _t10(w, pc, rel):  # jump + else compute + move
    d, dmi, dmm = bits(w, 44, 44), bits(w, 43, 41), bits(w, 40, 38)
    c, r = bits(w, 37, 33), bits(w, 26, 23)
    if rel:
        tgt = f"0x{pc + sext(bits(w, 32, 27), 6):X}"
    else:
        tgt = f"(M{8 + bits(w, 29, 27)},I{8 + bits(w, 32, 30)})"
    mv = (f"DM(I{dmi},M{dmm}) = R{r}" if d else f"R{r} = DM(I{dmi},M{dmm})")
    return (f"IF {COND[c]} JUMP {tgt}, ELSE " +
            _join(compute(bits(w, 22, 0)), mv))


def _branch_mods(j, la=0, ci=0, lr=0):
    mods = [m for m, f in (("DB", j), ("LA", la), ("CI", ci), ("LR", lr)) if f]
    return f" ({', '.join(mods)})" if mods else ""


def _t8(w, pc, rel):
    b, la, c = bits(w, 39, 39), bits(w, 38, 38), bits(w, 37, 33)
    j, ci = bits(w, 26, 26), bits(w, 24, 24)
    tgt = pc + sext(bits(w, 23, 0), 24) if rel else bits(w, 23, 0)
    op = "CALL" if b else "JUMP"
    return f"{cond_prefix(c)}{op} 0x{tgt:X}{_branch_mods(j, la, ci)}"


def _t9(w, pc, rel):
    b, la, c = bits(w, 39, 39), bits(w, 38, 38), bits(w, 37, 33)
    j, e, ci = bits(w, 26, 26), bits(w, 25, 25), bits(w, 24, 24)
    if rel:
        tgt = f"0x{pc + sext(bits(w, 32, 27), 6):X}"
    else:
        tgt = f"(M{8 + bits(w, 29, 27)},I{8 + bits(w, 32, 30)})"
    op = "CALL" if b else "JUMP"
    comp = compute(bits(w, 22, 0))
    sep = ", ELSE " if e else ", "
    return (f"{cond_prefix(c)}{op} {tgt}{_branch_mods(j, la, ci)}" +
            (sep + comp if comp else ""))


def _t11(w, rti):
    c, j, e, lr = bits(w, 37, 33), bits(w, 26, 26), bits(w, 25, 25), \
        bits(w, 24, 24)
    comp = compute(bits(w, 22, 0))
    sep = ", ELSE " if e else ", "
    op = "RTI" if rti else "RTS"
    return (f"{cond_prefix(c)}{op}{_branch_mods(j, lr=lr)}" +
            (sep + comp if comp else ""))


def _group0(w, pc):
    """Instructions with bits 47-45 = 000."""
    op = bits(w, 44, 40)
    if op >> 2 == 0b100:  # type 14: ureg <-> DM/PM(addr32)
        g, d, lw, r = bits(w, 41, 41), bits(w, 40, 40), bits(w, 39, 39), \
            bits(w, 38, 32)
        mem = f"{'PM' if g else 'DM'}(0x{bits(w, 31, 0):X})"
        lws = " (LW)" if lw else ""
        return (f"{mem} = {ureg(r)}{lws}" if d else
                f"{ureg(r)} = {mem}{lws}")
    if op == 0x00:
        if w == 0:
            return "NOP"
        if bits(w, 39, 38):
            return "EMUIDLE" if bits(w, 38, 38) else "IDLE"
        return f"?0x{w:012X}"
    if op == 0x01:
        return cond_prefix(bits(w, 37, 33)) + (compute(bits(w, 22, 0)) or "NOP")
    if op == 0x02:
        return cond_prefix(bits(w, 37, 33)) + shift_imm(bits(w, 22, 0),
                                                        bits(w, 30, 27))
    if op == 0x04:
        # Type 7a/7b. In the 214xx, bits 26-24 ("IdIs" in the opcode table of
        # the Programming Reference rev 2.4, p. 10-12) are the destination
        # XOR the source: 0 is the old MODIFY(Ia,Mb). Checked against the
        # base program, where the copies need exactly those registers.
        g, i, m = bits(w, 38, 38), bits(w, 32, 30), bits(w, 29, 27)
        d = i ^ bits(w, 26, 24)
        mod = (f"I{d + 8 * g} = " if d != i else "") + \
            f"MODIFY(I{i + 8 * g},M{m + 8 * g})"
        return cond_prefix(bits(w, 37, 33)) + _join(compute(bits(w, 22, 0)),
                                                    mod)
    if op in (0x06, 0x07):
        return _t8(w, pc, op == 0x07)
    if op in (0x08, 0x09):
        return _t9(w, pc, op == 0x09)
    if op in (0x0A, 0x0B):
        return _t11(w, op == 0x0B)
    if op == 0x0C:
        tgt = pc + sext(bits(w, 23, 0), 24)
        return f"LCNTR = {bits(w, 39, 24)}, DO 0x{tgt:X} UNTIL LCE"
    if op == 0x0D:
        tgt = pc + sext(bits(w, 23, 0), 24)
        return f"LCNTR = {ureg(bits(w, 38, 32))}, DO 0x{tgt:X} UNTIL LCE"
    if op == 0x0E:
        tgt = pc + sext(bits(w, 23, 0), 24)
        return f"DO 0x{tgt:X} UNTIL {TERM[bits(w, 37, 33)]}"
    if op == 0x0F:
        return f"{ureg(bits(w, 38, 32))} = 0x{bits(w, 31, 0):X}"
    return _group0b(w, op)


BOP = {0: "BIT SET", 1: "BIT CLR", 2: "BIT TGL", 4: "BIT TST", 5: "BIT XOR"}
STACK_OPS = ["PUSH LOOP", "POP LOOP", "PUSH STS", "POP STS", "PUSH PCSTK",
             "POP PCSTK", "FLUSH CACHE"]  # bits 39, 38, ... 33


def _group0b(w, op):
    if op == 0x14:
        bop, s = BOP.get(bits(w, 39, 37), "BIT ?"), bits(w, 36, 32)
        sreg = _SREG[s] if s < len(_SREG) else f"?SREG{s}"
        return f"{bop} {sreg} 0x{bits(w, 31, 0):X}"
    if op == 0x16:
        if bits(w, 37, 35):  # 214xx Id = MODIFY(Is,data): unconfirmed
            return f"?0x{w:012X}"
        g, i = bits(w, 38, 38), bits(w, 34, 32)
        name = "BITREV" if bits(w, 39, 39) else "MODIFY"
        return f"{name}(I{i + 8 * g},{sext(bits(w, 31, 0), 32)})"
    if op == 0x17:
        sel = [n for k, n in enumerate(STACK_OPS) if bits(w, 39 - k, 39 - k)]
        return ", ".join(sel) or "?STACK"
    if op == 0x18:
        rel = bits(w, 38, 38)
        return f"CJUMP {'+' if rel else ''}0x{bits(w, 23, 0):X} (DB)"
    if op == 0x19:
        return "RFRAME"
    return f"?0x{w:012X}"


def decode(w, pc):
    """Text of a 48-bit instruction at address pc."""
    top = bits(w, 47, 45)
    if top == 0:
        return _group0(w, pc)
    if top == 1:
        return _t1(w)
    if top == 2:
        return _t3(w)
    if top == 3:
        return _t5(w) if bits(w, 44, 44) else _t4(w)
    if top == 4:
        if bits(w, 44, 44):  # type 16: DM(Ia,Mb) = data32
            g, i, m = bits(w, 37, 37), bits(w, 43, 41), bits(w, 40, 38)
            return (f"{_mem(g, i + 8 * g, m + 8 * g, 1)} = "
                    f"0x{bits(w, 31, 0):X}")
        return _t6(w)
    if top == 5:  # type 15: ureg <-> DM(data32, Ia)
        g, i, d, lw, r = bits(w, 44, 44), bits(w, 43, 41), bits(w, 40, 40), \
            bits(w, 39, 39), bits(w, 38, 32)
        mem = f"{'PM' if g else 'DM'}(0x{bits(w, 31, 0):X},I{i + 8 * g})"
        lws = " (LW)" if lw else ""
        return (f"{mem} = {ureg(r)}{lws}" if d else
                f"{ureg(r)} = {mem}{lws}")
    return _t10(w, pc, top == 7)


# --- VISA (short word space: 16, 32 or 48-bit instructions) ----------------
#
# The first 16-bit unit holds bits 47-32 of the instruction. The 32-bit
# forms ("b") are the 48-bit ones without the compute field and carry
# 0111111 in bits 22-16. The 16-bit ones ("c") have their own marks.

_SHORT = ["R{n} = R{n} + R{x}", "R{n} = R{n} - R{x}", "R{n} = PASS R{x}",
          "COMP(R{n}, R{x})", "R{n} = NOT R{x}", "R{n} = R{x} + 1",
          "R{n} = R{x} - 1", "R{n} = R{n} * R{x} (SSI)", "F{n} = F{n} + F{x}",
          "F{n} = F{n} - F{x}", "F{n} = FLOAT R{x}", "COMP(F{n}, F{x})",
          "R{n} = R{n} AND R{x}", "R{n} = R{n} OR R{x}",
          "R{n} = R{n} XOR R{x}", "F{n} = F{n} * F{x}"]
_B_MARK = 0x3F  # bits 22-16 of a 32-bit form


def _visa16(p0):
    """16-bit instruction, or None if it is not one."""
    w = p0 << 32
    if p0 >> 12 == 0b1100:  # 2c
        return _SHORT[bits(p0, 11, 8)].format(n=bits(p0, 7, 4),
                                              x=bits(p0, 3, 0))
    if p0 >> 12 == 0b1001 and bits(p0, 4, 4):  # 3c
        dmi, dmm, d, r = bits(w, 43, 41), bits(w, 40, 38), bits(w, 37, 37), \
            bits(w, 35, 32)
        mem = f"DM(I{dmi},M{dmm})"
        return f"{mem} = R{r}" if d else f"R{r} = {mem}"
    if p0 >> 13:
        return None
    op, mark = bits(w, 44, 40), bits(w, 32, 32)
    if op in (0x0A, 0x0B) and bits(w, 39, 39):  # 11c
        return (cond_prefix(bits(w, 37, 33)) + ("RTI" if op == 0x0B else "RTS")
                + _branch_mods(bits(w, 38, 38), lr=bits(w, 32, 32)))
    if op == 0x00 and mark:  # 21c / 22c
        if bits(w, 39, 38):
            return "EMUIDLE" if bits(w, 38, 38) else "IDLE"
        return "NOP"
    if op == 0x19 and mark:  # 25c
        return "RFRAME"
    return None


def _visa32(p0, p1, pc):
    """32-bit instruction, or None if it is not one."""
    w = (p0 << 32) | (p1 << 16)
    top, op = bits(w, 47, 45), bits(w, 44, 40)
    if p0 >> 12 == 0b1001:
        i, sub = bits(w, 43, 41), bits(w, 36, 34)
        if sub == 0b010:  # 15b: ureg <-> DM(data7, Ia)
            d, lw, g = bits(w, 40, 40), bits(w, 39, 39), bits(w, 38, 38)
            r, data = bits(w, 29, 23), sext(bits(w, 22, 16), 7)
            mem = f"{'PM' if g else 'DM'}({data},I{i + 8 * g})"
            lws = " (LW)" if lw else ""
            return (f"{mem} = {ureg(r)}{lws}" if d else
                    f"{ureg(r)} = {mem}{lws}")
        if sub == 0b001:  # 16b: DM(Ia,Mb) = data16
            m, g = bits(w, 40, 38), bits(w, 37, 37)
            return (f"{_mem(g, i + 8 * g, m + 8 * g, 1)} = "
                    f"0x{bits(w, 31, 16):X}")
        return None  # sub = 000: 48-bit type 16a (DM(Ia,Mb) = data32)
    if top == 0 and op == 0x01 and bits(w, 39, 39):  # 2b
        return compute(bits(w, 38, 16)) or "NOP"
    if top == 0 and op == 0x0F and bits(w, 39, 39):  # 17b
        return f"{ureg(bits(w, 38, 32))} = 0x{bits(w, 31, 16):X}"
    if bits(w, 22, 16) == _B_MARK and (
            top in (1, 2, 3) or (top == 0 and op in (0x01, 0x04, 0x08,
                                                     0x09))):
        return decode(w & ~0x7FFFFF, pc)
    return None


def disassemble_visa(parcels, base):
    """Disassembles a list of 16-bit units from the base address."""
    k = 0
    while k < len(parcels):
        pc, p0 = base + k, parcels[k]
        text, n = _visa16(p0), 1
        if text is None and k + 1 < len(parcels):
            text, n = _visa32(p0, parcels[k + 1], pc), 2
        if text is None and k + 2 < len(parcels):
            w = (p0 << 32) | (parcels[k + 1] << 16) | parcels[k + 2]
            text, n = decode(w, pc), 3
        if text is None:
            text, n = f"?0x{p0:04X}", 1
        raw = "".join(f"{p:04X}" for p in parcels[k:k + n])
        print(f"{pc:06X}  {raw:<12}  {text}")
        k += n


# --- Firmware --------------------------------------------------------------

SEC2_OFFSET = 0x4EE090
SEC2_SIZE = 0x494000
TYPES = ["FX1", "FX2", "AMP", "NR", "CAB", "EQ", "FX3", "DLY", "RVB"]


def library_span(fw):
    """(absolute offset, size) of block 2 (module library), from the
    SHARC section header."""
    start, size = struct.unpack_from("<2I", fw, SEC2_OFFSET + 8)
    return SEC2_OFFSET + start, size


def library_sum(fw):
    """32-bit sum of the library bytes after its first word. That word
    (0x0E5DEAD7 in V3.1) is not a signature: the base program compares it
    with this sum at boot and, if it does not match, retries the load
    forever (0x124C45-0x124E1A)."""
    start, size = library_span(fw)
    return sum(fw[start + 4:start + size]) & 0xFFFFFFFF


def module_entries(fw):
    """Per type, list of (position of the entry in the table, absolute
    offset of the module, size)."""
    base, _ = library_span(fw)
    pos, tables = base + 4, []
    for _ in TYPES:
        cnt = struct.unpack_from("<I", fw, pos)[0]
        pos += 4
        entries = []
        for i in range(cnt):
            o, s = struct.unpack_from("<2I", fw, pos + 8 * i)
            entries.append((pos + 8 * i, base + o, s))
        tables.append(entries)
        pos += 8 * cnt
    return tables


def module_table(fw):
    """Per-type list of (absolute offset, size) of each module."""
    return [[(o, s) for _, o, s in tab] for tab in module_entries(fw)]


def disassemble(data, base):
    for k in range(len(data) // 6):
        w = int.from_bytes(data[6 * k:6 * k + 6], "little")
        pc = base + k
        print(f"{pc:06X}  {w:012X}  {decode(w, pc)}")


# --- Boot image (.ldr) of each module --------------------------------------
#
# 256-instruction kernel (0x600 bytes, loaded at 0x8C000) and then blocks
# with a header of 3 32-bit words: tag, count, address. FINAL_INIT (0)
# carries another 256 instructions for 0x8C000.

KERNEL_SIZE = 0x600
TAGS = {0: ("FINAL_INIT", 6), 1: ("ZERO_LDATA", 0), 2: ("ZERO_L48", 0),
        3: ("INIT_L16", 2), 4: ("INIT_L32", 4), 5: ("INIT_L48", 6),
        6: ("INIT_L64", 8)}


def ldr_blocks(fw, start, size):
    """List of (tag, count, address, data offset, bytes)."""
    pos, end, out = start + KERNEL_SIZE, start + size, []
    while pos + 12 <= end:
        tag, cnt, addr = struct.unpack_from("<3I", fw, pos)
        pos += 12
        if tag not in TAGS:
            sys.exit(f"unknown tag 0x{tag:X} at 0x{pos - 12:X}")
        if tag == 0:
            out.append((0, 256, 0x8C000, pos, KERNEL_SIZE))
            break
        length = TAGS[tag][1] * cnt
        if tag == 5 and cnt % 2:  # INIT_L48 is padded to pairs
            length += 6
        length += -length % 4
        out.append((tag, cnt, addr, pos, length))
        pos += length
    return out


def show_module(fw, start, size, code_only):
    print(f"; boot kernel (0x8C000)")
    if not code_only:
        disassemble(fw[start:start + KERNEL_SIZE], 0x8C000)
    for tag, cnt, addr, pos, length in ldr_blocks(fw, start, size):
        name = TAGS[tag][0]
        print(f"; {name}: {cnt} words at 0x{addr:X} "
              f"(module+0x{pos - start:X})")
        if tag in (0, 5):
            disassemble(fw[pos:pos + 6 * cnt], addr)
        elif tag == 3:  # may be VISA code or 16-bit data
            parcels = struct.unpack_from(f"<{cnt}H", fw, pos)
            disassemble_visa(list(parcels), addr)


_BITREV = bytes(int(f"{b:08b}"[::-1], 2) for b in range(256))


def core_image(fw):
    """Block 1 of the SHARC section (base program), with the bits of each
    byte already reversed so it has the same format as the modules."""
    start = SEC2_OFFSET + 0x10
    size = struct.unpack_from("<I", fw, SEC2_OFFSET + 4)[0]
    return fw[start:start + size].translate(_BITREV)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--module", nargs=2, metavar=("TYPE", "NUM"))
    ap.add_argument("--offset", type=lambda s: int(s, 0), default=0)
    ap.add_argument("--count", type=int, default=None)
    ap.add_argument("--base", type=lambda s: int(s, 0), default=0)
    ap.add_argument("--core", action="store_true",
                    help="disassembles the base program (block 1)")
    ap.add_argument("--no-kernel", action="store_true",
                    help="with --module/--core, omits the boot kernel")
    a = ap.parse_args()
    with open(a.file, "rb") as f:
        fw = f.read()
    start, size = a.offset, len(fw) - a.offset
    if a.core:
        core = core_image(fw)
        show_module(core, 0, len(core), a.no_kernel)
        return
    if a.module:
        t = TYPES.index(a.module[0].upper())
        start, size = module_table(fw)[t][int(a.module[1])]
        show_module(fw, start, size, a.no_kernel)
        return
    if a.count is not None:
        size = min(size, 6 * a.count)
    disassemble(fw[start:start + size], a.base)


if __name__ == "__main__":
    main()
