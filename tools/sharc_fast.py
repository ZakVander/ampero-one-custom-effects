#!/usr/bin/env python3
"""Fast SHARC simulator: translates an assembled program to C.

Same subset and semantics as sharc_sim.Machine (every register is read before
any is written, float32 with subnormals to zero, hardware loops, delayed
branches, the ABI checks of call()), but it runs whole recordings: the code is
compiled with gcc and loaded with ctypes. sharc_sim stays as the reference;
tools/tests/test_sustain_plus_asm.py compares them.

It also estimates the cycles, by the pipeline rules of the ADSP-214xx manual:
1 per instruction, 3 more per taken branch (1 if delayed), up to 2 when an
index register is used right after being loaded, 1 when both operands of a
multiplication come from the previous instruction.
"""

import ctypes
import functools
import os
import re
import shutil
import subprocess
import tempfile

import sharc_disasm as sd
import sharc_sim as sim
from sharc_sim import MASK, SimError

MEM_WORDS = 0x8C0000            # up to the SDRAM of FX3
CC = os.environ.get("CC", "gcc")

HEAD = """
#include <stdint.h>
#include <math.h>
#include <string.h>
#include <xmmintrin.h>
typedef uint32_t u; typedef int32_t s;
static inline float F(u w){float f;memcpy(&f,&w,4);return f;}
static inline u U(float f){u w;memcpy(&w,&f,4);return w;}
static inline u FIX(float x){double d=nearbyint((double)x);
 return d>=2147483647.0?0x7FFFFFFFu:d<=-2147483648.0?0x80000000u:(u)(s)d;}
static inline u TRUNC(float x){double d=trunc((double)x);
 return d>=2147483647.0?0x7FFFFFFFu:d<=-2147483648.0?0x80000000u:(u)(s)d;}
#define MEM %d
int run(u*r,u*m,uint64_t*count,u entry,u stop,uint64_t limit,u*fault){
 u ret[32],lc[8],le[8]; int rp=0,lp=0,az=0,an=0,sz=0; u pc=entry;
 uint64_t steps=0,cyc=0;
 _mm_setcsr(_mm_getcsr()|0x8040);
#define RD(a) ({u _a=(a); if(_a>=MEM){*fault=_a;return 3;} m[_a];})
#define WR(a,v) ({u _a=(a); if(_a>=MEM){*fault=_a;return 3;} m[_a]=(v);})
dispatch:
 if(pc==stop){count[0]+=steps;count[1]+=cyc;return rp?4:lp?5:0;}
 if(steps>limit)return 2;
 switch(pc){
""" % MEM_WORDS

COND = {"EQ": "az", "NE": "!az", "LT": "an", "GE": "!an", "LE": "(an||az)",
        "GT": "!(an||az)", "SZ": "sz", "NOT SZ": "!sz"}
_BASE = {"R": 0, "F": 0, "I": 16, "M": 32}
_INT = r"-?(?:0x[0-9A-Fa-f]+|\d+)"


def _reg(name):
    return f"r[{_BASE[name[0]] + int(name[1:])}]"


def _int(tok):
    if re.fullmatch(_INT, tok):
        return f"{int(tok, 0) & MASK}u"
    return _reg(tok)


FLOAT_OPS = [
    (r"(F\d+) \* (F\d+)", "{0}*{1}", False),
    (r"(F\d+) \+ (F\d+)", "{0}+{1}", True),
    (r"(F\d+) - (F\d+)", "{0}-{1}", True), (r"-(F\d+)", "-{0}", True),
    (r"PASS (F\d+)", "{0}+0.0f", True), (r"ABS (F\d+)", "fabsf({0})", True),
    (r"FLOAT (R\d+)", "(float)(s){0}", True),
    (r"MAX\((F\d+), (F\d+)\)", "({0}>{1}?{0}:{1})", True),
    (r"MIN\((F\d+), (F\d+)\)", "({0}<{1}?{0}:{1})", True)]
FIXED_OPS = [
    (r"PASS (R\d+)", "{0}", "alu"), (r"(R\d+) \+ 1", "{0}+1", "alu"),
    (r"(R\d+) - 1", "{0}-1", "alu"), (r"(R\d+) \+ (R\d+)", "{0}+{1}", "alu"),
    (r"(R\d+) - (R\d+)", "{0}-{1}", "alu"),
    (r"(R\d+) AND (R\d+)", "{0}&{1}", "alu"),
    (r"(R\d+) OR (R\d+)", "{0}|{1}", "alu"),
    (r"(R\d+) XOR (R\d+)", "{0}^{1}", "alu"),
    (r"FIX (F\d+)", "FIX({0})", "alu"), (r"TRUNC (F\d+)", "TRUNC({0})", "alu"),
    (r"([IM]\d+)", "{0}", "move")]


class _Inst:
    """One instruction as C: before (reads) and after (writes)."""

    def __init__(self, pc, text):
        self.pc, self.text, self.k = pc, text, 0
        self.pre, self.post = [], []
        self.jump = None                    # (kind, target, delayed)
        self.do = None
        self.loads, self.uses, self.mul, self.made = set(), set(), None, set()
        m = re.match(r"IF (NOT SZ|\w+) (.*)", text)
        self.cond = None
        if m:
            if m[1] not in COND:
                raise SimError(f"unsupported condition: {m[1]}")
            self.cond, text = COND[m[1]], m[2]
        self.lcntr = None
        for part in sim._split(text):
            self._part(part)

    def _tmp(self, expr, kind="u"):
        self.k += 1
        self.pre.append(f"{kind} t{self.k}={expr};")
        return f"t{self.k}"

    def _address(self, inner):
        args = [a.strip() for a in inner.split(",")]
        if len(args) == 1:
            return _int(args[0])
        a, b = args
        if a[0] == "I" and re.fullmatch(r"I\d+", a):
            self.uses.add(a)
            at = self._tmp(_reg(a))
            new = self._tmp(f"{at}+{_int(b)}")
            self.post.append(f"{_reg(a)}={new};")
            return at
        self.uses.add(b)
        return self._tmp(f"{_reg(b)}+{_int(a)}")

    def _part(self, part):
        if part == "NOP":
            return
        m = re.fullmatch(r"RTS( \(DB\))?", part)
        if m:
            self.jump = ("ret", None, bool(m[1]))
            return
        m = re.fullmatch(r"(JUMP|CALL) (.+?)( \(DB\))?", part)
        if m:
            ind = re.fullmatch(r"\((M\d+),(I\d+)\)", m[2])
            if ind:
                self.uses.add(ind[2])
                target = f"{_reg(ind[1])}+{_reg(ind[2])}"
            else:
                target = int(m[2], 0)
            self.jump = (m[1].lower(), target, bool(m[3]))
            return
        m = re.fullmatch(r"MODIFY\((I\d+),(-?\w+)\)", part)
        if m:
            self.uses.add(m[1])
            new = self._tmp(f"{_reg(m[1])}+{_int(m[2])}")
            self.post.append(f"{_reg(m[1])}={new};")
            return
        m = re.fullmatch(r"COMP\((F\d+), (F\d+)\)", part)
        if m:
            v = self._tmp(f"F({_reg(m[1])})-F({_reg(m[2])})", "float")
            self.post.append(f"az={v}==0;an={v}<0;")
            return
        m = re.fullmatch(r"DO (0x[0-9A-Fa-f]+) UNTIL LCE", part)
        if m:
            self.do = int(m[1], 16)
            return
        m = re.fullmatch(r"DM\((.*)\) = ([RFIM]\d+)", part)
        if m:
            at = self._address(m[1])
            v = self._tmp(_reg(m[2]))
            self.post.append(f"WR({at},{v});")
            return
        m = re.fullmatch(r"(LCNTR|[RFIM]\d+) = (.+)", part)
        if not m:
            raise SimError(f"0x{self.pc:X}: unsupported instruction: {part}")
        dest, expr = m.groups()
        if dest == "LCNTR":
            self.lcntr = _int(expr)
            return
        self._assign(dest, expr)

    def _assign(self, dest, expr):
        (self.loads if dest[0] in "IM" else self.made).add(
            dest if dest[0] in "IM" else int(dest[1:]))
        m = re.fullmatch(r"DM\((.*)\)", expr)
        if m:
            if dest[0] in "RF":
                self.made.discard(int(dest[1:]))
            v = self._tmp(f"RD({self._address(m[1])})")
            self.post.append(f"{_reg(dest)}={v};")
            return
        if re.fullmatch(_INT, expr) or dest[0] != "F" and \
                re.fullmatch(r"[RIM]\d+", expr):
            self.made.discard(int(dest[1:]))
            v = self._tmp(_int(expr))
            self.post.append(f"{_reg(dest)}={v};")
            return
        if dest[0] == "F":
            for pat, code, alu in FLOAT_OPS:
                m = re.fullmatch(pat, expr)
                if m:
                    if not alu:
                        self.mul = {int(g[1:]) for g in m.groups()}
                    v = self._tmp(code.format(*(
                        f"F({_reg(g)})" if g[0] == "F" else _reg(g)
                        for g in m.groups())), "float")
                    self.post.append(f"{_reg(dest)}=U({v});")
                    if alu:
                        self.post.append(f"az={v}==0;an={v}<0;")
                    return
            raise SimError(f"unsupported float operation: {expr}")
        m = re.fullmatch(r"LSHIFT (R\d+) BY (-?\d+)", expr)
        if m:
            n = int(m[2])
            v = self._tmp(f"{_reg(m[1])}{'<<' if n >= 0 else '>>'}{abs(n)}")
            self.post.append(f"{_reg(dest)}={v};sz={v}==0;")
            return
        for pat, code, kind in FIXED_OPS:
            m = re.fullmatch(pat, expr)
            if m:
                v = self._tmp(code.format(*(
                    f"F({_reg(g)})" if g[0] == "F" else _reg(g)
                    for g in m.groups())))
                self.post.append(f"{_reg(dest)}={v};")
                if kind == "alu":
                    self.post.append(f"az={v}==0;an=(s){v}<0;")
                return
        raise SimError(f"unsupported integer operation: {expr}")

    def body(self):
        return "{" + "".join(self.pre + self.post) + "}"


def _stalls(insts, pc):
    i, n = insts[pc], 0
    for back in (1, 2):
        p = insts.get(pc - back)
        if p and p.loads & i.uses:
            n = max(n, 3 - back)
    p = insts.get(pc - 1)
    if p and i.mul and i.mul <= p.made:
        n = max(n, 1)
    return n


def translate(prog):
    """The C source of the program."""
    insts = {}
    for block in prog.blocks:
        if block.kind == "code":
            for k, w in enumerate(block.words):
                pc = block.addr + k
                insts[pc] = _Inst(pc, sd.decode(w, pc))
    ends = {}
    for pc, i in insts.items():
        if i.do is not None:
            ends.setdefault(i.do, set()).add(pc + 1)
    if any(len(v) > 1 for v in ends.values()):
        raise SimError("two loops with the same end")
    out = [HEAD]
    for pc, i in sorted(insts.items()):
        cost = 1 + _stalls(insts, pc)
        out.append(f"case {pc}: L{pc}: steps++;cyc+={cost};")
        code = i.body()
        if i.do is not None:
            code += (f"if((s){i.lcntr}<=0)return 6;lc[lp]={i.lcntr};"
                     f"le[lp++]={i.do};")
        if i.jump:
            kind, target, late = i.jump
            after = pc + (3 if late else 1)
            if pc in ends:
                raise SimError(f"0x{pc:X}: jump at the end of a loop")
            t = f"{target}u" if isinstance(target, int) else target
            code += f"{{u to={'ret[--rp]' if kind == 'ret' else t};"
            if kind == "call":
                code += f"ret[rp++]={after};"
            if late:
                for q in (pc + 1, pc + 2):
                    if insts[q].jump or insts[q].do:
                        raise SimError(f"0x{q:X}: not allowed after a (DB)")
                    code += (f"if({insts[q].cond})" if insts[q].cond
                             else "") + insts[q].body() + "steps++;"
                code += "cyc+=2;"
            code += f"cyc+={1 if late else 3};pc=to;"
            code += (f"if(steps>limit)return 2;goto L{target};}}"
                     if isinstance(target, int) and target in insts
                     else "goto dispatch;}")
        if i.cond:
            code = f"if({i.cond}){{{code}}}"
        if pc in ends:
            start, = ends[pc]
            code += (f"if(lp&&le[lp-1]=={pc}){{if(--lc[lp-1])goto L{start};"
                     "lp--;}")
        out.append(code)
        if pc + 1 not in insts:
            out.append(f"*fault={pc + 1};return 1;")
    out.append("default:*fault=pc;return 1;}}")
    return "\n".join(out)


@functools.lru_cache(maxsize=4)
def _library(source):
    folder = tempfile.mkdtemp(prefix="sharc_fast_")
    try:
        c, so = (os.path.join(folder, n) for n in ("m.c", "m.so"))
        with open(c, "w", encoding="utf-8") as f:
            f.write(source)
        subprocess.run([CC, "-O1", "-w", "-fPIC", "-shared",
                        "-ffp-contract=off", c, "-o", so, "-lm"], check=True)
        return ctypes.CDLL(so)
    finally:
        shutil.rmtree(folder)


class Machine:
    """Like sharc_sim.Machine: read, write, write_floats, read_floats, call.
    steps and cycles count what has run."""

    ERRORS = {1: "PC outside the code", 2: "too many steps",
              3: "address out of range",
              4: "the PC stack was not left empty",
              5: "the loop stack was not left empty", 6: "loop with LCNTR <= 0"}

    def __init__(self, prog):
        self.lib = _library(translate(prog))
        self.mem = (ctypes.c_uint32 * MEM_WORDS)()
        for block in prog.blocks:
            if block.kind != "code":
                self.mem[block.addr:block.addr + len(block.words)] = \
                    [w & MASK for w in block.words]
        self.reg = (ctypes.c_uint32 * 48)()
        for k, v in sim.C_MODIFIERS.items():
            self.reg[32 + int(k[1:])] = v & MASK
        self.count = (ctypes.c_uint64 * 2)()

    steps = property(lambda self: self.count[0])
    cycles = property(lambda self: self.count[1])

    def read(self, addr):
        return self.mem[addr]

    def write(self, addr, value):
        self.mem[addr] = value & MASK

    def write_floats(self, addr, values):
        n = len(values)
        self.mem[addr:addr + n] = (ctypes.c_uint32 * n).from_buffer_copy(
            (ctypes.c_float * n)(*values))[:]

    def read_floats(self, addr, n):
        return list((ctypes.c_float * n).from_buffer(self.mem, 4 * addr))

    def call(self, entry, r4=0, r8=0, r12=0, stack_args=(),
             max_steps=10 ** 8):
        r, i7 = self.reg, sim.STACK_TOP
        for arg in reversed(stack_args):
            self.write(i7, arg)
            i7 -= 1
        r[4], r[8], r[12] = r4 & MASK, r8 & MASK, r12 & MASK
        r[16 + 6], r[16 + 7] = sim.CALLER_FRAME, i7
        before = list(r)
        self.write(i7, sim.CALLER_FRAME)
        self.write(i7 - 1, sim.RETURN - 1)
        r[16 + 6], r[16 + 7] = i7, i7 - 2
        fault = ctypes.c_uint32()
        err = self.lib.run(r, self.mem, self.count, ctypes.c_uint32(entry),
                           ctypes.c_uint32(sim.RETURN),
                           ctypes.c_uint64(max_steps), ctypes.byref(fault))
        if err:
            raise SimError(f"{self.ERRORS[err]} (0x{fault.value:X})")
        names = [f"{p}{n}" for p in "RIM" for n in range(16)]
        changed = [n for n, a, b in zip(names, before, r)
                   if a != b and n not in sim.SCRATCH]
        if changed:
            raise SimError(f"the function did not restore: {changed}")
