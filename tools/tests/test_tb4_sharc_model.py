"""Pruebas del Tone Bender MK III a 4x (tb4_sharc_model): tablas de Q3 y
del lazo del emisor contra sus funciones exactas, arranque y robustez, y
nivel contra la referencia float64 y contra la variante 8x.

Ejecutar desde la raíz del repo:
  python3 -B -m unittest tools.tests.test_tb4_sharc_model -v
"""

import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import tb4_sharc_model as t4  # noqa: E402
import tb_model as tm  # noqa: E402
import tb_sharc_model as sm  # noqa: E402

FS = sm.FS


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


class _Converged:
    """El circuito de tb_model a 8x con Newton hasta converger, con los
    filtros y la escala de salida del módulo (float64)."""

    def __init__(self, params):
        fz, vol, tn = (params[k] / sm.PARAM_MAX
                       for k in (sm.P_FUZZ, sm.P_VOLUME, sm.P_TONE))
        self.m = tm.ToneBender(FS * 8, sm.fuzz_resistance(fz) / tm.POT,
                               sm.tone_position(tn), sm.volume_position(vol),
                               iters=None)
        self.cascade = sm.hb.Cascade(sm.STAGES, exact=True)
        self.k = sm.OUTPUT_TRIM / sm.VOLTS_PER_UNIT

    def process(self, x):
        v = sm.VOLTS_PER_UNIT
        return [self.k * self.cascade.down([self.m.step(v * s)
                                            for s in self.cascade.up(u)])
                for u in x]


def _armed(params, exact=False):
    """Un modelo con las tablas de la base ya armadas para params."""
    fx = t4.SharcToneBender4(exact=exact)
    fx.process([0.0] * (t4.BUILD_STEPS // t4.BUILD_FAST + 1), params)
    assert fx.valid
    return fx


class TestTables(unittest.TestCase):

    def test_base_table(self):
        """b3 de tab_n y tab_s cumple la ecuación de la base,
        b3 + rth·i(b3) = vth, con error < 1e-4 V entre los nodos."""
        for fuzz in (0, 128, 255):
            fx = _armed((128, 255, fuzz), exact=True)
            for tab, rth in ((fx.tab_n, fx.c["q_nom"] + fx.rf3),
                             (fx.tab_s, fx.rf3)):
                for j in range(150):
                    vth = t4.VTH_LO + (t4.VTH_HI - t4.VTH_LO) * (
                        j + 0.37) / 150
                    v, dv = fx.base_lookup(tab, vth)
                    i, di = fx.base_current(v)
                    res = v + rth * i - vth
                    self.assertLess(abs(res / (1.0 + rth * di)), 1e-4,
                                    (fuzz, vth))

    def test_w_table(self):
        fx = t4.SharcToneBender4(exact=True)
        for k in range(200):
            x = 2.0 ** (-33.5 + 37 * k / 200)
            w, _ = fx.w_lookup(x)
            self.assertLess(abs(w - t4.w_of_x(x)), 5e-5, x)

    def test_w0_table(self):
        fx = t4.SharcToneBender4(exact=True)
        for k in range(200):
            y = 2.0 ** (-6 + 20 * k / 200)
            w = fx.lambert(y)
            self.assertLess(abs(w / t4.lambert_w0(y) - 1), 3e-4, y)


class TestRealtime(unittest.TestCase):

    def test_start_is_silent_until_armed(self):
        fx = t4.SharcToneBender4()
        y = fx.process(_sine(330, 0.5, -(-t4.BUILD_STEPS //
                                          t4.BUILD_FAST)),
                       (128, 255, 255))
        self.assertTrue(all(v == 0.0 for v in y))
        self.assertTrue(fx.valid)

    def test_fuzz_change_keeps_sound(self):
        """Mover Fuzz rearma las tablas de a un paso por muestra sin
        callar la salida."""
        fx = _armed((128, 255, 255))
        y = fx.process(_sine(330, 0.5, 300), (128, 255, 40))
        self.assertGreater(_rms(y[100:]), 1e-3)
        self.assertLess(fx.bk, 2 * t4.NB)

    def test_volume_zero_is_silence(self):
        y = _armed((128, 0, 200)).process(_sine(1000, 0.8, 100),
                                          (128, 0, 200))
        self.assertTrue(all(v == 0.0 for v in y))

    def test_full_scale_is_finite(self):
        x = [1.0 if (k // 40) % 2 else -1.0 for k in range(400)]
        for params in ((255, 255, 255), (0, 255, 0)):
            y = _armed(params).process(x, params)
            self.assertTrue(all(math.isfinite(v) for v in y))
            self.assertLess(max(abs(v) for v in y), 10.0)

    def test_level(self):
        """Nivel contra el circuito resuelto (tb_model a 8x con Newton
        hasta converger): ±1 dB en todos los casos. Contra la variante 8x
        del firmware (una iteración de Q3 por paso), ±0.5 dB con señal
        suave; con ataques fuertes y brillantes esa variante queda hasta
        unos 3.5 dB arriba del circuito resuelto, y el 4x no la sigue."""
        n = int(0.04 * FS)
        tail = slice(n // 4, None)
        soft = ((82.4, 0.05, (0, 255, 255)), (329.6, 0.05, (128, 255, 255)),
                (329.6, 0.05, (0, 255, 0)), (82.4, 0.05, (255, 255, 0)))
        hard = ((329.6, 0.8, (128, 255, 128)), (82.4, 0.8, (255, 255, 255)),
                (329.6, 0.8, (0, 200, 255)))
        for f, peak, params in soft + hard:
            x = _pluck(f, n, peak)
            y = _armed(params).process(x, params)[tail]
            r = _Converged(params).process(x)[tail]
            conv = 20 * math.log10(_rms(y) / _rms(r))
            self.assertLess(abs(conv), 1.0, f"{f} {peak} {params}")
            if (f, peak, params) in soft:
                e = sm.SharcToneBender().process(x, params)[tail]
                v8 = 20 * math.log10(_rms(y) / _rms(e))
                self.assertLess(abs(v8), 0.5, f"{f} {peak} {params}")

if __name__ == "__main__":
    unittest.main()
