#!/usr/bin/env python3
"""Mini simulador de SHARC para probar módulos antes de flashearlos.

Ejecuta el código de 48 bits de un programa ensamblado (sharc_asm) a partir
del texto que da sharc_disasm.decode, así que simula los bits reales que
irán al firmware. Cubre solo el subconjunto que usan nuestros módulos;
cualquier otra instrucción da SimError (nunca se ignora en silencio).

Semántica:
- Una instrucción con varias partes ("F2 = F1 * F0, R2 = DM(I4,M5)") lee
  todos los registros antes de escribir ninguno, como el SHARC.
- Float: float32 con redondeo al más cercano y subnormales a cero (en las
  entradas y en los resultados), como el SHARC en modo de 32 bits.
- Banderas: solo la ALU fija AZ y AN (las que leen EQ, NE, LT, GE, GT, LE);
  el multiplicador no las toca; el desplazador fija SZ.
- DM(Ii,Mm) y DM(Ii,n) usan Ii y después le suman el modificador;
  DM(Mm,Ii), DM(n,Ii) suman sin actualizar Ii. Direccionamiento lineal.
- Saltos con (DB): se ejecutan las 2 instrucciones siguientes antes de
  saltar. Bucles DO ... UNTIL LCE con pila de bucles. CALL guarda la
  dirección de vuelta (después de las 2 demoradas si lleva (DB)) en la pila
  de PC y RTS la saca.

call() reproduce la llamada del programa base (argumentos en R4, R8, R12 y
en la pila, marco en I6/I7, retorno con JUMP (M14,I12)) y al volver
comprueba el ABI: I6 e I7 restaurados, registros no temporales intactos y
pila de bucles vacía.
"""

import re
import struct

import sharc_disasm as sd

MASK = 0xFFFFFFFF
MIN_NORMAL = 2.0 ** -126
# Registros que una función puede pisar sin guardarlos (ABI de C).
SCRATCH = {"R0", "R1", "R2", "R4", "R8", "R12", "I4", "I12", "M4", "M12"}
# Modificadores fijos del entorno de C.
C_MODIFIERS = {"M5": 0, "M6": 1, "M7": -1, "M13": 0, "M14": 1, "M15": -1}
STACK_TOP = 0x0F0000
CALLER_FRAME = 0x0F8000
RETURN = 0xFFFFF0           # dirección de retorno ficticia
CONDITIONS = {
    "EQ": lambda f: f["AZ"], "NE": lambda f: not f["AZ"],
    "LT": lambda f: f["AN"], "GE": lambda f: not f["AN"],
    "LE": lambda f: f["AN"] or f["AZ"],
    "GT": lambda f: not (f["AN"] or f["AZ"]),
    "SZ": lambda f: f["SZ"], "NOT SZ": lambda f: not f["SZ"],
}


class SimError(Exception):
    pass


class _Writes(dict):
    """Escrituras de una instrucción: dos partes no pueden escribir el
    mismo registro o la misma dirección."""

    def __setitem__(self, key, value):
        if key in self:
            name = key if isinstance(key, str) else f"0x{key:X}"
            raise SimError(f"dos escrituras a {name} en una instrucción")
        super().__setitem__(key, value)


def sharc_float(x):
    """Redondea a float32 y pasa los subnormales a cero (con signo)."""
    x = struct.unpack("<f", struct.pack("<f", x))[0]
    return x if abs(x) >= MIN_NORMAL or x == 0.0 else 0.0 * x


def bits_to_float(w):
    return sharc_float(struct.unpack("<f", struct.pack("<I", w & MASK))[0])


def float_to_bits(x):
    return struct.unpack("<I", struct.pack("<f", sharc_float(x)))[0]


def _signed(w):
    w &= MASK
    return w - (1 << 32) if w & 0x80000000 else w


def _split(text):
    """Separa las partes de una instrucción por las comas de nivel 0."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return parts + [cur.strip()] if cur.strip() else parts


class Machine:
    def __init__(self, prog):
        self.code, self.mem = {}, {}
        for block in prog.blocks:
            target = self.code if block.kind == "code" else self.mem
            for k, w in enumerate(block.words):
                target[block.addr + k] = w
        self.reg = {f"{p}{n}": 0 for p in "RIM" for n in range(16)}
        self.reg.update({k: v & MASK for k, v in C_MODIFIERS.items()})
        self.flags = {"AZ": False, "AN": False, "SZ": False}
        self.loops, self.steps, self.pcstack = [], 0, []
        self._decoded = {}

    # --- memoria y registros -------------------------------------------

    def read(self, addr):
        return self.mem.get(addr & MASK, 0)

    def write(self, addr, value):
        self.mem[addr & MASK] = value & MASK

    def write_floats(self, addr, values):
        for k, v in enumerate(values):
            self.write(addr + k, float_to_bits(v))

    def read_floats(self, addr, n):
        return [bits_to_float(self.read(addr + k)) for k in range(n)]

    def _get(self, name):
        if name.startswith("F"):
            return bits_to_float(self.reg["R" + name[1:]])
        if name in self.reg:
            return self.reg[name]
        raise SimError(f"registro no soportado: {name}")

    def _int(self, tok):
        if re.fullmatch(r"-?(0x[0-9A-Fa-f]+|\d+)", tok):
            return int(tok, 0)
        if tok in self.reg:
            return _signed(self.reg[tok])
        raise SimError(f"operando no soportado: {tok}")

    # --- direcciones ---------------------------------------------------

    def _address(self, inner):
        """(dirección, actualización de I o None) de DM(a,b) o DM(a)."""
        args = [a.strip() for a in inner.split(",")]
        if len(args) == 1:
            return self._int(args[0]) & MASK, None
        a, b = args
        if re.fullmatch(r"I\d+", a):                   # post-modificación
            base = self.reg[a]
            return base, (a, (base + self._int(b)) & MASK)
        return (self.reg[b] + self._int(a)) & MASK, None  # pre-modificación

    # --- operaciones ---------------------------------------------------

    def _alu_flags(self, value, is_float):
        if is_float:
            return {"AZ": value == 0.0, "AN": value < 0.0}
        return {"AZ": value & MASK == 0, "AN": bool(value & 0x80000000)}

    def _eval(self, dest, expr):
        """(valor, banderas) de 'dest = expr'; valor en bits de 32."""
        fl = dest.startswith("F")
        m = re.fullmatch(r"DM\((.*)\)", expr)
        if m:
            addr, upd = self._address(m.group(1))
            return self.read(addr), {}, upd
        if re.fullmatch(r"[RIM]\d+", expr) and not fl:
            return self.reg[expr], {}, None
        if re.fullmatch(r"-?(0x[0-9A-Fa-f]+|\d+)", expr):
            return int(expr, 0) & MASK, {}, None
        if fl:
            val, kind = self._float_op(expr)
            flags = self._alu_flags(val, True) if kind == "alu" else {}
            return float_to_bits(val), flags, None
        val, kind = self._fixed_op(expr)
        if kind == "alu":
            return val, self._alu_flags(val, False), None
        if kind == "shift":
            return val, {"SZ": val == 0}, None
        return val, {}, None

    def _float_op(self, expr):
        g = self._get
        pats = [
            (r"(F\d+) \* (F\d+)", lambda a, b: (g(a) * g(b), "mul")),
            (r"(F\d+) \+ (F\d+)", lambda a, b: (g(a) + g(b), "alu")),
            (r"(F\d+) - (F\d+)", lambda a, b: (g(a) - g(b), "alu")),
            (r"-(F\d+)", lambda a: (-g(a), "alu")),
            (r"PASS (F\d+)", lambda a: (g(a), "alu")),
            (r"ABS (F\d+)", lambda a: (abs(g(a)), "alu")),
            (r"FLOAT (R\d+) BY (R\d+)", lambda a, b: (
                float(_signed(g(a))) * 2.0 ** _signed(g(b)), "alu")),
            (r"FLOAT (R\d+)", lambda a: (float(_signed(g(a))), "alu")),
            (r"MAX\((F\d+), (F\d+)\)", lambda a, b: (max(g(a), g(b)), "alu")),
            (r"MIN\((F\d+), (F\d+)\)", lambda a, b: (min(g(a), g(b)), "alu")),
        ]
        for pat, fn in pats:
            m = re.fullmatch(pat, expr)
            if m:
                val, kind = fn(*m.groups())
                return sharc_float(val), kind
        raise SimError(f"operación float no soportada: {expr}")

    def _fixed_op(self, expr):
        g = self._get
        pats = [
            (r"PASS (R\d+)", lambda a: (g(a), "alu")),
            (r"(R\d+) \+ 1", lambda a: (g(a) + 1, "alu")),
            (r"(R\d+) - 1", lambda a: (g(a) - 1, "alu")),
            (r"(R\d+) \+ (R\d+)", lambda a, b: (g(a) + g(b), "alu")),
            (r"(R\d+) - (R\d+)", lambda a, b: (g(a) - g(b), "alu")),
            (r"(R\d+) AND (R\d+)", lambda a, b: (g(a) & g(b), "alu")),
            (r"(R\d+) OR (R\d+)", lambda a, b: (g(a) | g(b), "alu")),
            (r"FIX (F\d+)", lambda a: (self._fix(g(a)), "alu")),
            (r"TRUNC (F\d+)", lambda a: (self._trunc(g(a)), "alu")),
            (r"LSHIFT (R\d+) BY (-?\d+)",
             lambda a, n: (self._lshift(g(a), int(n)), "shift")),
            (r"(I\d+|M\d+)", lambda a: (g(a), "move")),
        ]
        for pat, fn in pats:
            m = re.fullmatch(pat, expr)
            if m:
                val, kind = fn(*m.groups())
                return val & MASK, kind
        raise SimError(f"operación entera no soportada: {expr}")

    @staticmethod
    def _fix(x):
        n = int(round(x))   # redondeo al par más cercano, como RND32
        return max(-(1 << 31), min((1 << 31) - 1, n))

    @staticmethod
    def _trunc(x):
        n = int(x)          # hacia cero
        return max(-(1 << 31), min((1 << 31) - 1, n))

    @staticmethod
    def _lshift(v, n):
        v &= MASK
        return (v << n) & MASK if n >= 0 else v >> -n

    # --- una instrucción -----------------------------------------------

    def _decode(self, pc):
        if pc not in self.code:
            raise SimError(f"PC fuera del código: 0x{pc:X}")
        if pc not in self._decoded:
            self._decoded[pc] = sd.decode(self.code[pc], pc)
        return self._decoded[pc]

    def _condition(self, text):
        m = re.match(r"IF (NOT SZ|\w+) (.*)", text)
        if not m:
            return True, text
        if m.group(1) not in CONDITIONS:
            raise SimError(f"condición no soportada: {m.group(1)}")
        return CONDITIONS[m.group(1)](self.flags), m.group(2)

    def _part(self, part, pc, regs, mem, flags, ctl):
        """Calcula el efecto de una parte con el estado viejo."""
        if part == "NOP":
            return
        if part == "RFRAME":
            regs["I7"] = self.reg["I6"]
            regs["I6"] = self.read(self.reg["I6"])
            return
        m = re.fullmatch(r"RTS( \(DB\))?", part)
        if m:
            if not self.pcstack:
                raise SimError(f"0x{pc:X}: RTS con la pila de PC vacía")
            ctl["jump"] = (self.pcstack[-1], bool(m.group(1)))
            ctl["pop"] = True
            return
        m = re.fullmatch(r"(JUMP|CALL) (.+?)( \(DB\))?", part)
        if m:
            op, tgt, db = m.groups()
            if op == "CALL":
                ctl["push"] = pc + (3 if db else 1)
            m = re.fullmatch(r"\w+ (.+?)( \(DB\))?", part)
            tgt = m.group(1)
            jm = re.fullmatch(r"\((M\d+),(I\d+)\)", tgt)
            dest = (self.reg[jm.group(2)] + _signed(self.reg[jm.group(1)])
                    ) if jm else self._int(tgt)
            ctl["jump"] = (dest & MASK, bool(m.group(2)))
            return
        m = re.fullmatch(r"MODIFY\((I\d+),(-?\w+)\)", part)
        if m:
            regs[m.group(1)] = (self.reg[m.group(1)] + self._int(m.group(2))
                                ) & MASK
            return
        m = re.fullmatch(r"COMP\((F\d+), (F\d+)\)", part)
        if m:
            d = sharc_float(self._get(m.group(1)) - self._get(m.group(2)))
            flags.update(self._alu_flags(d, True))
            return
        m = re.fullmatch(r"DO (0x[0-9A-Fa-f]+) UNTIL LCE", part)
        if m:
            ctl["do"] = int(m.group(1), 16)
            return
        m = re.fullmatch(r"DM\((.*)\) = ([RFIM]\d+)", part)
        if m:
            addr, upd = self._address(m.group(1))
            src = m.group(2)
            mem[addr] = self.reg["R" + src[1:] if src[0] == "F" else src]
            if upd:
                regs[upd[0]] = upd[1]
            return
        m = re.fullmatch(r"(LCNTR|[RFIM]\d+) = (.+)", part)
        if m:
            dest, expr = m.groups()
            if dest == "LCNTR":
                ctl["lcntr"] = self._int(expr)
                return
            val, fl, upd = self._eval(dest, expr)
            regs["R" + dest[1:] if dest[0] == "F" else dest] = val
            flags.update(fl)
            if upd:
                regs[upd[0]] = upd[1]
            return
        raise SimError(f"0x{pc:X}: instrucción no soportada: {part}")

    def step(self, pc):
        """Ejecuta la instrucción en pc. Devuelve (salto o None)."""
        ok, body = self._condition(self._decode(pc))
        regs, mem, flags, ctl = _Writes(), _Writes(), {}, {}
        if ok:
            for part in _split(body):
                self._part(part, pc, regs, mem, flags, ctl)
        self.reg.update(regs)
        for a, v in mem.items():
            self.write(a, v)
        self.flags.update(flags)
        if "push" in ctl:
            self.pcstack.append(ctl["push"])
        if "pop" in ctl:
            self.pcstack.pop()
        if "do" in ctl:
            if ctl.get("lcntr", 1) <= 0:
                raise SimError(f"0x{pc:X}: bucle con LCNTR = 0")
            self.loops.append([pc + 1, ctl["do"], ctl.get("lcntr")])
        self.steps += 1
        return ctl.get("jump")

    # --- ejecución -----------------------------------------------------

    def run(self, pc, stop, max_steps=1_000_000):
        pending = None          # (destino, instrucciones que faltan)
        while pc != stop:
            if self.steps >= max_steps:
                raise SimError("demasiados pasos (¿bucle infinito?)")
            jump = self.step(pc)
            nxt = pc + 1
            if self.loops and pc == self.loops[-1][1]:
                self.loops[-1][2] -= 1
                if self.loops[-1][2]:
                    nxt = self.loops[-1][0]
                else:
                    self.loops.pop()
            if pending:
                pending = (pending[0], pending[1] - 1)
                if pending[1] == 0:
                    nxt, pending = pending[0], None
            if jump:
                if pending:
                    raise SimError(f"0x{pc:X}: salto dentro de un (DB)")
                if jump[1]:
                    pending = (jump[0], 2)
                else:
                    nxt = jump[0]
            pc = nxt

    def call(self, entry, r4=0, r8=0, r12=0, stack_args=(),
             max_steps=1_000_000):
        """Llama a la función en entry como el programa base. Los
        argumentos de stack_args quedan en DM(1,I6), DM(2,I6), ..."""
        i7 = STACK_TOP
        for arg in reversed(stack_args):
            self.write(i7, arg)
            i7 -= 1
        self.reg.update(R4=r4 & MASK, R8=r8 & MASK, R12=r12 & MASK,
                        I6=CALLER_FRAME, I7=i7)
        before = dict(self.reg)
        self.write(i7, CALLER_FRAME)          # DM(I7,M7) = R2 (marco viejo)
        self.write(i7 - 1, RETURN - 1)        # DM(I7,M7) = PC
        self.reg.update(I6=i7, I7=i7 - 2)
        self.run(entry, RETURN, max_steps)
        self._check_abi(before)

    def _check_abi(self, before):
        changed = sorted(k for k in before
                         if self.reg[k] != before[k] and k not in SCRATCH)
        if changed:
            raise SimError(f"la función no restauró: {', '.join(changed)}")
        if self.loops:
            raise SimError("la pila de bucles no quedó vacía")
        if self.pcstack:
            raise SimError("la pila de PC no quedó vacía")
