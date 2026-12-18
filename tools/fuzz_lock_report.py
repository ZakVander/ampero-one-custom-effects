#!/usr/bin/env python3
"""Informe del enganche de la oscilación a la nota (etapa osc_lock de
fuzz_char.py, ngspice).

Con Stab la oscilación puede engancharse al tono de la nota y sostenerla
(el "sustain" del pedal). Por bloque de 50 ms compara la salida con Stab y
la de la nota sola (Stab en 0, mismas perillas) y lo clasifica:

- nota: la salida con Stab no supera a la nota sola por más de SUSTAIN_DB;
- enganche: la supera y casi toda la energía es armónica de la nota
  (no armónica < LOCKED_DB);
- libre: domina la oscilación con su propio tono (no armónica > FREE_DB);
- mezcla: el resto (la nota y la oscilación libre a la vez).

Para cada caso informa el tramo de enganche más largo: nivel de entrada al
empezar y al soltarse (la nota es LOCK_AMP·e^(−θt)) y nivel sostenido.

Uso (desde la raíz del repo):
  python3 -B tools/fuzz_lock_report.py            resumen
  python3 -B tools/fuzz_lock_report.py --casos    además, un renglón por caso
  python3 -B tools/fuzz_lock_report.py --wav N... exporta las ondas del caso
                                                  N (con y sin Stab) a WAV
"""

import argparse
import json
import math
import os
import struct
import sys
import wave

sys.path.insert(0, os.path.dirname(__file__))

import fuzz_char as fc  # noqa: E402

SUSTAIN_DB = 3.0
LOCKED_DB = -12.0
FREE_DB = -6.0
NAMES = ("stab_r", "gate_r", "comp_r", "drive_x")


def load():
    with open(fc.OUT_PATH, encoding="ascii") as f:
        return json.load(f)


def pairs(char):
    """[(con Stab, nota sola)] en el orden de la corrida: por cada θ, los
    LOCK_N casos con Stab y después los mismos con Stab en 0."""
    out = []
    lock = char["osc_lock"]
    for theta, _ in char["lock_decays"]:
        part = [e for e in lock if e["theta"] == theta]
        half = len(part) // 2
        out += list(zip(part[:half], part[half:]))
    return out


def classify(with_stab, alone):
    """Clase de cada bloque de 50 ms (ver el docstring del módulo)."""
    step = round(fc.OSC_NOTE_BLOCK / fc.GATE_BLOCK)
    out = []
    for i, nh in enumerate(with_stab["nonharm_db"]):
        a = with_stab["env_db"][i * step:(i + 1) * step]
        b = alone["env_db"][i * step:(i + 1) * step]
        diff = sum(a) / len(a) - sum(b) / len(b)
        if nh > FREE_DB:
            out.append("libre")
        elif diff <= SUSTAIN_DB:
            out.append("nota")
        elif nh < LOCKED_DB:
            out.append("enganche")
        else:
            out.append("mezcla")
    return out


def longest_lock(classes):
    """(primer bloque, cantidad) del tramo de enganche más largo."""
    best, start = (0, 0), None
    for i, c in enumerate(classes + ["fin"]):
        if c == "enganche" and start is None:
            start = i
        elif c != "enganche" and start is not None:
            best = max(best, (i - start, start), key=lambda b: b[0])
            start = None
    return best[1], best[0]


def input_db(char, theta, block):
    """Nivel de la nota de entrada (pico, dB re 1 V) a mitad del bloque."""
    t = (block + 0.5) * fc.OSC_NOTE_BLOCK
    return fc.db(char["lock_amp"] * math.exp(-theta * t))


def case_summary(char, with_stab, alone):
    classes = classify(with_stab, alone)
    first, count = longest_lock(classes)
    theta = with_stab["theta"]
    res = {"knobs": tuple(with_stab["knobs"][n] for n in NAMES),
           "theta": theta, "classes": classes, "lock_s": count *
           fc.OSC_NOTE_BLOCK}
    if count:
        step = round(fc.OSC_NOTE_BLOCK / fc.GATE_BLOCK)
        env = with_stab["env_db"][first * step:(first + count) * step]
        res.update({"in_from_db": input_db(char, theta, first),
                    "in_to_db": input_db(char, theta, first + count - 1),
                    "held_db": sum(env) / len(env),
                    "held_span_db": max(env) - min(env)})
    return res


def report(char, per_case):
    rows = [case_summary(char, a, b) for a, b in pairs(char)]
    for theta, _ in char["lock_decays"]:
        part = [r for r in rows if r["theta"] == theta]
        locked = [r for r in part if r["lock_s"] >= 2 * fc.OSC_NOTE_BLOCK]
        print(f"θ = {theta:g} 1/s (τ = {1 / theta:.2f} s): {len(locked)} de "
              f"{len(part)} casos con enganche de 100 ms o más")
        if locked:
            for key, label in (("lock_s", "duración (s)"),
                               ("in_from_db", "entrada al engancharse (dB)"),
                               ("in_to_db", "entrada al soltarse (dB)"),
                               ("held_db", "nivel sostenido (dB)"),
                               ("held_span_db", "variación sostenida (dB)")):
                v = sorted(r[key] for r in locked)
                print(f"  {label:30s} mín {v[0]:6.2f}  mediana "
                      f"{v[len(v) // 2]:6.2f}  máx {v[-1]:6.2f}")
        counts = {}
        for r in part:
            for c in r["classes"]:
                counts[c] = counts.get(c, 0) + 1
        total = sum(counts.values())
        print("  bloques: " + ", ".join(f"{c} {100 * n / total:.0f} %"
                                         for c, n in sorted(counts.items())))
    if per_case:
        symbol = {"nota": ".", "enganche": "E", "libre": "o", "mezcla": "m"}
        print("\nN    θ   stab  gate  comp  drive  bloques (50 ms)")
        for i, r in enumerate(rows):
            print(f"{i:<3d} {r['theta']:4g}  " +
                  "  ".join(f"{v:4.2f}" for v in r["knobs"]) + "  " +
                  "".join(symbol[c] for c in r["classes"]))
    return rows


def export_wav(index, out_dir):
    """Ondas del caso `index` de --casos (con Stab y la nota sola), del
    archivo LOCK_WAVES que guarda fuzz_char, a WAV de 16 bits."""
    import numpy as np
    char = load()
    n_knobs = len(char["osc_lock"]) // (2 * len(char["lock_decays"]))
    block, k = divmod(index, n_knobs)
    theta = char["lock_decays"][block][0]
    data = np.load(fc.LOCK_WAVES)
    os.makedirs(out_dir, exist_ok=True)
    for tag, idx in (("stab", k), ("sola", k + n_knobs)):
        w = data[f"t{theta:g}_{idx}"]
        w = w / max(float(np.max(np.abs(w))), 1e-9) * 0.9
        path = os.path.join(out_dir, f"caso{index}_{tag}.wav")
        with wave.open(path, "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(fc.FS)
            f.writeframes(b"".join(struct.pack("<h", round(v * 32767))
                                   for v in w))
        print("escrito", path)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--casos", action="store_true")
    ap.add_argument("--wav", type=int, nargs="+")
    ap.add_argument("--dir", default=os.path.dirname(fc.LOCK_WAVES))
    args = ap.parse_args()
    if args.wav:
        for n in args.wav:
            export_wav(n, args.dir)
        return
    report(load(), args.casos)


if __name__ == "__main__":
    main()
