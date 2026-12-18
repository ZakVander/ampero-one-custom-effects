#!/usr/bin/env python3
"""Modelo de referencia del gate asimétrico (effects/gate-asimetrico/).

Reproduce en float32 lo que hará el módulo del SHARC, con el mismo contrato
(buffer en pares, parámetros de 0 a 255, bandera de encendido) y en el
MISMO ORDEN DE OPERACIONES: cada operación de float se redondea a float32
(redondeo al par más cercano), así que el módulo ensamblado, ejecutado en el
simulador, tiene que dar exactamente estos valores. La aritmética de float
es la del simulador (sharc_sim.sharc_float: float32 con redondeo al más
cercano y subnormales a cero, como el SHARC en modo de 32 bits).

También genera la tabla de 256 juegos de coeficientes del Pre-Lowpass.

Uso:
  gate_model.py --table      imprime la tabla como fuente de ensamblador
"""

import argparse
import functools
import math
import struct

from sharc_sim import sharc_float

SAMPLE_RATE = 44100
DC_CUTOFF = 10.0                    # Hz, HPF de DC
LP_MIN, LP_RATIO = 1000.0, 20.0     # fc = 1000 · 20^p
PARAM_MAX = 255
N_PARAMS = 5
GAIN, TONE, VOLUME, FAT, AIR = range(N_PARAMS)   # índices de Screamood


f32 = sharc_float   # una sola definición del float del SHARC


def f32_bits(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


INV_PARAM_MAX = f32(1.0 / PARAM_MAX)
DC_R = f32(1.0 - 2.0 * math.pi * DC_CUTOFF / SAMPLE_RATE)


# --- Controles -----------------------------------------------------------

def knob(value):
    """Posición de una perilla en float32: p = valor · (1/255)."""
    return f32(float(value) * INV_PARAM_MAX)


def threshold(value):
    """Magnitud del umbral con curva cúbica: th = (p · p) · p."""
    p = knob(value)
    return f32(f32(p * p) * p)


def cutoff(value):
    """Frecuencia de corte del Pre-Lowpass en Hz (doble precisión)."""
    return LP_MIN * LP_RATIO ** (value / PARAM_MAX)


# --- Coeficientes del Pre-Lowpass ----------------------------------------

def lowpass_coeffs(value):
    """(b0, b1, b2, a1, a2) del Butterworth de 2.º orden, bilineal con
    predeformación, calculados en doble y redondeados a float32.
    Convención: y = b0·x + b1·x1 + b2·x2 − a1·y1 − a2·y2."""
    k = math.tan(math.pi * cutoff(value) / SAMPLE_RATE)
    d = 1.0 + math.sqrt(2.0) * k + k * k
    b0 = k * k / d
    a1 = 2.0 * (k * k - 1.0) / d
    a2 = (1.0 - math.sqrt(2.0) * k + k * k) / d
    return tuple(f32(c) for c in (b0, 2.0 * b0, b0, a1, a2))


@functools.cache
def coeff_table():
    """Los 256 juegos de coeficientes, uno por valor de la perilla."""
    return tuple(lowpass_coeffs(v) for v in range(PARAM_MAX + 1))


def table_source(label="lp_table"):
    """La tabla como fuente de ensamblador: 5 .float por fila."""
    lines = ["; Generado por: python3 -B tools/gate_model.py --table > "
             "effects/gate-asimetrico/lp_table.inc",
             "; No editar a mano. Por fila: b0, b1, b2, a1, a2 (a1 y a2 se "
             "restan).",
             f"{label}:"]
    for v, row in enumerate(coeff_table()):
        nums = ", ".join(repr(c) for c in row)
        lines.append(f"        .float {nums}   ; {v}: {cutoff(v):.0f} Hz")
    return "\n".join(lines) + "\n"


# --- Procesamiento por muestra -------------------------------------------

def split_combine(x, th1, th2, octave, aggressive):
    """Separación por umbrales y combinación. th1 y th2 son magnitudes
    (th_2 se aplica como −th2). Lo que está en [−th2, th1] se descarta."""
    if x > th1:
        return x if aggressive else f32(x - th1)
    if x < -th2:
        y2 = x if aggressive else f32(x + th2)
        return -y2 if octave else y2
    return 0.0


class Gate:
    """Estado y procesamiento por bloque, con el contrato del módulo."""

    def __init__(self):
        self.reset()
        self.was_enabled = False

    def reset(self):
        self.x1 = self.x2 = self.y1 = self.y2 = 0.0   # biquad
        self.dc_x = self.dc_y = 0.0                   # HPF de DC

    def _lowpass(self, x, c):
        b0, b1, b2, a1, a2 = c
        acc = f32(b0 * x)
        acc = f32(acc + f32(b1 * self.x1))
        acc = f32(acc + f32(b2 * self.x2))
        acc = f32(acc - f32(a1 * self.y1))
        acc = f32(acc - f32(a2 * self.y2))
        self.x2, self.x1 = self.x1, x
        self.y2, self.y1 = self.y1, acc
        return acc

    def _dc_block(self, x):
        y = f32(f32(x - self.dc_x) + f32(DC_R * self.dc_y))
        self.dc_x, self.dc_y = x, y
        return y

    def sample(self, x, c, th1, th2, octave, aggressive):
        lp = self._lowpass(x, c)
        return self._dc_block(split_combine(lp, th1, th2, octave,
                                            aggressive))

    def process(self, buf, params, enabled):
        """Devuelve el buffer procesado (lista de floats en pares x0, x1).
        Apagado: el buffer no cambia. Al encender, el estado se limpia."""
        if len(buf) % 2:
            raise ValueError("el buffer tiene que tener pares completos")
        if not enabled:
            self.was_enabled = False
            return list(buf)
        if not self.was_enabled:
            self.reset()
            self.was_enabled = True
        c = coeff_table()[params[VOLUME]]
        th1, th2 = threshold(params[GAIN]), threshold(params[TONE])
        octave, aggressive = params[FAT] != 0, params[AIR] != 0
        out = list(buf)
        for k in range(0, len(buf), 2):
            y = self.sample(f32(buf[k]), c, th1, th2, octave, aggressive)
            out[k] = out[k + 1] = y
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--table", action="store_true",
                    help="imprime la tabla de coeficientes como .float")
    if ap.parse_args().table:
        print(table_source(), end="")
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
