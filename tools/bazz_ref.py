#!/usr/bin/env python3
"""Generates the ngspice characterization of the Bazz Fuss (phase 1).

Runs the circuit in effects/bazz-fuss/spice/bazz_fuss.cir with the MPSA13
macromodel and saves:
  ref/characterization.json  operating point, device curves, frequency
                            response, metrics of the sines and of the
                            burst
  ref/waves.npz             waveforms at 44.1 kHz (sines and burst)

It is an INFORMATIVE reference: the model equations assume a single
equivalent transistor and they are not expected to match (see model.md).

Needs ngspice and numpy (run inside the dsp_ubuntu container).
Usage:
  bazz_ref.py                    full characterization with the MPSA13
  bazz_ref.py --device 2N3904    only operating point and device curves
                                 (for bazz_fit.py), in
                                 ref/characterization_2n3904.json
"""

import concurrent.futures
import json
import os
import shutil
import subprocess
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPICE_DIR = os.path.join(ROOT, "effects", "bazz-fuss", "spice")
REF_DIR = os.path.join(SPICE_DIR, "ref")
FS = 44100
OS = 8
# abstol=1e-15 stalls the burst after the cutoff; default abstol and vntol
# with reltol=1e-6 give the same on the sines (< 1 mV).
OPTIONS = ".options reltol=1e-6 temp=27 tnom=27"

SINE_FREQS = [100.0, 1000.0]
SINE_AMPS = [0.1, 0.5]  # V at the pedal input (before A)
GAINS = [0.1, 1.0, 10.0]
SINE_DUR = 0.2
BURST = {"freq": 1000.0, "amp": 0.5, "gain": 10.0, "on": 0.1, "dur": 0.6}


def _ngspice(deck, files):
    """Runs ngspice in batch mode in a temporary directory; returns the
    requested files as numpy arrays."""
    if not shutil.which("ngspice"):
        raise SystemExit("ngspice is not in PATH (use dsp_ubuntu)")
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("bazz_fuss.cir", "mpsa13.sub", "2n3904.sub",
                     "diodes.lib"):
            if not os.path.exists(os.path.join(SPICE_DIR, name)):
                continue
            shutil.copy(os.path.join(SPICE_DIR, name), tmp)
        with open(os.path.join(tmp, "deck.cir"), "w") as f:
            f.write(deck)
        out = subprocess.run(["ngspice", "-b", "deck.cir"], cwd=tmp,
                             capture_output=True, text=True, check=False,
                             timeout=600)
        try:
            return [np.loadtxt(os.path.join(tmp, n), ndmin=2) for n in files]
        except OSError as exc:
            raise RuntimeError(out.stdout + out.stderr) from exc


def _deck(source, control):
    return ("* Bazz Fuss\n.include bazz_fuss.cir\n" + OPTIONS + "\n" +
            source + "\n.control\n" + control + "\n.endc\n.end\n")


def operating_point():
    """DC operating point (C1 and C2 open)."""
    (d,) = _ngspice(_deck("VIN in 0 0",
                          "op\nwrdata op.txt v(b) v(c) i(VCC)"), ["op.txt"])
    vb, vc, ivcc = d[0, 1], d[0, 3], -d[0, 5]
    return {"vb": vb, "vc": vc, "i_r1": (9.0 - vc) / 10e3, "i_vcc": ivcc}


# Devices: subcircuit file and V_BE sweep for Ic(Vbe).
DEVICES = {"MPSA13": ("mpsa13.sub", "0.7 1.3 0.005"),
           "2N3904": ("2n3904.sub", "0.4 0.9 0.0025")}


def device_operating_point(name):
    """Operating point of the circuit with another transistor."""
    sub = DEVICES[name][0]
    deck = ("* Bazz Fuss, " + name + "\n.include " + sub +
            "\n.include diodes.lib\n" + OPTIONS +
            "\nVCC vcc 0 9\nVIN in 0 0\nC1 in b 2.2u\nD1 c b D1N914\n"
            "R1 vcc c 10k\nX1 c b 0 " + name + "\nC2 c a 0.1u\nRP a 0 100k"
            "\n.control\nop\nwrdata op.txt v(b) v(c) i(VCC)\n.endc\n.end\n")
    (d,) = _ngspice(deck, ["op.txt"])
    vb, vc, ivcc = d[0, 1], d[0, 3], -d[0, 5]
    return {"vb": vb, "vc": vc, "i_r1": (9.0 - vc) / 10e3, "i_vcc": ivcc}


def device_curves(name="MPSA13"):
    """Ic(Vbe) at Vce = 5 V and saturation with R1 = 10 k at 9 V (M2)."""
    sub, sweep = DEVICES[name]
    dc = ("* Ic(Vbe)\n.include " + sub + "\n" + OPTIONS +
          "\nVC c 0 5\nVB b 0 1\nX1 c b 0 " + name + "\n.control\n"
          "dc VB " + sweep + "\nwrdata dc.txt i(VC) i(VB)\n.endc\n.end\n")
    sat = ("* Vce(sat)\n.include " + sub + "\n" + OPTIONS +
           "\nVCC vcc 0 9\nR1 vcc c 10k\nIB 0 b 1u\nX1 c b 0 " + name +
           "\n"
           ".control\ndc IB 10n 100u 10n\nwrdata sat.txt v(c) v(b)\n.endc\n"
           ".end\n")
    (d,) = _ngspice(dc, ["dc.txt"])
    (s,) = _ngspice(sat, ["sat.txt"])
    keep = np.unique(np.geomspace(1, len(s) - 1, 60).astype(int))
    return {"vbe": d[:, 0].tolist(), "ic": (-d[:, 1]).tolist(),
            "ib": (-d[:, 3]).tolist(),
            "sat_ib": s[keep, 0].tolist(), "sat_vc": s[keep, 1].tolist(),
            "sat_vb": s[keep, 3].tolist()}


def ac_response():
    """Small-signal response of v(a) / (A·Vi), from 10 Hz to 20 kHz."""
    (d,) = _ngspice(_deck("VIN in 0 DC 0 AC 1",
                          "ac dec 20 10 20k\nwrdata ac.txt v(a)"),
                    ["ac.txt"])
    h = d[:, 1] + 1j * d[:, 2]
    return {"freq": d[:, 0].tolist(),
            "mag_db": (20 * np.log10(np.abs(h))).tolist(),
            "phase_deg": np.degrees(np.angle(h)).tolist()}


def _tran(source, dur):
    """Transient at FS·OS; returns (t, v(a), v(b), v(c))."""
    step = 1.0 / (FS * OS)
    ctrl = (f"set interpolate\noption interp\ntran {step:.6e} {dur} 0 "
            f"{step:.6e}\nwrdata tr.txt v(a) v(b) v(c)")
    (d,) = _ngspice(_deck(source, ctrl), ["tr.txt"])
    t = np.arange(int(round(dur * FS * OS))) * step
    cols = [np.interp(t, d[:, 0], d[:, k]) for k in (1, 3, 5)]
    return (t, *cols)


def _harmonics(x, freq, rate, count=10):
    """Amplitude (dB re 1 V) of harmonics 1..count over a whole number of
    periods at the end of x."""
    periods = int(len(x) * freq / rate) // 2
    n = int(round(periods * rate / freq))
    seg = x[-n:] - np.mean(x[-n:])
    t = np.arange(n) / rate
    out = []
    for k in range(1, count + 1):
        c = 2 * np.mean(seg * np.exp(-2j * np.pi * k * freq * t))
        out.append(float(20 * np.log10(abs(c) + 1e-30)))
    return out


def sine_case(freq, amp, gain):
    src = f"VIN in 0 SIN(0 {gain * amp} {freq})"
    _, va, vb, vc = _tran(src, SINE_DUR)
    rate = FS * OS
    tail = slice(-int(0.02 * rate), None)
    metrics = {"freq": freq, "amp": amp, "gain": gain,
               "rms_a": float(np.sqrt(np.mean(va[tail] ** 2))),
               "vc_min": float(vc[tail].min()), "vc_max": float(vc[tail].max()),
               "vb_mean": float(vb[tail].mean()),
               "harm_a_db": _harmonics(va, freq, rate)}
    return metrics, va[::OS].astype(np.float32)


def burst_case():
    """Burst and silence: bias shift (M6)."""
    b = BURST
    # Soft window (0.1 ms): the "time < t ? : " condition leaves the
    # simulator with tiny steps after the cutoff.
    src = (f"BIN in 0 V = {b['gain'] * b['amp']}*sin(2*pi*{b['freq']}*time)"
           f"*(1 - 1/(1 + exp(-(time - {b['on']})/1e-4)))")
    _, va, vb, vc = _tran(src, b["dur"])
    ms = FS * OS // 1000
    n = len(vc) // ms
    vc_ms = vc[:n * ms].reshape(n, ms).mean(axis=1)
    vb_ms = vb[:n * ms].reshape(n, ms).mean(axis=1)
    return ({"vc_mean_ms": vc_ms.tolist(), "vb_mean_ms": vb_ms.tolist(),
             **b}, va[::OS].astype(np.float32))


def main_device(name):
    out = {"device_name": name, "op": device_operating_point(name),
           "device": device_curves(name)}
    path = os.path.join(REF_DIR, f"characterization_{name.lower()}.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps(out["op"], indent=1))


def main():
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--device":
        return main_device(sys.argv[2].upper())
    os.makedirs(REF_DIR, exist_ok=True)
    cases = [(f, a, g) for f in SINE_FREQS for a in SINE_AMPS for g in GAINS]
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        jobs = {"op": pool.submit(operating_point),
                "device": pool.submit(device_curves),
                "ac": pool.submit(ac_response),
                "burst": pool.submit(burst_case)}
        sines = [pool.submit(sine_case, *c) for c in cases]
        res = {k: j.result() for k, j in jobs.items()}
        sine_res = [s.result() for s in sines]
    waves = {f"sine_{f:g}_{a:g}_{g:g}": w
             for (f, a, g), (_, w) in zip(cases, sine_res)}
    waves["burst"] = res["burst"][1]
    out = {"fs": FS, "op": res["op"], "device": res["device"],
           "ac": res["ac"], "sines": [m for m, _ in sine_res],
           "burst": res["burst"][0]}
    with open(os.path.join(REF_DIR, "characterization.json"), "w") as f:
        json.dump(out, f, indent=1)
    np.savez_compressed(os.path.join(REF_DIR, "waves.npz"), **waves)
    print(json.dumps(out["op"], indent=1))


if __name__ == "__main__":
    main()
