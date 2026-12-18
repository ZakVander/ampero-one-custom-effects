#!/usr/bin/env python3
"""Report of the oscillation locking to the note (osc_lock stage of
fuzz_char.py, ngspice).

With Stab the oscillation can lock to the pitch of the note and sustain it
(the pedal's "sustain"). Per 50 ms block it compares the output with Stab
and that of the note alone (Stab at 0, same knobs) and classifies it:

- note: the output with Stab does not exceed the note alone by more than
  SUSTAIN_DB;
- locked: it exceeds it and almost all the energy is harmonic of the note
  (non-harmonic < LOCKED_DB);
- free: the oscillation dominates with its own pitch (non-harmonic > FREE_DB);
- mixed: the rest (the note and the free oscillation at once).

For each case it reports the longest locked stretch: input level when it
starts and when it lets go (the note is LOCK_AMP·e^(−θt)) and sustained level.

Usage (from the repository root):
  python3 -B tools/fuzz_lock_report.py            summary
  python3 -B tools/fuzz_lock_report.py --cases    also, one line per case
  python3 -B tools/fuzz_lock_report.py --wav N... exports the waves of case
                                                  N (with and without Stab) to WAV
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
    """[(with Stab, note alone)] in run order: for each θ, the LOCK_N cases
    with Stab and then the same ones with Stab at 0."""
    out = []
    lock = char["osc_lock"]
    for theta, _ in char["lock_decays"]:
        part = [e for e in lock if e["theta"] == theta]
        half = len(part) // 2
        out += list(zip(part[:half], part[half:]))
    return out


def classify(with_stab, alone):
    """Class of each 50 ms block (see the module docstring)."""
    step = round(fc.OSC_NOTE_BLOCK / fc.GATE_BLOCK)
    out = []
    for i, nh in enumerate(with_stab["nonharm_db"]):
        a = with_stab["env_db"][i * step:(i + 1) * step]
        b = alone["env_db"][i * step:(i + 1) * step]
        diff = sum(a) / len(a) - sum(b) / len(b)
        if nh > FREE_DB:
            out.append("free")
        elif diff <= SUSTAIN_DB:
            out.append("note")
        elif nh < LOCKED_DB:
            out.append("locked")
        else:
            out.append("mixed")
    return out


def longest_lock(classes):
    """(first block, count) of the longest locked stretch."""
    best, start = (0, 0), None
    for i, c in enumerate(classes + ["end"]):
        if c == "locked" and start is None:
            start = i
        elif c != "locked" and start is not None:
            best = max(best, (i - start, start), key=lambda b: b[0])
            start = None
    return best[1], best[0]


def input_db(char, theta, block):
    """Level of the input note (peak, dB re 1 V) in the middle of the block."""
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
        print(f"θ = {theta:g} 1/s (τ = {1 / theta:.2f} s): {len(locked)} of "
              f"{len(part)} cases locked for 100 ms or more")
        if locked:
            for key, label in (("lock_s", "duration (s)"),
                               ("in_from_db", "input when locking (dB)"),
                               ("in_to_db", "input when letting go (dB)"),
                               ("held_db", "sustained level (dB)"),
                               ("held_span_db", "sustained variation (dB)")):
                v = sorted(r[key] for r in locked)
                print(f"  {label:30s} min {v[0]:6.2f}  median "
                      f"{v[len(v) // 2]:6.2f}  max {v[-1]:6.2f}")
        counts = {}
        for r in part:
            for c in r["classes"]:
                counts[c] = counts.get(c, 0) + 1
        total = sum(counts.values())
        print("  blocks: " + ", ".join(f"{c} {100 * n / total:.0f} %"
                                         for c, n in sorted(counts.items())))
    if per_case:
        symbol = {"note": ".", "locked": "E", "free": "o", "mixed": "m"}
        print("\nN    θ   stab  gate  comp  drive  blocks (50 ms)")
        for i, r in enumerate(rows):
            print(f"{i:<3d} {r['theta']:4g}  " +
                  "  ".join(f"{v:4.2f}" for v in r["knobs"]) + "  " +
                  "".join(symbol[c] for c in r["classes"]))
    return rows


def export_wav(index, out_dir):
    """Waves of case `index` of --cases (with Stab and the note alone), from
    the LOCK_WAVES file saved by fuzz_char, to 16-bit WAV."""
    import numpy as np
    char = load()
    n_knobs = len(char["osc_lock"]) // (2 * len(char["lock_decays"]))
    block, k = divmod(index, n_knobs)
    theta = char["lock_decays"][block][0]
    data = np.load(fc.LOCK_WAVES)
    os.makedirs(out_dir, exist_ok=True)
    for tag, idx in (("stab", k), ("alone", k + n_knobs)):
        w = data[f"t{theta:g}_{idx}"]
        w = w / max(float(np.max(np.abs(w))), 1e-9) * 0.9
        path = os.path.join(out_dir, f"case{index}_{tag}.wav")
        with wave.open(path, "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(fc.FS)
            f.writeframes(b"".join(struct.pack("<h", round(v * 32767))
                                   for v in w))
        print("wrote", path)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cases", action="store_true")
    ap.add_argument("--wav", type=int, nargs="+")
    ap.add_argument("--dir", default=os.path.dirname(fc.LOCK_WAVES))
    args = ap.parse_args()
    if args.wav:
        for n in args.wav:
            export_wav(n, args.dir)
        return
    report(load(), args.cases)


if __name__ == "__main__":
    main()
