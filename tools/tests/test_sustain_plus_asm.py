"""Tests of the assembled Sustain+ (effects/sustain-plus/) in the simulator:
it follows tools/sustain_plus_model.py (class SustainPlus, the specification),
finds the same notes and stays within the cycles agreed.

Run from the repository root (it needs gcc, for sharc_fast):
  python3 -B -m unittest tools.tests.test_sustain_plus_asm -v
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sharc_asm as asm  # noqa: E402
import sharc_fast as fast  # noqa: E402
import sharc_sim as sim  # noqa: E402
import sustain_plus_model as sm  # noqa: E402

FOLDER = os.path.join(os.path.dirname(__file__), "..", "..", "effects",
                      "sustain-plus")
SOURCE = os.path.join(FOLDER, "sustain_plus_fx1.asm")
DATA = os.path.join(FOLDER, "sustain_plus_data.inc")
BUF, PARAMS, FLAG = 0xD0000, 0xD1000, 0xD2000
MAX_CYCLES = 1000               # per sample, in the worst block
_PROG = []


def program():
    if not _PROG:
        with open(SOURCE, encoding="utf-8") as f:
            _PROG.append(asm.assemble(f.read(), SOURCE))
    return _PROG[0]


class Module:
    """The module in a simulator, called like the pedal does."""

    def __init__(self, params=sm.DEFAULTS, machine=fast.Machine):
        self.prog = program()
        self.m = machine(self.prog)
        self.set(params)
        self.m.call(self.prog.symbols["INIT"], r4=PARAMS)

    def set(self, params):
        for i, p in enumerate(params):
            self.m.write(PARAMS + i, p)

    def number(self, name, is_float=True):
        v = self.m.read(self.prog.symbols[name.upper()])
        return sim.bits_to_float(v) if is_float else v

    def pairs(self, xs, params, on=True, words=None):
        m, n = self.m, len(xs)
        m.write_floats(BUF, [v for x in xs for v in (x, 0.0)])
        self.set(params)
        m.write(FLAG, int(on))
        m.call(self.prog.symbols["PROCESS"], r4=BUF, r8=words or 2 * n,
               r12=PARAMS, stack_args=(0, FLAG),
               max_steps=m.steps + 10 ** 7)
        return m.read_floats(BUF, 2 * n)

    def block(self, xs, params):
        """Only the left output, like SustainPlus.block."""
        return self.pairs(xs, params)[::2]


def phrase():
    """A note with a bend, another one stopped with the hand, a chord."""
    return sm.place(3.2, [
        (0.05, sm.note(64, 1.0, bend=lambda t: max(0, min(2, 6 * t - 3)))),
        (1.0, sm.note(50, 1.0, stop=0.7)),
        (2.0, sm.note(45, 1.2, 0.12)), (2.004, sm.note(52, 1.2, 0.12)),
        (2.008, sm.note(57, 1.2, 0.12))])


class SustainPlus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.x = phrase()

    def follow(self, p):
        """Largest difference of output, pitch and level; most cycles."""
        mod, ref = Module(p), sm.SustainPlus()
        worst = pitch = peak = cycles = 0
        for i in range(0, len(self.x) - 63, 64):
            x = self.x[i:i + 64]
            before = mod.m.cycles
            got = mod.block(x, p)
            cycles = max(cycles, (mod.m.cycles - before) / 64)
            want = ref.block(x, p)
            worst = max(worst, max(abs(a - b) for a, b in zip(got, want)))
            peak = max(peak, max(abs(a - b) for a, b in zip(want, x)))
            self.assertEqual(mod.number("s_on", False), ref.on, i / sm.FS)
            if ref.f0:
                pitch = max(pitch, abs(sm.cents(mod.number("s_f0"), ref.f0)))
        self.assertGreaterEqual(
            sum(e[0] == "start" for e in ref.events), 3)
        return worst, peak, pitch, cycles

    def check(self, p):
        worst, peak, pitch, cycles = self.follow(p)
        self.assertGreater(peak, 0.05)
        self.assertLess(pitch, 0.05)
        self.assertLess(worst, 0.01 * peak, (worst, peak))
        self.assertLess(cycles, MAX_CYCLES)

    def test_follows_the_model_in_feedback(self):
        self.check(sm.knobs(mode=0, amount=80, attack=10, harmonic=60))

    def test_follows_the_model_in_sustain(self):
        self.check(sm.knobs(mode=1, amount=100, attack=5, harmonic=10,
                            growl=60, wander=60))

    def test_holds_the_note_for_ever(self):
        self.check(sm.knobs(mode=1, amount=90, release=100, track=0))

    def test_the_data_file_is_current(self):
        with open(DATA, encoding="utf-8") as f:
            self.assertEqual(f.read(), sm.data_text())

    def test_the_fast_simulator_is_exact(self):
        p = sm.knobs(mode=1, amount=100, attack=0)
        a, b = Module(p), Module(p, sim.Machine)
        for i in range(2000, 2000 + 64 * 9, 64):
            self.assertEqual(a.pairs(self.x[i:i + 64], p),
                             b.pairs(self.x[i:i + 64], p))
        self.assertEqual(a.m.steps, b.m.steps)

    def test_both_outputs_and_off(self):
        p = sm.knobs(mode=1, amount=100, attack=0)
        mod = Module(p)
        for i in range(0, 64 * 60, 64):
            out = mod.pairs(self.x[i:i + 64], p)
        self.assertEqual(out[::2], out[1::2])
        out = mod.pairs(self.x[:64], p, on=False)
        self.assertEqual(out, [w for v in self.x[:64] for w in (
            sim.bits_to_float(sim.float_to_bits(v)), 0.0)])
        out = mod.pairs([0.0] * 64, p)      # on again: at rest
        self.assertEqual(max(map(abs, out)), 0.0)

    def test_a_broken_sample_does_not_stay(self):
        """Infinite or not a number, from another effect: silence in that
        block, a finite output after it, and the notes come back."""
        p = sm.knobs(mode=1, amount=100, attack=0)
        for bad in (math.inf, -math.inf, math.nan):
            mod, ref = Module(p), sm.SustainPlus()
            for i in range(0, 64 * 500, 64):
                x = self.x[i:i + 64]
                if i == 64 * 200:
                    x = x[:9] + [bad] + x[10:]
                    self.assertEqual(mod.block(x, p), [0.0] * 64)
                    self.assertEqual(ref.block(x, p), [0.0] * 64)
                    continue
                got, want = mod.block(x, p), ref.block(x, p)
                self.assertLess(max(abs(a - b) for a, b in zip(got, want)),
                                0.01)
            self.assertEqual(mod.number("s_on", False), 1)

    def test_the_tail_ends_in_silence(self):
        """After a note, with nothing at the input: exact zeros soon."""
        for mode in (0, 1):
            p = sm.knobs(mode=mode, amount=100, attack=0, release=20)
            mod = Module(p)
            for i in range(0, 64 * 500, 64):
                mod.block(self.x[i:i + 64], p)
            for _ in range(2 * 689):            # 2 s
                out = mod.block([0.0] * 64, p)
            self.assertEqual(set(out), {0.0})

    def test_the_effect_is_never_too_loud(self):
        x = [math.tanh(25 * v) * 3 for v in self.x]
        p = sm.knobs(mode=0, amount=100, attack=0, growl=100)
        mod, most = Module(p), 0
        for i in range(0, len(x) - 63, 64):
            out = mod.block(x[i:i + 64], p)
            most = max(most, max(abs(a - b) for a, b in zip(
                out, x[i:i + 64])))
        self.assertLess(most, 2.0)

    def test_any_block_length(self):
        mod, p = Module(), sm.DEFAULTS
        for n in (1, 3, 7, 32, 64, 65, 200):
            out = mod.pairs(self.x[3000:3000 + n], p)
            self.assertTrue(all(math.isfinite(v) for v in out))
            self.assertEqual(out[::2], out[1::2])
        out = mod.pairs([0.1] * 5, p, words=7)      # ceil(7/2) pairs
        self.assertEqual(out[9], 0.0)


if __name__ == "__main__":
    unittest.main()
