"""Pruebas del Fuzz Factory en el SHARC: modelo float32 (fuzz_sharc_model,
B2) y módulo ensamblado (effects/fuzz-factory/, B3) en el simulador.

Ejecutar desde la raíz del repo:
  python3 -B -m unittest tools.tests.test_fuzz_sharc -v
"""

import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import fuzz_hybrid_model as fhm  # noqa: E402
import fuzz_sharc_model as fsm  # noqa: E402
import sharc_asm as asm  # noqa: E402
import sharc_sim as sim  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
FF_DIR = os.path.join(ROOT, "effects", "fuzz-factory")
FX1 = {False: os.path.join(FF_DIR, "ff_fx1.asm"),
       True: os.path.join(FF_DIR, "ff_fx1_fina.asm")}     # tablas finas
DATA = {False: os.path.join(FF_DIR, "ff_data.inc"),
        True: os.path.join(FF_DIR, "ff_data_fina.inc")}
BUF, PARAMS, FLAG = 0xD0000, 0xD1000, 0xD2000
MATH_N = 120                   # entradas al azar por subrutina
CYCLES_MAX = 2000              # H10, ciclos por muestra (estimados)
JUMP_CYCLES = 2                # ciclos extra de un salto sin (DB)
SDRAM_CYCLES = 8               # ciclos extra por lectura de SDRAM (estimado)
f32 = fsm.f32

_CACHE = {}


def engine(fine=False):
    if ("engine", fine) not in _CACHE:
        _CACHE["engine", fine] = fsm.SharcFuzz(fine=fine)
    return _CACHE["engine", fine]


def program(fine=False):
    if ("prog", fine) not in _CACHE:
        with open(FX1[fine], encoding="utf-8") as f:
            _CACHE["prog", fine] = asm.assemble(f.read(), FX1[fine])
    return _CACHE["prog", fine]


class Module:
    """El módulo en el simulador, con el contrato del programa base."""

    def __init__(self, fine=False):
        self.prog = program(fine)
        self.sym = self.prog.symbols
        self.m = sim.Machine(self.prog)
        self.m.call(self.sym["INIT"], r4=PARAMS)

    def process(self, xs, params, on=True, words=None):
        m = self.m
        for i, x in enumerate(xs):
            m.write(BUF + 2 * i, sim.float_to_bits(x))
            m.write(BUF + 2 * i + 1, 0)
        for i, p in enumerate(params):
            m.write(PARAMS + i, p)
        m.write(FLAG, 1 if on else 0)
        n = 2 * len(xs) if words is None else words
        m.call(self.sym["PROCESS"], r4=BUF, r8=n, r12=PARAMS,
               stack_args=(0, FLAG), max_steps=m.steps + 10 ** 9)
        return ([sim.bits_to_float(m.read(BUF + 2 * i)) for i in range(len(xs))],
                [sim.bits_to_float(m.read(BUF + 2 * i + 1))
                 for i in range(len(xs))])


def note(n, amp, f0=330.0, start=0):
    return [f32(amp * math.sin(2 * math.pi * f0 * (k + start) / fsm.FS))
            for k in range(n)]


class MathKernels(unittest.TestCase):
    """Precisión de las aproximaciones del modelo float32."""

    def test_accuracy(self):
        r = random.Random(1)
        for _ in range(2000):
            x = 10 ** r.uniform(-8, 8)
            self.assertLess(abs(fsm.log2f(f32(x)) - math.log2(f32(x))), 1e-5)
            self.assertLess(abs(fsm.recipf(f32(x)) * f32(x) - 1), 3e-7)
            y = r.uniform(-60, 60)
            self.assertLess(abs(fsm.exp2f(f32(y)) / 2 ** f32(y) - 1), 3e-7)
            t = r.uniform(0, 12)
            th, s = fsm.tanh_e(f32(t))
            self.assertLess(abs(th - math.tanh(f32(t))), 1e-6)
            self.assertLess(abs(s - (1 - math.tanh(f32(t)) ** 2)), 1e-6)

    def test_clip_table(self):
        for k in range(2000):
            x = 9.0 * k / 2000
            t, lint = fsm.clip_norm(f32(x))
            exact = x + math.log1p(math.exp(-2 * x)) - math.log(2)
            self.assertLess(abs(t - math.tanh(x)), 1e-4)
            self.assertLess(abs(lint - exact), 1e-4)


class Reference(unittest.TestCase):
    """B2 contra el modelo float64 con las mismas perillas."""

    def test_close_to_float64(self):
        e = fsm.SharcFuzz()
        xs = note(4410, 0.1, 200.0)
        y = e.run(xs, [1.0, 0.5, 0.5, 0.5, 0.0])
        ref = fhm.FuzzHybrid(fsm.FS, {"gate_r": 0.5, "comp_r": 0.5,
                                      "drive_x": 0.5, "vol_x": 1.0,
                                      "stab_r": 0.0}, os_factor=4, adaa=True)
        z = ref.process(xs)
        rms = lambda v: math.sqrt(sum(a * a for a in v) / len(v))
        tail = slice(2205, None)
        diff = rms([a - b for a, b in zip(y[tail], z[tail])])
        self.assertLess(20 * math.log10(diff / rms(z[tail])), -20.0)


class LockModel(unittest.TestCase):
    """El enganche de SharcFuzz (tabla en el relleno de los registros) da
    lo mismo que fhm.interp_lock y fhm.lock_gain."""

    def test_table_survives_the_padding(self):
        e = engine()
        q = [v for a in fhm.load_params()["lock"]["q"] for b in a
             for c in b for v in c]
        got = [(e.words[j >> 2][fsm.LOCK_WORD] >> (16 + 4 * (j & 3))) & 0xF
               for j in range(len(q))]
        self.assertEqual(got, q)

    def test_rel_and_gain_match_hybrid(self):
        e, params, rng = engine(), fhm.load_params(), random.Random(3)
        for _ in range(300):
            key = [fsm.f32(rng.random()) for _ in range(4)]
            lock = fhm.interp_lock(params, *key)
            self.assertAlmostEqual(e._lock_rel(key),
                                   math.log2(lock[1] / fhm.LOCK_HOLD),
                                   delta=1e-4)
            level = 10.0 ** rng.uniform(-5.0, -0.5)
            self.assertAlmostEqual(
                e._lock_gain(fsm.f32(math.log2(level)), key),
                math.log2(fhm.lock_gain(level, lock)), delta=1e-4)


class Data(unittest.TestCase):
    def test_data_file_is_current(self):
        for fine in (False, True):
            with open(DATA[fine], encoding="utf-8") as f:
                self.assertEqual(f.read(), fsm.asm_data(engine(fine)),
                                 "regenerar con fuzz_sharc_model.py --data "
                                 "(y --fina)")


class Subroutines(unittest.TestCase):
    """Cada subrutina de ff_math.inc da lo mismo que su función, bit a bit."""

    CASES = {
        "LOG2F": (lambda r: 10 ** r.uniform(-12, 12), lambda x: (fsm.log2f(x),)),
        "EXP2F": (lambda r: r.uniform(-140, 140), lambda x: (fsm.exp2f(x),)),
        "RECIPF": (lambda r: 10 ** r.uniform(-12, 12),
                   lambda x: (fsm.recipf(x),)),
        "RSQRTF": (lambda r: 10 ** r.uniform(0, 30), lambda x: (fsm.rsqrtf(x),)),
        "FO_A1": (lambda r: r.uniform(0, 14.3),
                  lambda x: (fsm.first_order_a1(x),)),
        "TANH_E": (lambda r: r.uniform(0, 12), fsm.tanh_e),
        "LEAK": (lambda r: r.uniform(-16, -2), lambda x: (fsm.leak_coef(x),)),
        "CLIP_NORM": (lambda r: r.uniform(0, 9), fsm.clip_norm),
    }
    OUT = {"TANH_E": ("F0", "F4"), "CLIP_NORM": ("F0", "F1")}

    def test_bit_exact(self):
        prog = program()
        r = random.Random(3)
        for name, (gen, ref) in self.CASES.items():
            for _ in range(MATH_N):
                x = f32(gen(r))
                m = sim.Machine(prog)
                m.reg["R0"] = sim.float_to_bits(x)
                m.pcstack.append(sim.RETURN)
                m.run(prog.symbols[name], sim.RETURN)
                got = tuple(m._get(f) for f in self.OUT.get(name, ("F0",)))
                self.assertEqual(got, tuple(ref(x)), f"{name}({x!r})")


class ModuleExact(unittest.TestCase):
    """El módulo ensamblado da exactamente lo que SharcFuzz.process."""

    FINE = False

    def test_sequence(self):
        mod = Module(self.FINE)
        ref = fsm.SharcFuzz(tables=engine(self.FINE).t)
        plan = [(37, [255, 128, 128, 128, 200], 0.3),
                (64, [200, 255, 30, 60, 255], 0.05),
                (1, [200, 255, 30, 60, 0], 0.4),
                (0, [10, 0, 0, 0, 0], 0.1),
                (50, [128, 0, 255, 255, 120], 0.01)]
        start = 0
        for n, params, amp in plan:
            xs = note(n, amp, start=start)
            start += n
            y0, y1 = mod.process(xs, params, words=2 * n - (n % 2))
            want = ref.process(xs, params)
            self.assertEqual(y0, want, f"n={n} {params}")
            self.assertEqual(y1, want)

    def test_lock(self):
        """Nota que decae hasta la zona del enganche (Stab 0.05 → parámetro
        242; Gate 1.0 → 0; Comp 0.5 → 128; Drive 0.6 → 153): la ganancia
        del enganche actúa y el módulo sigue igual al modelo."""
        mod = Module(self.FINE)
        ref = fsm.SharcFuzz(tables=engine(self.FINE).t)
        params = [153, 255, 0, 128, 242]
        start = 0
        for n, amp in ((64, 0.03), (63, 0.01), (64, 0.004), (64, 0.002)):
            xs = note(n, amp, start=start)
            start += n
            y0, _ = mod.process(xs, params, words=2 * n - (n % 2))
            self.assertEqual(y0, ref.process(xs, params), f"amp={amp}")
        self.assertGreater(ref.g_in_log2(), 0.0)

    def test_disabled_leaves_buffer_and_reenable_resets(self):
        mod = Module(self.FINE)
        ref = fsm.SharcFuzz(tables=engine(self.FINE).t)
        params = [255, 90, 10, 200, 40]
        xs = note(40, 0.2)
        self.assertEqual(mod.process(xs, params)[0], ref.process(xs, params))
        off = note(10, 0.2, start=40)
        self.assertEqual(mod.process(off, params, on=False)[0], off)
        ref.reset()
        xs = note(40, 0.2, start=50)
        self.assertEqual(mod.process(xs, params)[0], ref.process(xs, params))


class Cost(unittest.TestCase):
    """H10: ciclos por muestra estimados (instrucciones, saltos sin (DB) y
    lecturas de SDRAM) en régimen, con varios bloques."""

    FINE = False

    def test_h10(self):
        mod = Module(self.FINE)
        m = mod.m
        stats = {"jumps": 0, "sdram": 0}
        step, read = m.step, m.read

        def counted_step(pc):
            j = step(pc)
            stats["jumps"] += bool(j and not j[1])
            return j

        def counted_read(addr):
            stats["sdram"] += 0x840000 <= (addr & sim.MASK) < 0x860000
            return read(addr)

        m.step, m.read = counted_step, counted_read
        n = 4 * fsm.BLOCK
        before = m.steps
        mod.process(note(n, 0.2), [255, 128, 128, 128, 200])
        cycles = (m.steps - before + JUMP_CYCLES * stats["jumps"] +
                  SDRAM_CYCLES * stats["sdram"]) / n
        self.assertLessEqual(cycles, CYCLES_MAX)



class ModuleExactFine(ModuleExact):
    """Lo mismo con las tablas finas (ff_fx1_fina.asm)."""

    FINE = True


class CostFine(Cost):
    FINE = True


if __name__ == "__main__":
    unittest.main()
