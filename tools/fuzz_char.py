#!/usr/bin/env python3
"""Characterization of the Fuzz Factory with ngspice (phase B0 of plan B).

Runs the circuit with the FULL card (models.lib) and saves the metrics used
by the design and the tests of the hybrid model in
effects/fuzz-factory/spice/ref/characterization.json:

  ac    : small-signal response (dB) from the guitar to v(out), per
          Gate × Comp × Drive (Stab 0, Volume 1)
  notes : 200 Hz note at NOTE_AMPS (10 to 500 mV), per Gate × Comp × Drive:
          RMS, harmonics 1-8 (dB re 1 V) and asymmetry (even/odd)
  gate  : decaying 0.5 V note (τ = 0.2 s), per Gate × Comp: envelope in
          10 ms blocks and cutoff time
  osc   : no signal (1 mV pulse), per Stab × Gate × Comp × Drive
          (OSC_GRIDS):
          vpp, frequency, duty cycle and RMS
  volume: 100 mV note with the knobs at noon, per Volume
  osc_note: sustained note (OSC_NOTE_AMPS) with OSC_NOTE_N oscillating
          knob sets: non-harmonic energy, Vpp and frequency of the residual
  osc_decay: the gate note with those knobs, with and without Stab:
          non-harmonic energy per block (when the oscillation comes back)
  stab_notes: like notes, with Stab at STAB_NOTE_STABS, in STAB_NOTE_N
          combinations of the grid
  osc_lock: locking of the oscillation to the note (the pedal's
          "sustain"): decaying notes (LOCK_DECAYS) with LOCK_N oscillating
          knob sets, with and without Stab; envelope every 10 ms and, every
          50 ms, non-harmonic energy, fundamental and frequency of the
          residual. Saves the waves at 44.1 kHz in LOCK_WAVES (not
          versioned) to listen to them
  lock_grid: like osc_lock, on the LOCK_GRIDS grid (the oscillating
          ones), only with Stab and the slow decay, without saving waves:
          the lock table comes from it
  osc_offgrid: like osc, in OSC_OFFGRID_N random combinations of the four
          knobs (tests the interpolation of the tables)
  offgrid: like notes, in OFFGRID_N random combinations of Gate, Comp and
          Drive off the grid (fixed seed): tests the interpolation of the
          hybrid model between points

Grids: ac, notes and gate use KNOB_GRIDS (Gate and Comp dense near 0,
where the circuit changes abruptly because the resistances are small;
Drive with GRID; Stab with STAB_GRID: it changes the note a lot); osc uses
OSC_GRIDS and volume, GRID. Takes ~2 hours (needs ngspice).
Usage:
  fuzz_char.py                 all stages
  fuzz_char.py gate notes      only those (updates the existing JSON)
"""

import cmath
import json
import math
import multiprocessing
import os
import random
import sys
import tempfile

import fuzz_factory_model as ffm
import fuzz_ref as fr

LIB = "models.lib"
FS = fr.FS
OS = 8
GRID = (0.0, 0.25, 0.5, 0.75, 1.0)
DENSE = (0.0, 0.02, 0.05, 0.1, 0.18, 0.3, 0.5, 0.75, 1.0)
STAB_GRID = (0.0, 1.0)   # Stab: almost linear level (stab_notes)
KNOB_GRIDS = (DENSE, DENSE, GRID, STAB_GRID)   # Gate, Comp, Drive, Stab
# osc: Stab, Gate, Comp, Drive. The frequency changes fast with Stab and
# Comp near 0 (at 0 it does not oscillate) and with Drive near 1.
OSC_GRIDS = ((0.02, 0.05, 0.1, 0.18, 0.3, 0.5, 0.75, 1.0), DENSE, DENSE,
             (0.0, 0.25, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0))
NOTE_F = 200.0                       # 100 ms = exactly 20 periods
NOTE_AMPS = (0.01, 0.02, 0.04, 0.1, 0.2, 0.5)
NOTE_DUR, NOTE_FROM = 0.2, 0.1
GATE_DUR, GATE_BLOCK = 1.5, 0.01
GATE_THETA = 5.0                     # 1/τ of the decaying note
OSC_DUR, OSC_FROM = 0.3, 0.1
OFFGRID_N = 20
OSC_OFFGRID_N = 40
OSC_NOTE_N = 40                      # oscillating combinations (from "osc")
OSC_NOTE_AMPS = (0.0003, 0.001, 0.002, 0.003, 0.01, 0.03, 0.1, 0.3)
STAB_NOTE_N = 60                     # combinations of the note grid
STAB_NOTE_STABS = (0.25, 0.5, 1.0)
OSC_NOTE_DUR, OSC_NOTE_FROM = 0.4, 0.2
OSC_NOTE_BLOCK = 0.05                # s, blocks of the decaying note
OSC_NOTE_FS = FS * 8                 # osc_note and osc_decay: output at 8x
LOCK_N = 96                          # oscillating combinations (from "osc")
LOCK_DECAYS = ((5.0, 1.8), (1.5, 4.5))   # (1/τ, duration in s); 0.5 V
LOCK_AMP = 0.5
# lock_grid: Stab, Gate, Comp, Drive (subset of OSC_GRIDS); only with Stab
# and the slow decay; the ones that do not oscillate are skipped
LOCK_GRIDS = ((0.02, 0.05, 0.1, 0.18, 0.3, 0.5, 0.75, 1.0),
              (0.1, 0.18, 0.3, 0.5, 0.75, 1.0), (0.05, 0.3, 1.0),
              (0.0, 0.25, 0.5, 0.7, 0.8, 0.9, 1.0))
LOCK_WAVES = os.path.join(os.path.dirname(__file__), "..", "work",
                          "fuzz-lock", "waves.npz")
OUT_PATH = os.path.join(ffm.SPICE_DIR, "ref", "characterization.json")


def _k(stab=0.0, comp=0.5, gate=0.5, drive=0.5, vol=1.0):
    return {"stab_r": stab, "comp_r": comp, "gate_r": gate,
            "drive_x": drive, "vol_x": vol}


def _grid_knobs(stabs=None):
    """Gate × Comp × Drive of KNOB_GRIDS, for each Stab in stabs (by
    default, all those of the grid)."""
    gates, comps, drives, all_stabs = KNOB_GRIDS
    return [_k(gate=g, comp=c, drive=d, stab=st)
            for st in (stabs or all_stabs) for g in gates for c in comps
            for d in drives]


# --- Metrics --------------------------------------------------------------

def harmonic_coefs(y, f0, fs, count=8):
    """Complex coefficients (amplitude and phase) of harmonics 1..count,
    2/n·Σ y[k]·e^(−jωhk) (y with whole periods)."""
    n = len(y)
    res = []
    for h in range(1, count + 1):
        w = -2j * math.pi * h * f0 / fs
        res.append(2.0 * sum(v * cmath.exp(w * k) for k, v in enumerate(y)) / n)
    return res


def db(x, floor=1e-9):
    return 20.0 * math.log10(max(x, floor))


def rms(y):
    mean = sum(y) / len(y)
    return math.sqrt(sum((v - mean) ** 2 for v in y) / len(y))


def coef_metrics(coefs, rms_value):
    """Metrics of a note from its complex harmonics: RMS, harmonics in dB,
    even/odd and phase of each harmonic relative to the fundamental,
    φh − h·φ1 (it does not depend on the input phase; for the even ones it
    changes by π if the output is inverted: it gives the polarity)."""
    h = [abs(c) for c in coefs]
    even = math.sqrt(sum(a * a for a in h[1::2]))
    odd = math.sqrt(sum(a * a for a in h[0::2]))
    p1 = cmath.phase(coefs[0])
    rel = [math.remainder(cmath.phase(c) - k * p1, 2.0 * math.pi)
           for k, c in enumerate(coefs, start=1)]
    return {"rms_db": db(rms_value), "harm_db": [db(a) for a in h],
            "even_odd_db": db(even) - db(odd), "rel_phase": rel}


def note_metrics(y):
    return coef_metrics(harmonic_coefs(y, NOTE_F, FS), rms(y))


def nonharmonic_db(y, f0, fs, guard=60.0, step=10.0):
    """Largest non-harmonic component (aliasing) in dB re the fundamental:
    spectrum with a 4-term Blackman-Harris window (side lobes at −92 dB;
    with Blackman, at −58 dB, the floor would be the window's), outside
    ±guard Hz of each harmonic, from 20 Hz to 20 kHz every `step` Hz."""
    n = len(y)
    a = (0.35875, 0.48829, 0.14128, 0.01168)
    yw = [v * (a[0] - a[1] * math.cos(2 * math.pi * k / (n - 1)) +
               a[2] * math.cos(4 * math.pi * k / (n - 1)) -
               a[3] * math.cos(6 * math.pi * k / (n - 1)))
          for k, v in enumerate(y)]

    def mag(f):
        rot, z, acc = cmath.exp(-2j * math.pi * f / fs), 1.0 + 0j, 0j
        for v in yw:
            acc += v * z
            z *= rot
        return abs(acc)

    freqs = [20.0 + step * k for k in range(int((20000.0 - 20.0) / step))]
    worst = max(mag(f) for f in freqs
                if min(f % f0, f0 - f % f0) > guard)
    return db(worst) - db(mag(f0))


def envelope(y, block):
    n = round(block * FS)
    return [db(rms(y[k:k + n])) for k in range(0, len(y) - n + 1, n)]


def cut_time(env_db, drop_db=20.0):
    """Last block (s) with the envelope within drop_db of the maximum."""
    top = max(env_db)
    last = max(k for k, v in enumerate(env_db) if v > top - drop_db)
    return (last + 1) * GATE_BLOCK


def duty(y):
    mean = sum(y) / len(y)
    return sum(v > mean for v in y) / len(y)


# --- Runs -------------------------------------------------------------------

def _ac_chunk(cases):
    with tempfile.TemporaryDirectory() as workdir:
        return _ac_cases(workdir, cases)


def run_ac(workdir, stabs=None):
    """Small-signal response, one ngspice per core (interleaved)."""
    cases = _grid_knobs(stabs)
    jobs = min(os.cpu_count() or 1, len(cases))
    with multiprocessing.Pool(jobs) as pool:
        parts = pool.map(_ac_chunk, [cases[k::jobs] for k in range(jobs)])
    out = [None] * len(cases)
    for k, part in enumerate(parts):
        out[k::jobs] = part
    return out


def _ac_cases(workdir, cases):
    body = ""
    for idx, k in enumerate(cases):
        body += fr.alter(k) + (f"ac dec 10 20 20k\nlet mag = vdb(out)\n"
                               f"wrdata ac{idx}.txt mag\ndestroy all\n")
    fr.run_ngspice(fr.header(LIB, "VG gtr 0 DC 0 AC 1") + body +
                   ".endc\n.end\n", workdir)
    res = []
    for idx, k in enumerate(cases):
        with open(os.path.join(workdir, f"ac{idx}.txt"), encoding="ascii") as f:
            rows = [line.split() for line in f if line.strip()]
        res.append({"knobs": k, "freq": [float(r[0]) for r in rows],
                    "db": [float(r[1]) for r in rows]})
    return res


def run_notes(workdir, stabs=None):
    return _note_cases(workdir, _grid_knobs(stabs))


def offgrid_knobs():
    rng = random.Random(7)
    out = []
    for _ in range(OFFGRID_N):
        g, c, d = (round(rng.uniform(0.0, 1.0), 3) for _ in range(3))
        out.append(_k(gate=g, comp=c, drive=d))
    return out


def _tran_chunk(job):
    source, cases, dur, out_fs = job
    with tempfile.TemporaryDirectory() as workdir:
        return fr.tran(LIB, workdir, source, cases, dur, OS, out_fs)


def _tran(source, cases, dur, out_fs=FS):
    """fuzz_ref.tran spread over one ngspice per core. The cases are
    distributed interleaved (k, k + jobs, ...): the expensive ones (fast
    oscillation) tend to be neighbors and, in consecutive blocks, one
    process would get almost all of them."""
    jobs = min(os.cpu_count() or 1, len(cases))
    parts = [cases[k::jobs] for k in range(jobs)]
    with multiprocessing.Pool(jobs) as pool:
        waves = pool.map(_tran_chunk, [(source, part, dur, out_fs)
                                       for part in parts])
    out = [None] * len(cases)
    for k, part in enumerate(waves):
        out[k::jobs] = part
    return out


def _note_cases(workdir, knob_list):
    cases = [(k, {"amp": a}) for k in knob_list for a in NOTE_AMPS]
    source = f".param amp=0.1\nVG gtr 0 SIN(0 {{amp}} {NOTE_F!r})"
    waves = _tran(source, cases, NOTE_DUR)
    start, stop = round(NOTE_FROM * FS), round(NOTE_DUR * FS)
    return [dict(note_metrics(w[start:stop]), knobs=k, amp=e["amp"])
            for (k, e), w in zip(cases, waves)]


def run_offgrid(workdir):
    return _note_cases(workdir, offgrid_knobs())


def run_gate(workdir, stabs=None):
    cases = [(_k(gate=g, comp=c, stab=st), {}) for st in (stabs or STAB_GRID)
             for g in KNOB_GRIDS[0] for c in KNOB_GRIDS[1]]
    waves = _tran(f"VG gtr 0 SIN(0 0.5 {NOTE_F!r} 0 {GATE_THETA!r})",
                    cases, GATE_DUR)
    res = []
    for (k, _), w in zip(cases, waves):
        env = envelope(w, GATE_BLOCK)
        res.append({"knobs": k, "env_db": env, "cut_s": cut_time(env)})
    return res


def _osc_cases(workdir, knob_list):
    cases = [(k, {}) for k in knob_list]
    waves = _tran(f"VG gtr 0 {fr.OSC['pulse']}", cases,
                    OSC_DUR)
    start = round(OSC_FROM * FS)
    res = []
    for (k, _), w in zip(cases, waves):
        seg = w[start:]
        vpp, freq = ffm.osc_metrics(seg, FS)
        res.append({"knobs": k, "vpp": vpp, "freq": freq, "duty": duty(seg),
                    "rms_db": db(rms(seg))})
    return res


def run_osc(workdir):
    stabs, gates, comps, drives = OSC_GRIDS
    return _osc_cases(workdir, [_k(stab=s, gate=g, comp=c, drive=d)
                                for s in stabs for g in gates for c in comps
                                for d in drives])


def run_osc_offgrid(workdir):
    """Random Stab, Gate, Comp and Drive (fixed seed), Stab > 0."""
    rng = random.Random(11)
    knobs = []
    for _ in range(OSC_OFFGRID_N):
        s, g, c, d = (round(rng.uniform(lo, 1.0), 3)
                      for lo in (0.05, 0.0, 0.0, 0.0))
        knobs.append(_k(stab=s, gate=g, comp=c, drive=d))
    return _osc_cases(workdir, knobs)


def residual_metrics(y, f0, fs):
    """Separates a note (whole periods of f0) from what is not harmonic,
    with an FFT (the harmonics fall on exact bins), up to 20 kHz:
    (non-harmonic energy re total in dB, Vpp and frequency of the
    residual). y at a high fs (OSC_NOTE_FS): at 44.1 kHz the ngspice
    aliasing would look like residual. Needs numpy (container)."""
    import numpy as np
    period = fs / f0
    y = np.asarray(y[:round(int(len(y) / period + 1e-9) * period)],
                   dtype=float)
    n = len(y)
    spec = np.fft.rfft(y - y.mean())
    k = np.arange(len(spec))
    step = n * f0 / fs                       # bins per harmonic
    band = (k > 0) & (k * fs / n <= 20000.0)
    harm = np.abs(k / step - np.round(k / step)) < 1e-6
    total = np.sum(np.abs(spec[band]) ** 2)
    res = np.where(band & ~harm, spec, 0.0)
    nh = np.sum(np.abs(res) ** 2)
    vpp, freq = ffm.osc_metrics(list(np.fft.irfft(res, n)), fs)
    return 10.0 * math.log10(max(nh, 1e-30) / max(total, 1e-30)), vpp, freq


def _osc_note_metrics(job):
    knobs, amp, w = job
    start = round(OSC_NOTE_FROM * OSC_NOTE_FS)
    nh, vpp, freq = residual_metrics(w[start:], NOTE_F, OSC_NOTE_FS)
    return {"knobs": knobs, "amp": amp, "rms_db": db(rms(w[start:])),
            "nonharm_db": nh, "res_vpp": vpp, "res_freq": freq}


def _decay_metrics(job):
    knobs, w = job
    n = round(OSC_NOTE_BLOCK * OSC_NOTE_FS)
    blocks = [residual_metrics(w[k:k + n], NOTE_F, OSC_NOTE_FS)[0]
              for k in range(0, len(w) - n + 1, n)]
    return {"knobs": knobs, "env_db": envelope(w[::OS], GATE_BLOCK),
            "nonharm_db": blocks}


def osc_note_knobs():
    """OSC_NOTE_N oscillating combinations of the osc grid (fixed seed);
    needs the osc stage already saved."""
    with open(OUT_PATH, encoding="ascii") as f:
        osc = json.load(f)["osc"]
    on = [e["knobs"] for e in osc if e["freq"] and e["vpp"] >= 0.05]
    return random.Random(13).sample(on, OSC_NOTE_N)


def run_osc_note(workdir):
    """Sustained 200 Hz note (OSC_NOTE_AMPS) with oscillating knobs: does
    the oscillation survive, change frequency, lock?"""
    cases = [(k, {"amp": a}) for k in osc_note_knobs() for a in OSC_NOTE_AMPS]
    source = f".param amp=0.1\nVG gtr 0 SIN(0 {{amp}} {NOTE_F!r})"
    waves = _tran(source, cases, OSC_NOTE_DUR, OSC_NOTE_FS)
    with multiprocessing.Pool() as pool:
        return pool.map(_osc_note_metrics, [(k, e["amp"], w) for (k, e), w
                                            in zip(cases, waves)])


def run_osc_decay(workdir):
    """The decaying note of the gating test, with oscillating knobs and
    with the same knobs and Stab at 0 (reference without oscillation): when
    the oscillation reappears as the note fades."""
    knobs = osc_note_knobs()
    cases = [(k, {}) for k in knobs] + [(dict(k, stab_r=0.0), {})
                                        for k in knobs]
    waves = _tran(f"VG gtr 0 SIN(0 0.5 {NOTE_F!r} 0 {GATE_THETA!r})",
                  cases, GATE_DUR, OSC_NOTE_FS)
    with multiprocessing.Pool() as pool:
        return pool.map(_decay_metrics, [(k, w) for (k, _), w
                                         in zip(cases, waves)])


def lock_knobs():
    """LOCK_N oscillating combinations of the osc grid (fixed seed,
    different from osc_note's)."""
    with open(OUT_PATH, encoding="ascii") as f:
        osc = json.load(f)["osc"]
    on = [e["knobs"] for e in osc if e["freq"] and e["vpp"] >= 0.05]
    return random.Random(19).sample(on, LOCK_N)


def _lock_metrics(job):
    """Envelope (10 ms) and, per OSC_NOTE_BLOCK block, non-harmonic energy
    re total, fundamental (dB) and frequency of the residual."""
    knobs, theta, w = job
    n = round(OSC_NOTE_BLOCK * OSC_NOTE_FS)
    blocks = [w[k:k + n] for k in range(0, len(w) - n + 1, n)]
    res = [residual_metrics(b, NOTE_F, OSC_NOTE_FS) for b in blocks]
    h1 = [db(abs(harmonic_coefs(b[::OS], NOTE_F, FS, 1)[0])) for b in blocks]
    return {"knobs": knobs, "theta": theta,
            "env_db": envelope(w[::OS], GATE_BLOCK),
            "nonharm_db": [r[0] for r in res], "h1_db": h1,
            "res_freq": [r[2] for r in res]}


def _lock_one(job):
    """One case of the decaying note, in its own ngspice: _lock_metrics
    metrics and, if requested, the wave at 44.1 kHz (float32). The 8x waves
    do not go back to the main process: they do not pile up in memory."""
    knobs, theta, dur, keep = job
    src = f"VG gtr 0 SIN(0 {LOCK_AMP!r} {NOTE_F!r} 0 {theta!r})"
    with tempfile.TemporaryDirectory() as workdir:
        w = fr.tran(LIB, workdir, src, [(knobs, {})], dur, OS,
                    OSC_NOTE_FS)[0]
    wave = None
    if keep:
        import numpy as np
        wave = np.asarray(w[::OS], dtype=np.float32)
    return _lock_metrics((knobs, theta, w)), wave


def _lock_cases(knobs, theta, dur, waves_44k=None, offset=0):
    """_lock_metrics metrics of the decaying note with each knob set: one
    case per task, in a queue shared by all the cores (no batches waiting
    for the slowest case); if waves_44k is a dict, it stores the 44.1 kHz
    waves there."""
    keep = waves_44k is not None
    jobs = [(k, theta, dur, keep) for k in knobs]
    out = []
    with multiprocessing.Pool(os.cpu_count()) as pool:
        for i, (m, wave) in enumerate(pool.imap(_lock_one, jobs), start=1):
            out.append(m)
            if keep:
                waves_44k[f"t{theta:g}_{offset + i - 1}"] = wave
            if i % 24 == 0 or i == len(jobs):
                print(f"  θ={theta:g}: {i}/{len(jobs)}", flush=True)
    return out

def run_osc_lock(workdir):
    """For each decay in LOCK_DECAYS, each knob set of lock_knobs with its
    Stab and with Stab at 0 (the note alone): does the output sustain
    above the note alone with harmonic energy (lock) and when does it let
    go?"""
    import numpy as np
    knobs = lock_knobs()
    out, waves_44k = [], {}
    for theta, dur in LOCK_DECAYS:
        out += _lock_cases(knobs, theta, dur, waves_44k)
        out += _lock_cases([dict(k, stab_r=0.0) for k in knobs], theta, dur,
                           waves_44k, len(knobs))
    os.makedirs(os.path.dirname(LOCK_WAVES), exist_ok=True)
    np.savez_compressed(LOCK_WAVES, **waves_44k)
    return out


def lock_grid_knobs():
    """The LOCK_GRIDS knob sets that oscillate according to the osc stage."""
    with open(OUT_PATH, encoding="ascii") as f:
        osc = json.load(f)["osc"]
    names = ("stab_r", "gate_r", "comp_r", "drive_x")
    on = {tuple(e["knobs"][n] for n in names) for e in osc
          if e["freq"] and e["vpp"] >= 0.05}
    return [_k(stab=s, gate=g, comp=c, drive=d)
            for s in LOCK_GRIDS[0] for g in LOCK_GRIDS[1]
            for c in LOCK_GRIDS[2] for d in LOCK_GRIDS[3]
            if (s, g, c, d) in on]


def run_lock_grid(workdir):
    theta, dur = LOCK_DECAYS[-1]
    return _lock_cases(lock_grid_knobs(), theta, dur)

def run_stab_notes(workdir):
    """The "notes" notes with Stab > 0, in STAB_NOTE_N combinations of the
    grid (fixed seed): how much the note changes with Stab (the core
    tables were measured with Stab at 0)."""
    keys = random.Random(17).sample(_grid_knobs((0.0,)), STAB_NOTE_N)
    knobs = [dict(k, stab_r=s) for k in keys for s in STAB_NOTE_STABS]
    return _note_cases(workdir, knobs)


def run_volume(workdir):
    cases = [(_k(vol=v), {}) for v in GRID]
    waves = _tran(f"VG gtr 0 SIN(0 0.1 {NOTE_F!r})", cases,
                    NOTE_DUR)
    start, stop = round(NOTE_FROM * FS), round(NOTE_DUR * FS)
    return [{"knobs": k, "rms_db": db(rms(w[start:stop]))}
            for (k, _), w in zip(cases, waves)]


STAGES = {"ac": run_ac, "volume": run_volume, "gate": run_gate,
          "notes": run_notes, "osc": run_osc, "offgrid": run_offgrid,
          "osc_offgrid": run_osc_offgrid, "osc_note": run_osc_note,
          "osc_decay": run_osc_decay, "stab_notes": run_stab_notes,
          "osc_lock": run_osc_lock, "lock_grid": run_lock_grid}


def main():
    names = sys.argv[1:] or list(STAGES)
    out = {}
    if sys.argv[1:] and os.path.exists(OUT_PATH):
        with open(OUT_PATH, encoding="ascii") as f:
            out = json.load(f)
    out.update({"fs": FS, "grid": GRID, "grids": KNOB_GRIDS,
                "osc_grids": OSC_GRIDS,
                "note_f": NOTE_F,
                "gate_block": GATE_BLOCK, "gate_theta": GATE_THETA,
                "lock_amp": LOCK_AMP, "lock_decays": LOCK_DECAYS,
                "lock_grids": LOCK_GRIDS})
    with tempfile.TemporaryDirectory() as workdir:
        for name in names:
            out[name] = STAGES[name](workdir)
            print(f"{name}: {len(out[name])} cases", flush=True)
    with open(OUT_PATH, "w", encoding="ascii") as f:
        json.dump(out, f, indent=1)
    print("wrote", os.path.relpath(OUT_PATH))


if __name__ == "__main__":
    main()
