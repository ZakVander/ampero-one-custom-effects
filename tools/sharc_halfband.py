#!/usr/bin/env python3
"""Filtros de media banda para sobremuestrear por potencias de 2 en el SHARC.

Cada etapa sube o baja por 2 con un FIR de media banda de fase lineal
(Kaiser). Los coeficientes de índice impar respecto del centro son cero,
así que cada salida cuesta len(c) sumas de pares simétricos y
multiplicaciones, más el coeficiente central.

Las operaciones se redondean a float32 como el SHARC (sharc_float), en el
orden en que las ejecuta el ensamblador. Es la misma estructura que usó el
Fuzz Factory (fuzz_sharc_model, rama feature/fuzz-factory).
"""

import math

from sharc_sim import sharc_float as f32


def _bessel_i0(x):
    term, total, k = 1.0, 1.0, 1
    while term > 1e-12 * total:
        term *= (x / (2.0 * k)) ** 2
        total += term
        k += 1
    return total


def halfband_taps(n, beta):
    """Media banda de n coeficientes (n = 4m + 3), Kaiser beta, suma 1."""
    if n % 4 != 3:
        raise ValueError("n debe ser 4m + 3")
    mid = (n - 1) // 2
    h = []
    for k in range(n):
        t = k - mid
        sinc = 0.5 if t == 0 else math.sin(math.pi * t / 2) / (math.pi * t)
        h.append(sinc * _bessel_i0(beta * math.sqrt(1.0 - (t / mid) ** 2))
                 / _bessel_i0(beta))
    total = sum(h)
    return [v / total for v in h]


def _exact(x):
    return x


def halfband_phases(taps, gain, rnd=f32):
    """(coeficientes de los pares, coeficiente central, retardo del central)
    con y = Σ c[j]·(x[n−j] + x[n−M+1+j]) + mid·x[n−lag]."""
    n = len(taps)
    mid = (n - 1) // 2
    even = [taps[2 * j] * gain for j in range((n + 1) // 2)]
    m = len(even)
    return ([rnd(v) for v in even[:m // 2]], rnd(taps[mid] * gain),
            (mid - 1) // 2)


def response_db(taps, f, fs):
    """Magnitud en dB del FIR en la frecuencia f (fs de esa etapa)."""
    w = 2 * math.pi * f / fs
    re = sum(h * math.cos(w * k) for k, h in enumerate(taps))
    im = sum(h * math.sin(w * k) for k, h in enumerate(taps))
    return 20 * math.log10(math.hypot(re, im) + 1e-30)


class HalfbandUp:
    """Interpolador por 2: cada muestra de entrada da el par (a, b). Con
    rnd = _exact calcula en float64 (referencia)."""

    def __init__(self, taps, rnd=f32):
        self.rnd = rnd
        self.c, self.mid, self.lag = halfband_phases(taps, 2.0, rnd)
        self.hist = [0.0] * (2 * len(self.c))

    def run(self, v):
        h, r = self.hist, self.rnd
        h.pop()
        h.insert(0, v)
        acc, last = 0.0, len(h) - 1
        for j, c in enumerate(self.c):
            p = r(h[j] + h[last - j])
            acc = r(acc + r(c * p))
        return acc, r(self.mid * h[self.lag])


class HalfbandDown:
    """Diezmador por 2: entra el par (a, b), a primero."""

    def __init__(self, taps, rnd=f32):
        self.rnd = rnd
        self.c, self.mid, self.lag = halfband_phases(taps, 1.0, rnd)
        self.hb = [0.0] * (2 * len(self.c))
        self.ha = [0.0] * (self.lag + 1)

    def run(self, a, b):
        r = self.rnd
        self.ha.pop()
        self.ha.insert(0, a)
        self.hb.pop()
        self.hb.insert(0, b)
        h, acc, last = self.hb, 0.0, len(self.hb) - 1
        for j, c in enumerate(self.c):
            p = r(h[j] + h[last - j])
            acc = r(acc + r(c * p))
        return r(acc + r(self.mid * self.ha[self.lag]))


class Cascade:
    """Sube por 2^len(stages) con HalfbandUp y baja con HalfbandDown; la
    etapa 0 es la de la frecuencia base (la más exigente)."""

    def __init__(self, stages, exact=False):
        rnd = _exact if exact else f32
        self.ups = [HalfbandUp(t, rnd) for t in stages]
        self.downs = [HalfbandDown(t, rnd) for t in stages]

    def up(self, x):
        block = [x]
        for st in self.ups:
            block = [v for s in block for v in st.run(s)]
        return block

    def down(self, block):
        for st in reversed(self.downs):
            block = [st.run(block[k], block[k + 1])
                     for k in range(0, len(block), 2)]
        return block[0]
