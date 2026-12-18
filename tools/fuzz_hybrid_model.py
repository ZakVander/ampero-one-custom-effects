#!/usr/bin/env python3
"""Hybrid model of the Fuzz Factory (plan B, phase B1), in float64.

It does not solve the circuit: it imitates it with simple blocks whose
parameters come from the ngspice characterization (fuzz_char.py) and are
fitted by fuzz_hybrid_fit.py. Per sample, at the internal rate fs·os:

    s   = pre(x)                          two 1st-order high-passes (fl1,
                                          fl2) and two low-passes (fh1,
                                          fh2)
    env += ka·(|s| − env) if |s| > env, otherwise kr·(|s| − env)
    u   = b0 − G·s − c                    c: charge of the 100 nF coupling
    c  += kc·(u − θ) if u > θ;  c −= kd·c clamp of the Q2 base: the
                                          capacitor charges while the
                                          junction conducts (τc) and
                                          discharges more slowly (τd)
    w   = clip(u) − clip(b0)              Vp·tanh(u/Vp) if u ≥ 0,
                                          otherwise Vn·tanh(u/Vn); without
                                          the rest point, silence gives 0
                                          with any knob setting
    y   = vol · (dc(−lp1(w) − ke·hp1(w)) + osc)
                                          low-pass (fp), edges (ke, fe), DC
                                          blocking (DC_HZ) and the Stab
                                          oscillator (Oscillator)

G = A0 / clip'(b0): this way the small-signal gain is the circuit's
(ngspice AC response, A0 = passband gain). With b0 deep in saturation (up
to B0_MAX·V) the core has a threshold: the small signal barely passes and
a strong note saturates (Comp fully clockwise). The clamp threshold is
θ = b0 + r·G·max(a, a_min), with a the amplitude of the note in s: this
way the clamp scales with the note (the pulse narrows as the note grows,
like in the circuit) and does not act below a_min (the small signal stays
linear). The core operates on −s and the output is inverted: the clamp
charges with the negative peaks of s, the side that gives ngspice's
polarity (the mirrored one gives the same harmonics with the phase of H2
inverted); fixing the side avoids twin solutions in the table.

The Stab oscillator is separate (without a signal the circuit oscillates
depending on the knobs): a band-limited pulse (polyBLEP) at the internal
rate, with frequency, duty cycle and Vpp from tables over Stab × Gate ×
Comp × Drive (the ngspice oscillation, "osc"). For now it is added to the
output without interacting with the note.

Tables (ref/hybrid.json), with one grid per knob ("grids"):
  AC_PARAMS   over Gate × Comp × Drive
  CORE_PARAMS over Gate × Comp × Drive × level
The level is the equivalent amplitude of a NOTE_F note at the input,
level = env / (C·|pre(NOTE_F)|), with C the fixed value of the envelope
for a sine of amplitude 1 (steady_env); it is interpolated on a
logarithmic scale and clipped to the measured levels.

The core parameters are recomputed every BLOCK samples (at fs); the knobs
are smoothed per block (KNOB_TAU). The oversampling uses linear-phase FIR
half-band filters. Stab is not modeled yet (the oscillator comes later):
it is equivalent to Stab = 0.
"""

import bisect
import json
import math
import os

import fuzz_char as fc
import fuzz_factory_model as ffm

PARAMS_PATH = os.path.join(ffm.SPICE_DIR, "ref", "hybrid.json")
AC_PARAMS = ("fl1", "fl2", "fh1", "fh2", "a0_db")
CORE_PARAMS = ("b0", "vp", "vn", "fp", "r", "tc", "td", "ke", "fe")
LOG_PARAMS = ("fl1", "fl2", "fh1", "fh2", "vp", "vn", "fp", "r", "tc", "td",
              "fe")
NOTE_F = 200.0             # Hz, the characterization note
DC_HZ = 5.0
BLOCK = 32                 # samples (at fs) between parameter recomputations
KNOB_TAU = 0.02            # s, knob smoothing
LEVEL_TAU = 0.005          # s, two poles: smoothing of the level read by
                           # the parameters:
                           # it removes the envelope ripple (2·f0) before
                           # sampling it per block (otherwise it folds and
                           # modulates the note)
C_MARGIN = 1.05           # margin of the clamp bound (Core.bound)
B0_MAX = 10.0              # maximum |b0/V| (Comp fully clockwise threshold)
OSC_FADE = (0.4, 0.5)      # oscillation: fraction of oscillating corners of
                           # the cell where it goes from 0 to full amplitude
LOCK_P = 4.0               # lock: gain drop below l_rel
LOCK_HOLD = 0.03           # V, input level at which the core sees the
                           # locked note (saturated fuzz; 20-50 mV give the
                           # same against ngspice)
HALFBAND_TAPS = 47         # internal oversampling stages (Blackman)
OUTER_TAPS = 111           # stage next to fs (Kaiser): passes up to 20 kHz and
OUTER_BETA = 7.86          # rejects ~80 dB from fs − 20 kHz (H8)


# --- Blocks -----------------------------------------------------------------

def clip(u, vp, vn):
    return vp * math.tanh(u / vp) if u >= 0.0 else vn * math.tanh(u / vn)


def _logcosh(x):
    x = abs(x)
    return x + math.log1p(math.exp(-2.0 * x)) - math.log(2.0)


def clip_integral(u, vp, vn):
    """Antiderivative of clip (0 at u = 0): V²·ln cosh(u/V) on each side."""
    v = vp if u >= 0.0 else vn
    return v * v * _logcosh(u / v)


def clip_slope(u, vp, vn):
    t = math.tanh(u / (vp if u >= 0.0 else vn))
    return 1.0 - t * t


def first_order(kind, fc, fs):
    """Prewarped bilinear 1st-order section: (b0, b1, a1)."""
    k = math.tan(math.pi * min(fc, 0.45 * fs) / fs)
    a1 = (k - 1.0) / (k + 1.0)
    if kind == "lp":
        return k / (1.0 + k), k / (1.0 + k), a1
    return 1.0 / (1.0 + k), -1.0 / (1.0 + k), a1


def pair_coefs(kind, f1, f2, fs):
    """Biquad (b0, b1, b2, a1, a2) = product of two 1st-order sections of
    the same kind ("lp" or "hp"), at f1 and f2."""
    b0, b1, a1 = first_order(kind, f1, fs)
    c0, c1, d1 = first_order(kind, f2, fs)
    return (b0 * c0, b0 * c1 + b1 * c0, b1 * c1, a1 + d1, a1 * d1)


def _z(f, fs):
    return complex(math.cos(2 * math.pi * f / fs), -math.sin(2 * math.pi * f / fs))


def biquad_mag(c, f, fs):
    z = _z(f, fs)
    return abs((c[0] + c[1] * z + c[2] * z * z) / (1.0 + c[3] * z + c[4] * z * z))


def lp1_coefs(fc, fs):
    """Bilinear 1st-order low-pass (prewarped): (b, a1)."""
    b0, _, a1 = first_order("lp", fc, fs)
    return b0, a1


def analog_shape(f, p):
    """Analog |pre(f)| (gain 1 in the passband); p with fl1, fl2, fh1 and
    fh2."""
    s = 1j * f
    h = (s / (s + p["fl1"])) * (s / (s + p["fl2"]))
    return abs(h / ((1.0 + s / p["fh1"]) * (1.0 + s / p["fh2"])))


class Biquad:
    """Biquad in transposed direct form II."""

    def __init__(self):
        self.c = (1.0, 0.0, 0.0, 0.0, 0.0)
        self.s1 = self.s2 = 0.0

    def run(self, x):
        b0, b1, b2, a1, a2 = self.c
        y = b0 * x + self.s1
        self.s1 = b1 * x - a1 * y + self.s2
        self.s2 = b2 * x - a2 * y
        return y


def _bessel_i0(x):
    term = total = 1.0
    for k in range(1, 40):
        term *= (x / (2.0 * k)) ** 2
        total += term
    return total


def halfband_taps(n=HALFBAND_TAPS, beta=None):
    """Linear-phase half-band filter (sinc with a Blackman window, or a
    Kaiser window with that beta), sum 1."""
    mid = (n - 1) // 2
    h = []
    for k in range(n):
        t = k - mid
        sinc = 0.5 if t == 0 else math.sin(math.pi * t / 2) / (math.pi * t)
        if beta is None:
            win = (0.42 - 0.5 * math.cos(2 * math.pi * k / (n - 1)) +
                   0.08 * math.cos(4 * math.pi * k / (n - 1)))
        else:
            win = _bessel_i0(beta * math.sqrt(1.0 - (t / mid) ** 2)) / \
                _bessel_i0(beta)
        h.append(sinc * win)
    total = sum(h)
    return [v / total for v in h]


class Fir:
    def __init__(self, taps):
        self.taps, self.buf = taps, [0.0] * len(taps)

    def run(self, x):
        self.buf.pop()
        self.buf.insert(0, x)
        return sum(a * b for a, b in zip(self.taps, self.buf))


def steady_env(r, ratio):
    """Fixed value of the envelope for a periodic shape r: the one that
    cancels the mean advance, with an attack ratio times faster than the
    release."""
    r = sorted(r)
    prefix = [0.0]
    for v in r:
        prefix.append(prefix[-1] + v)
    n, lo, hi = len(r), 0.0, r[-1]
    for _ in range(40):
        e = 0.5 * (lo + hi)
        k = bisect.bisect_right(r, e)          # r[:k] <= e < r[k:]
        push = (ratio * (prefix[n] - prefix[k] - e * (n - k)) +
                prefix[k] - e * k)
        lo, hi = (e, hi) if push > 0.0 else (lo, e)
    return 0.5 * (lo + hi)


def sine_env(ratio, n=1024):
    """C: fixed value of the envelope for |sin| of amplitude 1."""
    return steady_env([abs(math.sin(2 * math.pi * k / n)) for k in range(n)],
                      ratio)


class Core:
    """Per-sample core (at the internal rate fs): clamp, clipping and
    output filters. Used by FuzzHybrid and steady_note (a single
    implementation)."""

    def __init__(self, fs, adaa=False):
        self.fs, self.adaa = fs, adaa
        self.c = self.x1 = self.lp = self.hp = 0.0
        self.u1, self.f1 = 0.0, 0.0

    def set(self, p, g, a):
        """p: core parameters; g: G; a: amplitude of the note in s."""
        fs = self.fs
        self.g, self.b0, self.vp, self.vn = g, p["b0"], p["vp"], p["vn"]
        self.rest = clip(p["b0"], p["vp"], p["vn"])
        self.theta = p["b0"] + p["r"] * g * max(a, p["a_min"])
        self.kc = 1.0 - math.exp(-1.0 / (p["tc"] * fs))
        self.kd = 1.0 - math.exp(-1.0 / (p["td"] * fs))
        self.lp_b, self.lp_a1 = lp1_coefs(p["fp"], fs)
        hb, _, self.hp_a1 = first_order("hp", p["fe"], fs)
        self.hp_b, self.ke = hb, p["ke"]
        self.f1 = clip_integral(self.u1, self.vp, self.vn)

    def bound(self, amp):
        """Bounds the charge to the one that sustains the signal with the
        current parameters: c ≤ b0 + C_MARGIN·G·amp − θ (amp: amplitude of
        s). Without this, when a note starts the measured level lags, G (the
        one of the low level) is much larger, the clamp overcharges and the
        output stays silent until it discharges (0.1 to 0.3 s). In steady
        state it does not act (c ≈ b0 + G·amp − θ)."""
        top = self.b0 + C_MARGIN * self.g * amp - self.theta
        self.c = min(self.c, max(top, 0.0))

    def _clip(self, u):
        """clip(u), or with 1st-order ADAA: the mean of clip between the
        previous sample and this one, (F(u) − F(u1)) / (u − u1)."""
        if not self.adaa:
            return clip(u, self.vp, self.vn)
        f = clip_integral(u, self.vp, self.vn)
        du = u - self.u1
        if abs(du) > 1e-6 * (1.0 + abs(u)):
            w = (f - self.f1) / du
        else:
            w = clip(0.5 * (u + self.u1), self.vp, self.vn)
        self.u1, self.f1 = u, f
        return w

    def run(self, s):
        """The clamp charges with the negative peaks of s: the core operates
        on −s and the output is inverted back (y = −core(−s)). That side is
        the one that gives ngspice's polarity (phase of H2 ≈ 180° with a
        strong signal); the other one gives the mirrored waveform."""
        u = self.b0 - self.g * s - self.c
        if u > self.theta:
            self.c += self.kc * (u - self.theta)
        self.c -= self.kd * self.c
        w = self._clip(u) - self.rest
        self.lp = self.lp_b * (w + self.x1) - self.lp_a1 * self.lp
        self.hp = self.hp_b * (w - self.x1) - self.hp_a1 * self.hp
        self.x1 = w
        return -(self.lp + self.ke * self.hp)


# --- Tables -----------------------------------------------------------------

def load_params(path=PARAMS_PATH):
    with open(path, encoding="ascii") as f:
        return json.load(f)


def _bracket(grid, v):
    v = min(max(v, grid[0]), grid[-1])
    k = min(max(i for i, g in enumerate(grid) if g <= v), len(grid) - 2)
    return k, (v - grid[k]) / (grid[k + 1] - grid[k])


def _interp(table, idx, log):
    """Multilinear interpolation of a nested table; idx = [(k, t)]."""
    acc = 0.0
    for corner in range(1 << len(idx)):
        w, cell = 1.0, table
        for axis, (k, t) in enumerate(idx):
            bit = (corner >> axis) & 1
            w *= t if bit else 1.0 - t
            cell = cell[k + bit]
        if w:
            acc += w * (math.log(cell) if log else cell)
    return math.exp(acc) if log else acc


def interp_ac(params, key):
    """key = (Gate, Comp, Drive, Stab), like the grids of the tables."""
    idx = [_bracket(g, v) for g, v in zip(params["grids"], key)]
    return {n: _interp(params["ac"][n], idx, n in LOG_PARAMS)
            for n in AC_PARAMS}


def interp_core(params, key, level):
    """Core parameters; the level is interpolated on a logarithmic scale."""
    levels = [math.log(v) for v in params["levels"]]
    idx = [_bracket(g, v) for g, v in zip(params["grids"], key)]
    idx.append(_bracket(levels, math.log(max(level, 1e-12))))
    out = {n: _interp(params["core"][n], idx, n in LOG_PARAMS)
           for n in CORE_PARAMS}
    v = out["vp"] if out["b0"] >= 0.0 else out["vn"]
    out["b0"] = max(min(out["b0"], B0_MAX * v), -B0_MAX * v)
    return out


def point_params(params, key, level):
    """AC + core of the level + a_min: everything steady_note uses; key =
    (Gate, Comp, Drive, Stab)."""
    p = dict(interp_ac(params, key), **interp_core(params, key, level))
    p["a_min"] = params["levels"][0] * analog_shape(NOTE_F, p)
    return p


def small_gain(p):
    """G = A0 / clip'(b0)."""
    return 10.0 ** (p["a0_db"] / 20.0) / clip_slope(p["b0"], p["vp"], p["vn"])


def volume_gain(params, vol):
    """Volume: linear interpolation in amplitude of the measured table."""
    grid, gains = params["grid"], [10.0 ** (g / 20.0)
                                   for g in params["volume_db"]]
    k, t = _bracket(grid, vol)
    return gains[k] + t * (gains[k + 1] - gains[k])


def _blep(t, dt):
    """polyBLEP correction of a unit step (phase t in [0, 1))."""
    if t < dt:
        t /= dt
        return t + t - t * t - 1.0
    if t > 1.0 - dt:
        t = (t - 1.0) / dt
        return t * t + t + t + 1.0
    return 0.0


class Oscillator:
    """Band-limited pulse without DC (polyBLEP): Vpp, frequency and duty
    cycle (fraction of the period at the high level)."""

    def __init__(self, fs):
        self.fs, self.phase = fs, 0.0
        self.set(0.0, 100.0, 0.5)

    def set(self, vpp, freq, duty):
        self.vpp, self.dt = vpp, min(freq / self.fs, 0.25)
        self.duty = min(max(duty, 2.0 * self.dt), 1.0 - 2.0 * self.dt)

    def run(self):
        t, dt, d = self.phase, self.dt, self.duty
        self.phase = (t + dt) % 1.0
        if self.vpp == 0.0:
            return 0.0
        v = (1.0 if t < d else 0.0) + 0.5 * (_blep(t, dt) -
                                             _blep((t - d) % 1.0, dt))
        return self.vpp * (v - d)


def interp_osc(params, stab, gate, comp, drive):
    """(Vpp, frequency, duty cycle) of the oscillator: interpolation
    between the oscillating corners of the cell (log f, Vpp in dB); the
    amplitude goes from 0 to full depending on the fraction of oscillating
    corners (OSC_FADE) and drops linearly to 0 between the first Stab of
    the grid and Stab = 0 (which never oscillates)."""
    t = params["osc"]
    idx = [_bracket(g, v) for g, v in zip(t["grids"],
                                          (stab, gate, comp, drive))]
    acc = [0.0, 0.0, 0.0, 0.0]          # weight, log f, dB, duty
    for corner in range(16):
        w, key = 1.0, []
        for axis, (k, frac) in enumerate(idx):
            bit = (corner >> axis) & 1
            w *= frac if bit else 1.0 - frac
            key.append(k + bit)
        f = t["log_f"][key[0]][key[1]][key[2]][key[3]]
        if w and f is not None:
            cell = (f, t["vpp_db"][key[0]][key[1]][key[2]][key[3]],
                    t["duty"][key[0]][key[1]][key[2]][key[3]])
            acc = [acc[0] + w] + [a + w * c for a, c in zip(acc[1:], cell)]
    if acc[0] == 0.0:
        return 0.0, 100.0, 0.5
    lo, hi = OSC_FADE
    fade = min(max((acc[0] - lo) / (hi - lo), 0.0), 1.0)
    fade *= min(stab / t["grids"][0][0], 1.0)
    return (fade * 10.0 ** (acc[2] / acc[0] / 20.0), math.exp(acc[1] / acc[0]),
            acc[3] / acc[0])


def interp_lock(params, stab, gate, comp, drive):
    """(l_hold, l_rel) of the lock (lock_gain) or None if the table is not
    there. The table stores log(l_rel) quantized to `bits` between log_lo
    and log(LOCK_HOLD) (the top = no lock, gain 1); it is interpolated in
    log over Stab × Gate × Comp × Drive. Between the first Stab of the
    table and Stab = 0 (which never oscillates) it goes in log up to
    LOCK_HOLD, like the oscillator amplitude."""
    t = params.get("lock")
    if t is None:
        return None
    hi = math.log(LOCK_HOLD)
    step = (hi - t["log_lo"]) / ((1 << t["bits"]) - 1)
    sg = t["grids"][0]
    idx = [_bracket(g, v) for g, v in zip(t["grids"],
                                          (stab, gate, comp, drive))]
    acc = _interp(t["q"], idx, False)
    rel = t["log_lo"] + step * acc - hi            # log(l_rel / LOCK_HOLD)
    if stab < sg[0]:
        rel *= max(stab, 0.0) / sg[0]
    return LOCK_HOLD, LOCK_HOLD * math.exp(min(rel, 0.0))

def osc_gate(params, level):
    """The note turns off the oscillation (ngspice: osc_note): gain
    1/sqrt(1 + (level/L0)^(2p)) with global L0 and p."""
    t = params["osc"]
    return 1.0 / math.sqrt(1.0 + (level / t["gate_l0"]) ** (2.0 * t["gate_p"]))


def lock_gain(level, lock):
    """Input gain to the core with the oscillation locked to the note
    (ngspice: osc_lock): between l_rel and l_hold the core sees the note as
    if it had l_hold (it sustains it at the fuzz level); below l_rel the
    gain drops with LOCK_P and the oscillation lets go. lock = (l_hold,
    l_rel) or None (no lock)."""
    if lock is None or level >= lock[0]:
        return 1.0
    l_hold, l_rel = lock
    if level >= l_rel:
        return l_hold / level
    return max(1.0, l_hold / l_rel * (level / l_rel) ** LOCK_P)


# --- Per-sample model -------------------------------------------------------

DEFAULT_KNOBS = {"gate_r": 0.5, "comp_r": 0.5, "drive_x": 0.5, "vol_x": 1.0,
                 "stab_r": 0.0}
KNOB_NAMES = tuple(DEFAULT_KNOBS)


class FuzzHybrid:
    """Per-sample hybrid model; knobs as in fuzz_factory.cir (0..1)."""

    def __init__(self, fs, knobs=None, params=None, os_factor=2, adaa=False,
                 lock="table"):
        """lock: "table" (interp_lock), None (no lock) or a fixed pair
        (l_hold, l_rel) (tests)."""
        self.params = params or load_params()
        self.lock_mode, self.lock, self.g_in = lock, None, 1.0
        self.fs, self.os = fs, os_factor
        fsi = fs * os_factor
        self.pre = (Biquad(), Biquad())
        self.dc_a = math.exp(-2.0 * math.pi * DC_HZ / fsi)
        self.dc_x = self.dc_y = self.env = self.env_m = self.env_s = 0.0
        self.ks = 1.0 - math.exp(-1.0 / (LEVEL_TAU * fs * os_factor))
        self.core = Core(fsi, adaa)
        self.osc = Oscillator(fsi)
        tau_a, tau_r = self.params["tau_a"], self.params["tau_r"]
        self.ka = 1.0 - math.exp(-1.0 / (tau_a * fsi))
        self.kr = 1.0 - math.exp(-1.0 / (tau_r * fsi))
        self.c_sine = sine_env(tau_r / tau_a)
        stages = int(round(math.log2(os_factor)))
        # the stage next to fs (the first going up, the last going down)
        # needs the narrow transition; the internal ones do not
        inner = halfband_taps()
        outer = halfband_taps(OUTER_TAPS, OUTER_BETA)
        self.ups = [Fir(outer if k == 0 else inner) for k in range(stages)]
        self.downs = [Fir(outer if k == stages - 1 else inner)
                      for k in range(stages)]
        self.knob_a = 1.0 - math.exp(-BLOCK / (KNOB_TAU * fs))
        self.knobs = dict(DEFAULT_KNOBS, **(knobs or {}))
        self.target = dict(self.knobs)
        self.count = 0
        self._update_knobs()

    def set_knobs(self, knobs, smooth=True):
        self.target.update(knobs)
        if not smooth:
            self.knobs = dict(self.target)
            self._update_knobs()

    def small_signal_db(self, f):
        """Small-signal response (dB) at f: A0·pre·output·vol, with the
        current parameters (the lowest level if there is no signal)."""
        fsi = self.fs * self.os
        h = (10.0 ** (self.p["a0_db"] / 20.0) * self.vol *
             biquad_mag(self.pre[0].c, f, fsi) *
             biquad_mag(self.pre[1].c, f, fsi) * out_mag(self.p, fsi, f))
        return _db(h)

    def level(self):
        return self.env_s / (self.c_sine * self.norm)

    def _update_knobs(self):
        k, fsi = self.knobs, self.fs * self.os
        self.ac = interp_ac(self.params, self._key())
        self.norm = analog_shape(NOTE_F, self.ac)
        self.vol = volume_gain(self.params, k["vol_x"])
        self.pre[0].c = pair_coefs("hp", self.ac["fl1"], self.ac["fl2"], fsi)
        self.pre[1].c = pair_coefs("lp", self.ac["fh1"], self.ac["fh2"], fsi)
        self.osc_base = interp_osc(self.params, k["stab_r"], k["gate_r"],
                                   k["comp_r"], k["drive_x"])
        self.lock = (interp_lock(self.params, k["stab_r"], k["gate_r"],
                                 k["comp_r"], k["drive_x"])
                     if self.lock_mode == "table" else self.lock_mode)
        self._update_core()

    def _key(self):
        k = self.knobs
        return (k["gate_r"], k["comp_r"], k["drive_x"], k["stab_r"])

    def _update_core(self):
        g = self.g_in = lock_gain(self.level(), self.lock)
        level = g * self.level()
        self.p = dict(self.ac, **interp_core(self.params, self._key(), level))
        self.p["a_min"] = self.params["levels"][0] * self.norm
        self.core.set(self.p, small_gain(self.p),
                      g * self.env_s / self.c_sine)
        self.core.bound(g * self.env / self.c_sine)
        vpp, freq, duty = self.osc_base
        self.osc.set(vpp * osc_gate(self.params, level), freq, duty)

    def _block(self):
        moved = False
        for name in KNOB_NAMES:
            d = self.target[name] - self.knobs[name]
            moved = moved or d != 0.0
            self.knobs[name] = (self.target[name] if abs(d) < 1e-6 else
                                self.knobs[name] + d * self.knob_a)
        if moved:
            self._update_knobs()
        else:
            self._update_core()

    def _core(self, x):
        s = self.pre[1].run(self.pre[0].run(x))
        r = abs(s)
        self.env += (self.ka if r > self.env else self.kr) * (r - self.env)
        self.env_m += self.ks * (self.env - self.env_m)
        self.env_s += self.ks * (self.env_m - self.env_s)
        v = self.core.run(self.g_in * s)
        self.dc_y = v - self.dc_x + self.dc_a * self.dc_y
        self.dc_x = v
        return self.dc_y + self.osc.run()

    def step(self, x):
        if self.count % BLOCK == 0:
            self._block()
        self.count += 1
        xs = [x]
        for f in self.ups:
            xs = [y for v in xs for y in (2.0 * f.run(v), 2.0 * f.run(0.0))]
        ys = [self._core(v) for v in xs]
        for f in self.downs:
            ys = [f.run(v) for v in ys][1::2]
        return self.vol * ys[0]

    def process(self, xs):
        return [self.step(x) for x in xs]


# --- Steady-state note (for the fit) ----------------------------------------

_TABLES = {}


def _tables(n, count):
    if (n, count) not in _TABLES:
        _TABLES[(n, count)] = [
            ([math.cos(2 * math.pi * h * k / n) for k in range(n)],
             [math.sin(2 * math.pi * h * k / n) for k in range(n)])
            for h in range(1, count + 1)]
    return _TABLES[(n, count)]


STEADY_N = 441            # points per period: 88.2 kHz with NOTE_F = 200
STEADY_AITKEN = 4         # Aitken iterations on the charge c
STEADY_SETTLE = 2         # extra periods before the measured one


def steady_note(p, amp, f0=NOTE_F, n=STEADY_N, aitken=STEADY_AITKEN,
                count=8):
    """A sine note with the parameters p fixed (p = AC + core of the note's
    level + a_min), through the same Core as the per-sample model, in
    steady state: the charge c at the end of each period converges to a
    fixed point, accelerated with Aitken (starting from the equilibrium
    with an ideal clamp, peak at θ); then STEADY_SETTLE periods and the
    next one is measured (without the DC blocking). Returns the metrics of
    fuzz_char.coef_metrics (the same ones the characterization measures)."""
    a = amp * analog_shape(f0, p)
    core = Core(n * f0)
    core.set(p, small_gain(p), a)
    tab = _tables(n, count)
    wave = [a * v for v in tab[0][1]]

    def period(c):
        core.c = c
        for v in wave:
            core.run(v)
        return core.c

    c = max(0.0, core.g * a + core.b0 - core.theta)
    for _ in range(aitken):
        c1 = period(c)
        c2 = period(c1)
        den = c2 - 2.0 * c1 + c
        c = c - (c1 - c) ** 2 / den if abs(den) > 1e-12 * (1.0 + abs(c)) else c2
        c = max(c, 0.0)
    core.c = c
    for _ in range(STEADY_SETTLE):
        for v in wave:
            core.run(v)
    w = [core.run(v) for v in wave]
    mean = sum(w) / n
    rms = math.sqrt(sum((x - mean) ** 2 for x in w) / n)
    coefs = [2.0 / n * complex(sum(x * c for x, c in zip(w, cs)),
                               -sum(x * s for x, s in zip(w, sn)))
             for cs, sn in tab]
    return fc.coef_metrics(coefs, rms)


def out_mag(p, fs, f):
    """Digital |lp1(fp) + ke·hp1(fe)| at f (the output stage)."""
    z = _z(f, fs)
    lb, la = lp1_coefs(p["fp"], fs)
    hb, _, ha = first_order("hp", p["fe"], fs)
    return abs(lb * (1.0 + z) / (1.0 + la * z) +
               p["ke"] * hb * (1.0 - z) / (1.0 + ha * z))


def _db(x, floor=1e-9):
    return 20.0 * math.log10(max(x, floor))
