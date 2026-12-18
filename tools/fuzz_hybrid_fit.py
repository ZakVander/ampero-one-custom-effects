#!/usr/bin/env python3
"""Fit of the Fuzz Factory hybrid model (plan B, phase B1).

Reads ref/characterization.json (fuzz_char.py, ngspice) and writes
ref/hybrid.json with the tables of fuzz_hybrid_model.py:

1. AC: per Gate × Comp × Drive point, two 1st-order high-passes and two
   low-passes (fl1, fl2, fh1, fh2) and the gain A0 against the
   small-signal response (with fp = FP_SMALL, the one of the lowest level).
2. Notes: the core (b0, Vp, Vn, fp, the clamp r, τc, τd and the edges ke,
   fe) of all points and levels (NOTE_AMPS) at once, with
   fuzz_hybrid_batch (numpy): vectorized steady_note and an evolution
   strategy (CEM) against RMS, harmonics, even/odd and polarity (phase of
   H2 relative to the fundamental; without it, neighboring points choose
   inverted waveforms and the interpolation between them fails); then a
   coordinate refinement in which each point is tied to the average of its
   neighbors on the grid (Gate, Comp, Drive, Stab, level), so that the
   tables can be interpolated. At the lowest level fp stays fixed at
   FP_SMALL and without edges: the small signal (which uses that level)
   depends only on step 1.
3. Gating: global τr of the level detector (τa = τr/ENV_RATIO) against
   the cutoff time, with the per-sample model.
4. Stab oscillator: the tables are the ngspice measurements (no fitting;
   see fuzz_hybrid_model.interp_osc).

AC with Nelder-Mead (nelder_mead.py). At the end it prints how many cases
meet H1-H4 and H7 (with the fast evaluators; the tests in
tests/test_fuzz_hybrid.py use the per-sample model).
Needs numpy: run inside the container (distrobox enter dsp_ubuntu).
Usage:
  fuzz_hybrid_fit.py
"""

import json
import math
import multiprocessing
import os
import sys

import fuzz_char as fc
import fuzz_hybrid_model as fhm
import nelder_mead

CHAR_PATH = fc.OUT_PATH
ENV_RATIO = 10.0
# τr ≥ 20 ms: the level detector has to be smooth compared with the period
# of the note; with a τr of a few ms the level oscillates within each period
# and the per-sample model departs from the steady-state one.
TAU_R_CANDIDATES = (0.02, 0.05, 0.1, 0.2, 0.5)
FP_SMALL = 19000.0
OSC_VPP_MIN = 0.05         # V: below it, ngspice does not oscillate
OSC_GATE_P = (4.0, 6.0)    # candidate slopes of the turn-off by the note
LOCK_FREE_DB = -6.0        # lock: non-harmonic above this = free
                           # oscillation (it let go)
LOCK_STABS = (0.02, 0.05, 0.3, 0.5, 1.0)   # Stab values of the lock table
LOCK_BITS = 4
LOCK_DROP_DB = 6.0         # lock: the output stays within this of the
                           # maximum right before letting go
AC_BAND = (50.0, 8000.0)
HARM_SIGNIFICANT = -40.0   # dB re 1 V (H2 criterion)
HARM_RANGE = 40.0          # dB below the fundamental: floor of the fit
PHASE_WEIGHT = 20.0        # polarity: inverting it costs 2·PHASE_WEIGHT
PHASE_RANGE = 30.0         # H2 counts for the phase if within 30 dB of H1
BOUNDS = {"fl1": (1.0, 3000.0), "fl2": (1.0, 3000.0),
          "fh1": (300.0, 20000.0), "fh2": (300.0, 20000.0),
          "vp": (0.02, 5.0), "vn": (0.02, 5.0),
          "fp": (300.0, 20000.0), "r": (1e-3, 2.0), "tc": (2e-5, 0.01),
          "td": (2e-4, 0.1), "fe": (500.0, 20000.0)}
RESTARTS = 2
KE_MAX = 2.0
RANDOM_STARTS = 1024       # initial random sampling per point and level
CEM_POP, CEM_ELITE, CEM_ITERS = 32, 8, 60    # exploration (CEM)
REFINE_ITERS = 150         # coordinate refinement
SMOOTH_WEIGHT = 32.0       # tie to the average of the neighbors (raw)


def _bounded(name, raw):
    """Smooth map (no plateaus) from a real number to [lo, hi] in log scale."""
    lo, hi = BOUNDS[name]
    t = 0.5 * (1.0 + math.tanh(0.5 * raw))     # sigmoid without overflow
    return lo * (hi / lo) ** t


def _raw(name, value):
    lo, hi = BOUNDS[name]
    t = math.log(value / lo) / math.log(hi / lo)
    return math.log(t / (1.0 - t))


def _minimize(cost, x0, step, max_eval):
    """Nelder-Mead with restarts from the best point."""
    best = (x0, cost(x0), 0)
    for _ in range(RESTARTS):
        best = nelder_mead.minimize(cost, best[0], step, max_eval)
    return best


def _key(k):
    """Point of the tables: (Gate, Comp, Drive, Stab)."""
    return (k["gate_r"], k["comp_r"], k["drive_x"], k.get("stab_r", 0.0))


# --- 1. AC ------------------------------------------------------------------

def _ac_weights(freq):
    return [1.0 if AC_BAND[0] <= f <= AC_BAND[1] else 0.2 for f in freq]


def _ac_unpack(x):
    return {n: _bounded(n, v) for n, v in zip(fhm.AC_PARAMS[:4], x)}


def _lp1(f, fp):
    return 1.0 if fp is None else 1.0 / abs(1.0 + 1j * f / fp)


def ac_residual(p, freq, mag_db, fp=None):
    """(A0 in dB, residuals in dB) of pre·LP1(fp) against the measurement."""
    shape = [fhm._db(fhm.analog_shape(f, p) * _lp1(f, fp)) for f in freq]
    w = _ac_weights(freq)
    a0 = sum(wi * (m - s) for wi, m, s in zip(w, mag_db, shape)) / sum(w)
    return a0, [m - s - a0 for m, s in zip(mag_db, shape)]


def fit_ac(entry, fp=None):
    freq, mag = entry["freq"], entry["db"]
    w = _ac_weights(freq)

    def cost(x):
        _, res = ac_residual(_ac_unpack(x), freq, mag, fp)
        return sum(wi * r * r for wi, r in zip(w, res)) / sum(w)

    best = None
    for fl, fh in ((100.0, 5000.0), (300.0, 2000.0), (40.0, 10000.0)):
        x0 = [_raw("fl1", fl), _raw("fl2", fl / 4.0), _raw("fh1", fh),
              _raw("fh2", min(fh * 2.0, 15000.0))]
        res = _minimize(cost, x0, 0.5, 400)
        if best is None or res[1] < best[1]:
            best = res
    p = _ac_unpack(best[0])
    p["a0_db"] = ac_residual(p, freq, mag, fp)[0]
    return canon_ac(p)


def _fit_ac_small(entry):
    return fit_ac(entry, FP_SMALL)


def canon_ac(p):
    """The two poles of each pair are interchangeable: they are sorted
    (fl1 ≥ fl2, fh1 ≤ fh2) so neighboring points do not interpolate between
    permutations."""
    p = dict(p)
    p["fl1"], p["fl2"] = max(p["fl1"], p["fl2"]), min(p["fl1"], p["fl2"])
    p["fh1"], p["fh2"] = min(p["fh1"], p["fh2"]), max(p["fh1"], p["fh2"])
    return p


# --- 2. Notes ---------------------------------------------------------------

def _a_min(ac):
    return min(fc.NOTE_AMPS) * fhm.analog_shape(fc.NOTE_F, ac)


def _batch_cfg():
    return {"bounds": BOUNDS, "b0_max": fhm.B0_MAX, "ke_max": KE_MAX,
            "harm_range": HARM_RANGE, "phase_range": PHASE_RANGE,
            "phase_weight": PHASE_WEIGHT, "fp_raw": _raw("fp", FP_SMALL),
            "random": RANDOM_STARTS, "pop": CEM_POP, "elite": CEM_ELITE,
            "iters": CEM_ITERS, "sigma0": 1.0, "sigma_min": 0.02,
            "refine": REFINE_ITERS, "step0": 0.3, "step_min": 0.005,
            "smooth_weight": SMOOTH_WEIGHT,
            "chunks": 4 * os.cpu_count(), "log": True}


def fit_cores(acs, char, pool):
    """Core of all points and levels at once (fuzz_hybrid_batch: numpy +
    CEM, with the tie to the neighbors on the grid). Returns
    {point: [parameters per ascending level]}."""
    import fuzz_hybrid_batch as fb   # numpy: only needed for fitting
    grids, levels = char["grids"], sorted(fc.NOTE_AMPS)
    notes = [n for n in char["notes"] if _key(n["knobs"]) in acs]
    keys = [_key(n["knobs"]) for n in notes]
    index = [tuple(g.index(v) for g, v in zip(grids, k)) +
             (levels.index(n["amp"]),) for k, n in zip(keys, notes)]
    rows = [fb.note_job_row(acs[k], n, _a_min(acs[k]))
            for k, n in zip(keys, notes)]
    low = fb.np.array([i[-1] == 0 for i in index])
    raw = fb.fit_cores(fb.stack_rows(rows), low, fb.neighbors(index),
                       _batch_cfg(), pool)
    p = fb.unpack(raw, BOUNDS, fhm.B0_MAX, KE_MAX)
    out = {k: [None] * len(levels) for k in acs}
    for row, (k, i) in enumerate(zip(keys, index)):
        out[k][i[-1]] = {n: float(p[n][row]) for n in fhm.CORE_PARAMS}
    return out


# --- 3. Gating --------------------------------------------------------------

def gate_input():
    n = round(fc.GATE_DUR * fc.FS)
    return [0.5 * math.sin(2 * math.pi * fc.NOTE_F * k / fc.FS) *
            math.exp(-fc.GATE_THETA * k / fc.FS) for k in range(n)]


def gate_cut(params, knobs, os_factor=1):
    m = fhm.FuzzHybrid(fc.FS, knobs, params, os_factor)
    return fc.cut_time(fc.envelope(m.process(gate_input()), fc.GATE_BLOCK))


def _gate_job(job):
    params, knobs = job
    return gate_cut(params, knobs)


def fit_gate(params, cases, pool):
    """Global τr (τa = τr/ENV_RATIO) that best reproduces the cutoffs."""
    jobs = [(dict(params, tau_r=t, tau_a=t / ENV_RATIO), c["knobs"])
            for t in TAU_R_CANDIDATES for c in cases]
    flat = pool.map(_gate_job, jobs)
    n = len(cases)
    results = [flat[k * n:(k + 1) * n] for k in range(len(TAU_R_CANDIDATES))]

    def err(cuts):
        return sum(((m - c["cut_s"]) / c["cut_s"]) ** 2
                   for m, c in zip(cuts, cases))

    k = min(range(len(results)), key=lambda i: err(results[i]))
    return TAU_R_CANDIDATES[k], results[k]


# --- 4. Oscillator ---------------------------------------------------------

def osc_tables(char):
    """Tables of the Stab oscillator, as ngspice measures them ("osc"):
    log f, Vpp in dB and duty cycle over Stab × Gate × Comp × Drive; None
    where it does not oscillate (Vpp < OSC_VPP_MIN or no frequency)."""
    grids = char["osc_grids"]
    cases = {tuple(e["knobs"][n] for n in ("stab_r", "gate_r", "comp_r",
                                           "drive_x")): e
             for e in char["osc"]}

    def cell(key, field):
        e = cases[key]
        if not e["freq"] or e["vpp"] < OSC_VPP_MIN:
            return None
        return {"log_f": math.log(e["freq"]), "vpp_db": fc.db(e["vpp"]),
                "duty": e["duty"]}[field]

    l0, p = fit_osc_gate(char)
    return dict({"grids": grids, "gate_l0": l0, "gate_p": p}, **{
        f: [[[[cell((s, g, c, d), f) for d in grids[3]] for c in grids[2]]
             for g in grids[1]] for s in grids[0]]
        for f in ("log_f", "vpp_db", "duty")})


def fit_osc_gate(char):
    """Global L0 and p of fuzz_hybrid_model.osc_gate against osc_note: the
    oscillation that survives the note (non-harmonic energy re that of the
    oscillation without a note, in dB, with a −40 dB floor). The actual
    threshold varies a lot between knobs (0.3 to 13 mV); the cutoff is
    abrupt (p ≥ 4)."""
    names = ("stab_r", "gate_r", "comp_r", "drive_x")
    osc = {tuple(e["knobs"][n] for n in names): e for e in char["osc"]}
    pts = []
    for e in char["osc_note"]:
        o = osc[tuple(e["knobs"][n] for n in names)]
        pts.append((e["amp"], min(e["nonharm_db"] + e["rms_db"] -
                                  o["rms_db"], 0.0)))

    def err(l0, p):
        return sum((max(-10.0 * math.log10(1.0 + (a / l0) ** (2.0 * p)),
                        -40.0) - max(s, -40.0)) ** 2 for a, s in pts)

    cands = [(10.0 ** (x / 40.0) * 1e-3, p) for x in range(-40, 81)
             for p in OSC_GATE_P]
    return min(cands, key=lambda c: err(*c))


# --- Report and output ------------------------------------------------------

def lock_release(entry, amp, theta, drop=LOCK_DROP_DB):
    """Input level (peak V) at which the lock lets go in a lock_grid/
    osc_lock case (with Stab), or None if there was none: letting go is
    the first block with free oscillation (non-harmonic > LOCK_FREE_DB)
    after the note, and there was a lock if the previous block was still
    within `drop` dB of the maximum."""
    step = round(fc.OSC_NOTE_BLOCK / fc.GATE_BLOCK)
    e = entry["env_db"]
    env = [sum(e[k * step:(k + 1) * step]) / step
           for k in range(len(e) // step)]
    nh = entry["nonharm_db"]
    k_f = next((k for k in range(10, len(nh)) if nh[k] > LOCK_FREE_DB),
               len(nh))
    if env[k_f - 1] < max(env[:10]) - drop:
        return None
    return amp * math.exp(-theta * k_f * fc.OSC_NOTE_BLOCK)


def lock_table(char):
    """Lock table: l_rel from lock_release over LOCK_STABS × Gate × Comp ×
    Drive of LOCK_GRIDS (LOCK_HOLD, no lock, where it does not lock or
    does not oscillate), quantized to LOCK_BITS in log between the
    smallest value and LOCK_HOLD. 5 Stab points and 4 bits give the same
    as the full table against ngspice (LockTest); without 0.05 it drops a
    lot. Stab 1.0 does carry values: there the note goes into free
    oscillation at full level and l_rel marks when."""
    grids = char["lock_grids"]
    theta = char["lock_decays"][-1][0]
    names = ("stab_r", "gate_r", "comp_r", "drive_x")
    rel = {}
    for e in char["lock_grid"]:
        r = lock_release(e, char["lock_amp"], theta)
        rel[tuple(e["knobs"][n] for n in names)] = min(
            r if r is not None else fhm.LOCK_HOLD, fhm.LOCK_HOLD)
    cells = [[[[rel.get((s, g, c, d), fhm.LOCK_HOLD) for d in grids[3]]
               for c in grids[2]] for g in grids[1]] for s in LOCK_STABS]
    flat = [v for a in cells for b in a for c in b for v in c]
    lo, hi = math.log(min(flat)), math.log(fhm.LOCK_HOLD)
    top = (1 << LOCK_BITS) - 1
    q = [[[[round((math.log(v) - lo) / (hi - lo) * top) for v in c]
           for c in b] for b in a] for a in cells]
    return {"grids": [list(LOCK_STABS)] + [list(g) for g in grids[1:]],
            "log_lo": lo, "q": q, "bits": LOCK_BITS}

def _tables(grids, points, names, depth):
    """Nested tables over the grids (and per level if depth is larger than
    the number of grids): table[i0][i1]...[level]."""
    def cell(key, name):
        v = points[tuple(key)]
        return [lv[name] for lv in v] if depth > len(grids) else v[name]

    def nest(prefix, name):
        if len(prefix) == len(grids):
            return cell(prefix, name)
        return [nest(prefix + [v], name) for v in grids[len(prefix)]]

    return {n: nest([], n) for n in names}


def steady_scores(params, char):
    """Note cases that meet H1, H2 and H3 (steady state)."""
    h1 = h2 = h3 = 0
    for n in char["notes"]:
        k = n["knobs"]
        p = fhm.point_params(params, _key(k), n["amp"])
        m = fhm.steady_note(p, n["amp"])
        h1 += abs(m["rms_db"] - n["rms_db"]) <= 1.0
        h2 += all(abs(hm - hr) <= 3.0
                  for hm, hr in zip(m["harm_db"], n["harm_db"])
                  if hr > HARM_SIGNIFICANT)
        h3 += abs(m["even_odd_db"] - n["even_odd_db"]) <= 3.0
    return h1, h2, h3


def small_signal_scores(params, char, os_factor=2):
    """AC cases that meet H7 with the model's digital response."""
    ok = 0
    for e in char["ac"]:
        m = fhm.FuzzHybrid(char["fs"], e["knobs"], params, os_factor)
        ok += all(abs(m.small_signal_db(f) - ref) <= 1.5
                  for f, ref in zip(e["freq"], e["db"])
                  if AC_BAND[0] <= f <= AC_BAND[1])
    return ok


def gate_scores(cuts, cases):
    return sum(abs(m - c["cut_s"]) <= 0.2 * c["cut_s"]
               for m, c in zip(cuts, cases))


def report(params, char, cuts):
    n = len(char["notes"])
    h1, h2, h3 = steady_scores(params, char)
    print(f"H1 level ±1 dB:         {h1}/{n}")
    print(f"H2 harmonics ±3 dB:     {h2}/{n}")
    print(f"H3 even/odd ±3 dB:      {h3}/{n}")
    if "offgrid" in char:
        o1, o2, o3 = steady_scores(params, dict(char, notes=char["offgrid"]))
        print(f"off grid H1/H2/H3: {o1}/{o2}/{o3} of "
              f"{len(char['offgrid'])}")
    print(f"H4 cutoff ±20 %:        {gate_scores(cuts, char['gate'])}/"
          f"{len(cuts)}  (τr = {params['tau_r']} s)")
    print(f"H7 AC ±1.5 dB:          {small_signal_scores(params, char)}/"
          f"{len(char['ac'])}")


def update_lock():
    """Only the lock table, on the existing hybrid.json (it does not refit
    the rest)."""
    with open(CHAR_PATH, encoding="ascii") as f:
        char = json.load(f)
    params = fhm.load_params()
    params["lock"] = lock_table(char)
    with open(fhm.PARAMS_PATH, "w", encoding="ascii") as f:
        json.dump(params, f, indent=1)
    top = (1 << LOCK_BITS) - 1
    flat = [v for a in params["lock"]["q"] for b in a for c in b for v in c]
    print(f"wrote {os.path.relpath(fhm.PARAMS_PATH)}: lock at "
          f"{sum(v < top for v in flat)} of {len(flat)} points")


def main():
    if sys.argv[1:] == ["--lock-only"]:
        update_lock()
        return
    with open(CHAR_PATH, encoding="ascii") as f:
        char = json.load(f)
    grids = char["grids"]
    keys = [_key(e["knobs"]) for e in char["ac"]]
    with multiprocessing.Pool() as pool:
        acs = dict(zip(keys, pool.map(_fit_ac_small, char["ac"])))
        cores = fit_cores(acs, char, pool)
        vol_ref = char["volume"][-1]["rms_db"]
        params = {"grid": char["grid"], "grids": grids,
                  "levels": sorted(fc.NOTE_AMPS),
                  "ac": _tables(grids, acs, fhm.AC_PARAMS, len(grids)),
                  "core": _tables(grids, cores, fhm.CORE_PARAMS,
                                  len(grids) + 1),
                  "volume_db": [v["rms_db"] - vol_ref for v in char["volume"]],
                  "tau_a": 0.1 / ENV_RATIO, "tau_r": 0.1,
                  "osc": osc_tables(char), "lock": lock_table(char)}
        tau_r, cuts = fit_gate(params, char["gate"], pool)
    params.update(tau_r=tau_r, tau_a=tau_r / ENV_RATIO)
    with open(fhm.PARAMS_PATH, "w", encoding="ascii") as f:
        json.dump(params, f, indent=1)
    print("wrote", os.path.relpath(fhm.PARAMS_PATH))
    report(params, char, cuts)


if __name__ == "__main__":
    main()
