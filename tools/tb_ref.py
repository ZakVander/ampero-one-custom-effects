#!/usr/bin/env python3
"""Caracterización de ngspice del Tone Bender MK III (fase 1).

Corre effects/tone-bender/spice/tone_bender.cir (OC44 de Holmes et al.,
Q3 con más fuga) y guarda:
  ref/caracterizacion.json  punto de operación, respuesta de pequeña
                            señal, métricas de senos, notas y ráfaga
  ref/ondas.npz             formas de onda a 44.1 kHz (salida y nodos
                            internos c12, b3, c3)

Perillas en el circuito (0..1): rf = fracción del pot Fuzz en serie
(0 = máximo fuzz), tn = cursor de Tone (0 = agudos, 1 = graves), vr =
fracción de Volume en la pata inferior. Entrada en voltios.

Necesita ngspice y numpy (correr dentro del contenedor dsp_ubuntu).
"""

import concurrent.futures
import json
import os
import shutil
import subprocess
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPICE_DIR = os.path.join(ROOT, "effects", "tone-bender", "spice")
REF_DIR = os.path.join(SPICE_DIR, "ref")
FS = 44100
OS = 8
OPTIONS = ".options temp=22.8 tnom=22.8 reltol=1e-5"
NODES = ("out", "c12", "b3", "c3", "e2")

SINE_AMPS = (0.003, 0.01, 0.03, 0.1, 0.3, 1.0)
SINE_RF = (0.0, 0.3, 0.7, 1.0)
SINE_DUR = 0.4
TONES = (0.0, 0.25, 0.5, 0.75, 1.0)
PLUCK = {"freq": 110.0, "amp": 0.3, "tau": 0.7, "dur": 2.5}
BURST = {"freq": 196.0, "amp": 0.3, "on": 0.2, "dur": 0.6}


def _ngspice(deck, files):
    """Corre ngspice en lote en un directorio temporal; devuelve los
    archivos pedidos como arreglos de numpy."""
    if not shutil.which("ngspice"):
        raise SystemExit("ngspice no está en el PATH (usar dsp_ubuntu)")
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("tone_bender.cir", "modelos.lib"):
            shutil.copy(os.path.join(SPICE_DIR, name), tmp)
        with open(os.path.join(tmp, "deck.cir"), "w") as f:
            f.write(deck)
        out = subprocess.run(["ngspice", "-b", "deck.cir"], cwd=tmp,
                             capture_output=True, text=True, check=False,
                             timeout=3600)
        try:
            return [np.loadtxt(os.path.join(tmp, n), ndmin=2) for n in files]
        except OSError as exc:
            raise RuntimeError(out.stdout + out.stderr) from exc


def _deck(knobs, source, control):
    rf, tn, vr = knobs
    return (f"* Tone Bender MK III\n.param rf={rf} tn={tn} vr={vr}\n"
            ".include tone_bender.cir\n" + OPTIONS + "\n" + source +
            "\n.control\n" + control + "\n.endc\n.end\n")


def operating_point():
    nodes = ("b1", "e1", "e2", "c12", "b3", "c3", "n6")
    ctrl = "op\nwrdata op.txt " + " ".join(f"v({n})" for n in nodes) + \
        " i(VEE)"
    (d,) = _ngspice(_deck((0, 0.5, 1), "VIN in 0 0", ctrl), ["op.txt"])
    out = {n: float(d[0, 2 * k + 1]) for k, n in enumerate(nodes)}
    out["i_vee"] = float(-d[0, 2 * len(nodes) + 1])
    return out


def ac_response(rf, tn):
    """Pequeña señal de v(out)/v(in), Volume al máximo."""
    (d,) = _ngspice(_deck((rf, tn, 1), "VIN in 0 DC 0 AC 1",
                          "ac dec 20 10 20k\nwrdata ac.txt v(out)"),
                    ["ac.txt"])
    h = d[:, 1] + 1j * d[:, 2]
    return {"rf": rf, "tn": tn, "freq": d[:, 0].tolist(),
            "mag_db": (20 * np.log10(np.abs(h))).tolist()}


def _tran(knobs, source, dur):
    step = 1.0 / (FS * OS)
    ctrl = (f"tran {step:.6e} {dur} 0 {step:.6e}\nwrdata tr.txt " +
            " ".join(f"v({n})" for n in NODES))
    (d,) = _ngspice(_deck(knobs, source, ctrl), ["tr.txt"])
    t = np.arange(int(round(dur * FS * OS))) * step
    return {n: np.interp(t, d[:, 0], d[:, 2 * k + 1])
            for k, n in enumerate(NODES)}


def _harmonics(x, freq, rate, count=10):
    periods = int(len(x) * freq / rate) // 2
    n = int(round(periods * rate / freq))
    seg = x[-n:] - np.mean(x[-n:])
    t = np.arange(n) / rate
    return [float(20 * np.log10(abs(2 * np.mean(
        seg * np.exp(-2j * np.pi * k * freq * t))) + 1e-30))
        for k in range(1, count + 1)]


def _waves(v):
    return {n: v[n][::OS].astype(np.float32) for n in NODES}


def sine_case(freq, amp, rf, tn):
    v = _tran((rf, tn, 1), f"VIN in 0 SIN(0 {amp} {freq})", SINE_DUR)
    rate = FS * OS
    tail = slice(-int(0.1 * rate), None)
    m = {"freq": freq, "amp": amp, "rf": rf, "tn": tn,
         "rms_out": float(np.sqrt(np.mean(v["out"][tail] ** 2))),
         "harm_out_db": _harmonics(v["out"][tail], freq, rate)}
    for n in ("c12", "b3", "c3", "e2"):
        m[n + "_min"] = float(v[n][tail].min())
        m[n + "_max"] = float(v[n][tail].max())
        m[n + "_mean"] = float(v[n][tail].mean())
    return m, _waves(v)


def pluck_case(rf):
    p = PLUCK
    src = (f"BIN in 0 V = {p['amp']}*exp(-time/{p['tau']})"
           f"*sin(2*pi*{p['freq']}*time)")
    v = _tran((rf, 0.5, 1), src, p["dur"])
    return {"rf": rf, **p}, _waves(v)


def burst_case():
    b = BURST
    src = (f"BIN in 0 V = {b['amp']}*sin(2*pi*{b['freq']}*time)"
           f"*(1 - 1/(1 + exp(-(time - {b['on']})/1e-4)))")
    v = _tran((0, 0.5, 1), src, b["dur"])
    return dict(b), _waves(v)


def sine_cases():
    cases = [(196.0, a, rf, 0.5) for a in SINE_AMPS for rf in SINE_RF]
    cases += [(196.0, 0.1, rf, tn) for rf in (0.0, 1.0) for tn in (0.0, 1.0)]
    cases += [(1000.0, a, rf, 0.5) for a in (0.03, 0.3) for rf in (0.0, 1.0)]
    return cases


def main():
    os.makedirs(REF_DIR, exist_ok=True)
    cases = sine_cases()
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        op = pool.submit(operating_point)
        acs = [pool.submit(ac_response, rf, tn) for rf in (0.0, 1.0)
               for tn in TONES]
        plucks = [pool.submit(pluck_case, rf) for rf in (0.0, 0.5, 1.0)]
        burst = pool.submit(burst_case)
        sines = [pool.submit(sine_case, *c) for c in cases]
        sine_res = [s.result() for s in sines]
        pluck_res = [p.result() for p in plucks]
        burst_res = burst.result()
        out = {"fs": FS, "op": op.result(), "ac": [a.result() for a in acs],
               "sines": [m for m, _ in sine_res],
               "plucks": [m for m, _ in pluck_res], "burst": burst_res[0]}
    waves = {}
    for (f, a, rf, tn), (_, w) in zip(cases, sine_res):
        for n, x in w.items():
            waves[f"sine_{f:g}_{a:g}_{rf:g}_{tn:g}_{n}"] = x
    for m, w in pluck_res:
        for n, x in w.items():
            waves[f"pluck_{m['rf']:g}_{n}"] = x
    for n, x in burst_res[1].items():
        waves["burst_" + n] = x
    with open(os.path.join(REF_DIR, "caracterizacion.json"), "w") as f:
        json.dump(out, f, indent=1)
    np.savez_compressed(os.path.join(REF_DIR, "ondas.npz"), **waves)
    print(json.dumps(out["op"], indent=1))


if __name__ == "__main__":
    main()
