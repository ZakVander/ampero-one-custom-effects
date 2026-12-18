#!/usr/bin/env python3
"""Report of the Bazz Fuss model against ngspice (M1, M3-M6).

It is informative: the equations assume a single equivalent transistor and
the MPSA13 macromodel has two NPNs and an internal C-E diode, so they are
not expected to match. The cases run in parallel (one process per case).

Usage:
  bazz_report.py
"""

import cmath
import json
import math
import multiprocessing
import os

import bazz_fuss_model as bm

CHAR_PATH = os.path.join(bm.ROOT, "effects", "bazz-fuss", "spice", "ref",
                         "characterization.json")
FS = 44100 * 8
AC_FREQS = [10, 20, 50, 100, 1000, 5000, 20000]
BURST_MS = [0, 50, 99, 101, 105, 110, 120, 150, 300, 599]


def harmonics_db(x, freq, rate, count=3):
    """Amplitude (dB re 1 V) of harmonics 1..count at the end of x (same
    criterion as bazz_ref._harmonics)."""
    periods = int(len(x) * freq / rate) // 2
    n = int(round(periods * rate / freq))
    seg = x[-n:]
    mean = sum(seg) / n
    out = []
    for k in range(1, count + 1):
        w = 2 * math.pi * k * freq / rate
        c = 2 * sum((v - mean) * cmath.exp(-1j * w * i)
                    for i, v in enumerate(seg)) / n
        out.append(20 * math.log10(abs(c) + 1e-30))
    return out


def run_sine(case):
    f, a, g, dur = case
    m = bm.BazzFuss(FS)
    va, vb, vc, iters = [], [], [], []
    for k in range(int(dur * FS)):
        va.append(m.step(g * a * math.sin(2 * math.pi * f * k / FS)))
        vb.append(m.vb)
        vc.append(m.vc)
        iters.append(m.iters)
    tail = int(0.02 * FS)
    h = harmonics_db(va, f, FS)
    return {"rms_a": math.sqrt(sum(v * v for v in va[-tail:]) / tail),
            "vc_min": min(vc[-tail:]), "vc_max": max(vc[-tail:]),
            "vb_mean": sum(vb[-tail:]) / tail,
            "h2": h[1] - h[0], "h3": h[2] - h[0],
            "iters_max": max(iters), "iters_mean": sum(iters) / len(iters)}


def run_burst(b):
    m = bm.BazzFuss(FS)
    amp, w, ms = b["gain"] * b["amp"], 2 * math.pi * b["freq"], FS // 1000
    vc_ms, acc = [], 0.0
    for k in range(int(b["dur"] * FS)):
        t = k / FS
        win = 1 - 1 / (1 + math.exp(min(-(t - b["on"]) / 1e-4, 700)))
        m.step(amp * math.sin(w * t) * win)
        acc += m.vc
        if (k + 1) % ms == 0:
            vc_ms.append(acc / ms)
            acc = 0.0
    return vc_ms


def report_static(ref, model):
    vb, vc = model.operating_point()
    print("M1 operating point         model     ngspice")
    print(f"   V_B [V]               {vb:9.4f} {ref['op']['vb']:9.4f}")
    print(f"   V_C [V]               {vc:9.4f} {ref['op']['vc']:9.4f}")
    print("M3 small signal [dB]       model     ngspice")
    fr, mag = ref["ac"]["freq"], ref["ac"]["mag_db"]
    for f in AC_FREQS:
        k = min(range(len(fr)), key=lambda i: abs(fr[i] - f))
        g = 20 * math.log10(abs(bm.small_signal_gain(model, f)))
        print(f"   {f:6d} Hz             {g:9.2f} {mag[k]:9.2f}")


def report_sines(ref, results):
    print("M4/M5 sines (model / ngspice)")
    print("   f     amp  A    | rms V_A       | V_C min       | V_C max"
          "       | V_B mean      | H2 dBc        | H3 dBc        | iter")
    for s, r in zip(ref["sines"], results):
        cols = [(r[k], s[k2]) for k, k2 in
                (("rms_a", "rms_a"), ("vc_min", "vc_min"),
                 ("vc_max", "vc_max"), ("vb_mean", "vb_mean"))]
        hs = s["harm_a_db"]
        cols += [(r["h2"], hs[1] - hs[0]), (r["h3"], hs[2] - hs[0])]
        txt = " | ".join(f"{a:6.2f}/{b:6.2f}" for a, b in cols)
        print(f"   {s['freq']:5g} {s['amp']:3g} {s['gain']:4g} | {txt} | "
              f"{r['iters_mean']:.1f}/{r['iters_max']}")


def main():
    with open(CHAR_PATH) as f:
        ref = json.load(f)
    cases = [(s["freq"], s["amp"], s["gain"], 0.2) for s in ref["sines"]]
    with multiprocessing.Pool(os.cpu_count()) as pool:
        burst = pool.apply_async(run_burst, (ref["burst"],))
        sines = pool.map(run_sine, cases)
        burst = burst.get()
    report_static(ref, bm.BazzFuss(FS))
    report_sines(ref, sines)
    print("M6 burst: mean V_C per ms (model / ngspice)")
    for ms in BURST_MS:
        print(f"   {ms:4d} ms  {burst[ms]:7.3f} / "
              f"{ref['burst']['vc_mean_ms'][ms]:7.3f}")


if __name__ == "__main__":
    main()
