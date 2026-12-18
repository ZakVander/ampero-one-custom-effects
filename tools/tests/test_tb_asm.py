"""Tests of the assembled Tone Bender MK III (effects/tone-bender/) in the
simulator: it matches tb_sharc_model.SharcToneBender (the specification)
bit for bit, covers every pnj branch, and the cost per sample.

Run from the repository root:
  python3 -B -m unittest tools.tests.test_tb_asm -v
"""

import collections
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sharc_asm as asm  # noqa: E402
import sharc_halfband as hb  # noqa: E402
import sharc_sim as sim  # noqa: E402
import tb_sharc_model as sm  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
TB_DIR = os.path.join(ROOT, "effects", "tone-bender")
DATA = os.path.join(TB_DIR, "tb_data.inc")
BUF, PARAMS, FLAG = 0xD0000, 0xD1000, 0xD2000
CYCLES_MAX = 4700              # cycles per sample (estimated)
JUMP_CYCLES = 2                # extra cycles of a jump without (DB)
f32 = sm.f32

_CACHE = {}


def program(slot=1):
    if slot not in _CACHE:
        path = os.path.join(TB_DIR, f"tb_fx{slot}.asm")
        with open(path, encoding="utf-8") as f:
            _CACHE[slot] = asm.assemble(f.read(), path)
    return _CACHE[slot]


class Module:
    """The module in the simulator, with the base program's contract."""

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
    return [f32(amp * math.sin(2 * math.pi * f0 * (k + start) / sm.FS))
            for k in range(n)]


def run_blocks(mod, ref, x, params, block=16):
    """Processes x block by block in the module and in the specification;
    returns the first differing block (or None)."""
    for b in range(0, len(x), block):
        xs = x[b:b + block]
        if mod.process(xs, params)[0] != ref.process(xs, params):
            return b
    return None


class Data(unittest.TestCase):
    def test_data_file_is_current(self):
        with open(DATA, encoding="utf-8") as f:
            self.assertEqual(f.read(), sm.asm_data(),
                             "regenerate with tb_sharc_model.py --data")

    def test_filter_assumptions(self):
        """tb_core.inc assumes 29, 6 and 4 pairs (stages 0 to 2) and center
        delay = pairs − 1 in stages 1 and 2."""
        phases = [hb.halfband_phases(t, 1.0) for t in sm.STAGES]
        self.assertEqual([len(c) for c, _, _ in phases], [29, 6, 4])
        self.assertEqual([lag for _, _, lag in phases[1:]], [5, 3])

    def test_step_assumptions(self):
        """The step does one Q3 iteration (no loop) and the temporaries
        stay within −32..31 of vb0 (DM(x-vb0,I5))."""
        self.assertEqual(sm.Q3_ITERS, 1)
        sym = program().symbols
        names = [k for k in sym if k.startswith(("ST_D", "ST_I", "ST_V",
                                                  "ST_U", "S_", "Q_"))]
        offs = [sym[k] - sym["VB0"] for k in names]
        self.assertTrue(all(-32 <= o <= 31 for o in offs), names)


class ModuleExact(unittest.TestCase):
    """The assembled module gives exactly what SharcToneBender.process gives."""

    def test_sequence(self):
        """Blocks of different lengths (also empty and odd) and knobs that
        change between blocks; both positions of the pair."""
        mod, ref = Module(), sm.SharcToneBender()
        plan = [(9, [255, 255, 255], 0.9), (4, [0, 200, 0], 0.05),
                (1, [77, 255, 128], 0.5), (0, [3, 0, 10], 0.1),
                (7, [254, 128, 200], 1.0), (16, [130, 255, 255], 0.6)]
        start = 0
        for n, params, amp in plan:
            xs = note(n, amp, start=start)
            start += n
            y0, y1 = mod.process(xs, params, words=2 * n - (n % 2))
            want = ref.process(xs, params)
            self.assertEqual(y0, want, f"n={n} {params}")
            self.assertEqual(y1, want)

    def test_fx2(self):
        mod, ref = Module(2), sm.SharcToneBender()
        xs = note(24, 0.7, f0=196.0)
        self.assertEqual(mod.process(xs, [40, 255, 230])[0],
                         ref.process(xs, [40, 255, 230]))

    def test_disabled_leaves_buffer_and_reenable_resets(self):
        mod, ref = Module(), sm.SharcToneBender()
        params = [128, 255, 220]
        xs = note(6, 0.7)
        self.assertEqual(mod.process(xs, params)[0], ref.process(xs, params))
        off = note(3, 0.7, start=6)
        self.assertEqual(mod.process(off, params, on=False)[0], off)
        ref.reset()
        xs = note(6, 0.7, start=9)
        self.assertEqual(mod.process(xs, params)[0], ref.process(xs, params))


class Branches(unittest.TestCase):
    """Every branch of the step: stage 1 saturated and pnj (unlimited,
    with vo > 0 and log2, with arg ≤ 0 and with vo ≤ 0)."""

    def _run(self, x, params):
        mod, ref = Module(), sm.SharcToneBender()
        hits = collections.Counter()
        step = mod.m.step

        def counted(pc):
            hits[pc] += 1
            return step(pc)

        mod.m.step = counted
        self.assertIsNone(run_blocks(mod, ref, x, params))
        sym = mod.sym
        return {k: hits[sym[k]] for k in ("ST_SAT", "PNJ", "PNJ_NEG",
                                          "PNJ_CRIT", "LOG2F")}

    def test_step_input(self):
        """1.0 step with Fuzz at maximum: saturation and pnj with log2."""
        h = self._run([0.0] * 20 + [1.0] * 44, (255, 255, 255))
        for k in ("ST_SAT", "PNJ", "PNJ_NEG", "LOG2F"):
            self.assertGreater(h[k], 0, k)
        self.assertGreater(h["LOG2F"], h["PNJ_NEG"])   # also vo > 0

    def test_arg_limit(self):
        """196 Hz square: pnj with arg ≤ 0 (returns vcrit)."""
        x = [0.3 if (k * 392 // sm.FS) % 2 else -0.3 for k in range(288)]
        self.assertGreater(self._run(x, (255, 255, 255))["PNJ_CRIT"], 0)


class Cost(unittest.TestCase):
    """Estimated cycles per sample (instructions plus jumps without (DB))
    in steady state."""

    def test_cycles(self):
        mod = Module()
        mod.process(note(16, 0.5), [128, 255, 200])
        m = mod.m
        stats = {"jumps": 0}
        step = m.step

        def counted_step(pc):
            j = step(pc)
            stats["jumps"] += bool(j and not j[1])
            return j

        m.step = counted_step
        n = 8
        before = m.steps
        mod.process(note(n, 0.5, start=16), [128, 255, 200])
        cycles = (m.steps - before + JUMP_CYCLES * stats["jumps"]) / n
        print(f"\nTone Bender: {cycles:.0f} cycles per sample (estimated)")
        self.assertLessEqual(cycles, CYCLES_MAX)


if __name__ == "__main__":
    unittest.main()
