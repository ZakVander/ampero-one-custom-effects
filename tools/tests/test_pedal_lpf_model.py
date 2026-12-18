"""Pruebas del modelo del filtro del pedal (pedal_lpf_model): pasa-bajos
(polos en cascada) y zona muerta. No necesitan el firmware.

Ejecutar desde la raíz del repo:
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
    """Acumuladores del pasa-bajos asentados en x."""
    return m.run_lowpass([x] * 2 * m.FS_HZ, None, ks)[0]


def at_rest(x, d=m.DEADBAND, ks=m.STAGES):
    """Estado completo asentado en x."""
    return m.run([x] * 2 * m.FS_HZ, None, d, ks)[0]


class Filters(unittest.TestCase):
    def test_por_defecto_cuarto_orden_3_5hz(self):
        self.assertEqual(m.STAGES, (7, 7, 8, 8))
        self.assertAlmostEqual(m.cutoff(), 3.5, delta=0.05)
        self.assertEqual(m.DEADBAND, 3)

    def test_cortes(self):
        want = {"2o-8hz": 8.0, "2o-4hz": 4.0, "2o-2hz": 2.0,
                "4o-3.5hz": 3.5, "4o-3hz": 3.0}
        for name, hz in want.items():
            self.assertAlmostEqual(m.cutoff(m.FILTERS[name]), hz,
                                   delta=0.05 * hz, msg=name)

    def test_atenuacion(self):
        self.assertLess(m.response_db(50), -60)
        self.assertLess(m.response_db(60), -66)
        self.assertLess(m.response_db(50, (8, 8)), -36)

    def test_retardo_de_grupo(self):
        self.assertAlmostEqual(m.group_delay_ms(0.01), 76.4, delta=0.5)
        self.assertAlmostEqual(m.group_delay_ms(0.01, (8, 8)), 51.0,
                               delta=0.5)

    def test_sesgo_cubre_el_redondeo(self):
        # La última etapa termina en x·2^F + BIAS ± stall(ks).
        for ks in ALL:
            self.assertLessEqual(m.stall(ks), m.BIAS, ks)
            self.assertLess(m.BIAS + m.stall(ks), 1 << m.F, ks)
        self.assertEqual(m.BIAS % 256, 0)          # adds #imm8; lsls #8
        self.assertLessEqual(m.BIAS >> 8, 255)


class Lowpass(unittest.TestCase):
    def test_converge_exacto(self):
        # Desde varios puntos de partida, a cualquier destino.
        for ks in ALL:
            starts = [lp_at(v, ks) for v in (0, 2047, m.X_MAX)]
            for x in [0, 1, 2, 3, 100, 2046, 2048, 4093, 4094, m.X_MAX]:
                for s in starts:
                    _, ys = m.run_lowpass([x] * 2 * m.FS_HZ, s, ks)
                    self.assertEqual(ys[-1], x, (ks, x))

    def test_escalon_monotono_sin_sobrepaso(self):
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
        # 90 % de un escalón de 0 a 4095.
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
        # Con entradas aleatorias, wrap32 nunca cambia nada.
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
        # Pedal quieto con 50/60 Hz de ±40 cuentas: la salida no se mueve
        # más que la teoría lineal más el cuanto.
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
    def test_definicion(self):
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

    def test_ruido_lento_no_mueve_la_salida(self):
        # Pedal quieto y un ruido lento que el pasa-bajos deja pasar (1 Hz,
        # 3 s). Al quedar quieto, el retenido puede estar hasta d-1 cuentas
        # corrido, así que lo que cuenta es el ruido PICO A PICO: si es
        # menor que d, la salida cambia como mucho una vez.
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

    def test_sin_zona_muerta_si_oscila(self):
        # Contraprueba: el mismo tipo de ruido sin zona muerta sí mueve la
        # salida.
        xs = [round(2048 + 3 * math.sin(2 * math.pi * n / m.FS_HZ))
              for n in range(3 * m.FS_HZ)]
        _, outs = m.run(xs, at_rest(2048, 1), 1)
        self.assertGreater(len(set(outs)), 1)

    def test_barrido_avanza_de_a_d_sin_congelarse(self):
        # Barrido lento (0 a 4095 en 2 s): la salida sigue al pasa-bajos a
        # menos de d cuentas y cada cambio es de d cuentas (fuera del
        # recorte "< 3 -> 0").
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
        # Llega a menos de d cuentas de los extremos.
        d = m.DEADBAND
        state = at_rest(2048)
        state, outs = m.run([m.X_MAX] * 2 * m.FS_HZ, state)
        self.assertGreater(outs[-1], m.X_MAX - d)
        state, outs = m.run([0] * 2 * m.FS_HZ, state)
        self.assertLess(outs[-1], d)

    def test_salida_en_rango(self):
        rng = random.Random(2)
        _, outs = m.run([rng.choice((0, m.X_MAX)) for _ in range(20000)])
        self.assertTrue(all(0 <= v <= m.X_MAX for v in outs))


class FirmwareOutput(unittest.TestCase):
    def test_recorte_bajo(self):
        self.assertEqual([m.firmware_output(v) for v in (0, 1, 2, 3, 4)],
                         [0, 0, 0, 3, 4])


if __name__ == "__main__":
    unittest.main()
