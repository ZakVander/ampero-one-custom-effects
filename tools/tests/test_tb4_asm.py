"""Pruebas del Tone Bender MK III a 4x ensamblado (effects/tone-bender-4x/)
en el simulador: coincide bit a bit con tb4_sharc_model.SharcToneBender4
(la especificación), recorre las ramas del paso y el costo por muestra.

Ejecutar desde la raíz del repo (tarda alrededor de un minuto):
  python3 -B -m unittest tools.tests.test_tb4_asm -v
"""

import collections
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sharc_asm as asm  # noqa: E402
import sharc_sim as sim  # noqa: E402
import tb4_sharc_model as t4  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
TB4_DIR = os.path.join(ROOT, "effects", "tone-bender-4x")
DATA = os.path.join(TB4_DIR, "tb4_data.inc")
BUF, PARAMS, FLAG = 0xD0000, 0xD1000, 0xD2000
CYCLES_MAX = 2000              # ciclos por muestra (estimados), peor caso
JUMP_CYCLES = 2                # ciclos extra de un salto sin (DB)
ARM = -(-t4.BUILD_STEPS // t4.BUILD_FAST)  # muestras hasta armar
f32 = sim.sharc_float

_CACHE = {}


def program(slot=1):
    if slot not in _CACHE:
        path = os.path.join(TB4_DIR, f"tb4_fx{slot}.asm")
        with open(path, encoding="utf-8") as f:
            _CACHE[slot] = asm.assemble(f.read(), path)
    return _CACHE[slot]


class Module:
    """El módulo en el simulador, con el contrato del programa base."""

    def __init__(self, slot=1):
        self.prog = program(slot)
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
        return ([sim.bits_to_float(m.read(BUF + 2 * i))
                 for i in range(len(xs))],
                [sim.bits_to_float(m.read(BUF + 2 * i + 1))
                 for i in range(len(xs))])


def note(n, amp, f0=330.0, start=0):
    return [f32(amp * math.sin(2 * math.pi * f0 * (k + start) / t4.FS))
            for k in range(n)]


class Data(unittest.TestCase):
    def test_data_file_is_current(self):
        with open(DATA, encoding="utf-8") as f:
            self.assertEqual(f.read(), t4.asm_data(),
                             "regenerar con tb4_sharc_model.py --data")

    def test_layout(self):
        """Los temporales del paso quedan a −32..31 de vb0 (DM(x-vb0,I5))
        y las dos tablas de la base caben en la zona interna."""
        sym = program().symbols
        names = [k for k in sym if k.startswith(("ST_D", "ST_I", "ST_V",
                                                  "ST_U", "S_", "Q_", "C_",
                                                  "B_PTR", "B_IT"))
                 and k != "C_OUT"]
        offs = [sym[k] - sym["VB0"] for k in names]
        self.assertTrue(all(-32 <= o <= 31 for o in offs), names)
        self.assertLessEqual(sym["TAB_S"] + 2 * t4.NB, 0xC1000)


class ModuleExact(unittest.TestCase):
    """El módulo ensamblado da exactamente lo que SharcToneBender4.process,
    también durante el armado (en silencio) y el rearmado al mover Fuzz."""

    def _plan(self, plan, slot=1):
        mod, ref = Module(slot), t4.SharcToneBender4()
        hits = collections.Counter()
        step = mod.m.step

        def counted(pc):
            hits[pc] += 1
            return step(pc)

        mod.m.step = counted
        k0 = 0
        for n, params, amp, f0, on, block in plan:
            x = note(n, amp, f0, k0)
            k0 += n
            for b in range(0, n, block):
                xs = x[b:b + block]
                y0, y1 = mod.process(xs, params, on=on,
                                     words=2 * len(xs) - (len(xs) % 2))
                if on:
                    want = ref.process(xs, params)
                else:              # apagado: el buffer queda igual
                    want = xs
                    ref.reset()
                self.assertEqual(y0, want, f"muestra {k0 - n + b}")
                self.assertEqual(y1, want if on else [0.0] * len(xs))
        return {k: hits[mod.sym[k]] for k in ("ST_SAT", "COL_SAT", "W0LOOK",
                                              "SMP_FAST", "BP_IT")}

    def test_sequence(self):
        """Bloques de distinto largo (1, impares) y perillas que cambian:
        Tone y Volume en el acto, Fuzz rearma las tablas; fuzz fuerte con
        la etapa 1 saturada, Q3 saturado y el lazo del emisor por tabla."""
        h = self._plan([(ARM + 60, (128, 200, 255), 0.5, 330.0, True, 16),
                        (90, (10, 255, 100), 1.0, 196.0, True, 7),
                        (40, (250, 255, 30), 0.9, 330.0, True, 1),
                        (60, (250, 255, 30), 0.01, 1000.0, True, 32)])
        for k in ("ST_SAT", "COL_SAT", "W0LOOK"):
            self.assertGreater(h[k], 0, k)

    def test_fx2(self):
        self._plan([(ARM + 40, (40, 255, 230), 0.7, 196.0, True, 16)],
                   slot=2)

    def test_disabled_leaves_buffer_and_reenable_rearms(self):
        h = self._plan([(ARM + 30, (128, 200, 200), 0.5, 330.0, True, 16),
                        (10, (128, 200, 200), 0.5, 330.0, False, 16),
                        (ARM + 30, (128, 200, 200), 0.5, 330.0, True, 16)])
        self.assertEqual(h["SMP_FAST"], 2 * ARM * t4.BUILD_FAST)


class Cost(unittest.TestCase):
    """Ciclos por muestra estimados (instrucciones más saltos sin (DB)),
    con las tablas armadas y con el rearmado de un cambio de Fuzz."""

    def _cycles(self, params, amp, f0, rebuild=False):
        mod = Module()
        mod.process(note(ARM + 40, amp, f0), params)
        if rebuild:
            params = params[:2] + (params[2] - 1,)
        m = mod.m
        stats = {"jumps": 0}
        step = m.step

        def counted_step(pc):
            j = step(pc)
            stats["jumps"] += bool(j and not j[1])
            return j

        m.step = counted_step
        n = 32
        before = m.steps
        mod.process(note(n, amp, f0, ARM + 40), params)
        return (m.steps - before + JUMP_CYCLES * stats["jumps"]) / n

    def test_cycles(self):
        quiet = self._cycles((128, 200, 128), 0.0, 330.0)
        loud = self._cycles((128, 255, 255), 1.0, 196.0, rebuild=True)
        print(f"\nTone Bender 4x: {quiet:.0f} ciclos por muestra en reposo, "
              f"{loud:.0f} con fuzz fuerte y rearmado (estimados)")
        self.assertLessEqual(loud, CYCLES_MAX)


if __name__ == "__main__":
    unittest.main()
