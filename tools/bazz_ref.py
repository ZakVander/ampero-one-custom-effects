#!/usr/bin/env python3
"""Genera la caracterización de ngspice del Bazz Fuss (fase 1).

Corre el circuito de effects/bazz-fuss/spice/bazz_fuss.cir con el
macromodelo del MPSA13 y guarda:
  ref/caracterizacion.json  punto de operación, curvas del dispositivo,
                            respuesta en frecuencia, métricas de los senos
                            y de la ráfaga
  ref/ondas.npz             formas de onda a 44.1 kHz (senos y ráfaga)

Es una referencia INFORMATIVA: las ecuaciones del modelo suponen un solo
transistor equivalente y no se espera que coincidan (ver modelo.md).

Necesita ngspice y numpy (correr dentro del contenedor dsp_ubuntu).
Uso:
  bazz_ref.py                    caracterización completa con el MPSA13
  bazz_ref.py --device 2N3904    solo punto de operación y curvas del
                                 dispositivo (para bazz_fit.py), en
                                 ref/caracterizacion_2n3904.json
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
# abstol=1e-15 atasca la ráfaga después del corte; abstol y vntol por
# defecto con reltol=1e-6 dan lo mismo en los senos (< 1 mV).
OPTIONS = ".options reltol=1e-6 temp=27 tnom=27"

SINE_FREQS = [100.0, 1000.0]
SINE_AMPS = [0.1, 0.5]  # V en la entrada del pedal (antes de A)
GAINS = [0.1, 1.0, 10.0]
SINE_DUR = 0.2
BURST = {"freq": 1000.0, "amp": 0.5, "gain": 10.0, "on": 0.1, "dur": 0.6}


def _ngspice(deck, files):
    """Corre ngspice en lote en un directorio temporal; devuelve los
    archivos pedidos como arreglos de numpy."""
    if not shutil.which("ngspice"):
        raise SystemExit("ngspice no está en el PATH (usar dsp_ubuntu)")
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("bazz_fuss.cir", "mpsa13.sub", "2n3904.sub",
                     "diodos.lib"):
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
    """Punto de operación de DC (C1 y C2 abiertos)."""
    (d,) = _ngspice(_deck("VIN in 0 0",
                          "op\nwrdata op.txt v(b) v(c) i(VCC)"), ["op.txt"])
    vb, vc, ivcc = d[0, 1], d[0, 3], -d[0, 5]
    return {"vb": vb, "vc": vc, "i_r1": (9.0 - vc) / 10e3, "i_vcc": ivcc}


# Dispositivos: archivo del subcircuito y barrido de V_BE para Ic(Vbe).
DEVICES = {"MPSA13": ("mpsa13.sub", "0.7 1.3 0.005"),
           "2N3904": ("2n3904.sub", "0.4 0.9 0.0025")}


def device_operating_point(name):
    """Punto de operación del circuito con otro transistor."""
    sub = DEVICES[name][0]
    deck = ("* Bazz Fuss, " + name + "\n.include " + sub +
            "\n.include diodos.lib\n" + OPTIONS +
            "\nVCC vcc 0 9\nVIN in 0 0\nC1 in b 2.2u\nD1 c b D1N914\n"
            "R1 vcc c 10k\nX1 c b 0 " + name + "\nC2 c a 0.1u\nRP a 0 100k"
            "\n.control\nop\nwrdata op.txt v(b) v(c) i(VCC)\n.endc\n.end\n")
    (d,) = _ngspice(deck, ["op.txt"])
    vb, vc, ivcc = d[0, 1], d[0, 3], -d[0, 5]
    return {"vb": vb, "vc": vc, "i_r1": (9.0 - vc) / 10e3, "i_vcc": ivcc}


def device_curves(name="MPSA13"):
    """Ic(Vbe) a Vce = 5 V y saturación con R1 = 10 k a 9 V (M2)."""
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
    """Respuesta de pequeña señal de v(a) / (A·Vi), de 10 Hz a 20 kHz."""
    (d,) = _ngspice(_deck("VIN in 0 DC 0 AC 1",
                          "ac dec 20 10 20k\nwrdata ac.txt v(a)"),
                    ["ac.txt"])
    h = d[:, 1] + 1j * d[:, 2]
    return {"freq": d[:, 0].tolist(),
            "mag_db": (20 * np.log10(np.abs(h))).tolist(),
            "phase_deg": np.degrees(np.angle(h)).tolist()}


def _tran(source, dur):
    """Transitorio a FS·OS; devuelve (t, v(a), v(b), v(c))."""
    step = 1.0 / (FS * OS)
    ctrl = (f"set interpolate\noption interp\ntran {step:.6e} {dur} 0 "
            f"{step:.6e}\nwrdata tr.txt v(a) v(b) v(c)")
    (d,) = _ngspice(_deck(source, ctrl), ["tr.txt"])
    t = np.arange(int(round(dur * FS * OS))) * step
    cols = [np.interp(t, d[:, 0], d[:, k]) for k in (1, 3, 5)]
    return (t, *cols)


def _harmonics(x, freq, rate, count=10):
    """Amplitud (dB re 1 V) de los armónicos 1..count sobre un número entero
    de períodos al final de x."""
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
    """Ráfaga y silencio: corrimiento de la polarización (M6)."""
    b = BURST
    # Ventana suave (0.1 ms): la condición "time < t ? : " deja al
    # simulador con pasos diminutos después del corte.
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
    path = os.path.join(REF_DIR, f"caracterizacion_{name.lower()}.json")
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
    with open(os.path.join(REF_DIR, "caracterizacion.json"), "w") as f:
        json.dump(out, f, indent=1)
    np.savez_compressed(os.path.join(REF_DIR, "ondas.npz"), **waves)
    print(json.dumps(out["op"], indent=1))


if __name__ == "__main__":
    main()
