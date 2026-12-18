#!/usr/bin/env python3
"""Compara tools/tb_model.py con la caracterización de ngspice
(effects/tone-bender/spice/ref/): forma de onda, armónicos y nivel.

Las ondas de ngspice están muestreadas a 44.1 kHz tomando una de cada OS
muestras del transitorio a 8x; el modelo corre a 44.1 kHz · TB_OS (por
defecto el mismo OS) y se toma igual, así que se comparan muestra a
muestra en los mismos instantes.

Necesita numpy (contenedor dsp_ubuntu). Uso:
  [TB_ITERS=n] [TB_ITERS1=n] [TB_OS=n] tb_compare.py [--casos]
"""

import json
import math
import multiprocessing
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tb_model as tm  # noqa: E402
import tb_ref  # noqa: E402

FS, OS = tb_ref.FS, tb_ref.OS
REF = tb_ref.REF_DIR
ITERS = int(os.environ.get("TB_ITERS", "0")) or None   # 2: tiempo real
ITERS1 = int(os.environ.get("TB_ITERS1", "0")) or None  # etapa 1 aparte
OS_MODEL = int(os.environ.get("TB_OS", "0")) or OS     # sobremuestreo


def _run(job):
    kind, args, n = job
    if kind == "sine":
        f, a, rf, tn = args
        src = lambda k: a * math.sin(2 * math.pi * f * k / (FS * OS_MODEL))
    elif kind == "pluck":
        rf, = args
        p = tb_ref.PLUCK
        f, a, rf, tn = p["freq"], p["amp"], rf, 0.5
        src = lambda k: a * math.exp(-k / (FS * OS_MODEL) / p["tau"]) * \
            math.sin(2 * math.pi * f * k / (FS * OS_MODEL))
    else:
        b = tb_ref.BURST
        rf, tn = 0.0, 0.5

        def src(k):
            t = k / (FS * OS_MODEL)
            return b["amp"] * math.sin(2 * math.pi * b["freq"] * t) * \
                (1 - 1 / (1 + math.exp(min(-(t - b["on"]) / 1e-4, 700))))
    m = tm.ToneBender(FS * OS_MODEL, rf, tn, 1.0, iters=ITERS)
    m.iters1 = ITERS1
    out = []
    for k in range(n * OS_MODEL):
        y = m.step(src(k))
        if k % OS_MODEL == 0:
            out.append(y)
    return np.array(out)


def _err_db(y, ref):
    return float(20 * np.log10(np.sqrt(np.mean((y - ref) ** 2)) /
                               np.sqrt(np.mean(ref ** 2))))


def main():
    c = json.load(open(os.path.join(REF, "caracterizacion.json")))
    w = np.load(os.path.join(REF, "ondas.npz"))
    jobs, refs, names = [], [], []
    for s in c["sines"]:
        key = (f"sine_{s['freq']:g}_{s['amp']:g}_{s['rf']:g}_{s['tn']:g}"
               "_out")
        jobs.append(("sine", (s["freq"], s["amp"], s["rf"], s["tn"]),
                     len(w[key])))
        refs.append(w[key])
        names.append(key[5:-4])
    for p in c["plucks"]:
        key = f"pluck_{p['rf']:g}_out"
        jobs.append(("pluck", (p["rf"],), len(w[key])))
        refs.append(w[key])
        names.append(key[:-4])
    jobs.append(("burst", (), len(w["burst_out"])))
    refs.append(w["burst_out"])
    names.append("burst")
    with multiprocessing.Pool(os.cpu_count()) as pool:
        ys = pool.map(_run, jobs)
    worst, worst_lvl = -1e9, 0.0
    for name, y, ref, job in zip(names, ys, refs, jobs):
        tail = slice(-int(0.1 * FS), None)
        e_all = _err_db(y, ref)
        e_tail = _err_db(y[tail], ref[tail])
        lvl = 20 * np.log10(np.sqrt(np.mean(y[tail] ** 2)) /
                            np.sqrt(np.mean(ref[tail] ** 2)))
        line = f"{name:24s} error {e_all:6.1f} dB (final {e_tail:6.1f})" \
            f"  nivel {lvl:+5.2f} dB"
        if job[0] == "sine":
            f = job[1][0]
            hy = tb_ref._harmonics(y[tail], f, FS, 5)
            hr = tb_ref._harmonics(ref[tail], f, FS, 5)
            line += "  arm. " + " ".join(f"{a - b:+5.1f}" for a, b in
                                         zip(hy, hr))
        worst = max(worst, e_all)
        worst_lvl = max(worst_lvl, abs(lvl))
        print(line)
    print(f"peor error de forma de onda: {worst:.1f} dB; "
          f"peor nivel: ±{worst_lvl:.2f} dB")


if __name__ == "__main__":
    main()
