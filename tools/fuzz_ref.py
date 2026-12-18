#!/usr/bin/env python3
"""Genera las referencias de ngspice del Fuzz Factory para las pruebas del
modelo DK (effects/fuzz-factory/spice/ref/referencia.json).

Para cada biblioteca de modelos (modelos_em.lib = nivel A, la misma física
que el modelo de Python; modelos.lib = nivel B, la tarjeta completa) corre:
  dc   : tensiones de las uniones en varios juegos de perillas
  note : nota de 196 Hz a 10, 100 y 500 mV, v(out) muestreada a 44.1 kHz
  osc  : sin señal (pulso de 1 mV), vpp y frecuencia de v(out)

Necesita ngspice (en el PATH o en el contenedor distrobox dsp_ubuntu).
Uso:
  fuzz_ref.py            regenera referencia.json
"""

import json
import math
import os
import re
import shutil
import subprocess
import tempfile

import fuzz_factory_model as ffm

FS = 44100
REF_PATH = os.path.join(ffm.SPICE_DIR, "ref", "referencia.json")
LIBS = {"em": "modelos_em.lib", "full": "modelos.lib"}
OPTIONS = ".options reltol=1e-6 vntol=1e-9 abstol=1e-15"

MID = {"stab_r": 0.0, "comp_r": 0.5, "gate_r": 0.5, "drive_x": 0.5,
       "vol_x": 0.5}


def knobs(**kw):
    k = dict(MID)
    k.update(kw)
    return k


DC_CASES = [
    knobs(),
    knobs(stab_r=0.9, gate_r=1.0),
    knobs(gate_r=0.0),
    knobs(comp_r=0.0, drive_x=1.0),
    knobs(stab_r=0.0, comp_r=0.0, gate_r=0.0, drive_x=0.0, vol_x=0.0),
    knobs(stab_r=1.0, comp_r=1.0, gate_r=1.0, drive_x=1.0, vol_x=1.0),
]

NOTE = {"freq": 196.0, "amps": [0.01, 0.1, 0.5], "dur": 0.03,
        "os": 8, "knobs": knobs()}

# Casos de oscilación: (perillas, ¿entra en las pruebas unitarias?). Los
# que no entran (lentos de simular en Python) solo van al informe.
OSC = {"dur": 0.3, "from": 0.1, "os": 8,
       "pulse": "PULSE(0 1m 1m 10u 10u 100u 1)",
       "cases": [
           (knobs(stab_r=0.8, gate_r=0.5, drive_x=0.0), True),
           (knobs(stab_r=0.8, gate_r=0.5, drive_x=0.5), True),
           (knobs(stab_r=0.8, gate_r=1.0, drive_x=0.5), False),
           (knobs(stab_r=0.8, gate_r=0.1, drive_x=0.9), False),
           (knobs(stab_r=0.0, gate_r=0.5, drive_x=0.5), True),
           (knobs(stab_r=0.8, gate_r=0.05, drive_x=0.5), False),
           (knobs(stab_r=0.8, gate_r=0.5, comp_r=0.0, drive_x=0.5), True),
       ]}


def transistor_pins():
    """[(c, b, e)] de los transistores, en el orden del netlist."""
    _, elements = ffm.parse_netlist(ffm.NETLIST)
    return [pins for kind, _, pins, _ in elements if kind == "q"]


def _ngspice_cmd():
    if shutil.which("ngspice"):
        return ["ngspice", "-b"]
    return ["distrobox", "enter", "dsp_ubuntu", "--", "ngspice", "-b"]


def run_ngspice(text, workdir):
    path = os.path.join(workdir, "banco.sp")
    with open(path, "w", encoding="ascii") as f:
        f.write(text)
    out = subprocess.run(_ngspice_cmd() + [path], cwd=workdir, check=True,
                         capture_output=True, text=True)
    return out.stdout


def header(lib, source):
    return (f"* banco generado por fuzz_ref.py\n"
            f".include {os.path.join(ffm.SPICE_DIR, lib)}\n"
            f".include {ffm.NETLIST}\n{source}\n{OPTIONS}\n.control\n")


def alter(k):
    return "".join(f"alterparam {n}={v}\n" for n, v in k.items()) + "reset\n"


def _v(node):
    return "0" if node == "0" else f"v({node})"


def run_dc(lib, workdir):
    body = ""
    for idx, k in enumerate(DC_CASES):
        body += alter(k) + "op\n"
        for q, (c, b, e) in enumerate(transistor_pins()):
            body += (f"let vbe = {_v(b)}-{_v(e)}\nlet vbc = {_v(b)}-{_v(c)}\n"
                     f"echo \"DC {idx} {q} $&vbe $&vbc\"\n")
        body += "destroy all\n"
    text = header(lib, "VG gtr 0 DC 0") + body + ".endc\n.end\n"
    res = [[None] * len(transistor_pins()) for _ in DC_CASES]
    for m in re.finditer(r"^DC (\d+) (\d+) (\S+) (\S+)$",
                         run_ngspice(text, workdir), re.M):
        res[int(m.group(1))][int(m.group(2))] = [float(m.group(3)),
                                                float(m.group(4))]
    return [{"knobs": k, "junctions": r} for k, r in zip(DC_CASES, res)]


def tran(lib, workdir, source, cases, dur, os_factor, out_fs=FS):
    """Corre una transitoria por caso; devuelve v(out) muestreada a out_fs
    (44.1 kHz por defecto; sin filtro: lo que pase de out_fs/2 se pliega)."""
    tmax = 1.0 / (FS * os_factor)
    body = ""
    for idx, (k, extra) in enumerate(cases):
        body += alter(dict(k, **extra))
        body += (f"tran {1.0 / out_fs!r} {dur!r} 0 {tmax!r}\n"
                 f"linearize v(out)\n"
                 f"wrdata caso{idx}.txt v(out)\ndestroy all\n")
    text = header(lib, source) + body + ".endc\n.end\n"
    run_ngspice(text, workdir)
    waves = []
    for idx in range(len(cases)):
        with open(os.path.join(workdir, f"caso{idx}.txt"),
                  encoding="ascii") as f:
            waves.append([float(line.split()[1]) for line in f if line.strip()])
    return waves


def run_note(lib, workdir):
    cases = [(NOTE["knobs"], {"amp": a}) for a in NOTE["amps"]]
    source = (f".param amp=0.1\n"
              f"VG gtr 0 SIN(0 {{amp}} {NOTE['freq']!r})")
    waves = tran(lib, workdir, source, cases, NOTE["dur"], NOTE["os"])
    return [{"amp": a, "out": w} for a, w in zip(NOTE["amps"], waves)]


def run_osc(lib, workdir):
    cases = [(k, {}) for k, _ in OSC["cases"]]
    waves = tran(lib, workdir, f"VG gtr 0 {OSC['pulse']}", cases,
                  OSC["dur"], OSC["os"])
    start = round(OSC["from"] * FS)
    res = []
    for (k, unit), w in zip(OSC["cases"], waves):
        vpp, freq = ffm.osc_metrics(w[start:], FS)
        res.append({"knobs": k, "unit": unit, "vpp": vpp, "freq": freq})
    return res


def main():
    ref = {"fs": FS, "note_cfg": {k: v for k, v in NOTE.items()},
           "osc_cfg": {k: v for k, v in OSC.items() if k != "cases"}}
    with tempfile.TemporaryDirectory() as workdir:
        for name, lib in LIBS.items():
            ref[name] = {"dc": run_dc(lib, workdir),
                         "note": run_note(lib, workdir),
                         "osc": run_osc(lib, workdir)}
            print(f"{name}: listo")
    os.makedirs(os.path.dirname(REF_PATH), exist_ok=True)
    with open(REF_PATH, "w", encoding="ascii") as f:
        json.dump(ref, f, indent=1)
    print("escrito", os.path.relpath(REF_PATH))


if __name__ == "__main__":
    main()
