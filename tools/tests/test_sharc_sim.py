"""Tests of the mini SHARC simulator (sharc_sim). They do not need the
firmware.

Run from the repository root:
  python3 -B -m unittest discover -s tools/tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sharc_asm as asm  # noqa: E402
import sharc_sim as sim  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
GAIN = os.path.join(ROOT, "effects", "gain", "gain.asm")
PAIR_PROBE = os.path.join(ROOT, "effects", "pair-probe", "pair_probe.asm")
BUF, PARAMS, FLAG = 0xD0000, 0xD1000, 0xD2000
f32 = sim.sharc_float


def _run(body, setup=None):
    """Assembles body between 'start' and 'end' and runs it."""
    src = f"        .code 0xAC100\nstart:\n{body}\nend:    NOP\n" \
          "        .data 0xC0000\nmem:    .zero 16\n"
    prog = asm.assemble(src, "test")
    m = sim.Machine(prog)
    if setup:
        setup(m)
    m.run(prog.symbols["START"], prog.symbols["END"], max_steps=10_000)
    return m


def _f(m, n):
    return m._get(f"F{n}")


def _r(m, n):
    return m.reg[f"R{n}"]


def _load_module(path):
    with open(path, encoding="utf-8") as f:
        prog = asm.assemble(f.read(), path)
    return prog, sim.Machine(prog)


def _process(path, x0, x1, params, enabled):
    """Runs the module's process like the base program does."""
    prog, m = _load_module(path)
    buf = [v for pair in zip(x0, x1) for v in pair]
    m.write_floats(BUF, buf)
    for k, p in enumerate(params):
        m.write(PARAMS + k, p)
    m.write(FLAG, int(enabled))
    m.call(prog.symbols["PROCESS"], r4=BUF, r8=len(buf), r12=PARAMS,
           stack_args=[0, FLAG, 0, 0])
    out = m.read_floats(BUF, len(buf))
    return out[0::2], out[1::2]


class FloatArithmetic(unittest.TestCase):
    def test_mul_add_sub_round_to_float32(self):
        m = _run("        R0 = 0.1\n        R1 = 0.2\n"
                 "        F2 = F0 * F1\n        F3 = F0 + F1\n"
                 "        F4 = F0 - F1")
        a, b = f32(0.1), f32(0.2)
        self.assertEqual(_f(m, 2), f32(a * b))
        self.assertEqual(_f(m, 3), f32(a + b))
        self.assertEqual(_f(m, 4), f32(a - b))

    def test_unary_and_minmax(self):
        m = _run("        R0 = -0.75\n        R1 = 0.5\n"
                 "        F2 = ABS F0\n        F3 = -F0\n"
                 "        F4 = PASS F1\n        F5 = MAX(F0, F1)\n"
                 "        F6 = MIN(F0, F1)")
        self.assertEqual([_f(m, k) for k in range(2, 7)],
                         [0.75, 0.75, 0.5, 0.5, -0.75])

    def test_float_and_fix(self):
        m = _run("        R0 = 200\n        F1 = FLOAT R0\n"
                 "        R2 = 2.5\n        R3 = FIX F2\n"
                 "        R4 = -7\n        F5 = FLOAT R4")
        self.assertEqual(_f(m, 1), 200.0)
        self.assertEqual(_r(m, 3), 2)          # to the nearest even
        self.assertEqual(_f(m, 5), -7.0)

    def test_trunc_rounds_toward_zero(self):
        m = _run("        R1 = 2.75\n        R0 = TRUNC F1\n"
                 "        R3 = -2.75\n        R2 = TRUNC F3\n"
                 "        R5 = 2.5\n        R4 = FIX F5")
        self.assertEqual(_r(m, 0), 2)
        self.assertEqual(_r(m, 2), (-2) & sim.MASK)
        self.assertEqual(_r(m, 4), 2)

    def test_subnormals_flush_to_zero(self):
        m = _run("        R0 = 1e-20\n        F1 = F0 * F0")
        self.assertEqual(_f(m, 1), 0.0)
        self.assertEqual(sim.bits_to_float(0x00000001), 0.0)


class FixedArithmetic(unittest.TestCase):
    def test_add_sub_and_or_shift(self):
        m = _run("        R0 = 5\n        R1 = 3\n"
                 "        R2 = R0 + 1\n        R3 = R0 - 1\n"
                 "        R4 = R0 + R1\n        R5 = R0 - R1\n"
                 "        R6 = R0 AND R1\n        R7 = R0 OR R1\n"
                 "        R8 = LSHIFT R0 BY -1\n        R9 = LSHIFT R0 BY 2")
        self.assertEqual([_r(m, k) for k in range(2, 10)],
                         [6, 4, 8, 2, 1, 7, 2, 20])

    def test_wraps_to_32_bits(self):
        m = _run("        R0 = 0\n        R1 = R0 - 1\n        R2 = R1 + 1")
        self.assertEqual(_r(m, 1), 0xFFFFFFFF)
        self.assertEqual(_r(m, 2), 0)


class Flags(unittest.TestCase):
    def _branch(self, setup_code, cond):
        m = _run(f"{setup_code}\n        R9 = 0\n"
                 f"        IF {cond} JUMP taken\n        JUMP end\n"
                 "taken:  R9 = 1")
        return _r(m, 9)

    def test_comp(self):
        cases = {("0.5", "0.25"): {"GT", "GE", "NE"},
                 ("0.25", "0.5"): {"LT", "LE", "NE"},
                 ("0.5", "0.5"): {"EQ", "LE", "GE"}}
        for (a, b), true in cases.items():
            for cond in ("EQ", "NE", "LT", "LE", "GT", "GE"):
                code = f"        R0 = {a}\n        R1 = {b}\n" \
                       "        COMP(F0, F1)"
                self.assertEqual(self._branch(code, cond), cond in true,
                                 (a, b, cond))

    def test_multiplier_keeps_alu_flags(self):
        code = "        R0 = 0.5\n        COMP(F0, F0)\n        F1 = F0 * F0"
        self.assertEqual(self._branch(code, "EQ"), 1)

    def test_fixed_alu_flags(self):
        self.assertEqual(self._branch("        R0 = 1\n        R0 = R0 - 1",
                                      "EQ"), 1)
        self.assertEqual(self._branch("        R0 = 0\n        R0 = R0 - 1",
                                      "LT"), 1)

    def test_conditional_compute(self):
        m = _run("        R0 = 0.5\n        R1 = 0.25\n        R2 = 0\n"
                 "        COMP(F0, F1)\n        IF LT F2 = PASS F0\n"
                 "        IF GT F3 = PASS F0")
        self.assertEqual(_r(m, 2), 0)
        self.assertEqual(_f(m, 3), 0.5)


class Parallel(unittest.TestCase):
    def test_parts_read_old_values(self):
        def setup(m):
            m.write_floats(0xC0000, [3.0])
        m = _run("        I4 = 0xC0000\n        R1 = 2.0\n        R0 = 0.5\n"
                 "        NOP\n"
                 "        F2 = F1 * F0, R1 = DM(I4,M5)", setup)
        self.assertEqual(_f(m, 2), 1.0)     # uses the old F1 (2.0)
        self.assertEqual(_f(m, 1), 3.0)
        m = _run("        R0 = 2.0\n        R4 = 3.0\n        R8 = 10.0\n"
                 "        R12 = 1.0\n"
                 "        F8 = F0 * F4, F12 = F8 + F12")
        self.assertEqual(_f(m, 8), 6.0)
        self.assertEqual(_f(m, 12), 11.0)   # uses the old F8 (10)


    def test_two_writes_to_one_register_is_an_error(self):
        with self.assertRaisesRegex(sim.SimError, "R1"):
            _run("        I4 = 0xC0000\n        NOP\n        NOP\n"
                 "        F1 = F1 * F0, R1 = DM(I4,M5)")


class Memory(unittest.TestCase):
    def test_addressing_modes(self):
        def setup(m):
            for k in range(6):
                m.write(0xC0000 + k, 100 + k)
        m = _run("        I4 = 0xC0000\n        NOP\n        NOP\n"
                 "        R0 = DM(I4,M6)\n"        # post: reads 0, I4 = 1
                 "        R1 = DM(2,I4)\n"         # pre: reads 3, I4 = 1
                 "        R2 = DM(I4,2)\n"         # post: reads 1, I4 = 3
                 "        R3 = DM(0xC0005)\n"
                 "        DM(0xC0006) = R3\n"
                 "        DM(I4,M5) = R0\n", setup)
        self.assertEqual([_r(m, k) for k in range(4)], [100, 103, 101, 105])
        self.assertEqual(m.reg["I4"], 0xC0003)
        self.assertEqual(m.read(0xC0006), 105)
        self.assertEqual(m.read(0xC0003), 100)

    def test_modify(self):
        m = _run("        I4 = 0xC0000\n        MODIFY(I4,2)\n"
                 "        MODIFY(I4,-1)")
        self.assertEqual(m.reg["I4"], 0xC0001)


class ControlFlow(unittest.TestCase):
    def test_delayed_branch_runs_two_slots(self):
        m = _run("        R0 = 0\n        JUMP over (DB)\n"
                 "        R0 = R0 + 1\n        R0 = R0 + 1\n"
                 "        R0 = R0 + 1\nover:   NOP")
        self.assertEqual(_r(m, 0), 2)

    def test_do_loop(self):
        m = _run("        R0 = 0\n        R8 = 5\n"
                 "        LCNTR = R8, DO body UNTIL LCE\n"
                 "        NOP\nbody:   R0 = R0 + 1\n        R1 = R0")
        self.assertEqual(_r(m, 0), 5)
        self.assertEqual(m.loops, [])

    def test_counter_loop_with_jump(self):
        m = _run("        R0 = 0\n        R8 = 4\n"
                 "again:  R0 = R0 + 1\n        R8 = R8 - 1\n"
                 "        IF NE JUMP again")
        self.assertEqual(_r(m, 0), 4)

    def test_call_and_rts(self):
        m = _run("        R0 = 0\n        R1 = 10\n        CALL sub\n"
                 "        R0 = R0 + 1\n        JUMP end\n"
                 "sub:    R0 = R0 + R1\n        RTS")
        self.assertEqual(_r(m, 0), 11)
        self.assertEqual(m.pcstack, [])

    def test_delayed_call_returns_after_slots(self):
        m = _run("        R0 = 0\n        R1 = 10\n        CALL sub (DB)\n"
                 "        R0 = R0 + 1\n        R0 = R0 + 1\n"
                 "        R0 = R0 + R1\n        JUMP end\n"
                 "sub:    RTS (DB)\n        R0 = R0 + R1\n"
                 "        R0 = R0 + R1")
        self.assertEqual(_r(m, 0), 32)

    def test_rts_without_call_is_an_error(self):
        with self.assertRaisesRegex(sim.SimError, "PC stack"):
            _run("        RTS")

    def test_unsupported_instruction_is_an_error(self):
        with self.assertRaisesRegex(sim.SimError, "unsupported"):
            _run("        R2 = R2 * R3 (SSI)")

    def test_infinite_loop_is_caught(self):
        with self.assertRaisesRegex(sim.SimError, "too many steps"):
            _run("again:  JUMP again")


class Call(unittest.TestCase):
    RET = ("        I12 = DM(M7,I6)\n        JUMP (M14,I12) (DB)\n"
           "        I7 = I6\n        I6 = DM(0x0,I6)\n")

    def _call(self, body):
        src = f"        .code 0xAC100\nfunc:\n{body}{self.RET}"
        prog = asm.assemble(src, "func")
        m = sim.Machine(prog)
        m.call(prog.symbols["FUNC"], r4=1, r8=2, r12=3, stack_args=[7, 8])
        return m

    def test_arguments_and_return(self):
        m = self._call("        R0 = DM(1,I6)\n        R1 = DM(2,I6)\n"
                       "        R2 = R4 + R8\n")
        self.assertEqual((_r(m, 0), _r(m, 1), _r(m, 2)), (7, 8, 3))

    def test_clobbering_a_saved_register_is_an_error(self):
        with self.assertRaisesRegex(sim.SimError, "R3"):
            self._call("        R3 = 1\n")
        with self.assertRaisesRegex(sim.SimError, "I0"):
            self._call("        I0 = 1\n")


class KnownModules(unittest.TestCase):
    """Cross-validation with what was already tested on the pedal."""

    X0 = [0.5, -0.25, 0.125, -1.0]
    X1 = [0.1, 0.2, 0.3, 0.4]

    def test_gain_scales_x0_into_both_positions(self):
        for gain in (0, 128, 255):
            g = f32(float(gain) * f32(1 / 255))
            y0, y1 = _process(GAIN, self.X0, self.X1, [gain, 0, 0, 0, 0],
                              True)
            expected = [f32(x * g) for x in self.X0]
            self.assertEqual(y0, expected)
            self.assertEqual(y1, expected)

    def test_gain_disabled_leaves_buffer(self):
        y0, y1 = _process(GAIN, self.X0, self.X1, [0] * 5, False)
        self.assertEqual((y0, y1), (self.X0, [f32(v) for v in self.X1]))

    def test_pair_probe_variants(self):
        g = f32(128.0 * f32(1 / 255))
        sx0 = [f32(x * g) for x in self.X0]
        sx1 = [f32(f32(x) * g) for x in self.X1]
        x1 = [f32(v) for v in self.X1]
        cases = {(0, 0): (sx0, sx0), (1, 0): (sx1, sx1),
                 (0, 1): (sx0, x1), (1, 1): (self.X0, sx1)}
        for (fat, air), expected in cases.items():
            got = _process(PAIR_PROBE, self.X0, self.X1,
                           [128, 0, 0, fat, air], True)
            self.assertEqual(got, expected, (fat, air))


if __name__ == "__main__":
    unittest.main()
