"""Pruebas del modelo de referencia del wave shaper (wave_shaper_model).
No necesitan el firmware.

Ejecutar desde la raíz del repo:
  python3 -B -m unittest discover -s tools/tests -v
"""

import math
import os
import random
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import gate_model as gm  # noqa: E402
import wave_shaper_model as ws  # noqa: E402


def _exact_coefficients(taps):
    """Coeficientes exactos del polinomio de grado 4 por los 5 puntos
    (lo que da polyfit de Octave con 5 puntos), por Lagrange en
    fracciones."""
    xs = [Fraction(x) for x in ws.TAP_POINTS]
    coeffs = [Fraction(0)] * 5
    for i, (xi, ti) in enumerate(zip(xs, taps)):
        basis, denom = [Fraction(1)], Fraction(1)
        for j, xj in enumerate(xs):
            if j != i:
                basis = [a - xj * b for a, b in
                         zip([Fraction(0)] + basis, basis + [Fraction(0)])]
                denom *= xi - xj
        for k in range(5):
            coeffs[k] += Fraction(ti) * basis[k] / denom
    return coeffs                      # c0 ... c4


def _poly(c, x):
    return sum(ck * x ** k for k, ck in enumerate(c))


class Controls(unittest.TestCase):
    def test_device_values_match_the_arm(self):
        # Emulación de FUN_000201ec (conversión 0-100 -> 0-255 del ARM).
        for pct, dev in ((0, 0), (1, 2), (25, 63), (50, 127), (75, 191),
                         (99, 252), (100, 255)):
            self.assertEqual(ws.to_device(pct), dev)

    def test_taps_at_quarter_positions_are_exact(self):
        self.assertEqual([ws.tap(ws.to_device(p))
                          for p in (0, 25, 50, 75, 100)],
                         [-1.0, -0.5, 0.0, 0.5, 1.0])

    def test_taps_monotonic_and_in_range(self):
        taps = [ws.tap(v) for v in range(256)]
        self.assertEqual(taps, sorted(taps))
        self.assertEqual((taps[0], taps[-1]), (-1.0, 1.0))
        # Fuera de v = 0, el paso es 1/128.
        self.assertEqual(taps[1], -126 / 128)

    def test_gain_range(self):
        self.assertEqual(ws.gain(0), 1.0)
        self.assertAlmostEqual(ws.gain(255), 5.0, places=6)
        self.assertAlmostEqual(ws.gain(127), 1 + 4 * 127 / 255, places=6)
        g = [ws.gain(v) for v in range(256)]
        self.assertEqual(g, sorted(g))


class OutputGain(unittest.TestCase):
    def test_compensation(self):
        t = ws.comp_table()
        self.assertEqual(len(t), 256)
        self.assertEqual(t[0], 1.0)
        self.assertAlmostEqual(t[255], 1 / math.sqrt(5), places=7)
        for v in range(256):
            self.assertAlmostEqual(t[v] * t[v] * ws.gain(v), 1.0, places=6)

    def test_table_file_is_up_to_date(self):
        path = os.path.join(os.path.dirname(__file__), "..", "..",
                            "effects", "wave-shaper", "comp_table.inc")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), ws.table_source())


class Polynomial(unittest.TestCase):
    def test_identity_is_exact(self):
        taps = [ws.tap(ws.to_device(p)) for p in ws.DEFAULTS[:5]]
        self.assertEqual(ws.coefficients(taps), (0.0, 1.0, 0.0, 0.0, 0.0))
        for u in (-1.0, gm.f32(-0.3), 0.0, gm.f32(0.123), 1.0):
            self.assertEqual(ws.shape(u, ws.coefficients(taps)), u)

    def test_coefficients_match_exact_fit(self):
        rnd = random.Random(1)
        cases = [[-0.2, -0.8, -0.9, 0.7, 0.3]]      # wave_shaper.m
        cases += [[ws.tap(rnd.randrange(256)) for _ in range(5)]
                  for _ in range(200)]
        for taps in cases:
            taps = [gm.f32(t) for t in taps]
            exact = _exact_coefficients(taps)
            got = ws.coefficients(taps)
            for c, e in zip(got, exact):
                self.assertAlmostEqual(c, float(e), delta=4e-6, msg=taps)

    def test_passes_through_the_five_points(self):
        rnd = random.Random(2)
        for _ in range(100):
            taps = [ws.tap(rnd.randrange(256)) for _ in range(5)]
            c = ws.coefficients(taps)
            for x, t in zip(ws.TAP_POINTS, taps):
                self.assertAlmostEqual(_poly(c, x), t, delta=1e-5)

    def test_clipping(self):
        # Todos los taps en 1: p(u) = 1 dentro de [-1, 1]; con u = 2 el
        # polinomio sale de rango y se recorta.
        c = ws.coefficients([1.0, -1.0, 1.0, -1.0, 1.0])
        self.assertEqual(ws.shape(2.0, c), 1.0)
        self.assertEqual(ws.shape(-2.0, c), 1.0)
        c = ws.coefficients([-1.0, 1.0, -1.0, 1.0, -1.0])
        self.assertEqual(ws.shape(2.0, c), -1.0)
        for u in (-5.0, -1.0, 0.0, 0.7, 5.0):
            self.assertLessEqual(abs(ws.shape(u, c)), 1.0)


class Processing(unittest.TestCase):
    def _sine(self, n, amp=0.5, f=440.0):
        return [gm.f32(amp * math.sin(2 * math.pi * f * k / gm.SAMPLE_RATE))
                for k in range(n)]

    def test_disabled_leaves_buffer(self):
        buf = [v for x in self._sine(32) for v in (x, -x)]
        params = [ws.to_device(p) for p in ws.DEFAULTS]
        self.assertEqual(ws.WaveShaper().process(buf, params, False), buf)

    def test_default_is_close_to_identity(self):
        # Con los valores por defecto solo actúan el Pre-LP a 20 kHz y el
        # HPF de DC: un seno de 440 Hz pasa casi igual.
        x = self._sine(4000)
        params = [ws.to_device(p) for p in ws.DEFAULTS]
        y = ws.WaveShaper().process([v for s in x for v in (s, s)],
                                    params, True)[::2]
        err = max(abs(a - b) for a, b in zip(x[2000:], y[2000:]))
        self.assertLess(err, 0.02)

    def test_dc_offset_is_removed(self):
        # Tap 0 en 0.5 y el resto en 0.5: p(u) = 0.5 constante; el HPF de
        # DC lo lleva a 0.
        params = [191] * 5 + [0, 255]
        y = ws.WaveShaper().process([0.0] * 2 * 44100, params, True)
        self.assertEqual(y[0], 0.5)
        self.assertLess(abs(y[-1]), 1e-3)

    def test_output_stays_in_range(self):
        rnd = random.Random(3)
        x = self._sine(2000, amp=1.0)
        for _ in range(5):
            params = [rnd.randrange(256) for _ in range(7)]
            y = ws.WaveShaper().process([v for s in x for v in (s, s)],
                                        params, True)
            # Recorte a ±1 antes del HPF de DC: el HPF puede sumar como
            # mucho el doble.
            self.assertLessEqual(max(abs(v) for v in y), 2.0)


if __name__ == "__main__":
    unittest.main()
