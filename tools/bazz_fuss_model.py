#!/usr/bin/env python3
"""Modelo de referencia del Bazz Fuss en float64 (fase 2).

Resuelve las ecuaciones de effects/bazz-fuss/modelo.md: Darlington como un
solo transistor equivalente (Ebers-Moll), diodo de realimentación de
colector a base, C1 y C2 discretizados con la regla trapezoidal y Newton de
2×2 en (V_B, V_C) por muestra.

Todo en voltios. La escala de la Ampero (VOLTS_PER_UNIT) y el
sobremuestreo se aplican afuera.

Los parámetros del dispositivo salen de effects/bazz-fuss/parametros.json
(los genera tools/bazz_fit.py contra ngspice).
"""

import dataclasses
import json
import math
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARAMS_PATH = os.path.join(ROOT, "effects", "bazz-fuss", "parametros.json")

VT = 1.380649e-23 * 300.15 / 1.602176634e-19  # 27 °C
VOLTS_PER_UNIT = 0.5
GAIN_MIN = 0.05
GAIN_MAX = 5.0         # pedido del usuario; desde ~2, con la entrada a escala
                        # completa, V_C baja de 0 V (el modelo sigue, pero
                        # fuera de lo medido del MPSA13)
OUTPUT_TRIM = 2.0 / 3.0  # pico típico ~1.0 con el volumen al máximo
EXP_ARG_MAX = 40.0      # más allá, extensión lineal (≈235 A en la B-E)
STEP_MAX = 0.2          # paso máximo de Newton por iteración [V]
TOL = 1e-12             # convergencia [V]
MAX_ITERS = 200


@dataclasses.dataclass(frozen=True)
class Device:
    n_f: float      # unión B-E compuesta
    is_f: float
    beta_f: float
    n_r: float      # unión B-C de Q1 (saturación)
    is_r: float
    beta_r: float
    n_d: float      # diodo de realimentación
    is_d: float


@dataclasses.dataclass(frozen=True)
class Circuit:
    r1: float = 10e3
    c1: float = 22e-6
    c2: float = 1e-6
    rp: float = 100e3
    vcc: float = 9.0


def device_params_path(name):
    """Parámetros ajustados de un transistor (bazz_fit.py)."""
    if name == "MPSA13":
        return PARAMS_PATH
    return os.path.join(ROOT, "effects", "bazz-fuss",
                        f"parametros_{name.lower()}.json")


def load_device(path=PARAMS_PATH):
    with open(path) as f:
        data = json.load(f)
    return Device(**{k: data[k] for k in
                     (fl.name for fl in dataclasses.fields(Device))})


def gain_from_knob(phi):
    """Perilla 0..100 -> A, exponencial de GAIN_MIN a GAIN_MAX."""
    return GAIN_MIN * (GAIN_MAX / GAIN_MIN) ** (phi / 100.0)


def volume_from_knob(phi):
    """Perilla 0..100 -> alfa, lineal de 0 a 1."""
    return phi / 100.0


def _junction(i_s, n, v):
    """Corriente de Shockley y su derivada. Por encima de EXP_ARG_MAX sigue
    en línea recta con la misma pendiente (continua y derivable), para que
    Newton no se arrastre cuando la semilla cae lejos."""
    x = v / (n * VT)
    if x <= EXP_ARG_MAX:
        e = math.exp(x)
        return i_s * (e - 1.0), i_s * e / (n * VT)
    e = math.exp(EXP_ARG_MAX)
    return i_s * (e * (1.0 + x - EXP_ARG_MAX) - 1.0), i_s * e / (n * VT)


def _junctions(dev, vb, vc):
    """Corrientes y conductancias de las tres uniones."""
    i_f, g_f = _junction(dev.is_f, dev.n_f, vb)
    i_r, g_r = _junction(dev.is_r, dev.n_r, vb - vc)
    i_d, g_d = _junction(dev.is_d, dev.n_d, vc - vb)
    return i_f, g_f, i_r, g_r, i_d, g_d


def currents(dev, vb, vc):
    """(I_B, I_C, I_D) y el jacobiano de cada una respecto de (V_B, V_C)."""
    i_f, g_f, i_r, g_r, i_d, g_d = _junctions(dev, vb, vc)
    k_r = 1.0 + 1.0 / dev.beta_r
    ib = i_f / dev.beta_f + i_r / dev.beta_r
    ic = i_f - i_r * k_r
    d_ib = (g_f / dev.beta_f + g_r / dev.beta_r, -g_r / dev.beta_r)
    d_ic = (g_f - g_r * k_r, g_r * k_r)
    d_id = (-g_d, g_d)
    return (ib, ic, i_d), (d_ib, d_ic, d_id)


def _newton_step(dev, s, t, g1, gc, vb, vc):
    """Paso de Newton (dvb, dvc). El determinante y los numeradores van
    desarrollados: los términos g_d² y g_r² se cancelan en forma exacta, y
    así no se pierden por redondeo cuando una unión conduce muchísimo."""
    i_f, g_f, i_r, g_r, i_d, g_d = _junctions(dev, vb, vc)
    bf, br = dev.beta_f, dev.beta_r
    k_r = 1.0 + 1.0 / br
    f1 = i_f / bf + i_r / br - i_d + g1 * vb - s
    f2 = i_d + i_f - i_r * k_r + gc * vc - t
    a = g_f / bf + g_r / br + g1       # dI_B/dV_B + g1
    b = -g_r / br                      # dI_B/dV_C
    c = g_f - g_r * k_r                # dI_C/dV_B
    e = g_r * k_r + gc                 # dI_C/dV_C + gc
    det = (g_f * g_r * (k_r / bf + 1.0 / br) + (g_f / bf + g_r / br) * gc
           + g1 * (e - gc) + g1 * gc + g_d * (g_f * (1.0 + 1.0 / bf)
                                             + g1 + gc))
    dvb = (g_d * (f1 + f2) + f1 * e - f2 * b) / det
    dvc = (g_d * (f1 + f2) + a * f2 - c * f1) / det
    return dvb, dvc


def solve(dev, s, t, g1, gc, vb, vc):
    """Resuelve
         I_B − I_D + g1·V_B = s
         I_D + I_C + gc·V_C = t
    con Newton desde (vb, vc). Devuelve (vb, vc, iteraciones)."""
    for it in range(1, MAX_ITERS + 1):
        dvb, dvc = _newton_step(dev, s, t, g1, gc, vb, vc)
        big = max(abs(dvb), abs(dvc))
        if big > STEP_MAX:
            dvb, dvc = dvb * STEP_MAX / big, dvc * STEP_MAX / big
        vb, vc = vb - dvb, vc - dvc
        if big < TOL:
            return vb, vc, it
    raise ArithmeticError(f"Newton no converge (s={s}, t={t})")


class BazzFuss:
    """El circuito a una frecuencia de muestreo fija."""

    def __init__(self, fs, device=None, circuit=Circuit()):
        self.dev = device or load_device()
        self.ckt = circuit
        c = circuit
        self.g1 = 2.0 * c.c1 * fs
        self.g2 = 2.0 * c.c2 * fs
        self.k2 = 1.0 / (1.0 + self.g2 * c.rp)
        self.gc = 1.0 / c.r1 + self.g2 * self.k2
        self.reset()

    def operating_point(self):
        """Punto de operación de DC (C1 y C2 abiertos)."""
        c = self.ckt
        vb, vc, _ = solve(self.dev, 0.0, c.vcc / c.r1, 0.0, 1.0 / c.r1,
                          1.0, 1.2)
        return vb, vc

    def reset(self):
        """Arranca en el punto de operación: sin golpe al encender."""
        self.vb, self.vc = self.operating_point()
        self.h1 = self.g1 * (-self.vb)    # v1 = 0 − V_B, i1 = 0
        self.h2 = self.g2 * (-self.vc)    # v2 = 0 − V_C, i2 = 0
        self.s_prev = self.g1 * self.vb
        self.iters = 0

    def excitation(self, vin):
        """(s, t) de la muestra: todo lo lineal del sistema."""
        return (self.g1 * vin - self.h1,
                self.ckt.vcc / self.ckt.r1 - self.h2 * self.k2)

    def step(self, vin):
        """Una muestra: vin = A·Vi en voltios. Devuelve V_A."""
        c = self.ckt
        s, t = self.excitation(vin)
        # Predictor: C1 domina el nodo de la base, que sigue a la entrada.
        vb0 = self.vb + (s - self.s_prev) / self.g1
        self.s_prev = s
        self.vb, self.vc, self.iters = solve(self.dev, s, t, self.g1,
                                             self.gc, vb0, self.vc)
        i1 = self.g1 * (vin - self.vb) - self.h1
        i2 = -(self.g2 * self.vc + self.h2) * self.k2
        va = -c.rp * i2
        self.h1 = self.g1 * (vin - self.vb) + i1
        self.h2 = self.g2 * (va - self.vc) + i2
        return va

    def process(self, x, gain, alpha):
        """x en voltios (entrada del pedal). Devuelve V_o = alfa·V_A."""
        return [alpha * self.step(gain * v) for v in x]


def small_signal_gain(m, f):
    """V_A/(A·Vi) de pequeña señal: nodos B y C con C1, C2 y R_p como
    impedancias (independiente de la regla trapezoidal)."""
    c, w = m.ckt, 2 * math.pi * f
    _, (d_ib, d_ic, d_id) = currents(m.dev, m.vb, m.vc)
    y1, y2 = 1j * w * c.c1, 1j * w * c.c2
    y_out = y2 / (1 + y2 * c.rp)          # C2 en serie con R_p
    # Base:     y1·(vin − vb) + i_d − i_b = 0
    # Colector: i_d + i_c + vc/R1 + y_out·vc = 0
    a11 = y1 + d_ib[0] - d_id[0]
    a12 = d_ib[1] - d_id[1]
    a21 = d_id[0] + d_ic[0]
    a22 = d_id[1] + d_ic[1] + 1 / c.r1 + y_out
    det = a11 * a22 - a12 * a21
    vc = (-a21 * y1) / det
    return -c.rp * (-vc * y_out)          # V_A = −R_p·I_C2
