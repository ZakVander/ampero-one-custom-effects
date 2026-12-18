"""Tests of the pedal filter model (pedal_lpf_model): low-pass (cascaded
poles) and dead zone. They do not need the firmware.

Run from the repository root:
  python3 -B -m unittest discover -s tools/tests -v
"""

import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pedal_lpf_model as m  # noqa: E402

INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1
ALL = list(m.FILTERS.values())


def lp_at(x, ks=m.STAGES):
    """Low-pass accumulators settled at x."""
    return m.run_lowpass([x] * 2 * m.FS_HZ, None, ks)[0]


def at_rest(x, d=m.DEADBAND, ks=m.STAGES):
    """Full state settled at x."""
    return m.run([x] * 2 * m.FS_HZ, None, d, ks)[0]


class Filters(unittest.TestCase):
    def test_por_defecto_cuarto_orden_3_5hz(self):
        self.assertEqual(m.STAGES, (7, 7, 8, 8))
        self.assertAlmostEqual(m.cutoff(), 3.5, delta=0.05)
        self.assertEqual(m.DEADBAND, 3)

    def test_cutoffs(self):
        want = {"2nd-8hz": 8.0, "2nd-4hz": 4.0, "2nd-2hz": 2.0,
                "4th-3.5hz": 3.5, "4th-3hz": 3.0}
        for name, hz in want.items():
            self.assertAlmostEqual(m.cutoff(m.FILTERS[name]), hz,
                                   delta=0.05 * hz, msg=name)

    def test_attenuation(self):
        self.assertLess(m.response_db(50), -60)
        self.assertLess(m.response_db(60), -66)
        self.assertLess(m.response_db(50, (8, 8)), -36)

    def test_retardo_de_grupo(self):
        self.assertAlmostEqual(m.group_delay_ms(0.01), 76.4, delta=0.5)
        self.assertAlmostEqual(m.group_delay_ms(0.01, (8, 8)), 51.0,
                               delta=0.5)

    def test_sesgo_cubre_el_redondeo(self):
        # The last stage ends at x·2^F + BIAS ± stall(ks).
        for ks in ALL:
            self.assertLessEqual(m.stall(ks), m.BIAS, ks)
            self.assertLess(m.BIAS + m.stall(ks), 1 << m.F, ks)
        self.assertEqual(m.BIAS % 256, 0)          # adds #imm8; lsls #8
        self.assertLessEqual(m.BIAS >> 8, 255)


class Lowpass(unittest.TestCase):
    def test_converge_exacto(self):
        # From several starting points, to any target.
        for ks in ALL:
            starts = [lp_at(v, ks) for v in (0, 2047, m.X_MAX)]
            for x in [0, 1, 2, 3, 100, 2046, 2048, 4093, 4094, m.X_MAX]:
                for s in starts:
                    _, ys = m.run_lowpass([x] * 2 * m.FS_HZ, s, ks)
                    self.assertEqual(ys[-1], x, (ks, x))

    def test_step_monotonic_without_overshoot(self):
        for ks in ALL:
            for a, b in ((0, m.X_MAX), (m.X_MAX, 0), (1000, 1003),
                         (2000, 1997)):
                _, ys = m.run_lowpass([b] * 2 * m.FS_HZ, lp_at(a, ks), ks)
                lo, hi = min(a, b), max(a, b)
                self.assertTrue(all(lo <= y <= hi for y in ys), (ks, a, b))
                pairs = list(zip(ys, ys[1:]))
                if b > a:
                    self.assertTrue(all(p <= q for p, q in pairs))
                else:
                    self.assertTrue(all(p >= q for p, q in pairs))

    def test_latencia(self):
        # 90 % of a step from 0 to 4095.
        for ks, lo, hi in (((7, 7, 8, 8), 0.125, 0.135),
                           ((8, 8), 0.095, 0.105)):
            _, ys = m.run_lowpass([m.X_MAX] * m.FS_HZ, None, ks)
            n90 = next(i for i, y in enumerate(ys) if y >= 0.9 * m.X_MAX)
            self.assertTrue(lo < n90 / m.FS_HZ < hi, (ks, n90))

    def test_sin_desbordamiento(self):
        worst = (m.X_MAX << m.F) + m.BIAS
        self.assertLess(worst, INT32_MAX)
        self.assertGreater(-worst, INT32_MIN)

    def test_coincide_con_enteros_sin_limite(self):
        # With random inputs, wrap32 never changes anything.
        rng = random.Random(1)
        accs = (0,) * 4
        ref = [0] * 4
        for _ in range(20000):
            x = rng.randrange(m.X_MAX + 1)
            accs, y = m.lowpass(accs, x)
            inp = (x << m.F) + m.BIAS
            for i, k in enumerate(m.STAGES):
                if i % 2 == 0:
                    ref[i] += (inp - ref[i]) >> k
                else:
                    ref[i] -= (ref[i] - inp) >> k
                inp = ref[i]
            self.assertEqual(accs, tuple(ref))
            self.assertEqual(y, ref[-1] >> m.F)

    def test_rechazo_de_zumbido(self):
        # Pedal at rest with ±40 counts of 50/60 Hz: the output does not move
        # more than the linear theory plus the quantum.
        for ks in ALL:
            for f in (50, 60):
                xs = [round(2048 + 40 * math.sin(2 * math.pi * f * n
                                                 / m.FS_HZ))
                      for n in range(2 * m.FS_HZ)]
                _, ys = m.run_lowpass(xs, lp_at(2048, ks), ks)
                tail = ys[m.FS_HZ:]
                gain = 10 ** (m.response_db(f, ks) / 20)
                self.assertLessEqual(max(tail) - min(tail),
                                     math.ceil(80 * gain) + 2, (ks, f))


class Deadband(unittest.TestCase):
    def test_definition(self):
        for d in (1, 2, 3, 4, 8, m.DEADBAND_MAX):
            for held in (0, 3, 2048, m.X_MAX):
                for y in range(max(0, held - d - 3),
                               min(m.X_MAX, held + d + 3) + 1):
                    want = held if abs(y - held) < d else y
                    self.assertEqual(m.deadband(y, held, d), want,
                                     (d, held, y))

    def test_d1_es_solo_el_pasa_bajos(self):
        rng = random.Random(3)
        xs = [rng.randrange(m.X_MAX + 1) for _ in range(5000)]
        _, outs = m.run(xs, None, 1)
        _, ys = m.run_lowpass(xs)
        self.assertEqual(outs, [m.firmware_output(y) for y in ys])

    def test_slow_noise_does_not_move_output(self):
        # Pedal at rest and a slow noise the low-pass lets through (1 Hz,
        # 3 s). When it settles, the held value can be up to d-1 counts
        # off, so what matters is the PEAK-TO-PEAK noise: if it is smaller
        # than d, the output changes at most once.
        for d in (2, 3, 4, 8):
            for x0 in (500, 2048, 3500):
                for phase in (0, math.pi):
                    amp = (d - 1) / 2
                    xs = [math.floor(x0 + amp * math.sin(
                              2 * math.pi * n / m.FS_HZ + phase) + 0.5)
                          for n in range(3 * m.FS_HZ)]
                    self.assertLess(max(xs) - min(xs), d)
                    _, outs = m.run(xs, at_rest(x0, d), d)
                    changes = sum(p != q for p, q in zip(outs, outs[1:]))
                    self.assertLessEqual(changes, 1, (d, x0, phase))

    def test_without_dead_zone_it_oscillates(self):
        # Counter-test: the same kind of noise without a dead zone does
        # move the output.
        xs = [round(2048 + 3 * math.sin(2 * math.pi * n / m.FS_HZ))
              for n in range(3 * m.FS_HZ)]
        _, outs = m.run(xs, at_rest(2048, 1), 1)
        self.assertGreater(len(set(outs)), 1)

    def test_barrido_avanza_de_a_d_sin_congelarse(self):
        # Slow sweep (0 to 4095 in 2 s): the output follows the low-pass
        # within d counts and each change is d counts (outside the
        # "< 3 -> 0" clamp).
        for d in (2, 3, 4):
            n = 2 * m.FS_HZ
            xs = [round(m.X_MAX * i / n) for i in range(n)]
            state, accs, prev = m.initial(), (0,) * 4, 0
            for x in xs:
                state, _ = m.step(state, x, d)
                accs, y = m.lowpass(accs, x)
                held = state[-1]
                self.assertLess(abs(y - held), d if held >= 3 else d + 3)
                if held != prev and prev >= 3:
                    self.assertEqual(held - prev, d)
                prev = held

    def test_topes(self):
        # It gets within d counts of the ends.
        d = m.DEADBAND
        state = at_rest(2048)
        state, outs = m.run([m.X_MAX] * 2 * m.FS_HZ, state)
        self.assertGreater(outs[-1], m.X_MAX - d)
        state, outs = m.run([0] * 2 * m.FS_HZ, state)
        self.assertLess(outs[-1], d)

    def test_output_in_range(self):
        rng = random.Random(2)
        _, outs = m.run([rng.choice((0, m.X_MAX)) for _ in range(20000)])
        self.assertTrue(all(0 <= v <= m.X_MAX for v in outs))


class FirmwareOutput(unittest.TestCase):
    def test_low_clamp(self):
        self.assertEqual([m.firmware_output(v) for v in (0, 1, 2, 3, 4)],
                         [0, 0, 0, 3, 4])


if __name__ == "__main__":
    unittest.main()
