"""Pruebas del modelo de tiempo real del Tone Bender MK III
(tb_sharc_model): filtros, tablas de las perillas, reformulación en
desviaciones (exacta contra tb_model), arranque, robustez y nivel contra la
referencia float64. El aliasing necesita numpy: tools/tb_rt_study.py
semibanda.

Ejecutar desde la raíz del repo:
  python3 -B -m unittest tools.tests.test_tb_sharc_model -v
"""

import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import bazz_sharc_model as bz  # noqa: E402
import tb_model as tm  # noqa: E402
import tb_sharc_model as sm  # noqa: E402

FS = sm.FS
CONSTS = sm.Consts()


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


def _rms(x):
    return math.sqrt(sum(v * v for v in x) / len(x))


class TestTables(unittest.TestCase):

    def test_stages_are_the_bazz_ones(self):
        """Las tres medias bandas son las primeras del Bazz Fuss (mismo
        código de filtros en el módulo)."""
        self.assertEqual(sm.STAGES, bz.STAGES[:3])

    def test_fuzz(self):
        """Fuzz 0 = 100 kΩ en serie, 255 = 0 Ω (RMIN); rf3 baja de forma
        monótona y gs = 1/rf3."""
        t = CONSTS.tables.fuzz if hasattr(CONSTS, "tables") else \
            sm.Tables(CONSTS).fuzz
        g2 = 1.0 / CONSTS.ref.G2
        self.assertEqual(len(t), 256)
        self.assertAlmostEqual(t[0][0], g2 + tm.POT, delta=1e-6)
        self.assertAlmostEqual(t[255][0], g2 + tm.RMIN, delta=1e-6)
        self.assertTrue(all(a[0] > b[0] for a, b in zip(t, t[1:])))
        self.assertTrue(all(abs(rf * gs - 1.0) < 1e-12 for rf, gs in t))

    def test_volume(self):
        """Volume 0 es silencio exacto, sube de forma monótona y al máximo
        da la ganancia física del divisor (pico de ~1)."""
        v = sm.Tables(CONSTS).volume
        self.assertEqual(v[0], 0.0)
        self.assertTrue(all(a < b for a, b in zip(v, v[1:])))
        self.assertAlmostEqual(v[255], sm.volume_gain(1.0), places=12)

    def test_tone_rows(self):
        """65 filas de 13 palabras; la interpolación por bloque da la fila
        exacta en las posiciones de la tabla."""
        fx = sm.SharcToneBender(exact=True)
        self.assertEqual(len(fx.t_tone), sm.TONE_SEGMENTS + 1)
        self.assertTrue(all(len(r) == sm.TONE_WORDS for r in fx.t_tone))
        fx.set_params((0, 0, 0))
        self.assertEqual(fx.tw, fx.t_tone[0])

    def test_tone_interpolation(self):
        """Interpolar los coeficientes cambia la respuesta de la red de tono
        en menos de 0.01 dB (50 Hz a 12.8 kHz) en posiciones entre filas."""
        def resp(t, f):
            z = complex(math.cos(2 * math.pi * f / sm.FSI),
                        math.sin(2 * math.pi * f / sm.FSI))
            a, b, c, d = z - t[5], -t[6], -t[8], z - t[9]
            det = a * d - b * c
            x0 = (d * t[4] - b * t[7]) / det
            x1 = (-c * t[4] + a * t[7]) / det
            return t[11] * x0 + t[12] * x1 + t[10]
        fx = sm.SharcToneBender(exact=True)
        for p in (3, 70, 131, 202, 254):
            fx.set_params((p, 0, 0))
            exact = CONSTS.tone_words(sm.tone_position(p / sm.PARAM_MAX))
            for f in (50, 200, 800, 3200, 12800):
                err = 20 * math.log10(abs(resp(fx.tw, f)) /
                                      abs(resp(exact, f)))
                self.assertLess(abs(err), 0.01, f"Tone {p}, {f} Hz")

    def test_constants_fit_the_window(self):
        """Las constantes que el módulo lee con DM(K_x,I1) quedan a −32..31
        de kconst + KBIAS (los bloques de pnj se leen por I2)."""
        n = len(sm.KCONST) - 4 * len(sm.PNJ_BLOCKS)
        self.assertLessEqual(n - sm.KBIAS, 32)


class TestReformulation(unittest.TestCase):

    def test_exact_matches_tb_model(self):
        """Con exact=True la reformulación en desviaciones da lo mismo que
        tb_model con las mismas iteraciones (2 en la etapa 1, Q3_ITERS en
        Q3) y la carga fija del Volume sobre el tono. (Con Fuzz al máximo
        y 0.6 a 1 kHz el circuito pasa por un umbral y la diferencia de
        redondeo de float64 crece hasta ~1e-6: ver modelo.md.)"""
        for fuzz, tone, amp, f in ((0.3, 1.0, 0.05, 1000.0),
                                   (1.0, 0.0, 0.6, 196.0),
                                   (0.5, 0.5, 0.3, 330.0)):
            ref = tm.ToneBender(sm.FSI, rf=sm.fuzz_resistance(fuzz) / tm.POT,
                                tn=sm.tone_position(tone), vr=0.5,
                                iters=sm.Q3_ITERS)
            ref.iters1 = 2
            ref.rlw = sm.RLW_TONE
            ref._collector_matrix()
            fx = sm.SharcToneBender(exact=True, fuzz=fuzz, tone=tone)
            x = [amp * math.sin(2 * math.pi * f * k / sm.FSI)
                 for k in range(3000)]
            y = [fx.step(v) for v in x]
            r = [ref.step(sm.VOLTS_PER_UNIT * v) / ref.kout for v in x]
            err = max(abs(a - b) for a, b in zip(y, r)) / max(map(abs, r))
            self.assertLess(err, 1e-8, f"fuzz {fuzz} tone {tone}")


class TestRealtime(unittest.TestCase):

    def test_volume_zero_is_silence(self):
        y = sm.SharcToneBender().process(_sine(1000, 0.8, 100), (128, 0, 200))
        self.assertTrue(all(v == 0.0 for v in y))

    def test_start_is_silent(self):
        """50 ms de silencio con Volume al máximo quedan bajo −80 dB."""
        y = sm.SharcToneBender().process([0.0] * (FS // 20), (255, 255, 255))
        self.assertLess(max(abs(v) for v in y), 1e-4)

    def test_full_scale_is_finite(self):
        """Cuadrada de escala completa con Fuzz y Tone en los extremos."""
        x = [1.0 if (k // 40) % 2 else -1.0 for k in range(400)]
        for params in ((255, 255, 255), (0, 255, 0)):
            y = sm.SharcToneBender().process(x, params)
            self.assertTrue(all(math.isfinite(v) for v in y))
            self.assertLess(max(abs(v) for v in y), 10.0)

    def test_matches_reference(self):
        """Contra la referencia float64 (tb_model con la carga real del
        Volume): notas suaves muestra a muestra (< 1 %) y, en los casos de
        fuzz fuerte, donde un flanco corrido una muestra cambia el error
        muestra a muestra, el nivel (±1 dB)."""
        n = int(0.04 * FS)
        soft = ((82.4, 0.05, (0, 255, 255)), (329.6, 0.05, (128, 255, 255)),
                (329.6, 0.05, (0, 255, 0)), (329.6, 0.8, (128, 255, 128)))
        hard = ((82.4, 0.8, (255, 255, 255)), (329.6, 0.8, (0, 200, 255)),
                (82.4, 0.05, (255, 255, 0)))
        tail = slice(n // 4, None)
        for f, peak, params in soft + hard:
            x = _pluck(f, n, peak)
            y = sm.SharcToneBender().process(x, params)[tail]
            r = sm.ReferenceToneBender().process(x, params)[tail]
            level = 20 * math.log10(_rms(y) / _rms(r))
            self.assertLess(abs(level), 1.0, f"{f} {peak} {params}")
            if (f, peak, params) in soft:
                err = _rms([a - b for a, b in zip(y, r)]) / _rms(r)
                self.assertLess(err, 0.01, f"{f} {peak} {params}")


if __name__ == "__main__":
    unittest.main()
