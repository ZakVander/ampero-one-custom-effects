"""Tests of the Bazz Fuss reference model (bazz_fuss_model).

Strict: knobs (M7), robustness (M8), calibration (M2), start-up (M11) and
the solver against a linear analysis done another way. The comparison
with ngspice (M1, M3-M6) is informative: tools/bazz_report.py.

Run from the repository root:
  python3 -B -m unittest discover -s tools/tests -v
"""

import cmath
import dataclasses
import json
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import bazz_fuss_model as bm  # noqa: E402

CHAR_PATH = os.path.join(bm.ROOT, "effects", "bazz-fuss", "spice", "ref",
                         "characterization.json")
FS = 44100 * 8


def _sine(freq, amp, n, fs=FS):
    return [amp * math.sin(2 * math.pi * freq * k / fs) for k in range(n)]


class TestKnobs(unittest.TestCase):
    """M7."""

    def test_gain_map(self):
        self.assertAlmostEqual(bm.gain_from_knob(0), 0.05, places=15)
        self.assertAlmostEqual(bm.gain_from_knob(50), 0.5,
                               places=14)
        self.assertAlmostEqual(bm.gain_from_knob(100), 5.0, places=13)

    def test_volume_map(self):
        self.assertEqual(bm.volume_from_knob(0), 0.0)
        self.assertEqual(bm.volume_from_knob(100), 1.0)

    def test_volume_zero_is_silence(self):
        out = bm.BazzFuss(FS).process(_sine(1000, 0.3, 2000), 1.0, 0.0)
        self.assertTrue(all(v == 0.0 for v in out))

    def test_volume_scales_exactly(self):
        x = _sine(1000, 0.3, 2000)
        full = bm.BazzFuss(FS).process(x, 1.0, 1.0)
        half = bm.BazzFuss(FS).process(x, 1.0, 0.5)
        self.assertEqual(half, [0.5 * v for v in full])


class TestRobustness(unittest.TestCase):
    """M8: full scale with A = 10 without failures or absurd values."""

    def _check(self, x):
        m = bm.BazzFuss(FS)
        for v in x:
            va = m.step(10.0 * v)
            self.assertTrue(math.isfinite(va))
            self.assertLess(m.vc, m.ckt.vcc + 0.1)

    def test_sine(self):
        self._check(_sine(1000, bm.VOLTS_PER_UNIT, 4000))

    def test_square(self):
        x = [bm.VOLTS_PER_UNIT * (1 if (k // 400) % 2 else -1)
             for k in range(4000)]
        self._check(x)

    def test_low_frequency_full_scale(self):
        self._check(_sine(40, bm.VOLTS_PER_UNIT, 9000))


class TestCalibration(unittest.TestCase):
    """M2: the equivalent transistor follows the MPSA13 macromodel."""

    @classmethod
    def setUpClass(cls):
        with open(CHAR_PATH) as f:
            cls.dev_ref = json.load(f)["device"]
        cls.dev = bm.load_device()

    def test_forward_vbe_near_operating_point(self):
        """n_f = 2 follows the macromodel near the operating point (at
        µA currents it departs by up to ~90 mV: documented decision)."""
        d, worst = self.dev, 0.0
        for vbe, ic in zip(self.dev_ref["vbe"], self.dev_ref["ic"]):
            if 0.3e-3 < ic < 0.9e-3:
                model = d.n_f * bm.VT * math.log(ic / d.is_f + 1.0)
                worst = max(worst, abs(model - vbe))
        self.assertLess(worst, 0.005)

    def test_operating_point_anchor(self):
        with open(CHAR_PATH) as f:
            op = json.load(f)["op"]
        vb, vc = bm.BazzFuss(FS).operating_point()
        self.assertAlmostEqual(vb, op["vb"], delta=0.001)
        self.assertAlmostEqual(vc, op["vc"], delta=0.005)

    def test_saturation(self):
        d = dataclasses.replace(self.dev, is_d=0.0)
        ref = self.dev_ref
        for ib, vc, vb in zip(ref["sat_ib"], ref["sat_vc"], ref["sat_vb"]):
            if vc < 1.0:
                mvb, mvc, _ = bm.solve(d, ib, 9.0 / 10e3, 0.0, 1.0 / 10e3,
                                       1.0, 0.6)
                self.assertAlmostEqual(mvc, vc, delta=0.01)
                self.assertAlmostEqual(mvb, vb, delta=0.01)


class TestSolver(unittest.TestCase):

    def test_start_is_silent(self):
        """M11: with zero input the output stays at zero from sample 0."""
        m = bm.BazzFuss(FS)
        for _ in range(3000):
            self.assertLess(abs(m.step(0.0)), 1e-9)
            self.assertLessEqual(m.iters, 2)

    def test_residual(self):
        dev = bm.load_device()
        m = bm.BazzFuss(FS)
        for s, t in ((0.0, 9e-4), (2.0, 9e-4), (-3.0, 5e-4), (1.6, 2e-3)):
            vb, vc, _ = bm.solve(dev, s, t, m.g1, m.gc, 1.0, 1.2)
            (ib, ic, i_d), _ = bm.currents(dev, vb, vc)
            self.assertLess(abs(ib - i_d + m.g1 * vb - s), 1e-12)
            self.assertLess(abs(i_d + ic + m.gc * vc - t), 1e-12)

    def test_small_signal_gain(self):
        """Gain at 1 kHz against the linear analysis at the operating
        point (phasors, no discretization)."""
        fs, f = 44100 * 4, 1000.0
        m = bm.BazzFuss(fs)
        expected = abs(bm.small_signal_gain(m, f))
        n_settle, n_meas = int(0.15 * fs), int(0.02 * fs)
        y = [m.step(v) for v in _sine(f, 1e-5, n_settle + n_meas, fs)]
        tail = y[-n_meas:]
        w = [cmath.exp(-2j * math.pi * f * (n_settle + k) / fs)
             for k in range(n_meas)]
        amp = 2 * abs(sum(v * e for v, e in zip(tail, w))) / n_meas
        self.assertAlmostEqual(20 * math.log10(amp / 1e-5),
                               20 * math.log10(expected), delta=0.05)

    def test_oversampling_converges(self):
        """The discretization changes little between 4x and 16x."""
        f, dur = 1000.0, 0.02
        outs = []
        for os_ in (4, 16):
            fs = 44100 * os_
            y = bm.BazzFuss(fs).process(_sine(f, 0.1, int(dur * fs), fs),
                                        1.0, 1.0)
            outs.append(y[::os_ // 4])
        n = min(len(outs[0]), len(outs[1]))
        err = math.sqrt(sum((a - b) ** 2 for a, b in
                            zip(outs[0][:n], outs[1][:n])) / n)
        ref = math.sqrt(sum(b * b for b in outs[1][:n]) / n)
        self.assertLess(err / ref, 0.02)


if __name__ == "__main__":
    unittest.main()
