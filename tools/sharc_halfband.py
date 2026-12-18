#!/usr/bin/env python3
"""Half-band filters to oversample by powers of 2 on the SHARC.

Each stage goes up or down by 2 with a linear-phase half-band FIR
(Kaiser). The odd-index coefficients relative to the center are zero, so
each output costs len(c) symmetric pair sums and multiplications, plus
the center coefficient.

Operations are rounded to float32 like the SHARC (sharc_float), in the
order the assembly executes them. It is the same structure the Fuzz
Factory uses (fuzz_sharc_model).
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
    """Half-band of n coefficients (n = 4m + 3), Kaiser beta, sum 1."""
    if n % 4 != 3:
        raise ValueError("n must be 4m + 3")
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
    """(pair coefficients, center coefficient, delay of the center)
    with y = Σ c[j]·(x[n−j] + x[n−M+1+j]) + mid·x[n−lag]."""
    n = len(taps)
    mid = (n - 1) // 2
    even = [taps[2 * j] * gain for j in range((n + 1) // 2)]
    m = len(even)
    return ([rnd(v) for v in even[:m // 2]], rnd(taps[mid] * gain),
            (mid - 1) // 2)


def response_db(taps, f, fs):
    """Magnitude in dB of the FIR at frequency f (fs of that stage)."""
    w = 2 * math.pi * f / fs
    re = sum(h * math.cos(w * k) for k, h in enumerate(taps))
    im = sum(h * math.sin(w * k) for k, h in enumerate(taps))
    return 20 * math.log10(math.hypot(re, im) + 1e-30)


class HalfbandUp:
    """Interpolator by 2: each input sample gives the pair (a, b). With
    rnd = _exact it computes in float64 (reference)."""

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
    """Decimator by 2: the pair (a, b) comes in, a first."""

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
    """Goes up by 2^len(stages) with HalfbandUp and down with HalfbandDown;
    stage 0 is the one at the base rate (the most demanding)."""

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
