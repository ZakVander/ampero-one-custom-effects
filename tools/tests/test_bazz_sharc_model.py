"""Pruebas del modelo de tiempo real del Bazz Fuss (bazz_sharc_model):
filtros de media banda, tabla, perillas (M7), robustez (M8), error contra
la referencia float64 (M9) y arranque (M11). M10 (aliasing) necesita numpy:
tools/bazz_rt_study.py m10.

Ejecutar desde la raíz del repo:
  python3 -B -m unittest discover -s tools/tests -v
"""

import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import bazz_fuss_model as bm  # noqa: E402
import bazz_sharc_model as sm  # noqa: E402
import sharc_halfband as hb  # noqa: E402

FS = sm.FS
TABLE = sm.Table()
R1_100K, T_STEP_100K = sm.R1_OPTIONS[1]
TABLE_100K = sm.Table(circuit=bm.Circuit(r1=R1_100K), t_step=T_STEP_100K)
Q2N3904 = bm.load_device(bm.device_params_path("2N3904"))


def _sine(freq, amp, n):
    return [amp * math.sin(2 * math.pi * freq * k / FS) for k in range(n)]


def _pluck(freq, n, peak, seed=1):
    rng = random.Random(seed)
    p = round(FS / freq)
    buf = [rng.uniform(-1, 1) for _ in range(p)]
    out = []
    for i in range(n):
        v = buf[i % p]
        out.append(v)
        buf[i % p] = 0.996 * 0.5 * (v + buf[(i + 1) % p])
    top = max(abs(v) for v in out)
    return [v * peak / top for v in out]


class TestHalfband(unittest.TestCase):

    def test_stages_reject_images(self):
        """Cada etapa: ≥ 80 dB desde (fs de entrada − 20 kHz) y ondulación
        < 0.01 dB hasta 20 kHz."""
        for k, taps in enumerate(sm.STAGES):
            fin = FS * 2 ** k
            rate, stop = 2 * fin, fin - 20000.0
            worst = max(hb.response_db(taps, stop + i * (rate / 2 - stop)
                                       / 100, rate) for i in range(101))
            ripple = max(abs(hb.response_db(taps, 200.0 * i, rate))
                         for i in range(101))
            self.assertLess(worst, -80.0, f"etapa {k}")
            self.assertLess(ripple, 0.01, f"etapa {k}")

    def test_cascade_is_transparent(self):
        c = hb.Cascade(sm.STAGES)
        y = [c.down(c.up(v)) for v in _sine(1000, 1.0, 900)]
        self.assertAlmostEqual(max(y[450:]), 1.0, delta=1e-3)


class TestTable(unittest.TestCase):

    def test_size(self):
        """Las filas de los dos lados entran en la zona de datos de la
        casilla (16 KB) con el resto del módulo."""
        words = 2 * (TABLE.ncell + 1) * sm.ROW_WORDS
        self.assertLessEqual(words * 4, 11 * 1024)

    def test_cells(self):
        """El reposo (d = 0) es el borde de la celda 0 de ambos lados, la
        celda junto al reposo mide BIAS/(celdas por octava) y |d| = D_MAX cae en la celda de
        relleno."""
        self.assertEqual(TABLE.cell(0.0), (1, 0, 0.0))
        self.assertEqual(TABLE.cell(-1e-9)[:2], (-1, 0))
        side, k, x = TABLE.cell(sm.BIAS / 2 ** (24 - sm.CELL_SHIFT))
        self.assertEqual((k, x), (0, 0.5))
        self.assertEqual(TABLE.cell(-50.0)[1:], (TABLE.ncell, 0.0))

    def test_rest_point(self):
        """En el reposo de la tabla p y q son prácticamente cero."""
        fx = sm.SharcBazz(TABLE)
        p, q = TABLE.lookup(fx.cd, 1.0)
        self.assertLess(abs(p), 1e-9)
        self.assertLess(abs(q), 1e-6)


class TestRealtime(unittest.TestCase):

    def test_gain_table(self):
        """M7: perilla de ganancia 0 -> A = 0.05, 255 -> A = 5."""
        g = sm.gain_table()
        self.assertEqual(len(g), 256)
        self.assertAlmostEqual(g[0], bm.GAIN_MIN * bm.VOLTS_PER_UNIT, places=9)
        self.assertAlmostEqual(g[255], bm.GAIN_MAX * bm.VOLTS_PER_UNIT, places=6)

    def test_volume_zero_is_silence(self):
        """M7."""
        y = sm.SharcBazz(TABLE).process(_sine(1000, 0.8, 300), (200, 0))
        self.assertTrue(all(v == 0.0 for v in y))

    def test_start_is_silent(self):
        """M11: un cuarto de segundo de silencio queda bajo −80 dB."""
        y = sm.SharcBazz(TABLE).process([0.0] * (FS // 4), (128, 255))
        self.assertLess(max(abs(v) for v in y), 1e-4)

    def test_full_scale_is_finite(self):
        """M8: escala completa con la ganancia al máximo."""
        x = [1.0 if (k // 40) % 2 else -1.0 for k in range(400)]
        y = sm.SharcBazz(TABLE).process(x, (255, 255))
        self.assertTrue(all(math.isfinite(v) for v in y))

    def _error(self, x, gain_p, table=TABLE, circuit=None):
        y = sm.SharcBazz(table).process(x, (gain_p, 255))
        r = sm.ReferenceBazz(circuit).process(x, (gain_p, 255))
        return math.sqrt(sum((a - b) ** 2 for a, b in zip(y, r)) /
                         sum(b * b for b in r))

    def test_matches_reference(self):
        """M9: error RMS < 1 % contra float64 con Newton (mismos filtros)."""
        n = int(0.03 * FS)
        for x, p in ((_pluck(329.6, n, 0.8), 0), (_sine(1000, 0.8, n), 128),
                     (_pluck(82.4, n, 0.8), 255)):
            self.assertLess(self._error(x, p), 0.01, f"perilla {p}")

    def test_matches_reference_2n3904(self):
        """M9 con el 2N3904, R1 de 10 kΩ y de 100 kΩ."""
        n = int(0.03 * FS)
        for r1, t_step in sm.R1_OPTIONS:
            circuit = bm.Circuit(r1=r1)
            table = sm.Table(circuit=circuit, t_step=t_step, device=Q2N3904)
            for x, p in ((_pluck(329.6, n, 0.8), 0),
                         (_sine(1000, 0.8, n), 128),
                         (_pluck(82.4, n, 0.8), 255)):
                y = sm.SharcBazz(table).process(x, (p, 255))
                r = sm.ReferenceBazz(circuit, Q2N3904).process(x, (p, 255))
                err = math.sqrt(sum((a - b) ** 2 for a, b in zip(y, r)) /
                                sum(b * b for b in r))
                self.assertLess(err, 0.01, f"R1 {r1} perilla {p}")

    def test_matches_reference_r1_100k(self):
        """M9 con R1 = 100 kΩ (su tabla y su T_STEP)."""
        n = int(0.03 * FS)
        circuit = bm.Circuit(r1=R1_100K)
        for x, p in ((_pluck(329.6, n, 0.8), 0), (_sine(1000, 0.8, n), 128),
                     (_pluck(82.4, n, 0.8), 255)):
            self.assertLess(self._error(x, p, TABLE_100K, circuit), 0.01,
                            f"perilla {p}")


class TestSwitches(unittest.TestCase):

    def test_rows_come_from_nodes(self):
        """Las filas son las cúbicas de los nodos guardados (lo que calcula
        el DSP) y el relleno es constante."""
        for side in (1, -1):
            self.assertEqual(TABLE.sides[side], sm.expand_rows(
                TABLE.recs[side]))
            last = TABLE.sides[side][-1]
            self.assertTrue(all(c3 == 0.0 and c2 == 0.0 and c1 == 0.0
                                for c3, c2, c1, _ in last))

    def test_position(self):
        """Interruptores: encendidos con cualquier valor distinto de 0."""
        self.assertEqual([sm.position((0, 0, p, 0)) for p in (0, 1, 127,
                                                             255)],
                         [0, 1, 1, 1])
        self.assertEqual(sm.position((0, 0, 0, 200)), 2)
        self.assertEqual(sm.position((0, 0)), 0)

    def test_switch_mutes_then_runs_the_new_circuit(self):
        """Al cambiar de posición: silencio mientras se calculan las filas
        (ROWS_PER_PAIR por par) y luego el circuito nuevo desde el
        reposo."""
        fx = sm.SharcBazz(tables=[TABLE, TABLE_100K] * 2)
        fresh = sm.SharcBazz(tables=[TABLE_100K] * 4)
        x = _sine(330, 0.5, 40)
        fx.process(x, (200, 255, 0))
        blocks = -(-2 * fx.nrows // (sm.ROWS_PER_PAIR * len(x)))
        for _ in range(blocks):
            self.assertEqual(fx.process(x, (200, 255, 255)), [0.0] * 40)
        self.assertEqual(fx.process(x, (200, 255, 255)),
                         fresh.process(x, (200, 255)))


if __name__ == "__main__":
    unittest.main()
