#!/usr/bin/env python3
"""Bazz Fuss phase 3 study (exploratory): which oversampling and which
solver fit in the pedal.

  ranges : range of (u = s/g1, t) and of (V_B, V_C) with realistic signals
  alias  : aliasing after going down to 44.1 kHz depending on the
           oversampling
  table  : 2D table solver g(u, t) -> (V_B, V_C) with stretches of
           different step in u; closed-loop error and size

Uses the float64 model (bazz_fuss_model) as the exact solver and polyphase
Kaiser filters to go up and down. Cases in parallel.

Needs numpy and scipy (run inside the dsp_ubuntu container).
Usage:
  bazz_rt_study.py ranges|alias|alias_notes|table|m10
"""

import math
import multiprocessing
import os
import sys

import numpy as np
from scipy import signal

import bazz_fuss_model as bm

FS = 44100
VMAX = bm.VOLTS_PER_UNIT          # Ampero full scale
KAISER_BETA = 8.0                  # ~80 dB of rejection
TAPS_PER_PHASE = 16


def resampling_filter(os_):
    """Kaiser FIR to go up/down by os_ (cutoff at 20 kHz)."""
    n = TAPS_PER_PHASE * os_
    return signal.firwin(n, 20000.0, window=("kaiser", KAISER_BETA),
                         fs=FS * os_)


def upsample(x, os_, h):
    z = np.zeros(len(x) * os_)
    z[::os_] = x
    return signal.lfilter(h * os_, 1.0, z)


def downsample(y, os_, h):
    return signal.lfilter(h, 1.0, y)[::os_]


def pluck(freq, dur, peak=VMAX, seed=1):
    """Synthetic plucked note (Karplus-Strong) with peak `peak`."""
    rng = np.random.default_rng(seed)
    n, p = int(dur * FS), int(round(FS / freq))
    buf = list(rng.uniform(-1, 1, p))
    out = np.empty(n)
    for i in range(n):
        v = buf[i % p]
        out[i] = v
        buf[i % p] = 0.996 * 0.5 * (v + buf[(i + 1) % p])
    return out * peak / np.abs(out).max()


def run_circuit(x_os, gain, os_):
    """Runs the exact model; returns V_A and the trajectories."""
    m = bm.BazzFuss(FS * os_)
    n = len(x_os)
    va, u, t, vb, vc, it = (np.empty(n) for _ in range(6))
    for k, v in enumerate(x_os):
        s, t[k] = m.excitation(gain * v)
        u[k] = s / m.g1
        va[k] = m.step(gain * v)
        vb[k], vc[k], it[k] = m.vb, m.vc, m.iters
    return va, u, t, vb, vc, it


def case_ranges(args):
    name, x, gain, os_ = args
    h = resampling_filter(os_)
    _, u, t, vb, vc, it = run_circuit(upsample(x, os_, h), gain, os_)
    return (name, gain, os_, u.min(), u.max(), t.min(), t.max(),
            vb.min(), vb.max(), vc.min(), vc.max(), it.mean(), it.max())


def pluck_f0(freq):
    """Actual frequency of pluck(freq): whole period plus half a sample
    of the averager."""
    return FS / (round(FS / freq) + 0.5)


def _lobe(n):
    """Half width of the Blackman-Harris main lobe (4 bins) plus half a
    bin of margin, in Hz, for a window of n samples."""
    return 4.5 * FS / n


def _harmonic_mask(n, f0):
    width = _lobe(n)
    freqs = np.fft.rfftfreq(n, 1.0 / FS)
    harm = np.zeros(len(freqs), bool)
    for k in range(1, int(FS / 2 / f0) + 1):
        harm |= np.abs(freqs - k * f0) < width
    return freqs, harm


def _power(x):
    w = signal.windows.blackmanharris(len(x))
    return np.abs(np.fft.rfft((x - x.mean()) * w)) ** 2


def alias_db(y, f0):
    """Energy outside the harmonics of f0 relative to the fundamental."""
    freqs, harm = _harmonic_mask(len(y), f0)
    spec, lobe = _power(y), _lobe(len(y))
    fund = spec[np.abs(freqs - f0) < lobe].sum()
    return 10 * math.log10(spec[~harm & (freqs > lobe)].sum() / fund)


def split_error_db(y, ref, f0):
    """Error y − ref relative to the fundamental of ref, split into
    harmonic bands (edge shifts, mostly inaudible) and the rest (aliasing:
    non-harmonic components)."""
    freqs, harm = _harmonic_mask(len(y), f0)
    e, r, lobe = _power(y - ref), _power(ref), _lobe(len(y))
    fund = r[np.abs(freqs - f0) < lobe].sum()
    ok = freqs > lobe
    return (10 * math.log10(e[harm & ok].sum() / fund),
            10 * math.log10(e[~harm & ok].sum() / fund))


OS_REF = 32


def _decimated(f0, amp, gain, os_, dur=0.15):
    x = amp * np.sin(2 * np.pi * f0 * np.arange(int(dur * FS)) / FS)
    h = resampling_filter(os_)
    return downsample(run_circuit(upsample(x, os_, h), gain, os_)[0], os_, h)


def case_alias(args):
    """Error against the reference at OS_REF (aliasing + discretization),
    and the non-harmonic energy of the reference (actual content of the
    circuit, not aliasing)."""
    f0, amp, gain, os_ = args
    tail = int(0.1 * FS)
    y = _decimated(f0, amp, gain, os_)[-tail:]
    ref = _decimated(f0, amp, gain, OS_REF)[-tail:]
    e_h, e_nh = split_error_db(y, ref, f0)
    return f0, amp, gain, os_, e_h, e_nh, alias_db(ref, f0)


T_GRID = (0.86e-3, 0.915e-3)


class Table:
    """(V_B, V_C) = g(u, t) with bilinear interpolation. u in contiguous
    stretches [(u0, u1, step), ...]; t uniform with nt points."""

    def __init__(self, fs, segments, nt):
        m = bm.BazzFuss(fs)
        self.g1, self.gc, self.nt = m.g1, m.gc, nt
        knots = []
        for u0, u1, du in segments:
            n = int(round((u1 - u0) / du))
            knots.extend(u0 + du * np.arange(n))
        knots.append(segments[-1][1])
        self.u = np.array(knots)
        self.t = np.linspace(*T_GRID, nt)
        self.vb = np.empty((len(self.u), nt))
        self.vc = np.empty((len(self.u), nt))
        vb, vc = 1.0, 1.2
        for j, t in enumerate(self.t):
            for i, u in enumerate(self.u):
                vb, vc, _ = bm.solve(m.dev, u * self.g1, t, self.g1,
                                     self.gc, vb, vc)
                self.vb[i, j], self.vc[i, j] = vb, vc

    def entries(self):
        return 2 * self.vb.size

    def lookup(self, u, t):
        i = int(np.clip(np.searchsorted(self.u, u) - 1, 0, len(self.u) - 2))
        fu = (u - self.u[i]) / (self.u[i + 1] - self.u[i])
        ft = (t - self.t[0]) / (self.t[1] - self.t[0])
        j = int(np.clip(math.floor(ft), 0, self.nt - 2))
        ft -= j
        out = []
        for g in (self.vb, self.vc):
            a = g[i, j] + fu * (g[i + 1, j] - g[i, j])
            b = g[i, j + 1] + fu * (g[i + 1, j + 1] - g[i, j + 1])
            out.append(a + ft * (b - a))
        return out


class HermiteTable(Table):
    """Like Table, but cubic Hermite in u with the exact derivatives
    d(V_B, V_C)/du from the implicit function theorem (J·dv = [g1, 0])."""

    def __init__(self, fs, segments, nt):
        super().__init__(fs, segments, nt)
        dev = bm.load_device()
        self.dvb = np.empty_like(self.vb)
        self.dvc = np.empty_like(self.vc)
        for j in range(nt):
            for i in range(len(self.u)):
                _, (d_ib, d_ic, d_id) = bm.currents(dev, self.vb[i, j],
                                                    self.vc[i, j])
                j11 = d_ib[0] - d_id[0] + self.g1
                j12 = d_ib[1] - d_id[1]
                j21 = d_id[0] + d_ic[0]
                j22 = d_id[1] + d_ic[1] + self.gc
                det = j11 * j22 - j12 * j21
                self.dvb[i, j] = self.g1 * j22 / det
                self.dvc[i, j] = -self.g1 * j21 / det

    def entries(self):
        return 4 * self.vb.size

    def lookup(self, u, t):
        i = int(np.clip(np.searchsorted(self.u, u) - 1, 0, len(self.u) - 2))
        h = self.u[i + 1] - self.u[i]
        x = (u - self.u[i]) / h
        h00 = (1 + 2 * x) * (1 - x) ** 2
        h10 = x * (1 - x) ** 2
        h01 = x * x * (3 - 2 * x)
        h11 = x * x * (x - 1)
        ft = (t - self.t[0]) / (self.t[1] - self.t[0])
        j = int(np.clip(math.floor(ft), 0, self.nt - 2))
        ft -= j
        out = []
        for g, d in ((self.vb, self.dvb), (self.vc, self.dvc)):
            col = [h00 * g[i, jj] + h10 * h * d[i, jj] + h01 * g[i + 1, jj]
                   + h11 * h * d[i + 1, jj] for jj in (j, j + 1)]
            out.append(col[0] + ft * (col[1] - col[0]))
        return out


class CurrentTable(Table):
    """Method K: tabulates i1 = I_B − I_D (the current of C1) and V_C
    instead of V_B. With i1 the history is exact: h1 ← h1 + 2·i1. Hermite
    in u with exact derivatives; linear in t."""

    def __init__(self, fs, segments, nt):
        super().__init__(fs, segments, nt)
        dev = bm.load_device()
        self.i1 = np.empty_like(self.vb)
        self.di1 = np.empty_like(self.vb)
        self.dvc = np.empty_like(self.vb)
        for j in range(nt):
            for i in range(len(self.u)):
                (ib, _, i_d), (d_ib, d_ic, d_id) = bm.currents(
                    dev, self.vb[i, j], self.vc[i, j])
                j11 = d_ib[0] - d_id[0] + self.g1
                j12 = d_ib[1] - d_id[1]
                j21 = d_id[0] + d_ic[0]
                j22 = d_id[1] + d_ic[1] + self.gc
                det = j11 * j22 - j12 * j21
                dvb, dvc = self.g1 * j22 / det, -self.g1 * j21 / det
                self.i1[i, j] = ib - i_d
                self.di1[i, j] = (d_ib[0] - d_id[0]) * dvb + j12 * dvc
                self.dvc[i, j] = dvc

    def entries(self):
        return 4 * self.vb.size

    def lookup(self, u, t):
        i = int(np.clip(np.searchsorted(self.u, u) - 1, 0, len(self.u) - 2))
        h = self.u[i + 1] - self.u[i]
        x = (u - self.u[i]) / h
        hb = ((1 + 2 * x) * (1 - x) ** 2, x * (1 - x) ** 2 * h,
              x * x * (3 - 2 * x), x * x * (x - 1) * h)
        ft = (t - self.t[0]) / (self.t[1] - self.t[0])
        j = int(np.clip(math.floor(ft), 0, self.nt - 2))
        ft -= j
        out = []
        for g, d in ((self.i1, self.di1), (self.vc, self.dvc)):
            col = [hb[0] * g[i, jj] + hb[1] * d[i, jj] + hb[2] * g[i + 1, jj]
                   + hb[3] * d[i + 1, jj] for jj in (j, j + 1)]
            out.append(col[0] + ft * (col[1] - col[0]))
        return out


class CurrentTableCircuit(bm.BazzFuss):
    """The circuit with the current table (method K)."""

    def __init__(self, fs, table):
        self.table = table
        super().__init__(fs)

    def step(self, vin):
        c = self.ckt
        s, t = self.excitation(vin)
        i1, self.vc = self.table.lookup(s / self.g1, t)
        self.vb = (s - i1) / self.g1
        i2 = -(self.g2 * self.vc + self.h2) * self.k2
        va = -c.rp * i2
        self.h1 = self.h1 + 2.0 * i1
        self.h2 = self.g2 * (va - self.vc) + i2
        return va


class TableCircuit(bm.BazzFuss):
    """The same circuit, with the table instead of Newton."""

    def __init__(self, fs, table):
        self.table = table
        super().__init__(fs)

    def step(self, vin):
        c = self.ckt
        s, t = self.excitation(vin)
        self.vb, self.vc = self.table.lookup(s / self.g1, t)
        i1 = self.g1 * (vin - self.vb) - self.h1
        i2 = -(self.g2 * self.vc + self.h2) * self.k2
        va = -c.rp * i2
        self.h1 = self.g1 * (vin - self.vb) + i1
        self.h2 = self.g2 * (va - self.vc) + i2
        return va


TABLES = {
    # Candidate: 1 mV step only in the transition band (u ≈ 1.0-1.08,
    # where V_C crosses the whole clipping in ~9 mV). With nt = 5: < 1 %, 24 KB.
    "core 1mV": [(-12.0, 0.2, 0.2), (0.2, 0.98, 0.01), (0.98, 1.08, 0.001),
                   (1.08, 1.6, 0.01), (1.6, 2.6, 0.05)],
    "A 2mV": [(-12.0, 0.2, 0.05), (0.2, 1.6, 0.002), (1.6, 2.6, 0.01)],
    "B 5mV": [(-12.0, 0.2, 0.1), (0.2, 1.6, 0.005), (1.6, 2.6, 0.02)],
    "C 10mV": [(-12.0, 0.2, 0.2), (0.2, 1.6, 0.01), (1.6, 2.6, 0.05)],
    "D 20mV": [(-12.0, 0.2, 0.4), (0.2, 1.6, 0.02), (1.6, 2.6, 0.1)],
}
KINDS = {"bilinear": Table, "hermite": HermiteTable,
         "current": CurrentTable}


def case_table(args):
    kind, tname, nt, os_, sname, gain = args
    fs = FS * os_
    table = KINDS[kind](fs, TABLES[tname], nt)
    x = SIGNALS[sname]()
    h = resampling_filter(os_)
    xo = upsample(x, os_, h)
    exact = bm.BazzFuss(fs)
    approx = (CurrentTableCircuit if kind == "current"
              else TableCircuit)(fs, table)
    ye = downsample(np.array([exact.step(gain * v) for v in xo]), os_, h)
    ya = downsample(np.array([approx.step(gain * v) for v in xo]), os_, h)
    err = math.sqrt(np.mean((ya - ye) ** 2) / np.mean(ye ** 2))
    return kind, tname, nt, os_, sname, gain, table.entries(), 100 * err


SIGNALS = {
    "pluck 82": lambda: pluck(82.4, 0.5),
    "pluck 330": lambda: pluck(329.6, 0.5, seed=2),
    "sine 1k": lambda: VMAX * np.sin(2 * np.pi * 1000 *
                                     np.arange(FS // 8) / FS),
}


def study_table(kinds=("hermite",), nts=(2, 3), oss=(8,)):
    cases = [(k, tn, nt, o, sn, g) for k in kinds for tn in TABLES
             for nt in nts for o in oss for sn in SIGNALS
             for g in (0.1, 1.0, 10.0)]
    res = _pool_map(case_table, cases)
    print("kind      table    nt  OS  entries   RMS error [%] (signal, A)")
    for k in kinds:
        for tn in TABLES:
            for nt in nts:
                for o in oss:
                    row = [r for r in res if r[:4] == (k, tn, nt, o)]
                    txt = " ".join(f"{r[4].split()[1]}/{r[5]:g}:{r[7]:.2f}"
                                   for r in row)
                    print(f"{k:9s} {tn:7s} {nt:3d} {o:3d} {row[0][6]:8d}"
                          f"  {txt}")


def case_alias_pluck(args):
    f0, gain, os_ = args
    x = pluck(f0, 0.4, seed=int(f0))
    tail = int(0.2 * FS)

    def run(o):
        h = resampling_filter(o)
        return downsample(run_circuit(upsample(x, o, h), gain, o)[0], o, h)
    y, ref = run(os_)[-tail:], run(OS_REF)[-tail:]
    return f0, gain, os_, split_error_db(y, ref, pluck_f0(f0))[1]


def study_alias_pluck():
    cases = [(f, g, o) for f in (82.4, 329.6, 659.3)
             for g in (0.1, 1.0, 10.0) for o in (4, 8, 16)]
    res = _pool_map(case_alias_pluck, cases)
    print(f"Plucked notes: aliasing (non-harmonic against {OS_REF}x) "
          f"[dB re fundamental]")
    print("note     A      4x      8x     16x")
    for f in (82.4, 329.6, 659.3):
        for g in (0.1, 1.0, 10.0):
            v = [r[3] for r in res if r[:2] == (f, g)]
            print(f"{f:6.1f} {g:5g}  " + "  ".join(f"{a:6.1f}" for a in v))


M10_MARGIN_DB = 3.0


def case_m10(args):
    """Aliasing of the real effect (bazz_sharc_model, 16x with half-band
    filters, table and float32) against the float64 reference at OS_REF,
    and the circuit's own non-harmonic content in the reference."""
    import bazz_sharc_model as sm
    f0, gain_p = args
    x = VMAX / bm.VOLTS_PER_UNIT * np.sin(
        2 * np.pi * f0 * np.arange(int(0.15 * FS)) / FS)
    y = np.array(sm.SharcBazz().process(list(x), (gain_p, sm.PARAM_MAX)))
    gain = bm.gain_from_knob(100.0 * gain_p / sm.PARAM_MAX)
    h = resampling_filter(OS_REF)
    ref = downsample(run_circuit(upsample(x * bm.VOLTS_PER_UNIT, OS_REF, h),
                                 gain, OS_REF)[0], OS_REF, h)
    ref = ref / bm.VOLTS_PER_UNIT
    # Align the filters' delay before comparing.
    tail = int(0.1 * FS)
    lag = int(np.argmax(np.correlate(y[-tail - 200:], ref[-tail:], "valid")))
    y = y[-tail - 200 + lag:][:tail]
    ref = ref[-tail:]
    return f0, gain, split_error_db(y, ref, f0)[1], alias_db(ref, f0)


def study_m10():
    cases = [(f0, p) for f0 in (1000.0, 2500.0) for p in (85, 170, 255)]
    print(f"M10: effect aliasing at 16x <= circuit's own non-harmonic "
          f"content + {M10_MARGIN_DB} dB")
    ok = True
    for f0, g, alias, own in _pool_map(case_m10, cases):
        good = alias <= own + M10_MARGIN_DB
        ok &= good
        print(f"  f0={f0:6g} A={g:6.3f}: aliasing {alias:6.1f} dB, circuit "
              f"{own:6.1f} dB  {'ok' if good else 'FALLA'}")
    print("M10", "passes" if ok else "does NOT pass")


def _pool_map(fn, cases):
    with multiprocessing.Pool(os.cpu_count()) as pool:
        return pool.map(fn, cases)


def study_ranges():
    sigs = [("pluck 82 Hz", pluck(82.4, 1.0)),
            ("pluck 330 Hz", pluck(329.6, 1.0, seed=2)),
            ("sine 1 kHz", VMAX * np.sin(2 * np.pi * 1000 *
                                         np.arange(FS // 4) / FS))]
    cases = [(n, x, g, 8) for n, x in sigs for g in (0.01, 0.1, 1.0, 10.0)]
    print("signal         A      u [V]            t [mA]         "
          "V_B [V]          V_C [V]          iter (mean/max)")
    for r in _pool_map(case_ranges, cases):
        print(f"{r[0]:13s} {r[1]:5g}  [{r[3]:6.2f},{r[4]:6.2f}]  "
              f"[{r[5]*1e3:5.3f},{r[6]*1e3:5.3f}]  [{r[7]:6.2f},{r[8]:6.2f}]"
              f"  [{r[9]:6.2f},{r[10]:6.2f}]  {r[11]:.1f}/{r[12]:.0f}")


def study_alias():
    cases = [(f0, VMAX, g, o) for f0 in (1000.0, 2500.0)
             for g in (0.1, 1.0, 10.0) for o in (2, 4, 8, 16)]
    print(f"dB re fundamental. Error against {OS_REF}x in harmonics / "
          f"outside them (aliasing); circuit's own non-harmonic content")
    print("f0      A     OS   harmonics  aliasing   circuit")
    for f0, _, g, o, eh, enh, nh in _pool_map(case_alias, cases):
        print(f"{f0:6g} {g:5g} {o:4d}   {eh:7.1f}   {enh:7.1f}   {nh:7.1f}")


if __name__ == "__main__":
    {"ranges": study_ranges, "alias": study_alias,
     "alias_notes": study_alias_pluck, "m10": study_m10,
     "table": study_table}[sys.argv[1]]()
