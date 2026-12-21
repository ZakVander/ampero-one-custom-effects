"""Tests of the assembled Leslie (effects/leslie/) in the simulator: it
follows tools/leslie_model.py (class Leslie, the specification) within
float32 rounding, in stereo, through the knobs that move.

Run from the repository root:
  python3 -B -m unittest tools.tests.test_leslie_asm -v
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import leslie_model as lm  # noqa: E402
import sharc_asm as asm  # noqa: E402
import sharc_sim as sim  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
SOURCE = os.path.join(ROOT, "effects", "leslie", "leslie_fx3.asm")
DATA = os.path.join(ROOT, "effects", "leslie", "leslie_data.inc")
BUF, PARAMS, FLAG = 0xD0000, 0xD1000, 0xD2000
_PROG = []


def program():
    if not _PROG:
        with open(SOURCE, encoding="utf-8") as f:
            _PROG.append(asm.assemble(f.read(), SOURCE))
    return _PROG[0]


class Module:
    def __init__(self, params):
        self.prog = program()
        self.m = sim.Machine(self.prog)
        self.set(params)
        self.m.call(self.prog.symbols["INIT"], r4=PARAMS)

    def set(self, params):
        for i, p in enumerate(params):
            self.m.write(PARAMS + i, p)

    def process(self, xs, params, on=True):
        m = self.m
        for i, x in enumerate(xs):
            m.write(BUF + 2 * i, sim.float_to_bits(x))
            m.write(BUF + 2 * i + 1, 0)
        self.set(params)
        m.write(FLAG, 1 if on else 0)
        m.call(self.prog.symbols["PROCESS"], r4=BUF, r8=2 * len(xs),
               r12=PARAMS, stack_args=(0, FLAG), max_steps=m.steps + 10 ** 8)
        return ([sim.bits_to_float(m.read(BUF + 2 * i))
                 for i in range(len(xs))],
                [sim.bits_to_float(m.read(BUF + 2 * i + 1))
                 for i in range(len(xs))])


def signal(n, start=0):
    return [0.3 * math.sin(2 * math.pi * 196.0 * (k + start) / lm.FS) +
            0.2 * math.sin(2 * math.pi * 1318.5 * (k + start) / lm.FS)
            for k in range(n)]


class Leslie(unittest.TestCase):
    def follow(self, plan, block=32):
        """plan: list of (blocks, params). Returns the largest difference
        and the largest output."""
        mod = Module(plan[0][1])
        ref = lm.Leslie(plan[0][1])
        worst = peak = 0.0
        t = 0
        for blocks, p in plan:
            for _ in range(blocks):
                x = signal(block, t)
                t += block
                got = mod.process(x, p)
                want = ref.block(x, p)
                for g, w in zip(got, want):
                    for a, b in zip(g, w):
                        worst = max(worst, abs(a - b))
                        peak = max(peak, abs(b))
        return worst, peak

    def test_the_data_file_is_current(self):
        with open(DATA, encoding="utf-8") as f:
            have = f.read()
        want = lm.data_text().replace("        .data CONST_BASE", "".join(
            f"        .equ M_{n}, {k}\n" for k, n in enumerate(lm.MISC)) +
            "        .data CONST_BASE")
        self.assertEqual(have, want)

    def test_follows_the_model(self):
        """Fast with a drive, then the knobs move (Depth makes the tables
        again, Speed starts the ramps, Balance, Width, Mix, Tone)."""
        fast = (230, 128, 128, 153, 51, 128, 255, 255, 128)
        moved = (40, 200, 60, 90, 180, 200, 100, 160, 30)
        worst, peak = self.follow([(6, fast), (6, moved)])
        self.assertGreater(peak, 0.05)
        self.assertLess(worst, 2e-4 * max(1.0, peak), (worst, peak))

    def test_stopped_it_sounds_like_the_input(self):
        """The model, stopped (Speed 0, no Drive): within 6 dB from 60 Hz to
        8 kHz (b_whirl's cabinet filters went from +6 to -21 dB, "the amp
        inside a box")."""
        p = list(lm.DEFAULTS)
        p[0] = p[4] = 0
        gains = []
        for f in (60, 150, 300, 800, 2000, 4500, 8000):
            les = lm.Leslie(p)
            acc = 0.0
            for b in range(0, 3072, 64):
                x = [0.1 * math.sin(2 * math.pi * f * (b + k) / lm.FS)
                     for k in range(64)]
                left, right = les.block(x, p)
                if b >= 1536:
                    acc += sum(v * v for v in left + right)
            gains.append(10 * math.log10(acc / 1536 / 2 / 0.005))
        self.assertLess(max(gains) - min(gains), 6.0, gains)
        self.assertLess(max(map(abs, gains)), 6.0, gains)

    def test_stereo_differs_and_width_zero_is_mono(self):
        mod = Module(lm.DEFAULTS)
        p = list(lm.DEFAULTS)
        for t in range(8):
            l, r = mod.process(signal(32, 32 * t), p)
        self.assertGreater(max(abs(a - b) for a, b in zip(l, r)), 1e-3)
        p[6] = 0
        l, r = mod.process(signal(32, 256), p)
        self.assertLess(max(abs(a - b) for a, b in zip(l, r)), 1e-6)

    def test_off_leaves_the_buffer_and_on_starts_quiet(self):
        mod = Module(lm.DEFAULTS)
        x = signal(16)
        l, r = mod.process(x, lm.DEFAULTS, on=False)
        self.assertEqual(l, [sim.bits_to_float(sim.float_to_bits(v))
                             for v in x])
        self.assertEqual(r, [0.0] * 16)
        l, r = mod.process([0.0] * 16, lm.DEFAULTS)
        self.assertEqual(max(map(abs, l + r)), 0.0)

    def test_odd_word_counts(self):
        mod = Module(lm.DEFAULTS)
        m = mod.m
        for i in range(8):
            m.write(BUF + i, sim.float_to_bits(0.1))
        mod.set(lm.DEFAULTS)
        m.write(FLAG, 1)
        m.write(BUF + 8, 0x12345678)              # past ceil(7/2) pairs
        m.call(mod.prog.symbols["PROCESS"], r4=BUF, r8=7, r12=PARAMS,
               stack_args=(0, FLAG), max_steps=m.steps + 10 ** 7)
        self.assertEqual(m.read(BUF + 8), 0x12345678)


if __name__ == "__main__":
    unittest.main()
