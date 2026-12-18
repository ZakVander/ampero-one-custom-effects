#!/usr/bin/env python3
"""Real-time model of the Tone Bender MK III in float32 for the SHARC.

It is the specification of the assembled module (effects/tone-bender/):
each float operation is rounded like the SHARC (sharc_float) in the order
the assembly executes it, so the module in the simulator has to give
exactly these values. With exact=True the same computations run in
float64 with exact exp, log and 1/x (to separate the effect of rounding).

It is the real-time model of tb_model.ToneBender (fixed Newton
iterations with pnjlim: 2 in the stage 1 loop and 1 in Q3; explicit
stage 1 saturation), reformulated for float32
(effects/tone-bender/model.md):
- The capacitor histories and the accumulating nodes are stored as the
  deviation from the rest point (in float32, h7 ≈ −9 cannot accumulate
  increments of 1e-7; a deviation close to zero can).
- The stage 1 emitter loop is solved in z = rs·ie (the voltage across rs,
  ~50 µV) instead of in v: ie = (vx − v)/rs loses precision in the
  subtraction.
- The linearization of the stage 1 collector comes out with a single
  division.
- The Volume load on the tone network is fixed (R10 + 100k at the
  midpoint: it varies from 311k to 320k): the tone network depends only on
  Tone, with its coefficients in a 256-position table.
- exp with 2^y (exponent by bits and a degree-5 polynomial), log2 and 1/x
  from fuzz_sharc_model (polynomial and magic seed, without RECIPS).
- 8x oversampling with the first three half-band filters of the Bazz
  Fuss.
- Knobs per block from tables (0-255): Fuzz (rf3 and 1/rf3) and Volume
  directly; Tone with 65 rows and linear interpolation (the module image
  has to fit in the place of the original).

With --data it generates effects/tone-bender/tb_data.inc.
"""

import math

import fuzz_sharc_model as fm
import sharc_halfband as hb
import tb_model as tm
from sharc_sim import sharc_float as f32

FS = 44100
OS = 8
FSI = FS * OS
PARAM_MAX = 255
PARAM_NAMES = ("fuzz", "tone", "volume")
VOLTS_PER_UNIT = 0.5               # Ampero scale (like the Bazz)
STAGES = [hb.halfband_taps(115, 8.2), hb.halfband_taps(23, 7.86),
          hb.halfband_taps(15, 7.2)]

LOG2E = 1.0 / math.log(2.0)
LN2 = math.log(2.0)
EXP_MAX2 = f32(tm.EXP_MAX * LOG2E)  # exponent limit (in log2)
EXP_MIN2 = -125.0
EXP2_C = fm._lsq_poly(lambda f: 2.0 ** f, -0.5, 0.5, 5, fixed0=1.0)

# Knobs.
R_Q3 = 7.5e3          # input resistance of Q3 (scale of the curve)
RLW_TONE = tm.R10 + 0.5 * tm.POT + (0.5 * tm.POT * tm.RL /
                                     (0.5 * tm.POT + tm.RL))
OUTPUT_TRIM = 1.0     # physical scale (0.5 V per unit at the input and at
                      # the output): peak of ~1 with Volume at maximum


def fuzz_resistance(k):
    """Fuzz knob (0..1) -> series resistance [Ω]: a curve so that the
    small-signal gain changes evenly in dB (at maximum, 0 Ω)."""
    return R_Q3 * ((1.0 + tm.POT / R_Q3) ** (1.0 - k) - 1.0)


def tone_position(k):
    """Tone knob (0..1, 1 = treble) -> circuit tn (linear)."""
    return 1.0 - k


def volume_position(k):
    """Volume knob (0..1) -> wiper fraction (A curve: 10 % at the
    midpoint)."""
    return (10.0 ** (2.0 * k) - 1.0) / 99.0


def volume_gain(k):
    """Output (Ampero units per volt of w) with Volume at k."""
    vr = volume_position(k)
    rvl = max(vr * tm.POT, tm.RMIN)
    rvl = rvl * tm.RL / (rvl + tm.RL)
    rvh = max((1.0 - vr) * tm.POT, tm.RMIN)
    return OUTPUT_TRIM * rvl / (tm.R10 + rvh + rvl) / VOLTS_PER_UNIT


class Consts:
    """Circuit constants (float64), the rest point and the per-knob
    tables."""

    def __init__(self, fs=FSI):
        ref = tm.ToneBender(fs, rf=0.0, tn=0.5, vr=0.5)
        c = ref.c
        self.ref = ref
        vt = tm.VT
        nf, nr, ne, nd, nc = (tm.NF * vt, tm.NR * vt, tm.NE * vt,
                              tm.ND * vt, tm.NC * vt)
        self.nvt = {"f": nf, "r": nr, "e": ne, "d": nd, "c": nc}
        g1, g4, g7, g2 = ref.G1, ref.G4, ref.G7, ref.G2
        gb = g1 + g4 + 1.0 / ref.rth
        self.G1x2, self.G4x2, self.G7x2 = 2 * g1, 2 * g4, 2 * g7
        self.G4 = g4
        self.kv = VOLTS_PER_UNIT          # x (Ampero) -> vin [V]
        self.kvin = g1 / gb
        self.kh = 1.0 / gb
        self.ab = g4 / gb
        self.r7p = ref.r7p
        self.g7p = 1.0 / ref.r7p
        self.rss = ref.r7p + 1.0 / gb     # loop with stage 1 saturated
        self.grss = 1.0 / self.rss
        self.iVAF = 1.0 / tm.VAF
        self.VAF = tm.VAF
        self.IS2 = c["IS2"]
        self.inf = 1.0 / nf
        self.A0 = 1.0 / tm.R5 + g4 * (1.0 - self.ab)
        self.iR3 = 1.0 / tm.R3
        self.iR5G4 = 1.0 / tm.R5 + g4
        self.iG2 = 1.0 / g2
        # Rest point (float64).
        self.b1o, self.e2o, self.c12o = ref.b1, ref.e2, ref.c12
        self.b3o, self.uo, self.ieo = ref.b3, ref.c3, ref.ie
        self.vo = ref.v
        self.mo = ref.m
        self.vxo = self.vo + ref.r7p * self.ieo
        self.ir3o = -(self.b1o + c["V1"]) / tm.R3
        self.ksat = self.e2o - self.c12o - c["VSAT1"]
        # Exponentes (2^(k·v)).
        self.k_be1 = LOG2E / nf
        self.k_d, self.k_f, self.k_e = LOG2E / nd, -LOG2E / nf, -LOG2E / ne
        self.k_r, self.k_c = LOG2E / nr, LOG2E / nc
        # Q3 (OC44L) y D1.
        isc = c["ISC3"]
        self.a_f, self.a_e = tm.IS / tm.BF, tm.ISE
        self.a_r, self.a_c = tm.IS / tm.BR, isc
        self.a_sum = self.a_f + self.a_e + self.a_r + self.a_c
        self.isd = tm.ISD
        self.d_d, self.d_f = tm.ISD / nd, self.a_f / nf
        self.d_e, self.d_r, self.d_c = self.a_e / ne, self.a_r / nr, isc / nc
        self.IS = tm.IS
        self.is_nf, self.is_nr = tm.IS / nf, tm.IS / nr
        self.is_vaf = tm.IS / tm.VAF
        self.a_rc = self.a_r + self.a_c
        # pnjlim: vcrit, 2·nvt, 1/nvt y nvt·ln 2.
        self.vcrit = {"be": ref.vcrit_be, "bc": ref.vcrit_bc,
                      "d": ref.vcrit_d}

    def tone_words(self, tn):
        """Coefficients of the collector network for tn: a, cm10, cm20,
        c0o (c3 = a·I + c0, c0 = c0o + δh3·cm10 + δh5·cm20) and, with
        u = c3, δh3' = T0·δu + T1·δh3 + T2·δh5, δh5' = T3·δu + T4·δh3 +
        T5·δh5, w = T6·δu + T7·δh3 + T8·δh5."""
        ref = self.ref
        ref.rlw = RLW_TONE
        ref.rtb = max((1 - tn) * tm.POT, tm.RMIN)
        ref.rtt = max(tn * tm.POT, tm.RMIN)
        ref._collector_matrix()
        cm = ref.cm
        a = cm[0][0]
        # Rest current of Q3 and rest c0.
        h3o, h5o = ref.G3 * self.uo, ref.G5 * ref.n6
        c0o = h3o * cm[1][0] + h5o * cm[2][0] + cm[3][0]
        # nudo_k = I·cm0k + h3·cm1k + h5·cm2k + cm3k con I = (u − c0)/a:
        # in deviations, node_k = δu·cm0k/a + δh3·(cm1k − cm0k·cm10/a)
        # + δh5·(cm2k − cm0k·cm20/a).
        def lin(k):
            return (cm[0][k] / a, cm[1][k] - cm[0][k] * cm[1][0] / a,
                    cm[2][k] - cm[0][k] * cm[2][0] / a)
        c3, n6, t1, t3, w = (lin(k) for k in range(5))
        g3x2, g5x2 = 2 * ref.G3, 2 * ref.G5
        h3n = tuple(g3x2 * (x - y) for x, y in zip(c3, t1))
        h5n = tuple(g5x2 * (x - y) for x, y in zip(n6, t3))
        h3n = (h3n[0], h3n[1] - 1.0, h3n[2])
        h5n = (h5n[0], h5n[1], h5n[2] - 1.0)
        # The tb_model histories are G·(v) + i; here they are stored in
        # current units just like there (δh3, δh5).
        return [a, cm[1][0], cm[2][0], c0o] + list(h3n) + list(h5n) + \
            list(w)


TONE_WORDS = 13
Q3_ITERS = 1          # Q3 Newton per step (stage 1 does 2; with 1 in Q3,
                      # against ngspice the level stays within ±0.8 dB)
TONE_SEGMENTS = 64                 # Tone rows: TONE_SEGMENTS + 1
# Order of the module parameters (that of the pedal knobs, from left to
# right; also, that name array is already in the firmware:
# build_firmware --tone-bender takes no space with it).
P_TONE, P_VOLUME, P_FUZZ = 0, 1, 2
TONE_SCALE = f32(TONE_SEGMENTS / PARAM_MAX)


class Tables:
    """Knob tables (float64; the module stores float32)."""

    def __init__(self, consts):
        g2 = 1.0 / consts.ref.G2
        self.fuzz = []
        for p in range(PARAM_MAX + 1):
            rf3 = g2 + max(fuzz_resistance(p / PARAM_MAX), tm.RMIN)
            self.fuzz.append((rf3, 1.0 / rf3))
        self.tone = [consts.tone_words(tone_position(i / TONE_SEGMENTS))
                     for i in range(TONE_SEGMENTS + 1)]
        self.volume = [0.0] + [volume_gain(p / PARAM_MAX)
                               for p in range(1, PARAM_MAX + 1)]


class SharcToneBender:
    """The circuit at 8x in float32 (or float64 with exact=True)."""

    def __init__(self, consts=None, exact=False, fuzz=1.0, tone=0.5):
        self.k = consts or Consts()
        self.exact = exact
        self.r = (lambda x: x) if exact else f32
        k, r = self.k, self.r
        # Constants rounded to float32 (what the module stores).
        self.c = {name: r(val) for name, val in vars(k).items()
                  if isinstance(val, float)}
        self.nvt = {n: r(v) for n, v in k.nvt.items()}
        self.inv = {n: r(1.0 / v) for n, v in k.nvt.items()}
        self.lnk = {n: r(v * LN2) for n, v in k.nvt.items()}
        self.two = {n: r(2.0 * v) for n, v in k.nvt.items()}
        self.vcrit = {n: r(v) for n, v in k.vcrit.items()}
        if not hasattr(k, "tables"):
            k.tables = Tables(k)
        t = k.tables
        self.t_fuzz = [(r(a), r(b)) for a, b in t.fuzz]
        self.t_tone = [[r(v) for v in row] for row in t.tone]
        self.t_vol = [r(v) for v in t.volume]
        self.cascade = hb.Cascade(STAGES, exact=exact)
        self.set_knobs(fuzz, tone)
        self.reset()

    def set_knobs(self, fuzz, tone):
        r = self.r
        rf3 = 1.0 / self.k.ref.G2 + max(fuzz_resistance(fuzz), tm.RMIN)
        self.rf3, self.gs = r(rf3), r(1.0 / rf3)
        self.tw = [r(v) for v in self.k.tone_words(tone_position(tone))]

    def set_params(self, params):
        """Block knobs (0-255): Tone, Volume, Fuzz (P_*). Returns the
        output gain."""
        r = self.r
        self.rf3, self.gs = self.t_fuzz[params[P_FUZZ]]
        x = r(float(params[P_TONE]) * TONE_SCALE)
        i = min(int(x), TONE_SEGMENTS - 1)
        fr = r(x - float(i))
        lo, hi = self.t_tone[i], self.t_tone[i + 1]
        self.tw = [r(a + r(fr * r(b - a))) for a, b in zip(lo, hi)]
        return self.t_vol[params[P_VOLUME]]

    def process(self, x, params):
        """x in Ampero units (one block, one sample per pair);
        params = (tone, volume, fuzz) from 0 to 255 (P_*)."""
        r = self.r
        out_k = self.set_params(params)
        out = []
        for v in x:
            block = [self.step(s) for s in self.cascade.up(v)]
            out.append(r(out_k * self.cascade.down(block)))
        return out

    def reset(self):
        c = self.c
        self.dh1 = self.dh4 = self.dh7 = self.dh2 = 0.0
        self.dh3 = self.dh5 = 0.0
        self.dc12 = self.de2 = self.die = self.ibr = 0.0
        self.v1, self.vb, self.u = c["vo"], c["b3o"], c["uo"]
        self.cascade = hb.Cascade(STAGES, exact=self.exact)

    # --- functions -------------------------------------------------------
    def exp2(self, y):
        """2^y with y clipped (exponent by bits, degree-5 polynomial)."""
        y = min(max(y, EXP_MIN2), EXP_MAX2)
        if self.exact:
            return 2.0 ** y
        n = fm._round_even(y)
        f = f32(y - f32(float(n)))
        p = fm._horner(EXP2_C, f)
        return fm.from_bits(fm.bits(p) + ((n << 23) & fm.MASK))

    def recip(self, x):
        """1/x for x > 0."""
        return 1.0 / x if self.exact else fm.recipf(x)

    def srecip(self, x):
        """Signed 1/x."""
        if self.exact:
            return 1.0 / x
        y = fm.recipf(abs(x))
        return -y if x < 0.0 else y

    def log2(self, x):
        return math.log2(x) if self.exact else fm.log2f(x)

    def pnj(self, vn, vo, j, kind):
        """SPICE pnjlim: new vn, previous vo, j = name of the nvt."""
        r = self.r
        d = r(vn - vo)
        if vn > self.vcrit[kind] and abs(d) > self.two[j]:
            if vo > 0.0:
                arg = r(r(d * self.inv[j]) + 1.0)
                if arg > 0.0:
                    return r(vo + r(self.log2(arg) * self.lnk[j]))
                return self.vcrit[kind]
            return r(self.log2(r(vn * self.inv[j])) * self.lnk[j])
        return vn

    # --- stage 1 ----------------------------------------------------------
    def loop1(self, z, vx, ism, rs):
        """z = rs·f(vx − z) (emitter loop), two Newton iterations with
        pnjlim on v = vx − z."""
        r, c = self.r, self.c
        for _ in range(2):
            v = r(vx - z)
            e = self.exp2(r(v * c["k_be1"]))
            rf = r(r(ism * e) * rs)
            g = r(z - rf)
            dg = r(r(rf * c["inf"]) + 1.0)
            dz = r(g * self.recip(dg))
            zn = r(z - dz)
            vn = r(v + dz)
            vl = self.pnj(vn, v, "f", "be")
            z = zn if vl == vn else r(vx - vl)
        return z

    # --- Q3 ---------------------------------------------------------------
    def solve_q3(self, vth, rth):
        """Base (v) and collector (u) of Q3: 2×2 Newton, Q3_ITERS
        iterations."""
        r, c, t = self.r, self.c, self.tw
        a = t[0]
        c0 = r(r(r(self.dh3 * t[1]) + t[3]) + r(self.dh5 * t[2]))
        v, u = self.vb, self.u
        for _ in range(Q3_ITERS):
            vu = r(u - v)
            ed = self.exp2(r(v * c["k_d"]))
            ef = self.exp2(r(v * c["k_f"]))
            ee = self.exp2(r(v * c["k_e"]))
            er = self.exp2(r(vu * c["k_r"]))
            erc = self.exp2(r(vu * c["k_c"]))
            # currents
            ib = r(r(r(c["a_f"] * ef) + r(c["a_e"] * ee)) +
                   r(r(c["a_r"] * er) + r(c["a_c"] * erc)))
            ib = r(ib - c["a_sum"])
            i = r(r(r(c["isd"] * ed) - c["isd"]) - ib)
            dr = r(r(c["d_r"] * er) + r(c["d_c"] * erc))
            div = r(r(r(c["d_d"] * ed) + r(c["d_f"] * ef)) +
                    r(r(c["d_e"] * ee) + dr))
            early = r(1.0 - r(vu * c["iVAF"]))
            fr = r(ef - er)
            ic = r(r(r(c["IS"] * fr) * early) -
                   r(r(r(c["a_r"] * er) + r(c["a_c"] * erc)) - c["a_rc"]))
            sl = r(r(c["is_nr"] * er) - r(c["is_nf"] * ef))
            fv = r(c["is_vaf"] * fr)
            dic_v = r(r(r(sl * early) + fv) + dr)
            dic_u = r(r(r(c["is_nr"] * er) * early) + r(fv + dr))  # −dic/du
            # system
            f1 = r(r(v - vth) + r(rth * i))
            f2 = r(r(u - r(a * ic)) - c0)
            j11 = r(r(rth * div) + 1.0)
            j12 = r(rth * dr)                  # −j12 of the model
            j21 = r(a * dic_v)                 # −j21
            j22 = r(r(a * dic_u) + 1.0)
            det = r(r(j11 * j22) - r(j12 * j21))
            rd = self.srecip(det)
            dv = r(r(r(f1 * j22) + r(f2 * j12)) * rd)
            du = r(r(r(j11 * f2) + r(j21 * f1)) * rd)
            vn = self.pnj(r(v - dv), v, "d", "d")
            vn = -self.pnj(-vn, -v, "f", "be")
            wn = self.pnj(r(r(u - du) - vn), vu, "r", "bc")
            v, u = vn, r(vn + wn)
        self.vb, self.u = v, u

    # --- step -------------------------------------------------------------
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
        z = self.loop1(r(vx - self.v1), vx, ism, c["r7p"])
        v1 = r(vx - z)
        ie = r(z * c["g7p"])
        die = r(ie - c["ieo"])
        # q = 1/a: a = A0 + N/D with D = s·m·VAF and N = x·ab·m·VAF + ie·s.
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
        sat = r(dp - r(q * self.ibr)) > lim_p
        if not sat:
            vth = r(r(dp - r(self.dh2 * c["iG2"])) + c["b3o"])
            rth = r(q + self.rf3)
            self.solve_q3(vth, rth)
            ibr = r(r(vth - self.vb) * self.recip(rth))
            dc12 = r(dp - r(q * ibr))
            dc12 = min(dc12, r(de2 + c["ksat"]))
            db1 = r(r(c["ab"] * dc12) + dbeta)
        else:
            dc12 = lim_p
            vth = r(r(dc12 - r(self.dh2 * c["iG2"])) + c["b3o"])
            self.solve_q3(vth, self.rf3)
            ibr = r(r(vth - self.vb) * self.gs)
            db10 = r(r(c["ab"] * dc12) + dbeta)
            dir3 = max(r(-c["ir3o"]), r(-r(db10 * c["iR3"])))
            dct = r(r(r(dc12 * c["iR5G4"]) - r(c["G4"] * db10)) +
                    r(self.dh4 + ibr))
            vx = r(r(r(self.dh7 * c["r7p"]) - db10) + c["vxo"])
            vx = r(vx - r(r(r(dir3 - dct) - c["ieo"]) * c["kh"]))
            z = self.loop1(r(vx - self.v1), vx, ism, c["rss"])
            v1 = r(vx - z)
            ie = r(z * c["grss"])
            die = r(ie - c["ieo"])
            de2 = r(r(self.dh7 - die) * c["r7p"])
            db1 = r(r(r(r(die + dir3) - dct) * c["kh"]) + db10)
        # Collector network (Tone) with u = c3.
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


class ReferenceToneBender:
    """The same effect in float64 from tb_model (fixed iterations, the
    real Volume load on the tone): same filters and knobs."""

    def __init__(self):
        self.m = None
        self.cascade = hb.Cascade(STAGES, exact=True)

    def process(self, x, params):
        fz, vol, tn = (params[k] / PARAM_MAX
                       for k in (P_FUZZ, P_VOLUME, P_TONE))
        rf = fuzz_resistance(fz) / tm.POT
        vr = volume_position(vol)
        if self.m is None:
            self.m = tm.ToneBender(FSI, rf, tone_position(tn), vr,
                                   iters=Q3_ITERS)
            self.m.iters1 = 2
        else:
            self.m.set_knobs(rf, tone_position(tn), vr)
        k = OUTPUT_TRIM / VOLTS_PER_UNIT if params[P_VOLUME] else 0.0
        return [k * self.cascade.down([self.m.step(VOLTS_PER_UNIT * s)
                                       for s in self.cascade.up(v)])
                for v in x]


# --- Data for the assembly (effects/tone-bender/tb_data.inc) -------------

# Constants in the order of the kconst area (the module reads them with
# DM(K_name,I1), I1 = kconst + KBIAS). Those the model uses negated are
# stored negated (the negation is exact).
KCONST = (
    "kv", "kvin", "kh", "ab", "iVAF", "mo", "IS2", "r7p", "vxo", "k_be1",
    "inf", "g7p", "VAF", "A0", "ieo", "iR3", "-ir3o", "G4", "ksat", "iG2",
    "b3o", "rss", "grss", "iR5G4", "uo", "G1x2", "G4x2", "G7x2",
    "k_d", "k_f", "k_e", "k_r", "k_c", "a_f", "a_e", "a_r", "a_c", "a_sum",
    "isd", "d_d", "d_f", "d_e", "d_r", "d_c", "IS", "a_rc", "is_nr",
    "is_nf", "is_vaf", "vo", "exp_min", "exp_max", "one", "two",
    # pnjlim per junction (pj_be, pj_d, pj_bc): vcrit, 2·nvt, 1/nvt, nvt·ln 2
    "vcrit_be", "two_f", "inv_f", "lnk_f",
    "vcrit_d", "two_d", "inv_d", "lnk_d",
    "vcrit_bc", "two_r", "inv_r", "lnk_r")
PNJ_BLOCKS = ("pj_be", "pj_d", "pj_bc")
KBIAS = 32


def kconst_values(fx):
    """KCONST values (float32) of a SharcToneBender."""
    c = dict(fx.c)
    c["-ir3o"] = -c["ir3o"]
    for kind in ("be", "bc", "d"):
        c["vcrit_" + kind] = fx.vcrit[kind]
    for j in ("f", "r", "d"):
        c["two_" + j], c["inv_" + j], c["lnk_" + j] = (fx.two[j], fx.inv[j],
                                                        fx.lnk[j])
    c["exp_min"], c["exp_max"] = EXP_MIN2, EXP_MAX2
    c["one"], c["two"] = 1.0, 2.0
    return [c[name] for name in KCONST]


def _f(v):
    return repr(float(v))


def _floats(label, values, per_line=4):
    lines = [f"{label}:"] if label else []
    for k in range(0, len(values), per_line):
        lines.append("        .float " +
                     ", ".join(_f(v) for v in values[k:k + per_line]))
    return lines


def _name(n):
    return "K_" + n.replace("-", "m")


def asm_data(fx=None):
    """Text of tb_data.inc: sizes and offsets (.equ); in DATA_TABLES
    (internal memory) the coefficients of the half-band filters, of exp2
    and log2 and the constants; in TABLE_BASE (SDRAM) the knob tables."""
    fx = fx or SharcToneBender()
    eq = []
    for k, taps in enumerate(STAGES):
        c, _, lag = hb.halfband_phases(taps, 1.0)
        n = len(c)
        eq += [(f"HB{k}_N", n), (f"HB{k}_M", 2 * n), (f"HB{k}_LAG", lag),
               (f"HB{k}_BUF", 4 * n), (f"HB{k}_LA", lag + 1),
               (f"HB{k}_ABUF", 2 * (lag + 1))]
    eq += [("P_TONE", P_TONE), ("P_VOLUME", P_VOLUME), ("P_FUZZ", P_FUZZ)]
    eq += [("TONE_WORDS", TONE_WORDS), ("TONE_SEGMENTS", TONE_SEGMENTS),
           ("KWORDS", len(KCONST)), ("KBIAS", KBIAS)]
    eq += [(_name(n), i - KBIAS) for i, n in enumerate(KCONST)]
    out = ["; Generated by: python3 -B tools/tb_sharc_model.py --data "
           "effects/tone-bender/tb_data.inc", "; Do not edit by hand.", ""]
    out += [f"        .equ {k}, {v}" for k, v in eq]
    out += ["", "        .data DATA_TABLES"]
    for k, taps in enumerate(STAGES):
        for name, gain in (("up", 2.0), ("dn", 1.0)):
            c, mid, _ = hb.halfband_phases(taps, gain)
            out += _floats(f"{name}{k}_c", c + [mid])
    out += _floats("exp2_c", EXP2_C)
    out += _floats("log2_c", fm.LOG2_C)
    k = kconst_values(fx)
    npj = 4 * len(PNJ_BLOCKS)
    out += _floats("kconst", k[:-npj])
    for i, label in enumerate(PNJ_BLOCKS):
        out += _floats(label, k[len(k) - npj + 4 * i:][:4])
    out += _floats("tone_scale", [TONE_SCALE])
    out += ["", "        .data TABLE_BASE"]
    out += _floats("fuzz_t", [v for pair in fx.t_fuzz for v in pair])
    out += _floats("vol_t", fx.t_vol)
    out.append("tone_t:")
    for row in fx.t_tone:
        out += _floats(None, row, per_line=TONE_WORDS)
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--data":
        with open(sys.argv[2], "w", encoding="utf-8") as fh:
            fh.write(asm_data())
