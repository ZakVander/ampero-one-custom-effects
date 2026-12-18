#!/usr/bin/env python3
"""Tone Bender MK III at 4x: the reduced circuit of the light SHARC module
(effects/tone-bender-4x/), in float32 with the SAME ORDER OF OPERATIONS as
the assembly (or in float64 with exact=True).

It is the tb_sharc_model circuit (8x variant) with three changes that make
it cheaper without changing its response (effects/tone-bender-4x/model.md):
- 4x (the first two half-band filters of the Bazz) with Q3 actually
  solved (no Newton iterations from the previous step): the base of Q3
  does not see the exponential current of the B-C junction (only its
  constant leakage), so b3 depends only on (vth, rth) and comes from a
  table per Fuzz knob value (512 points, Hermite); the collector, given
  b3, is closed-form in the active region and in saturation it is two
  Newton steps on the B-C excess current with the inverse w = W(X)
  tabulated.
- The stage 1 emitter loop in closed form (Lambert W: series or table).
- Stage 1 saturation is decided after solving the step without
  saturation (at 4x, deciding with the previous current destabilizes).

The base tables are rebuilt when Fuzz moves by continuation (each point,
three Newton steps from the previous one), one step every BUILD_EVERY
samples (about 280 ms, without muting); when the effect is turned on,
BUILD_FAST steps per sample with the output muted (about 35 ms).

With --data it generates effects/tone-bender-4x/tb4_data.inc.
"""

import math
import struct

import fuzz_sharc_model as fm
import tb_model as tm
import tb_sharc_model as sm
from sharc_sim import sharc_float as f32

FS = sm.FS
OS = 4
FSI = FS * OS
# Half-band filters: the first one shorter than the 8x's (79 coefficients
# instead of 115): flat up to 19 kHz and −78 dB of rejection for everything
# coming from inputs up to 19 kHz; the second one, the 8x's.
STAGES = [sm.hb.halfband_taps(79, 7.6), sm.STAGES[1]]
PARAM_MAX = sm.PARAM_MAX
P_TONE, P_VOLUME, P_FUZZ = sm.P_TONE, sm.P_VOLUME, sm.P_FUZZ
TONE_WORDS, TONE_SEGMENTS = sm.TONE_WORDS, sm.TONE_SEGMENTS
LOG2E, LN2 = sm.LOG2E, sm.LN2

# Q3 base tables (uniform in vth).
NB = 512
VTH_LO, VTH_HI = -12.0, 12.0
BUILD_ITERS = 3          # Newton per point (from the previous point)
BUILD_FIRST = 12         # the first point, from V_START
V_START = -0.3
BUILD_FAST = 4           # steps per sample while the output is muted
BUILD_STEPS = 2 * (BUILD_FIRST + (NB - 1) * BUILD_ITERS)  # total steps
BUILD_EVERY = 4          # with the output active, one step every 4 samples
DV_MAX = 0.05            # limit of the build's Newton step
# Collector.
WTHR, WSAT = -0.2, 0.15  # saturation threshold and initial w
COL_ITERS = 1
X_MIN = 1e-30
# Tables in u' = e + m − 1 (float bits): nodes every 1/SUB of an octave.
SUB = 2
# 2^f for f ∈ [−0.5, 0.5]: degree 4 (relative error 7e-6; the 8x uses 5).
EXP2_C = fm._lsq_poly(lambda f: 2.0 ** f, -0.5, 0.5, 4, fixed0=1.0)
W_LO, W_HI = -34.0, 4.0
W0_LO, W0_HI = -6.0, 14.0
W0_SERIES = 1.0 / 64.0   # below, Lambert W by series


def _bits(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


def _ubits(x):
    """u' = e + m − 1 of a positive float32 (exact in float64)."""
    return _bits(x) / 8388608.0 - 127.0


def _from_u(u):
    e = math.floor(u)
    return 2.0 ** e * (1.0 + (u - e))


# --- Exact functions (float64) to build tables and constants -------------

LEAK = tm.IS / tm.BR + tm.ISC3
_ND, _NF, _NE = tm.ND * tm.VT, tm.NF * tm.VT, tm.NE * tm.VT
_NR, _NC = tm.NR * tm.VT, tm.NC * tm.VT


def _bisect(f, lo, hi, n=80):
    for _ in range(n):
        m = 0.5 * (lo + hi)
        if f(m) > 0:
            hi = m
        else:
            lo = m
    return 0.5 * (lo + hi)


def h_bc(w):
    """B-C excess current of saturated Q3 (X) as a function of
    w = c3 − b3 and its derivative."""
    er, erc = math.exp(w / _NR), math.exp(w / _NC)
    k = tm.IS * (1.0 - w / tm.VAF) + tm.IS / tm.BR
    return er * k + tm.ISC3 * erc, \
        er / _NR * k - er * tm.IS / tm.VAF + tm.ISC3 * erc / _NC


def w_of_x(x):
    """Inverse of h_bc."""
    return _bisect(lambda w: h_bc(w)[0] - x, -3.0, 0.8)


def lambert_w0(y):
    w = math.log1p(y)
    for _ in range(60):
        ew = math.exp(w)
        w -= (w * ew - y) / (ew * (1.0 + w))
    return w


def bit_table(f, dfdx, lo, hi):
    """Rows (f, df/du' on the left, df/du' on the right) in u' from lo to
    hi every 1/SUB (dX/du' = 2^e to the right of an octave node and
    2^(e−1) to its left)."""
    rows = []
    n = int(round((hi - lo) * SUB)) + 1
    for k in range(n):
        u = lo + k / SUB
        x = _from_u(u)
        e = math.floor(u + 1e-12)
        d_r = dfdx(x) * 2.0 ** e
        d_l = dfdx(x) * 2.0 ** (e - 1) if abs(u - e) < 1e-12 else d_r
        rows.append((f(x), d_l, d_r))
    return rows


def coef_table(rows, deriv):
    """Per-interval coefficients of the bit_table cubic Hermite:
    (c0, c1, c2, c3) of the value in s ∈ [0, 1) and, with deriv, (d0, d1,
    d2) of the derivative with respect to u' (times SUB: dX/du' is applied
    separately)."""
    h, out = 1.0 / SUB, []
    for k in range(len(rows) - 1):
        v0, _, d0 = rows[k]
        v1, d1, _ = rows[k + 1]
        e0, e1 = h * d0, h * d1
        a = v1 - v0
        c2 = 3.0 * a - 2.0 * e0 - e1
        c3 = e0 + e1 - 2.0 * a
        row = (v0, e0, c2, c3)
        if deriv:
            row += (SUB * e0, 2.0 * SUB * c2, 3.0 * SUB * c3)
        out.append(row)
    return out


def _t_top(n):
    """Upper limit of t (a bit less than n): int(t) ≤ n − 1."""
    return n * (1.0 - 2.0 ** -20)


class Consts4(sm.Consts):
    """Constants of the 8x variant at 4x plus those of the reduced circuit."""

    def __init__(self):
        super().__init__(fs=FSI)
        self.kap = 1.0 / _NF                  # κ = 1/(NF·VT)
        self.ikap = _NF
        self.kr7p = self.kap * self.r7p       # κ·rs of both loops
        self.krss = self.kap * self.rss
        self.c_i = -tm.ISD + self.a_f + self.a_e + LEAK
        self.leak = LEAK
        self.vth_lo = VTH_LO
        self.hb = (VTH_HI - VTH_LO) / (NB - 1)
        self.ihb = (NB - 1) / (VTH_HI - VTH_LO)
        self.dv_max = DV_MAX
        self.v_start = V_START
        self.wthr, self.wsat, self.x_min = WTHR, WSAT, X_MIN
        self.w0_series = W0_SERIES
        self.c_w4 = 8.0 / 3.0
        self.c_w3 = 1.5
        self.three = 3.0
        self.zero = 0.0
        # t = bits·bka − kb (u' in 1/SUB steps) and the base t = vth·ihb − kb_b
        self.bka = SUB / 8388608.0
        self.kb_w = (127.0 + W_LO) * SUB
        self.kb_w0 = (127.0 + W0_LO) * SUB
        self.tm_w = _t_top(round((W_HI - W_LO) * SUB))
        self.tm_w0 = _t_top(round((W0_HI - W0_LO) * SUB))
        self.kb_b = VTH_LO * self.ihb
        self.tm_b = _t_top(NB - 1)
        self.q_nom = self._q_rest()
        self.w_rows = bit_table(w_of_x, lambda x: 1.0 / h_bc(w_of_x(x))[1],
                                W_LO, W_HI)
        self.w0_rows = bit_table(
            lambert_w0, lambda y: (lambda w: w / (y * (1.0 + w)))(
                lambert_w0(y)), W0_LO, W0_HI)
        self.w_tab = coef_table(self.w_rows, True)
        self.w0_tab = coef_table(self.w0_rows, False)

    def _q_rest(self):
        """Output resistance of stage 1 at rest."""
        ie, m = self.ieo, self.mo
        xg = ie * self.inf
        s = xg * self.r7p + 1.0
        mv = m * self.VAF
        dd = s * mv
        nn = xg * self.ab * mv + ie * s
        return dd / (self.A0 * dd + nn)


class Tables4(sm.Tables):
    """Knobs: fuzz_t with (rf3, gs, 1/(q_nom + rf3)) per value."""

    def __init__(self, consts):
        super().__init__(consts)
        self.fuzz = [(rf3, gs, 1.0 / (consts.q_nom + rf3))
                     for rf3, gs in self.fuzz]


_CONSTS = None


def consts4():
    global _CONSTS
    if _CONSTS is None:
        _CONSTS = Consts4()
        _CONSTS.tables = Tables4(_CONSTS)
    return _CONSTS


class SharcToneBender4:
    """The reduced circuit at 4x in float32 (or float64 with exact=True)."""

    def __init__(self, exact=False):
        self.k = k = consts4()
        self.exact = exact
        self.r = r = (lambda x: x) if exact else f32
        self.c = {n: r(v) for n, v in vars(k).items()
                  if isinstance(v, float)}
        t = k.tables
        self.t_fuzz = [tuple(r(v) for v in row) for row in t.fuzz]
        self.t_tone = [[r(v) for v in row] for row in t.tone]
        self.t_vol = [r(v) for v in t.volume]
        self.w_tab = [tuple(r(v) for v in row) for row in k.w_tab]
        self.w0_tab = [tuple(r(v) for v in row) for row in k.w0_tab]
        self.tab_n = [(0.0, 0.0)] * NB
        self.tab_s = [(0.0, 0.0)] * NB
        self.fuzz = None
        self.valid = False
        self.reset()

    # --- state -----------------------------------------------------------
    def reset(self):
        """Signal rest point; the tables are rebuilt (output muted)."""
        c = self.c
        self.dh1 = self.dh4 = self.dh7 = self.dh2 = 0.0
        self.dh3 = self.dh5 = 0.0
        self.dc12 = self.de2 = self.die = self.ibr = 0.0
        self.v1, self.vb, self.u = c["vo"], c["b3o"], c["uo"]
        self.cascade = sm.hb.Cascade(STAGES, exact=self.exact)
        self.valid = False
        self.bk = self.bi = self.bd = 0
        self.bv = c["v_start"]

    def set_params(self, params):
        """Block knobs (0-255, P_*). Returns the output gain. If Fuzz
        changed, the table build starts over."""
        r = self.r
        p = params[P_FUZZ]
        self.rf3, self.gs, self.irn = self.t_fuzz[p]
        if p != self.fuzz:
            self.fuzz = p
            self.bk = self.bi = 0
        x = r(float(params[P_TONE]) * sm.TONE_SCALE)
        i = min(int(x), TONE_SEGMENTS - 1)
        fr = r(x - float(i))
        lo, hi = self.t_tone[i], self.t_tone[i + 1]
        self.tw = [r(a + r(fr * r(b - a))) for a, b in zip(lo, hi)]
        self.ia = self.recip(self.tw[0])
        return self.t_vol[params[P_VOLUME]]

    def process(self, x, params):
        """x in Ampero units (one block); params = (tone, volume, fuzz)
        from 0 to 255 (P_*)."""
        r = self.r
        out_k = self.set_params(params)
        out = []
        for v in x:
            up = self.cascade.up(v)
            if not self.valid:
                for _ in range(BUILD_FAST):
                    self.build_point()
                block = [0.0] * len(up)
            else:
                self.bd -= 1
                if self.bd <= 0:
                    self.bd = BUILD_EVERY
                    self.build_point()
                block = [self.step(s) for s in up]
            y = self.cascade.down(block)
            out.append(r(out_k * y) if self.valid else 0.0)
            if self.bk >= 2 * NB:
                self.valid = True
        return out

    # --- functions -------------------------------------------------------
    def exp2(self, y):
        """2^y with y clipped (like the 8x's, with the degree-4 EXP2_C)."""
        y = min(max(y, sm.EXP_MIN2), sm.EXP_MAX2)
        if self.exact:
            return 2.0 ** y
        n = fm._round_even(y)
        f = f32(y - f32(float(n)))
        p = fm._horner(EXP2_C, f)
        return fm.from_bits(fm.bits(p) + ((n << 23) & fm.MASK))

    def recip(self, x):
        return 1.0 / x if self.exact else fm.recipf(x)

    def pow2_neg_e(self, x):
        """2^−e with e the exponent of x (dX/du' = 2^e)."""
        if self.exact:
            return 2.0 ** -math.floor(_ubits(x))
        return fm.from_bits((254 - (_bits(x) >> 23)) << 23)

    def coef_lookup(self, tab, kb, tm, x, deriv):
        """Per-interval table in u' (bits of x): value and, with deriv, the
        derivative with respect to x."""
        r, c = self.r, self.c
        b = float(_bits(x)) if self.exact else f32(float(_bits(x)))
        t = min(max(r(r(b * c["bka"]) - c[kb]), 0.0), c[tm])
        k = int(t)
        s = r(t - float(k))
        row = tab[k]
        v = r(row[0] + r(s * r(row[1] + r(s * r(row[2] + r(s * row[3]))))))
        if not deriv:
            return v
        d = r(row[4] + r(s * r(row[5] + r(s * row[6]))))
        return v, r(d * self.pow2_neg_e(x))

    def w_lookup(self, x):
        """w = W(X) y dw/dX."""
        return self.coef_lookup(self.w_tab, "kb_w", "tm_w", x, True)

    # --- base tables -----------------------------------------------------
    def base_current(self, v):
        """Current leaving b3 (Q3 active) and its derivative."""
        r, c = self.r, self.c
        ed = self.exp2(r(v * c["k_d"]))
        ef = self.exp2(r(v * c["k_f"]))
        ee = self.exp2(r(v * c["k_e"]))
        i = r(r(r(r(c["isd"] * ed) - r(c["a_f"] * ef)) -
                r(c["a_e"] * ee)) + c["c_i"])
        di = r(r(r(c["d_d"] * ed) + r(c["d_f"] * ef)) + r(c["d_e"] * ee))
        return i, di

    def build_point(self):
        """One Newton step of the point being built in the base tables
        (tab_n and then tab_s). Each point starts from the previous one and
        takes BUILD_ITERS steps (BUILD_FIRST from V_START in the first of
        each table); bi counts the ones left (0: the point has not started)."""
        if self.bk >= 2 * NB:
            return
        r, c = self.r, self.c
        k = self.bk % NB
        if self.bk < NB:
            tab, rth = self.tab_n, r(c["q_nom"] + self.rf3)
        else:
            tab, rth = self.tab_s, self.rf3
        x = r(c["vth_lo"] + r(float(k) * c["hb"]))
        if self.bi == 0:
            if k == 0:
                self.bv, self.bi = c["v_start"], BUILD_FIRST
            else:
                self.bi = BUILD_ITERS
        v = self.bv
        i, di = self.base_current(v)
        g = r(r(rth * di) + 1.0)
        f = r(r(v - x) + r(rth * i))
        d = self.recip(g)
        dv = min(max(r(f * d), -c["dv_max"]), c["dv_max"])
        self.bv = v = r(v - dv)
        self.bi -= 1
        if self.bi == 0:
            tab[k] = (v, r(d * c["hb"]))
            self.bk += 1

    def base_lookup(self, tab, x, deriv=True):
        """b3 from the table (nodes (v, hb·dv/dvth), Hermite) and dv/dvth."""
        r, c = self.r, self.c
        t = min(max(r(r(x * c["ihb"]) - c["kb_b"]), 0.0), c["tm_b"])
        k = int(t)
        s = r(t - float(k))
        (v0, e0), (v1, e1) = tab[k], tab[k + 1]
        three = c["three"]
        a = r(v1 - v0)
        c2 = r(r(r(a * three) - r(e0 + e0)) - e1)
        c3 = r(r(e0 + e1) - r(a + a))
        v = r(v0 + r(s * r(e0 + r(s * r(c2 + r(s * c3))))))
        if not deriv:
            return v
        dv = r(e0 + r(s * r(r(c2 + c2) + r(s * r(c3 * three)))))
        return v, r(dv * c["ihb"])

    # --- Q3 --------------------------------------------------------------
    def collector(self, v, c0):
        """c3 given b3: closed-form in the active region; saturated, Newton
        on the B-C excess X with w = W(X)."""
        r, c = self.r, self.c
        a, ia = self.tw[0], self.ia
        f = r(c["IS"] * self.exp2(r(v * c["k_f"])))
        s = r(r(c0 - v) + r(a * c["leak"]))
        af = r(a * f)
        wa = r(r(s + af) * self.recip(r(r(af * c["iVAF"]) + 1.0)))
        if wa < c["wthr"]:
            return r(v + wa)
        wc = min(wa, c["wsat"])
        fv = r(f * c["iVAF"])
        x = r(r(f - r(fv * wc)) - r(r(wc - s) * ia))
        x = max(x, c["x_min"])
        kd = r(fv + ia)
        for _ in range(COL_ITERS):
            w, dw = self.w_lookup(x)
            res = r(r(r(x - f) + r(fv * w)) + r(r(w - s) * ia))
            den = r(r(dw * kd) + 1.0)
            xn = max(r(x - r(res * self.recip(den))), c["x_min"])
            dx, x = r(xn - x), xn
        return r(v + r(w + r(dw * dx)))     # w final lineal

    def solve_q3(self, vth, dq, sat):
        """b3: tab_n table with the q correction, or tab_s saturated. The
        collector (c3) is solved once, after deciding stage 1
        saturation."""
        r = self.r
        if sat:
            v = self.base_lookup(self.tab_s, vth, False)
        else:
            v0, dv = self.base_lookup(self.tab_n, vth)
            v = r(v0 - r(r(dq * r(r(vth - v0) * self.irn)) * dv))
        self.vb = v

    def q3_c0(self):
        r, t = self.r, self.tw
        return r(r(r(self.dh3 * t[1]) + t[3]) + r(self.dh5 * t[2]))

    # --- emitter loop ----------------------------------------------------
    def lambert(self, y):
        r, c = self.r, self.c
        if y < c["w0_series"]:
            p = r(c["c_w3"] - r(y * c["c_w4"]))
            p = r(1.0 - r(y * p))
            p = r(1.0 - r(y * p))
            return r(y * p)
        return self.coef_lookup(self.w0_tab, "kb_w0", "tm_w0", y, False)

    def loop1(self, vx, ism, kr):
        """z = rs·ism·e^(κ(vx − z)) in closed form (kr = κ·rs)."""
        r, c = self.r, self.c
        y = r(r(ism * kr) * self.exp2(r(vx * c["k_be1"])))
        return r(self.lambert(y) * c["ikap"])

    # --- step ------------------------------------------------------------
    def step(self, x):
        """One internal sample; x in Ampero units. Returns w [V] (without
        the volume)."""
        r, c = self.r, self.c
        vin = r(x * c["kv"])
        dbeta = r(r(vin * c["kvin"]) + r(r(self.dh1 + self.dh4) * c["kh"]))
        db1p = r(r(c["ab"] * self.dc12) + dbeta)
        m = r(r(r(self.de2 - self.dc12) * c["iVAF"]) + c["mo"])
        ism = r(m * c["IS2"])
        vx = r(r(r(self.dh7 * c["r7p"]) - db1p) + c["vxo"])
        die_p = self.die
        z = self.loop1(vx, ism, c["kr7p"])
        v1 = r(vx - z)
        ie = r(z * c["g7p"])
        die = r(ie - c["ieo"])
        xg = r(ie * c["inf"])
        s = r(r(xg * c["r7p"]) + 1.0)
        mv = r(m * c["VAF"])
        dd = r(s * mv)
        nn = r(r(r(xg * c["ab"]) * mv) + r(ie * s))
        q = r(dd * self.recip(r(r(c["A0"] * dd) + nn)))
        de2 = r(r(self.dh7 - die) * c["r7p"])
        dir3 = max(r(-c["ir3o"]), r(-r(db1p * c["iR3"])))
        acc = r(r(r(die + dir3) + r(c["G4"] * dbeta)) -
                r(self.dh4 + r(c["A0"] * self.dc12)))
        dp = r(r(q * acc) + self.dc12)
        lim_p = r(r(r(self.dh7 - die_p) * c["r7p"]) + c["ksat"])
        h2 = r(self.dh2 * c["iG2"])
        # Not saturated: Q3 with the Thevenin of stage 1.
        vth = r(r(dp - h2) + c["b3o"])
        rth = r(q + self.rf3)
        self.solve_q3(vth, r(q - c["q_nom"]), False)
        dvb = r(vth - self.vb)
        # dc12 = dp − q·dvb/rth ≤ lim_p, without dividing (rth > 0)
        if r(r(dp - lim_p) * rth) <= r(q * dvb):
            ibr = r(dvb * self.recip(rth))
            dc12 = r(dp - r(q * ibr))
            dc12 = min(dc12, r(de2 + c["ksat"]))
            db1 = r(r(c["ab"] * dc12) + dbeta)
        else:
            # Stage 1 saturated: c12 at the limit and the loop with the base.
            dc12 = lim_p
            vth = r(r(dc12 - h2) + c["b3o"])
            self.solve_q3(vth, 0.0, True)
            ibr = r(r(vth - self.vb) * self.gs)
            db10 = r(r(c["ab"] * dc12) + dbeta)
            dir3 = max(r(-c["ir3o"]), r(-r(db10 * c["iR3"])))
            dct = r(r(r(dc12 * c["iR5G4"]) - r(c["G4"] * db10)) +
                    r(self.dh4 + ibr))
            vx = r(r(r(self.dh7 * c["r7p"]) - db10) + c["vxo"])
            vx = r(vx - r(r(r(dir3 - dct) - c["ieo"]) * c["kh"]))
            z = self.loop1(vx, ism, c["krss"])
            v1 = r(vx - z)
            ie = r(z * c["grss"])
            die = r(ie - c["ieo"])
            de2 = r(r(self.dh7 - die) * c["r7p"])
            db1 = r(r(r(r(die + dir3) - dct) * c["kh"]) + db10)
        # c3 given b3 and the collector network (Tone) with u = c3.
        self.u = self.collector(self.vb, self.q3_c0())
        t = self.tw
        du = r(self.u - c["uo"])
        dh3, dh5 = self.dh3, self.dh5
        self.dh3 = r(r(r(du * t[4]) + r(dh3 * t[5])) + r(dh5 * t[6]))
        self.dh5 = r(r(r(du * t[7]) + r(dh3 * t[8])) + r(dh5 * t[9]))
        w = r(r(r(du * t[10]) + r(dh3 * t[11])) + r(dh5 * t[12]))
        # Stage 1 histories.
        self.dh1 = r(r(r(db1 - vin) * c["G1x2"]) - self.dh1)
        self.dh4 = r(r(r(db1 - dc12) * c["G4x2"]) - self.dh4)
        self.dh7 = r(r(de2 * c["G7x2"]) - self.dh7)
        self.dh2 = r(r(ibr + ibr) + self.dh2)
        self.dc12, self.de2, self.die, self.ibr, self.v1 = (dc12, de2, die,
                                                            ibr, v1)
        return w


# --- Data for the assembly (effects/tone-bender-4x/tb4_data.inc) ---------

# Constants in kconst order (DM(K_name,I1), I1 = kconst + KBIAS): the
# first 64 can be read in parallel with a compute.
KCONST = (
    "kv", "kvin", "kh", "ab", "iVAF", "mo", "IS2", "r7p", "vxo", "k_be1",
    "inf", "g7p", "VAF", "A0", "ieo", "iR3", "-ir3o", "G4", "ksat", "iG2",
    "b3o", "rss", "grss", "iR5G4", "uo", "G1x2", "G4x2", "G7x2", "q_nom",
    "kr7p", "krss", "ikap", "one", "two", "three", "IS", "k_f", "leak",
    "wthr", "kb_w0", "x_min", "zero", "bka", "kb_w", "tm_w", "w0_series",
    "c_w3", "c_w4", "ihb", "hb", "tm_w0", "exp_max", "kb_b", "tm_b",
    # building the base tables
    "k_d", "k_e", "isd", "a_f", "a_e", "c_i", "d_d", "d_f", "d_e",
    "dv_max",
    # only in standalone reads (outside −32..31)
    "exp_min", "wsat", "vth_lo", "v_start", "vo")
KBIAS = 32


def kconst_values(fx):
    c = dict(fx.c)
    c["-ir3o"] = -c["ir3o"]
    c["exp_min"], c["exp_max"] = sm.EXP_MIN2, sm.EXP_MAX2
    c["one"], c["two"] = 1.0, 2.0
    return [c[n] for n in KCONST]


def asm_data(fx=None):
    """Text of tb4_data.inc (like tb_sharc_model.asm_data, with the W and
    W0 tables in internal memory and a three-word fuzz_t)."""
    fx = fx or SharcToneBender4()
    eq = []
    for k, taps in enumerate(STAGES):
        c, _, lag = sm.hb.halfband_phases(taps, 1.0)
        n = len(c)
        eq += [(f"HB{k}_N", n), (f"HB{k}_M", 2 * n), (f"HB{k}_LAG", lag),
               (f"HB{k}_BUF", 4 * n), (f"HB{k}_LA", lag + 1),
               (f"HB{k}_ABUF", 2 * (lag + 1))]
    eq += [("P_TONE", P_TONE), ("P_VOLUME", P_VOLUME), ("P_FUZZ", P_FUZZ)]
    eq += [("TONE_WORDS", TONE_WORDS), ("TONE_SEGMENTS", TONE_SEGMENTS),
           ("KWORDS", len(KCONST)), ("KBIAS", KBIAS), ("NB", NB), ("NB2", 2 * NB),
           ("U1_SLIDE", 128), ("U1_LEN", 128 + 13), ("D1_SLIDE", 128),
           ("D1_LEN", 128 + 26),
           ("W_STRIDE", len(fx.w_tab[0])), ("W0_STRIDE", len(fx.w0_tab[0])),
           ("BUILD_ITERS", BUILD_ITERS), ("BUILD_FIRST", BUILD_FIRST),
           ("BUILD_FAST", BUILD_FAST), ("BUILD_EVERY", BUILD_EVERY), ("COL_ITERS", COL_ITERS),
           ("W_N", len(fx.w_tab)), ("W0_N", len(fx.w0_tab))]
    eq += [(sm._name(n), i - KBIAS) for i, n in enumerate(KCONST)]
    out = ["; Generated by: python3 -B tools/tb4_sharc_model.py --data "
           "effects/tone-bender-4x/tb4_data.inc", "; Do not edit by hand.", ""]
    out += [f"        .equ {k}, {v}" for k, v in eq]
    out += ["", "        .data DATA_TABLES"]
    for k, taps in enumerate(STAGES):
        for name, gain in (("up", 2.0), ("dn", 1.0)):
            c, mid, _ = sm.hb.halfband_phases(taps, gain)
            out += sm._floats(f"{name}{k}_c", c + [mid])
    out += sm._floats("exp2_c", EXP2_C)
    out += sm._floats("kconst", kconst_values(fx))
    out += sm._floats("w_t", [v for row in fx.w_tab for v in row], 7)
    out += sm._floats("w0_t", [v for row in fx.w0_tab for v in row], 4)
    out += sm._floats("tone_scale", [sm.TONE_SCALE])
    out += ["", "        .data TABLE_BASE"]
    out += sm._floats("fuzz_t", [v for row in fx.t_fuzz for v in row], 3)
    out += sm._floats("vol_t", fx.t_vol)
    out.append("tone_t:")
    for row in fx.t_tone:
        out += sm._floats(None, row, per_line=TONE_WORDS)
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--data":
        with open(sys.argv[2], "w", encoding="utf-8") as fh:
            fh.write(asm_data())
    else:
        print(__doc__)
