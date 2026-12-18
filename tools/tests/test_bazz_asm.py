"""Tests of the assembled Bazz Fuss (effects/bazz-fuss/, phase 4) in the
simulator: it matches bazz_sharc_model.SharcBazz (the specification) bit
for bit, and M12, cycles per sample.

Run from the repository root:
  python3 -B -m unittest tools.tests.test_bazz_asm -v
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import bazz_sharc_model as sm  # noqa: E402
import sharc_asm as asm  # noqa: E402
import sharc_halfband as hb  # noqa: E402
import sharc_sim as sim  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
BZ_DIR = os.path.join(ROOT, "effects", "bazz-fuss")
DATA = os.path.join(BZ_DIR, "bz_data.inc")
BUF, PARAMS, FLAG = 0xD0000, 0xD1000, 0xD2000
CYCLES_MAX = 2000              # M12, cycles per sample (estimated)
JUMP_CYCLES = 2                # extra cycles of a jump without (DB)
f32 = sm.f32

_CACHE = {}


def tables():
    if "tables" not in _CACHE:
        _CACHE["tables"] = sm.variant_tables()
    return _CACHE["tables"]


def program(slot=1):
    if slot not in _CACHE:
        path = os.path.join(BZ_DIR, f"bz_fx{slot}.asm")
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


def warm(slot=1, params=(0, 0)):
    """Module and specification after the first copy (the work area starts
    empty): a block of silence that fills it."""
    mod = Module(slot)
    ref = sm.SharcBazz(tables=tables(), loaded=False)
    pairs = -(-ref.nrows * 2 // sm.ROWS_PER_PAIR)
    zeros = [0.0] * pairs
    assert mod.process(zeros, list(params))[0] == ref.process(zeros, params)
    assert ref.rows_left == 0
    return mod, ref


def note(n, amp, f0=330.0, start=0):
    return [f32(amp * math.sin(2 * math.pi * f0 * (k + start) / sm.FS))
            for k in range(n)]


class Data(unittest.TestCase):
    def test_data_file_is_current(self):
        with open(DATA, encoding="utf-8") as f:
            self.assertEqual(f.read(), sm.asm_data(sm.SharcBazz(
                tables=tables())),
                             "regenerate with bazz_sharc_model.py --data")

    def test_step_assumptions(self):
        """bz_step.inc assumes NT = 2 and 16-word rows (shift of 4); the
        cell shift comes from CELL_SHIFT in bz_data.inc."""
        self.assertEqual((sm.NT, sm.ROW_WORDS), (2, 16))

    def test_filter_assumptions(self):
        """bz_core.inc assumes 29, 6, 4 and 4 pairs (stages 0 to 3) and
        center delay = pairs − 1 in stages 1 to 3."""
        phases = [hb.halfband_phases(t, 1.0) for t in sm.STAGES]
        self.assertEqual([len(c) for c, _, _ in phases], [29, 6, 4, 4])
        self.assertEqual([lag for _, _, lag in phases[1:]], [5, 3, 3])


class ModuleExact(unittest.TestCase):
    """The assembled module gives exactly what SharcBazz.process gives."""

    def test_sequence(self):
        mod, ref = warm()
        plan = [(9, [255, 255], 0.9), (4, [0, 200], 0.05),
                (1, [128, 255], 0.5), (0, [10, 0], 0.1),
                (7, [200, 128], 1.0)]
        start = 0
        for n, params, amp in plan:
            xs = note(n, amp, start=start)
            start += n
            y0, y1 = mod.process(xs, params, words=2 * n - (n % 2))
            want = ref.process(xs, params)
            self.assertEqual(y0, want, f"n={n} {params}")
            self.assertEqual(y1, want)

    def test_long_note(self):
        """More samples than the circular history of stage 0 (58), with
        blocks of different lengths and the gain at maximum."""
        mod, ref = warm()
        start = 0
        for n in (32, 17, 32, 9):
            xs = note(n, 0.8, f0=196.0, start=start)
            start += n
            self.assertEqual(mod.process(xs, [255, 230])[0],
                             ref.process(xs, [255, 230]), f"from {start}")

    def test_disabled_leaves_buffer_and_reenable_resets(self):
        mod, ref = warm(2)
        params = [220, 255]
        xs = note(6, 0.7)
        self.assertEqual(mod.process(xs, params)[0], ref.process(xs, params))
        off = note(3, 0.7, start=6)
        self.assertEqual(mod.process(off, params, on=False)[0], off)
        ref.reset()
        xs = note(6, 0.7, start=9)
        self.assertEqual(mod.process(xs, params)[0], ref.process(xs, params))


class Switches(unittest.TestCase):
    """Switches: silence while the rows of the new position are computed
    from SDRAM and then the new circuit, bit for bit with SharcBazz."""

    def test_first_block_copies(self):
        """The work area starts empty: silence until it is filled."""
        mod = Module()
        ref = sm.SharcBazz(tables=tables(), loaded=False)
        start = 0
        for n in (20, 0, 30, 40):
            xs = note(n, 0.6, start=start)
            start += n
            self.assertEqual(mod.process(xs, [200, 255])[0],
                             ref.process(xs, [200, 255]), f"from {start}")

    def test_switch_sequence(self):
        mod, ref = warm(2)
        plan = [(20, [200, 255, 0, 0]), (20, [200, 255, 255, 0]),
                (9, [200, 255, 255, 0]), (0, [200, 255, 0, 255]),
                (31, [200, 255, 0, 255]), (40, [180, 255, 0, 255]),
                (16, [180, 255, 1, 1]), (60, [180, 255, 1, 1]),
                (30, [180, 255, 1, 1]), (12, [255, 200, 0, 0]),
                (50, [255, 200, 0, 0]), (8, [255, 200, 0, 0])]
        start, muted = 0, 0
        for n, params in plan:
            xs = note(n, 0.6, start=start)
            start += n
            want = ref.process(xs, params)
            muted += n and all(v == 0.0 for v in want)
            self.assertEqual(mod.process(xs, params)[0], want,
                             f"from {start} {params}")
        self.assertGreaterEqual(muted, 4)
        self.assertTrue(any(ref.process(note(8, 0.6), [255, 200, 0, 0])))

    def test_rows_reach_working_area(self):
        """After copying, the work area (kconst and rows) is the one of the
        requested position, in FX1 and FX2."""
        fx = sm.SharcBazz(tables=tables())
        for slot in (1, 2):
            for pos, params in ((3, [0, 255, 1, 1]),
                                (2, [0, 255, 0, 1])):
                mod, _ = warm(slot)
                for _ in range(8):
                    mod.process(note(16, 0.1), params)
                m, sym = mod.m, mod.sym
                self.assertEqual(m.read(sym["COPY_LEFT"]), 0)
                want = [sim.float_to_bits(v) if isinstance(v, float) else
                        v & 0xFFFFFFFF for v in sm.kconst_words(fx, pos)]
                got = [m.read(sym["KCONST"] + k) for k in range(len(want))]
                self.assertEqual(got, want, f"FX{slot} position {pos}")
                t = fx.tables[pos]
                for label, side in (("ROWS_POS", 1), ("ROWS_NEG", -1)):
                    rows = [sim.float_to_bits(c) for row in t.sides[side]
                            for cub in row for c in cub]
                    got = [m.read(sym[label] + k) for k in range(len(rows))]
                    self.assertEqual(got, rows, f"FX{slot} {pos} {label}")


class Cost(unittest.TestCase):
    """M12: estimated cycles per sample (instructions plus jumps without
    (DB)) in steady state."""

    def test_m12(self):
        mod, _ = warm()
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
        mod.process(note(n, 0.5), [200, 255])
        cycles = (m.steps - before + JUMP_CYCLES * stats["jumps"]) / n
        print(f"\nM12: {cycles:.0f} cycles per sample (estimated)")
        self.assertLessEqual(cycles, CYCLES_MAX)


if __name__ == "__main__":
    unittest.main()
