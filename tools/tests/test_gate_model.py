"""Pruebas del modelo de referencia del gate asimétrico (gate_model) y de
la tabla de coeficientes del Pre-Lowpass. No necesitan el firmware.

Ejecutar desde la raíz del repo:
  python3 -B -m unittest discover -s tools/tests -v
"""

import cmath
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import gate_model as gm  # noqa: E402
import sharc_asm as asm  # noqa: E402

FS = gm.SAMPLE_RATE
LP_OPEN = gm.PARAM_MAX   # Pre-Lowpass al máximo (20 kHz)


def _sine(freq, n, amp=0.5):
    return [gm.f32(amp * math.sin(2 * math.pi * freq * k / FS))
            for k in range(n)]


def _pairs(x0, x1=None):
    """Buffer en pares (x0, x1); por defecto x1 es basura distinta de x0."""
    x1 = x1 if x1 is not None else [9.0] * len(x0)
    return [v for pair in zip(x0, x1) for v in pair]


def _params(gain=0, tone=0, volume=LP_OPEN, fat=0, air=0):
    return [gain, tone, volume, fat, air]


def _response(c, freq):
    """|H(e^jw)| del biquad con los coeficientes c."""
    b0, b1, b2, a1, a2 = c
    z = cmath.exp(-1j * 2 * math.pi * freq / FS)
    return abs((b0 + b1 * z + b2 * z * z) / (1 + a1 * z + a2 * z * z))


def _peak(x):
    return max(abs(v) for v in x)


class Controls(unittest.TestCase):
    def test_threshold_is_cubic(self):
        self.assertEqual(gm.threshold(0), 0.0)
        self.assertEqual(gm.threshold(255), 1.0)
        self.assertAlmostEqual(gm.threshold(128), (128 / 255) ** 3,
                               places=6)
        ths = [gm.threshold(v) for v in range(256)]
        self.assertEqual(ths, sorted(ths))

    def test_cutoff_range(self):
        self.assertAlmostEqual(gm.cutoff(0), 1000.0)
        self.assertAlmostEqual(gm.cutoff(255), 20000.0)

    def test_dc_coefficient(self):
        self.assertAlmostEqual(gm.DC_R, 0.998575, places=6)
        self.assertEqual(gm.DC_R, gm.f32(gm.DC_R))


class CoeffTable(unittest.TestCase):
    table = gm.coeff_table()

    def test_size_and_float32(self):
        self.assertEqual(len(self.table), 256)
        for row in self.table:
            self.assertEqual(len(row), 5)
            for c in row:
                self.assertEqual(c, gm.f32(c))

    def test_unit_dc_gain(self):
        for row in self.table:
            self.assertAlmostEqual(_response(row, 0.0), 1.0, places=5)

    def test_minus_3db_at_cutoff(self):
        for v in (0, 64, 128, 192, 255):
            got = _response(self.table[v], gm.cutoff(v))
            self.assertAlmostEqual(got, 1 / math.sqrt(2), places=3, msg=v)

    def test_stable(self):
        for v, (_, _, _, a1, a2) in enumerate(self.table):
            self.assertLess(abs(a2), 1.0, v)
            self.assertLess(abs(a1), 1.0 + a2, v)

    def test_cutoff_grows_with_knob(self):
        gains = [_response(row, 5000.0) for row in self.table]
        self.assertEqual(gains, sorted(gains))

    def test_source_assembles_to_the_same_bits(self):
        prog = asm.assemble("        .data 0xC0000\n" + gm.table_source(),
                            "tabla")
        words = prog.blocks[0].words
        self.assertEqual(len(words), 256 * 5)
        bits = [gm.f32_bits(c) for row in self.table for c in row]
        self.assertEqual(words, bits)


    def test_committed_table_is_up_to_date(self):
        path = os.path.join(os.path.dirname(__file__), "..", "..", "effects",
                            "gate-asimetrico", "lp_table.inc")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), gm.table_source(),
                             "regenerar con gate_model.py --table")


class SplitCombine(unittest.TestCase):
    VALUES = [gm.f32(v) for v in (-0.9, -0.3, -1e-3, 0.0, 1e-3, 0.3, 0.9)]

    def test_zero_thresholds(self):
        for aggressive in (False, True):
            for x in self.VALUES:
                self.assertEqual(gm.split_combine(x, 0, 0, False,
                                                  aggressive), x)
                self.assertEqual(gm.split_combine(x, 0, 0, True,
                                                  aggressive), abs(x))

    def test_inside_band_is_dropped(self):
        # Los bordes solo se distinguen con Aggressive en On (en Off,
        # x − th da 0 igual).
        th1, th2 = gm.f32(0.5), gm.f32(0.2)
        for octave in (False, True):
            for aggressive in (False, True):
                for x in (0.25, -0.1, 0.0, th1, -th2):
                    self.assertEqual(gm.split_combine(
                        x, th1, th2, octave, aggressive), 0.0)

    def test_aggressive_off_subtracts(self):
        self.assertAlmostEqual(gm.split_combine(0.75, 0.5, 0.2, False,
                                                False), 0.25, places=6)
        self.assertAlmostEqual(gm.split_combine(-0.5, 0.5, 0.2, False,
                                                False), -0.3, places=6)
        self.assertAlmostEqual(gm.split_combine(-0.5, 0.5, 0.2, True,
                                                False), 0.3, places=6)

    def test_aggressive_on_passes(self):
        self.assertEqual(gm.split_combine(0.75, 0.5, 0.2, False, True), 0.75)
        self.assertEqual(gm.split_combine(-0.5, 0.5, 0.2, False, True), -0.5)
        self.assertEqual(gm.split_combine(-0.5, 0.5, 0.2, True, True), 0.5)


class Process(unittest.TestCase):
    def test_disabled_is_passthrough(self):
        buf = _pairs(_sine(440, 64))
        self.assertEqual(gm.Gate().process(buf, _params(), False), buf)

    def test_writes_both_positions_and_reads_x0(self):
        out = gm.Gate().process(_pairs(_sine(440, 64)), _params(), True)
        self.assertEqual(out[0::2], out[1::2])
        other = gm.Gate().process(_pairs(_sine(440, 64), [0.0] * 64),
                                  _params(), True)
        self.assertEqual(out, other)

    def test_identity_like_with_zero_thresholds(self):
        # Gate, umbrales en 0, Pre-Lowpass a 20 kHz: una nota de 440 Hz
        # sale casi igual (solo el filtro y el HPF de DC la tocan).
        x = _sine(440, 4410)
        y = gm.Gate().process(_pairs(x), _params(), True)[0::2]
        tail = slice(2205, None)
        err = max(abs(a - b) for a, b in zip(x[tail], y[tail]))
        self.assertLess(err, 0.03)

    def test_octave_has_no_dc_after_settling(self):
        y = gm.Gate().process(_pairs(_sine(110, 44100)),
                              _params(fat=1), True)[0::2]
        tail = y[-4410:]
        self.assertLess(abs(sum(tail) / len(tail)), 1e-3)
        self.assertGreater(_peak(tail), 0.1)

    def test_dc_block_removes_step_and_keeps_82hz(self):
        g = gm.Gate()
        y = g.process(_pairs([0.5] * 44100), _params(), True)[0::2]
        self.assertLess(abs(y[-1]), 1e-3)
        # 1.er orden con corte en 10 Hz: |H(82 Hz)| = 82/√(82² + 10²),
        # −0.06 dB.
        x = _sine(82, 44100)
        y = gm.Gate().process(_pairs(x), _params(), True)[0::2]
        expected = 82 / math.hypot(82, gm.DC_CUTOFF)
        self.assertAlmostEqual(_peak(y[-4410:]) / _peak(x), expected,
                               delta=0.005)

    def test_lowpass_attenuates_highs(self):
        x = _sine(8000, 4410)
        open_ = gm.Gate().process(_pairs(x), _params(), True)[0::2]
        dark = gm.Gate().process(_pairs(x), _params(volume=0), True)[0::2]
        self.assertGreater(_peak(open_[-441:]), 0.4)
        self.assertLess(_peak(dark[-441:]), 0.01)

    def test_thresholds_cut_low_level(self):
        quiet = _sine(440, 4410, amp=0.05)   # por debajo de 0.08
        y = gm.Gate().process(_pairs(quiet), _params(gain=110, tone=110),
                              True)[0::2]
        self.assertEqual(_peak(y), 0.0)

    def test_split_blocks_equal_one_block(self):
        buf, params = _pairs(_sine(330, 300)), _params(gain=60, fat=1)
        whole = gm.Gate().process(buf, params, True)
        g, parts, k = gm.Gate(), [], 0
        for size in (2, 18, 64, 100, 416):
            parts += g.process(buf[k:k + size], params, True)
            k += size
        self.assertEqual(k, len(buf))
        self.assertEqual(parts, whole)

    def test_reenable_clears_state(self):
        a, b, c = (_pairs(_sine(f, 100)) for f in (220, 330, 440))
        g = gm.Gate()
        g.process(a, _params(), True)
        self.assertEqual(g.process(b, _params(), False), b)
        self.assertEqual(g.process(c, _params(), True),
                         gm.Gate().process(c, _params(), True))

    def test_empty_and_odd_blocks(self):
        self.assertEqual(gm.Gate().process([], _params(), True), [])
        with self.assertRaises(ValueError):
            gm.Gate().process([0.1, 0.2, 0.3], _params(), True)


if __name__ == "__main__":
    unittest.main()
