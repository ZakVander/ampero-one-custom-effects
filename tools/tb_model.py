#!/usr/bin/env python3
"""Model of the Tone Bender MK III (float64, pure Python).

It has the structure of the real-time model (effects/tone-bender/
model.md) and is compared against ngspice (tools/tb_ref.py):

- Stage 1 (Q1+Q2): Q1 carries almost only the current of R3, so its V_EB
  is constant (V1); the current of Q2 is exponential in
  V = e2 − b1 − V1, with the Early effect (VAF). The emitter loop
  (C7 ‖ R4) is solved in one variable (Newton); the collector dependence
  (C4 and Early) is linearized around the previous step. Saturation: c12
  does not go past e2 − VSAT1.
- C2 / Fuzz / Q3 base node: one unknown (b3) with D1 and the base of Q3
  (Gummel-Poon with the B-C junction reverse-biased: constant leakage).
- Q3 collector, tone and volume: linear, with saturation (c3 does not go
  past −VSAT3).

Trapezoidal rule with step T. Voltages relative to ground (−9 V rail).
"""

import math

K_B, Q_E = 1.380649e-23, 1.602176634e-19
TEMP = 273.15 + 22.8
VT = K_B * TEMP / Q_E

VEE = -9.0
R1, R2, R3, R4, R5 = 47e3, 220e3, 10e3, 3.3e3, 10e3
R6, R7, R8, R9, R10 = 10e3, 18e3, 10e3, 10e3, 220e3
C1, C2, C3, C4, C5, C7 = 0.1e-6, 0.22e-6, 2.2e-9, 220e-12, 0.1e-6, 10e-6
POT = 100e3
RL = 1e6
RMIN = 1.0

# OC44 (Holmes et al., DAFx-17); Q3 with ISC = 1.12u (OC44L).
IS, BF, BR, NF, NR = 1.423e-6, 307.0, 20.27, 1.022, 1.025
ISE, NE, VAF = 30.54e-9, 1.316, 8.167
NC = 1.258
ISC3 = 1.12e-6
# D1 (1N270)
ISD, ND = 200e-9, 1.3
# Model constants (fitted to ngspice in tb_fit.py)
V1 = 0.1148         # V_EB of Q1 at rest
IB1 = 0.99e-6       # base current of Q1 (constant) through R1 ‖ R2
IS2 = 1.371e-6      # effective IS of Q2 (ngspice operating point)
VSAT1 = 0.10        # saturation of stage 1
VSAT3 = 0.012       # saturation of Q3
EXP_MAX = 40.0


def _exp(x):
    return math.exp(min(x, EXP_MAX))


class ToneBender:
    """Complete circuit; step(vin) returns the voltage at the Volume
    wiper. Knobs: rf (fraction of Fuzz in series, 0 = maximum fuzz),
    tn (0 = treble, 1 = bass), vr (Volume, lower fraction)."""

    def __init__(self, fs, rf=0.0, tn=0.5, vr=1.0, consts=None, iters=None):
        """iters = None: Newton until convergence (reference). With an
        integer: that fixed number of iterations per step from the previous
        step and explicit stage 1 saturation (real time)."""
        self.iters = iters
        self.iters1 = None                      # stage 1 (None = iters)
        self.q3_vsat = None                     # Q3 in 2D (reference)
        # With fixed iterations, SPICE junction limiting (pnjlim) instead
        # of fixed limits: it lets the edges through (c3 jumps 4 V).
        self.pnj = iters is not None
        self.vcrit_d = ND * VT * math.log(ND * VT / (math.sqrt(2) * ISD))
        self.vcrit_be = NF * VT * math.log(NF * VT / (math.sqrt(2) * IS))
        self.vcrit_bc = NR * VT * math.log(NR * VT / (math.sqrt(2) * IS))
        self.sat3 = False
        self.lim_v, self.lim_u = 0.05, 0.2      # Newton step limits
        self.T = 1.0 / fs
        self.c = {"V1": V1, "VSAT1": VSAT1, "VSAT3": VSAT3, "ISC3": ISC3,
                  "IS2": IS2, "IB1": IB1}
        if consts:
            self.c.update(consts)
        g = lambda cap: 2.0 * cap / self.T
        self.G1, self.G2, self.G3 = g(C1), g(C2), g(C3)
        self.G4, self.G5, self.G7 = g(C4), g(C5), g(C7)
        self.rth = R1 * R2 / (R1 + R2)
        self.vth = VEE * R1 / (R1 + R2) + self.rth * self.c["IB1"]
        self.r7p = 1.0 / (self.G7 + 1.0 / R4)
        self.set_knobs(rf, tn, vr)
        self.reset()

    # --- devices -------------------------------------------------------
    def stage1_current(self, v, m):
        """Emitter current of Q2 for V = e2 − b1 − V1 and Early factor
        m."""
        return self.c["IS2"] * m * _exp(v / (NF * VT))

    def b3_current(self, v, c3):
        """Current leaving node b3 through D1 and the base of Q3 (with the
        B-C junction: forward-biased when Q3 saturates; c3 of the previous
        step) and its derivative with respect to b3."""
        ed = _exp(v / (ND * VT))
        ef = _exp(-v / (NF * VT))
        ee = _exp(-v / (NE * VT))
        er = _exp((c3 - v) / (NR * VT))
        erc = _exp((c3 - v) / (NC * VT))
        # Base current of the PNP (leaves the base toward the node).
        ib = IS / BF * (ef - 1) + ISE * (ee - 1) + IS / BR * (er - 1) + \
            self.c["ISC3"] * (erc - 1)
        i = ISD * (ed - 1) - ib
        di = ISD * ed / (ND * VT) + IS / BF * ef / (NF * VT) + \
            ISE * ee / (NE * VT) + IS / BR * er / (NR * VT) + \
            self.c["ISC3"] * erc / (NC * VT)
        return i, di

    def q3_collector(self, v, c3):
        """Collector current of Q3 (leaves toward c3), with Early."""
        vcb = c3 - v
        er = _exp(vcb / (NR * VT))
        erc = _exp(vcb / (NC * VT))
        early = 1.0 - vcb / VAF
        return IS * (_exp(-v / (NF * VT)) - er) * early - \
            IS / BR * (er - 1) - self.c["ISC3"] * (erc - 1)

    # --- knobs ----------------------------------------------------------
    def set_knobs(self, rf, tn, vr):
        self.rf, self.tn, self.vr = rf, tn, vr
        self.rfz = max(rf * POT, RMIN)
        self.gs = 1.0 / (1.0 / self.G2 + self.rfz)
        rvl = max(vr * POT, RMIN)
        rvl = rvl * RL / (rvl + RL)
        rvh = max((1 - vr) * POT, RMIN)
        self.rlw = R10 + rvh + rvl
        self.kout = rvl / self.rlw
        self.rtb = max((1 - tn) * POT, RMIN)
        self.rtt = max(tn * POT, RMIN)
        self._collector_matrix()

    def _collector_matrix(self):
        """Linear network of the Q3 collector: unknowns (c3, n6, t1, t3,
        w); sources: I (collector), h3, h5 and the constant. Stores the
        solution as a linear combination of the sources."""
        g7, g6, g8, g9 = 1 / R7, 1 / R6, 1 / R8, 1 / R9
        gtt, gtb, glw = 1 / self.rtt, 1 / self.rtb, 1 / self.rlw
        G3, G5 = self.G3, self.G5
        a = [[g7 + G3, -g7, -G3, 0, 0],
             [-g7, g7 + g6 + g8 + G5, 0, -G5, 0],
             [-G3, 0, G3 + gtt + g9, 0, -gtt],
             [0, -G5, 0, G5 + gtb, -gtb],
             [0, 0, -gtt, -gtb, gtt + gtb + glw]]
        # Sources per column: I enters c3; h3: +h3 at c3, −h3 at t1;
        # h5: +h5 at n6, −h5 at t3; constant: VEE·g6 at n6.
        srcs = [[1, 0, 0, 0, 0], [1, 0, -1, 0, 0], [0, 1, 0, -1, 0],
                [0, VEE * g6, 0, 0, 0]]
        self.cm = [_solve(a, s) for s in srcs]   # cm[k][node]

    # --- state ----------------------------------------------------------
    def reset(self):
        """DC operating point (capacitors open)."""
        c = self.c
        b1 = self.vth
        e2, c12, ie = -1.29, -3.67, 0.39e-3
        for _ in range(200):
            m = 1 + (e2 - c12) / VAF
            # e2 = −R4·ie, ie = f(e2 − b1 − V1)
            v = e2 - b1 - c["V1"]
            for _ in range(50):
                f = self.stage1_current(v, m)
                gfun = v - (-R4 * f - b1 - c["V1"])
                dg = 1 + R4 * f / (NF * VT)
                v -= gfun / dg
            ie = self.stage1_current(v, m)
            e2 = -R4 * ie
            ir3 = max(0.0, -(b1 + c["V1"]) / R3)
            c12 = VEE + R5 * (ie + ir3)
        # b3: C2 open
        b3 = -0.1
        c3 = -2.0
        for _ in range(100):
            for _ in range(50):
                i, di = self.b3_current(b3, c3)
                b3 -= i / di
            ic = self.q3_collector(b3, c3)
            n6 = (VEE / R6 + ic) / (1 / R6 + 1 / R8)
            c3 = n6 + R7 * ic
        self.b1, self.e2, self.c12, self.b3, self.c3 = b1, e2, c12, b3, c3
        self.ie, self.m = ie, 1 + (e2 - c12) / VAF
        self.ibr = 0.0
        self.v = e2 - b1 - c["V1"]
        # Histories with zero current: h = G·v
        self.h1 = self.G1 * (b1 - 0.0)
        self.h4 = self.G4 * (b1 - c12)
        self.h7 = self.G7 * e2
        self.h2 = self.G2 * (c12 - b3)
        self.h3 = self.G3 * c3           # t1 = t3 = w = 0 en DC
        self.h5 = self.G5 * n6
        self.n6 = n6

    # --- step -----------------------------------------------------------
    def step(self, vin):
        c = self.c
        G1, G4 = self.G1, self.G4
        gb = G1 + G4 + 1.0 / self.rth
        beta_b = (G1 * vin + self.h1 + self.h4 + self.vth / self.rth) / gb
        alpha_b = G4 / gb
        c12p = self.c12
        b1p = alpha_b * c12p + beta_b
        m = 1 + (self.e2 - c12p) / VAF
        # Emitter loop: v = h7·r7p − ie·r7p − b1 − V1
        vx = self.h7 * self.r7p - b1p - c["V1"]
        v = self._loop(self.v, vx, self.r7p, m)
        ie = (vx - v) / self.r7p
        gm = ie / (NF * VT) / (1 + self.r7p * ie / (NF * VT))
        e2 = (self.h7 - ie) * self.r7p
        # Linearization in c12: ie ≈ ie0 + d·(c12 − c12p)
        ifree = ie / m
        d = -gm * alpha_b - ifree / VAF
        ir3 = max(0.0, -(b1p + c["V1"]) / R3)
        # c12: I + (VEE − c12)/R5 − G4(c12 − b1) − h4 − i_br = 0,
        # b1 = alpha_b·c12 + beta_b, I = ie0 + ir3 + d·(c12 − c12p)
        ic0 = ie + ir3 - d * c12p
        a = 1.0 / R5 + G4 * (1 - alpha_b) - d
        p = (ic0 + VEE / R5 + G4 * beta_b - self.h4) / a
        q = 1.0 / a
        # c12 = p − q·i_br; b3 = c12 − i_br/gs − h2/G2
        vth3 = p - self.h2 / self.G2
        rth3 = q + 1.0 / self.gs
        c12max = e2 - c["VSAT1"]
        if self.iters is not None and p - q * self.ibr > \
                (self.h7 - self.ie) * self.r7p - c["VSAT1"]:
            ie, e2, c12, b1, b3, ibr, v = self._saturated_rt(
                m, alpha_b, beta_b, gb)
        else:
            b3, ibr = self._solve_b3(vth3, rth3)
            c12 = p - q * ibr
            b1 = alpha_b * c12 + beta_b
            if c12 > c12max:
                if self.iters is None:
                    ie, e2, c12, b1, b3, ibr, v = self._saturated(
                        ie, m, alpha_b, beta_b, gb)
                else:
                    c12 = c12max
                    b1 = alpha_b * c12 + beta_b
        # Collector network with the Q3 current solved together with b3
        cm = self.cm
        ic3 = self._q3[1]
        lin = [self.h3 * cm[1][k] + self.h5 * cm[2][k] + cm[3][k]
               for k in range(5)]
        nodes = [ic3 * cm[0][k] + lin[k] for k in range(5)]
        c3, n6, t1, t3, w = nodes
        # Histories
        self.h1 = 2 * G1 * (b1 - vin) - self.h1
        self.h4 = 2 * G4 * (b1 - c12) - self.h4
        self.h7 = 2 * self.G7 * e2 - self.h7
        vc2 = (ibr + self.h2) / self.G2
        self.h2 = 2 * self.G2 * vc2 - self.h2
        self.h3 = 2 * self.G3 * (c3 - t1) - self.h3
        self.h5 = 2 * self.G5 * (n6 - t3) - self.h5
        self.b1, self.e2, self.c12, self.b3, self.c3 = b1, e2, c12, b3, c3
        self.n6, self.v, self.ie, self.ibr = n6, v, ie, ibr
        return w * self.kout

    def _loop(self, v, vx, rs, m):
        """v = vx − rs·f(v) (stage 1 emitter loop), Newton from v."""
        n = self.iters1 or self.iters or 60
        for _ in range(n):
            f = self.stage1_current(v, m)
            gfun = v - vx + rs * f
            dg = 1 + rs * f / (NF * VT)
            dv = gfun / dg
            if self.pnj:
                v = _pnjlim(v - dv, v, NF * VT, self.vcrit_be)
            else:
                v -= max(-self.lim_v, min(self.lim_v, dv))
            if self.iters is None and abs(dv) < 1e-12:
                break
        return v

    def _saturated_rt(self, m, alpha_b, beta_b, gb):
        """Stage 1 saturated, explicit: c12 = e2 − VSAT1 with e2 from the
        previous emitter current; b3 with c12 fixed; then the emitter
        current with the C1 charge (one variable)."""
        c = self.c
        c12 = (self.h7 - self.ie) * self.r7p - c["VSAT1"]
        b3, ibr = self._solve_b3(c12 - self.h2 / self.G2, 1.0 / self.gs)
        b10 = alpha_b * c12 + beta_b
        ir3 = max(0.0, -(b10 + c["V1"]) / R3)
        ictot = (c12 - VEE) / R5 + self.G4 * (c12 - b10) + self.h4 + ibr
        rs = self.r7p + 1.0 / gb
        vx = self.h7 * self.r7p - b10 - c["V1"] - (ir3 - ictot) / gb
        v = self._loop(self.v, vx, rs, m)
        ie = (vx - v) / rs
        e2 = (self.h7 - ie) * self.r7p
        b1 = b10 + (ie + ir3 - ictot) / gb
        return ie, e2, c12, b1, b3, ibr, v

    def _saturated(self, ie0, m, alpha_b, beta_b, gb):
        """Stage 1 saturated: c12 = e2 − VSAT1 and whatever the emitter
        current does not deliver to the collector leaves through the base
        toward b1 (charging C1). Secant on the emitter current."""
        c = self.c

        def solve(ie):
            e2 = (self.h7 - ie) * self.r7p
            c12 = e2 - c["VSAT1"]
            b3, ibr = self._solve_b3(c12 - self.h2 / self.G2, 1.0 / self.gs)
            b10 = alpha_b * c12 + beta_b
            ir3 = max(0.0, -(b10 + c["V1"]) / R3)
            ictot = (c12 - VEE) / R5 + self.G4 * (c12 - b10) + self.h4 + ibr
            b1 = b10 + (ie + ir3 - ictot) / gb
            v = e2 - b1 - c["V1"]
            return ie - self.stage1_current(v, m), (ie, e2, c12, b1, b3,
                                                    ibr, v)

        x0, x1 = ie0, ie0 * 0.9
        r0, st = solve(x0)
        r1, st = solve(x1)
        for _ in range(60):
            if r1 == r0:
                break
            x2 = x1 - r1 * (x1 - x0) / (r1 - r0)
            x0, r0 = x1, r1
            x1 = max(x2, 0.0)
            r1, st = solve(x1)
            if abs(x1 - x0) < 1e-13:
                break
        return st

    def _solve_b3(self, vth, rth):
        if self.q3_vsat is not None:
            return self._solve_b3_1d(vth, rth)
        return self._solve_b3_2d(vth, rth)

    def _solve_b3_1d(self, vth, rth):
        """Q3 in two one-variable modes: active (B-C junction reverse
        biased: constant leakage; c3 comes from the linear network) or
        saturated (c3 fixed at −q3_vsat; the B-C junction conducts
        according to b3). Mode of the previous step; if the active one
        gives c3 > −q3_vsat it switches to saturated."""
        cm = self.cm
        a = cm[0][0]
        c0 = self.h3 * cm[1][0] + self.h5 * cm[2][0] + cm[3][0]
        us = -self.q3_vsat
        for sat in ((self.sat3, not self.sat3) if self.iters is None
                    else (self.sat3,)):
            uref = us if sat else -5.0
            v = self.b3
            for _ in range(self.iters or 80):
                i, di = self.b3_current(v, uref)
                gfun = v - vth + rth * i
                dv = gfun / (1 + rth * di)
                v -= max(-self.lim_v, min(self.lim_v, dv))
                if self.iters is None and abs(dv) < 1e-12:
                    break
            if sat:
                u, ok = us, True
                ic = (us - c0) / a
                # it stays saturated if the current the network asks for
                # is smaller than what the transistor can give
                ok = ic <= self.q3_collector(v, -5.0)
            else:
                ic = self.q3_collector(v, -5.0)
                u = a * ic + c0
                ok = u <= us
            if ok:
                break
        self.sat3 = sat if ok else (not sat)
        self._q3 = (u, ic)
        return v, (vth - v) / rth

    def _solve_b3_2d(self, vth, rth):
        """Base and collector of Q3 together (2×2 Newton): b3 = vth −
        rth·i(b3, c3) and c3 = a·I_C(b3, c3) + c0 (linear collector
        network). Returns (b3, branch current, c3, I_C)."""
        cm = self.cm
        a = cm[0][0]
        c0 = self.h3 * cm[1][0] + self.h5 * cm[2][0] + cm[3][0]
        v, u = self.b3, self.c3
        isc = self.c["ISC3"]
        for _ in range(self.iters or 80):
            ed = _exp(v / (ND * VT))
            ef = _exp(-v / (NF * VT))
            ee = _exp(-v / (NE * VT))
            er = _exp((u - v) / (NR * VT))
            erc = _exp((u - v) / (NC * VT))
            ib = IS / BF * (ef - 1) + ISE * (ee - 1) + IS / BR * (er - 1) + \
                isc * (erc - 1)
            i = ISD * (ed - 1) - ib
            dr = IS / BR * er / (NR * VT) + isc * erc / (NC * VT)
            di_v = ISD * ed / (ND * VT) + IS / BF * ef / (NF * VT) + \
                ISE * ee / (NE * VT) + dr
            di_u = -dr
            early = 1.0 - (u - v) / VAF
            ic = IS * (ef - er) * early - IS / BR * (er - 1) - isc * (erc - 1)
            dic_v = IS * (-ef / (NF * VT) + er / (NR * VT)) * early + \
                IS * (ef - er) / VAF + dr
            dic_u = -IS * er / (NR * VT) * early - IS * (ef - er) / VAF - dr
            f1 = v - vth + rth * i
            f2 = u - a * ic - c0
            j11, j12 = 1 + rth * di_v, rth * di_u
            j21, j22 = -a * dic_v, 1 - a * dic_u
            det = j11 * j22 - j12 * j21
            dv = (f1 * j22 - f2 * j12) / det
            du = (j11 * f2 - j21 * f1) / det
            if self.pnj:
                vn = _pnjlim(v - dv, v, ND * VT, self.vcrit_d)
                vn = -_pnjlim(-vn, -v, NF * VT, self.vcrit_be)
                wn = _pnjlim((u - du) - vn, u - v, NR * VT, self.vcrit_bc)
                v, u = vn, vn + wn
            else:
                v -= max(-self.lim_v, min(self.lim_v, dv))
                u -= max(-self.lim_u, min(self.lim_u, du))
                u = min(u, v + 0.4)
            if self.iters is None and abs(dv) < 1e-12 and abs(du) < 1e-10:
                break
        # Currents from the linear side: consistent with KCL even if
        # Newton did not converge (fixed iterations).
        self._q3 = (u, (u - c0) / a)
        return v, (vth - v) / rth

    def process(self, xs):
        return [self.step(x) for x in xs]

    def probe(self):
        return {"b1": self.b1, "e2": self.e2, "c12": self.c12,
                "b3": self.b3, "c3": self.c3, "n6": self.n6}


def _pnjlim(vnew, vold, nvt, vcrit):
    """Limiting of a junction voltage between iterations (SPICE)."""
    if vnew > vcrit and abs(vnew - vold) > 2 * nvt:
        if vold > 0:
            arg = 1 + (vnew - vold) / nvt
            return vold + nvt * math.log(arg) if arg > 0 else vcrit
        return nvt * math.log(vnew / nvt)
    return vnew


def _solve(a, b):
    """Gauss with partial pivoting (small systems)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                for k in range(col, n + 1):
                    m[r][k] -= f * m[col][k]
    return [m[i][n] / m[i][i] for i in range(n)]
