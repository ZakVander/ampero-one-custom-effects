#!/usr/bin/env python3
"""Modelo de referencia del wave shaper (effects/wave-shaper/).

Cada muestra se mapea con el polinomio de grado 4 que pasa por los 5
puntos (x_i, t_i), con x_i = -1, -0.5, 0, 0.5, 1 y t_i los 5 taps:

  x -> Pre-LP -> x Gain -> p(u) -> recorte a [-1, 1] -> x 1/raiz(Gain)
    -> HPF de DC -> y

La ganancia de salida 1/raiz(Gain) compensa a medias el aumento de volumen
(-7 dB con Gain = 5): 1/Gain compensaría de más al saturar, porque el
recorte ya limita la salida. Va en una tabla de 256 valores (el SHARC no
tiene raíz cuadrada), generada por este módulo.

El Pre-LP (tabla de 256 juegos de coeficientes) y el HPF de DC son los del
gate asimétrico (gate_model.py). Como allí, el modelo sigue el MISMO ORDEN
DE OPERACIONES que el módulo del SHARC, en float32, para que coincidan bit
a bit en el simulador.

Coeficientes de p(u) = c0 + c1·u + c2·u² + c3·u³ + c4·u⁴ (interpolación
por los 5 puntos, resuelta una vez):

  c0 = t2
  c1 = (8·d31 - d40) / 6              d40 = t4 - t0,  d31 = t3 - t1
  c2 = (16·s13 - s04 - 30·t2) / 6     s04 = t0 + t4,  s13 = t1 + t3
  c3 = (4·d40 - 8·d31) / 6
  c4 = (4·s04 - 16·s13 + 24·t2) / 6

Los numeradores son exactos en float32 (taps múltiplos de 1/128); solo se
redondea la multiplicación por 1/6.

Uso:
  wave_shaper_model.py --table   imprime la tabla de 1/raiz(Gain)
"""

import argparse
import functools
import math

import gate_model as gm

f32 = gm.f32
N_PARAMS = 7
TAPS = range(5)                       # índices de los 5 taps
GAIN, PRE_LP = 5, 6
TAP_POINTS = (-1.0, -0.5, 0.0, 0.5, 1.0)
GAIN_MAX = 5.0                        # Gain lineal de 1 a 5
TAP_STEP = f32(1.0 / 128)
GAIN_STEP = f32((GAIN_MAX - 1.0) / gm.PARAM_MAX)
SIXTH = f32(1.0 / 6)
# Valores por defecto (0-100, como los guarda el ARM): identidad, Gain x1 y
# Pre-LP en 20 kHz.
DEFAULTS = (0, 25, 50, 75, 100, 0, 100)


def to_device(percent):
    """Valor 0-100 de la pedalera -> 0-255 que recibe el DSP (el ARM
    trunca: verificado emulando FUN_000201ec)."""
    return percent * gm.PARAM_MAX // 100


def tap(value):
    """Tap en [-1, 1]: (v - 127) / 128; v = 0 se toma como -1 para que
    0, 25, 50, 75 y 100 % den exactamente -1, -0.5, 0, 0.5 y 1."""
    n = value - 127 if value else -128
    return f32(float(n) * TAP_STEP)


def gain(value):
    """Ganancia lineal de 1 a 5: 1 + v·(4/255)."""
    return f32(f32(float(value) * GAIN_STEP) + 1.0)


@functools.cache
def comp_table():
    """Ganancia de salida 1/raiz(g) por valor de Gain (doble -> float32)."""
    return tuple(f32(1.0 / math.sqrt(gain(v)))
                 for v in range(gm.PARAM_MAX + 1))


def table_source(label="comp_table"):
    lines = ["; Generado por: python3 -B tools/wave_shaper_model.py --table "
             "> effects/wave-shaper/comp_table.inc",
             "; No editar a mano. 1/raiz(Gain) por valor de Gain (0-255).",
             f"{label}:"]
    t = comp_table()
    for k in range(0, len(t), 4):
        nums = ", ".join(repr(c) for c in t[k:k + 4])
        lines.append(f"        .float {nums}   ; {k}-{k + 3}")
    return "\n".join(lines) + "\n"


def coefficients(taps):
    """(c0, c1, c2, c3, c4) de p(u), en el orden de operaciones del
    módulo."""
    t0, t1, t2, t3, t4 = taps
    d40, d31 = f32(t4 - t0), f32(t3 - t1)
    s04, s13 = f32(t0 + t4), f32(t1 + t3)
    d31x8, s13x16 = f32(d31 * 8.0), f32(s13 * 16.0)
    c1 = f32(d31x8 - d40)
    c2 = f32(f32(s13x16 - s04) - f32(t2 * 30.0))
    c3 = f32(f32(d40 * 4.0) - d31x8)
    c4 = f32(f32(f32(s04 * 4.0) - s13x16) + f32(t2 * 24.0))
    return (t2,) + tuple(f32(c * SIXTH) for c in (c1, c2, c3, c4))


def shape(u, c):
    """p(u) por Horner y recorte a [-1, 1] (MAX y luego MIN)."""
    c0, c1, c2, c3, c4 = c
    acc = f32(c4 * u)
    for k in (c3, c2, c1):
        acc = f32(f32(acc + k) * u)
    acc = f32(acc + c0)
    return min(max(acc, -1.0), 1.0)


class WaveShaper(gm.Gate):
    """Estado y procesamiento por bloque (mismo contrato que el gate)."""

    def sample(self, x, lp_coeffs, g, c, comp):
        u = f32(self._lowpass(x, lp_coeffs) * g)
        return self._dc_block(f32(shape(u, c) * comp))

    def process(self, buf, params, enabled):
        if len(buf) % 2:
            raise ValueError("el buffer tiene que tener pares completos")
        if not enabled:
            self.was_enabled = False
            return list(buf)
        if not self.was_enabled:
            self.reset()
            self.was_enabled = True
        lp_coeffs = gm.coeff_table()[params[PRE_LP]]
        g, comp = gain(params[GAIN]), comp_table()[params[GAIN]]
        c = coefficients([tap(params[k]) for k in TAPS])
        out = list(buf)
        for k in range(0, len(buf), 2):
            y = self.sample(f32(buf[k]), lp_coeffs, g, c, comp)
            out[k] = out[k + 1] = y
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--table", action="store_true",
                    help="imprime la tabla de 1/raiz(Gain) como .float")
    if ap.parse_args().table:
        print(table_source(), end="")
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
