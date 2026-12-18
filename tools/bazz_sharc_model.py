#!/usr/bin/env python3
"""Real-time model of the Bazz Fuss in float32 for the SHARC (phase 3).

It is the specification of the assembled module: each float operation is
rounded like the SHARC (sharc_float), in the order the assembly will
execute it, so the module in the simulator has to give exactly these
values.

Differences from the float64 model (bazz_fuss_model), all measured in
tools/bazz_rt_study.py and documented in effects/bazz-fuss/model.md:
- 16x oversampling with four cascaded half-band filters (sharc_halfband).
- Instead of Newton, a 5 KB table g(u′, t) -> (i1, V_C): Hermite in
  u′ = u − β·(t − t_op) with the exact derivatives and linear in t. The
  shear β holds still the steep band where V_C crosses the clipping, so
  two points in t are enough. The rest point falls on a node.
  i1 = I_B − I_D is the current of C1.
- The capacitor state is stored as the deviation from the rest point
  (d1, d2): in float32, h1 ≈ 3 cannot accumulate increments of 1e-7; a
  deviation close to zero can.
- The knobs arrive as integers from 0 to 255: the gain comes from a
  256-value table (no exp2 in the module) and the volume is linear.
"""

import math
import struct

import bazz_fuss_model as bm
import sharc_halfband as hb
from sharc_sim import sharc_float as f32

FS = 44100
OS = 16
FSI = FS * OS
PARAM_MAX = 255
PARAM_NAMES = ("gain", "volume")     # Sound Clone Gain and VOL knobs

STAGES = [hb.halfband_taps(115, 8.2), hb.halfband_taps(23, 7.86),
          hb.halfband_taps(15, 7.2), hb.halfband_taps(15, 7.86)]

# Logarithmic-scale table around the rest point: with d = u′ − u_c,
# z = |d| + BIAS and the cells come from the bits of z in float32 (exponent
# and the first 2 mantissa bits: 4 cells per octave). Cells of 0.24 mV
# next to the rest point and of ~19 % of |d| far away; each side (d < 0,
# d >= 0) has its own rows. |d| is clipped to D_MAX. With A up to 5, |d|
# reaches ~8 V (2N3904): D_MAX of 10 V; 4 cells per octave so that the
# switch tables fit; BIAS of ~1 mV because of the 2N3904 knee (n_f = 1).
CELL_SHIFT = 21                      # 23 − log2(cells per octave)
BIAS = 2.0 ** -10                    # [V]
D_MAX = 10.0                         # [V]
NT = 2                               # points in t: t0 and t_op
T_STEP = 60e-6                       # [A]
T_REST_INDEX = 1

# Switches (parameters 2 and 3 of Sound Clone 2, with maximum 1 in the ARM:
# they arrive as 0 or 1): position = R1 + 2·transistor, each bit = (p != 0).
# Each position has its circuit and its table (with T_STEP scaled to its
# rest current); the 4 go in the block's SDRAM as nodes (kconst and
# REC_WORDS per node) and the chosen one is expanded into the internal area
# (kconst and rows): kconst when chosen and ROWS_PER_PAIR rows per pair of
# each block, with the output muted; when done, state at zero. The internal
# area starts empty (position −1): the first block already copies.
R1_OPTIONS = ((10e3, 60e-6), (100e3, 6e-6))     # (R1 [ohm], T_STEP [A])
TRANSISTORS = ("MPSA13", "2N3904")
POSITIONS = 4
ROWS_SHIFT = 1
ROWS_PER_PAIR = 1 << ROWS_SHIFT


def f32_bits(v):
    return struct.unpack("<I", struct.pack("<f", v))[0]


def bits_f32(b):
    return struct.unpack("<f", struct.pack("<I", b))[0]


def gain_table():
    """A·VOLTS_PER_UNIT for each knob value (units -> V)."""
    return [f32(bm.VOLTS_PER_UNIT * bm.gain_from_knob(100.0 * p / PARAM_MAX))
            for p in range(PARAM_MAX + 1)]


def position(params):
    """Switch position (0-3) from the knobs."""
    bits = [1 if len(params) > i and params[i] else 0 for i in (2, 3)]
    return bits[0] + 2 * bits[1]


def variant_circuit(pos):
    """(circuit, T_STEP, transistor) of a position."""
    r1, t_step = R1_OPTIONS[pos & 1]
    return bm.Circuit(r1=r1), t_step, TRANSISTORS[pos >> 1]


def variant_tables():
    """The tables of the 4 positions."""
    out = []
    for pos in range(POSITIONS):
        circuit, t_step, name = variant_circuit(pos)
        out.append(Table(circuit=circuit, t_step=t_step, device=bm.load_device(
            bm.device_params_path(name))))
    return out


def rest_t(m):
    """t at rest (C2 charged to −V_C, no current)."""
    return m.ckt.vcc / m.ckt.r1 + m.k2 * m.g2 * m.vc


def shear(m, vb, vc):
    """β such that V_C does not change along u = u′ + β·(t − t_op): the
    steep band of the transition stays still in (u′, t) and the
    interpolation in t is almost flat."""
    _, (d_ib, d_ic, d_id) = bm.currents(m.dev, vb, vc)
    j11 = d_ib[0] - d_id[0] + m.g1
    j21 = d_id[0] + d_ic[0]
    return j11 / (m.g1 * j21)


REC_WORDS = 9                        # node: Y of the 4 curves, D and du


def cubic32(y0, d0, y1, d1, du):
    """(c3, c2, c1, c0) of the cubic Hermite in x ∈ [0, 1], in float32 and
    in the order of expand_row in bz_core.inc."""
    m0, m1 = f32(du * d0), f32(du * d1)
    a = f32(y0 - y1)
    c3 = f32(f32(f32(a + a) + m0) + m1)
    b = f32(y1 - y0)
    c2 = f32(f32(f32(f32(b + b) + b) - f32(m0 + m0)) - m1)
    return c3, c2, m0, y0


def expand_rows(recs):
    """Rows (16 words) of one side from its nodes: row k uses nodes k and
    k + 1 and the du of node k."""
    rows = []
    for k in range(len(recs) - 1):
        (y0, d0, du), (y1, d1, _) = recs[k], recs[k + 1]
        rows.append([cubic32(y0[c], d0[c], y1[c], d1[c], du)
                     for c in range(4)])
    return rows


class Table:
    """Circuit table in u′ = u − β·(t − t_op) (a shear that holds the steep
    band still) and 2 points in t (t0, t_op). At each node the circuit is
    solved: p = 2·i1/g1 and q = g2·(V_C − V_C,op) with their derivatives.
    The nodes are stored (recs: value and derivative in float32 of p(t0),
    p(t_op), q(t0) and q(t_op), and the width du of the cell starting at
    the node) and from them come, per cell, the cubic Hermites in x as (c3,
    c2, c1, c0): 16 words (expand_rows, the same thing the DSP does when
    copying). Logarithmic cells in d = u′ − u_c (see CELL_SHIFT); at the
    end of each side, a constant padding cell for |d| = D_MAX (final node
    repeated, du = 0)."""

    def __init__(self, fs=FSI, circuit=None, t_step=T_STEP, device=None,
                 bias=BIAS, d_max=D_MAX):
        self.circuit = circuit or bm.Circuit()
        self.t_step = t_step
        self.bias, self.d_max = bias, d_max
        self.device = device
        m = bm.BazzFuss(fs, device=device, circuit=self.circuit)
        self.g1, self.gc = m.g1, m.gc
        self.u_op, self.t_op = m.vb, rest_t(m)
        self.beta = shear(m, m.vb, m.vc)
        self.scale = (2.0 / m.g1, m.g2)
        self.vc_op = m.vc
        self.uc = f32(self.u_op)
        self.bb = f32_bits(bias)
        self.ncell = (f32_bits(f32(d_max + bias)) - self.bb) >> CELL_SHIFT
        self.zmax = bits_f32(self.bb + (self.ncell << CELL_SHIFT))
        zs = [bits_f32(self.bb + (k << CELL_SHIFT))
              for k in range(self.ncell + 1)]
        t0 = self.t_op - T_REST_INDEX * t_step
        self.sides, self.recs = {}, {}
        for sgn in (1, -1):
            us = [self.uc + sgn * (z - bias) for z in zs]
            nodes = [[self._node(m, uu + self.beta * (j - T_REST_INDEX) *
                                 t_step, t0 + j * t_step) for j in range(NT)]
                     for uu in us]
            recs = []
            for k, nd in enumerate(nodes):
                du = f32(us[k + 1] - us[k]) if k < self.ncell else 0.0
                recs.append(([f32(nd[j][g]) for g in (0, 2)
                              for j in range(NT)],
                             [f32(nd[j][g + 1]) for g in (0, 2)
                              for j in range(NT)], du))
            recs.append(recs[-1])
            self.recs[sgn] = recs
            self.sides[sgn] = expand_rows(recs)

    def _node(self, m, u, t):
        """(p, dp/du, q, dq/du) en (u, t), float64."""
        vb, vc, _ = bm.solve(m.dev, u * self.g1, t, self.g1, self.gc,
                             1.0, 1.2)
        (ib, _, i_d), (d_ib, d_ic, d_id) = bm.currents(m.dev, vb, vc)
        j11 = d_ib[0] - d_id[0] + self.g1
        j12 = d_ib[1] - d_id[1]
        j21 = d_id[0] + d_ic[0]
        j22 = d_id[1] + d_ic[1] + self.gc
        det = j11 * j22 - j12 * j21
        dvb, dvc = self.g1 * j22 / det, -self.g1 * j21 / det
        di1 = (d_ib[0] - d_id[0]) * dvb + j12 * dvc
        sp, sq = self.scale
        return (sp * (ib - i_d), sp * di1, sq * (vc - self.vc_op), sq * dvc)

    def cell(self, d):
        """(side, k, x) of d with the SHARC's operations."""
        z = min(f32(abs(d) + self.bias), self.zmax)
        r = f32_bits(z) - self.bb
        x = f32(float(r & ((1 << CELL_SHIFT) - 1)) * 2.0 ** -CELL_SHIFT)
        return (-1 if d < 0.0 else 1), r >> CELL_SHIFT, x

    def lookup(self, d, w):
        """(p, q) at d and w ∈ [0, 1] (0: t0, 1: t_op): Horner at each
        point of t and linear in t."""
        side, k, x = self.cell(d)
        v = []
        for c3, c2, c1, c0 in self.sides[side][k]:
            h = f32(f32(c3 * x) + c2)
            h = f32(f32(h * x) + c1)
            v.append(f32(f32(h * x) + c0))
        return [f32(v[0] + f32(w * f32(v[1] - v[0]))),
                f32(v[2] + f32(w * f32(v[3] - v[2])))]


def _rest_d(table):
    """Rest d of the table (p = 0 with w = 1): bisection in float32, so
    the effect starts in almost exact silence."""
    lo, hi = -0.01, 0.01
    for _ in range(60):
        mid = f32(0.5 * (lo + hi))
        if table.lookup(mid, 1.0)[0] > 0.0:
            hi = mid
        else:
            lo = mid
    return lo


class SharcBazz:
    """The complete effect: knobs, 16x, circuit by table, output.

    State in the form of the deviation from the rest point, reduced to two
    variables: e = d1 + i1p/g1 (C1) and s2 = g2·d2 + i2p (C2), with d1, d2
    the capacitor deviations and i1p, i2p their currents of the previous
    step (trapezoidal companions). Then
      d = u′ − u_c = (A·Vi + cd − e) + k2·β·s2,   w = 1 − (k2/Δt)·s2,
      r = q + s2,   V_A = Rp·k2·r,   s2 ← k2·(g2·Rp − 1)·r − q,
      e ← e + p,
    with (p, q) from the table."""

    def __init__(self, table=None, tables=None, loaded=True):
        if tables is None:
            tables = [table] * POSITIONS if table else variant_tables()
        self.tables = tables
        self.gains = gain_table()
        self.vol_k = f32(bm.OUTPUT_TRIM / (PARAM_MAX * bm.VOLTS_PER_UNIT))
        self._consts = {}
        self.nrows = tables[0].ncell + 1
        if any(t.ncell != tables[0].ncell for t in tables):
            raise ValueError("the position tables differ in size")
        self.rows_left = 0
        self.pos = 0 if loaded else -1
        self._use(0)
        self.reset()

    def consts(self, pos):
        """(cd, kb, kw, cA, cB) of a position."""
        t = self.tables[pos]
        if id(t) not in self._consts:
            m = bm.BazzFuss(FSI, device=t.device, circuit=t.circuit)
            rp = m.ckt.rp
            self._consts[id(t)] = (_rest_d(t), f32(t.beta * m.k2),
                                   f32(m.k2 / t.t_step), f32(rp * m.k2),
                                   f32(m.k2 * (m.g2 * rp - 1.0)))
        return self._consts[id(t)]

    def _use(self, pos):
        self.table = self.tables[pos]
        self.cd, self.kb, self.kw, self.ca, self.cb = self.consts(pos)

    def reset(self):
        self.e = self.s2 = 0.0
        self.cascade = hb.Cascade(STAGES)

    def step(self, vin):
        """One internal sample; vin = A·Vi [V]. Returns V_A [V]."""
        d = f32(f32(f32(vin + self.cd) - self.e) + f32(self.kb * self.s2))
        w = max(min(f32(1.0 - f32(self.kw * self.s2)), 1.0), 0.0)
        p, q = self.table.lookup(d, w)
        r = f32(q + self.s2)
        va = f32(self.ca * r)
        self.s2 = f32(f32(self.cb * r) - q)
        self.e = f32(self.e + p)
        return va

    def process(self, x, params):
        """x in Ampero units (one block, one sample per pair);
        params = (gain, volume[, R1, transistor]) from 0 to 255."""
        pos = position(params)
        if pos != self.pos:
            self.pos, self.rows_left = pos, 2 * self.nrows
        if self.rows_left:
            self.rows_left -= min(self.rows_left, ROWS_PER_PAIR * len(x))
            if not self.rows_left:
                self._use(pos)
                self.reset()
            return [0.0] * len(x)
        a = self.gains[params[0]]
        out_k = f32(float(params[1]) * self.vol_k)
        out = []
        for v in x:
            block = [self.step(f32(a * s)) for s in self.cascade.up(v)]
            out.append(f32(out_k * self.cascade.down(block)))
        return out


class ReferenceBazz:
    """The same effect in float64 with Newton (for M9): same filters and
    same knobs, no table or float32."""

    def __init__(self, circuit=None, device=None):
        self.circuit = bm.BazzFuss(FSI, device=device,
                                   circuit=circuit or bm.Circuit())
        self.cascade = hb.Cascade(STAGES, exact=True)

    def process(self, x, params):
        a = bm.VOLTS_PER_UNIT * bm.gain_from_knob(100.0 * params[0] /
                                                  PARAM_MAX)
        out_k = params[1] * bm.OUTPUT_TRIM / (PARAM_MAX * bm.VOLTS_PER_UNIT)
        return [out_k * self.cascade.down(
            [self.circuit.step(a * s) for s in self.cascade.up(v)])
            for v in x]


def cost_estimate():
    """Multiplications and sums of the filters per 44.1 kHz sample."""
    pairs = [len(hb.halfband_phases(t, 1.0)[0]) for t in STAGES]
    up = sum((p + 1) * 2 ** k for k, p in enumerate(pairs))
    return {"pairs per stage": pairs, "mac up": up, "mac down": up}


# --- Data for the assembly (effects/bazz-fuss/bz_data.inc) --------------

ROW_WORDS = 16                       # 4 cubics (c3, c2, c1, c0)


def _f(v):
    return repr(float(v))


def _floats(label, values, per_line=4):
    lines = [f"{label}:"] if label else []
    for k in range(0, len(values), per_line):
        lines.append("        .float " +
                     ", ".join(_f(v) for v in values[k:k + per_line]))
    return lines


def _halfband_equates():
    eq = []
    for k, taps in enumerate(STAGES):
        c, _, lag = hb.halfband_phases(taps, 1.0)
        n = len(c)
        eq += [(f"HB{k}_N", n), (f"HB{k}_M", 2 * n), (f"HB{k}_LAG", lag),
               (f"HB{k}_BUF", 4 * n), (f"HB{k}_LA", lag + 1),
               (f"HB{k}_ABUF", 2 * (lag + 1))]
    return eq


KCONST = ("cd", "kb", "kw", "1", "0", "bias", "zmax", "bits(bias)",
          "mask", "−CELL_SHIFT", "cA", "cB", "k_vol")


def kconst_words(fx, pos):
    """kconst of a position, in KCONST order (float or integer)."""
    t = fx.tables[pos]
    cd, kb, kw, ca, cb = fx.consts(pos)
    return ([cd, kb, kw, 1.0, 0.0, t.bias, t.zmax] +
            [t.bb, (1 << CELL_SHIFT) - 1, -CELL_SHIFT] + [ca, cb, fx.vol_k])


def _variant_lines(fx, pos):
    """A position in SDRAM: kconst and the nodes of both sides (side
    d >= 0 and side d < 0; NROWS + 1 nodes each, REC_WORDS words: Y and D
    of p(t0), p(t_op), q(t0), q(t_op) and du)."""
    w = kconst_words(fx, pos)
    out = [f"var{pos}:                           ; " + ", ".join(KCONST)]
    out += _floats(None, w[:7])
    out.append("        .word " + ", ".join(str(v) for v in w[7:10]))
    out += _floats(None, w[10:])
    t = fx.tables[pos]
    for side in (1, -1):
        for y, d, du in t.recs[side]:
            out.append("        .float " + ", ".join(_f(v) for v in
                                                     y + d + [du]))
    return out


def asm_data(fx):
    """Text of bz_data.inc: sizes (.equ); at TABLE_BASE, the half-band
    coefficients, gains, pointers to the positions and the empty work area
    (kconst, in KCONST order, and the table rows: side d >= 0 and side
    d < 0); at SDRAM_BASE, the 4 positions as nodes (the module image has
    to fit in the place of the original)."""
    eq = _halfband_equates() + [("ROW_WORDS", ROW_WORDS),
                                ("NROWS", fx.nrows),
                                ("CELL_SHIFT", CELL_SHIFT),
                                ("KWORDS", len(KCONST)),
                                ("REC_WORDS", REC_WORDS),
                                ("ROWS_SHIFT", ROWS_SHIFT),
                                ("ROWS_TOTAL", 2 * fx.nrows),
                                ("SIDE_WORDS", fx.nrows * ROW_WORDS)]
    out = ["; Generated by: python3 -B tools/bazz_sharc_model.py --data "
           "effects/bazz-fuss/bz_data.inc", "; Do not edit by hand.", ""]
    out += [f"        .equ {k}, {v}" for k, v in eq]
    out += ["", "        .data TABLE_BASE"]
    for k, taps in enumerate(STAGES):
        for name, gain in (("up", 2.0), ("dn", 1.0)):
            c, mid, _ = hb.halfband_phases(taps, gain)
            out += _floats(f"{name}{k}_c", c + [mid])
    out += _floats("gains", fx.gains)
    out.append("var_ptr:                        ; position -> data in SDRAM")
    out.append("        .word " + ", ".join(f"var{q}" for q in
                                            range(POSITIONS)))
    out += ["kconst: .zero KWORDS             ; work area: " +
            ", ".join(KCONST),
            "rows_pos: .zero SIDE_WORDS       ; (c3, c2, c1, c0) of p(t0), "
            "p(t_op), q(t0), q(t_op)",
            "rows_neg: .zero SIDE_WORDS",
            "", "        .data SDRAM_BASE"]
    for pos in range(POSITIONS):
        out += _variant_lines(fx, pos)
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--data":
        with open(sys.argv[2], "w", encoding="utf-8") as fh:
            fh.write(asm_data(SharcBazz()))
    else:
        print(cost_estimate())
