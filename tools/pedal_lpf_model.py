#!/usr/bin/env python3
"""Reference model of the internal pedal filter (ADC channel 1).

Replaces the original hysteresis (16-count dead zone + 256-call
confirmation counter) of FUN_00002754 with:

1. Low-pass: real poles in cascade, in fixed point. By default, two
   second-order sections in cascade (fourth order, -3 dB at ~3.5 Hz): the
   first with a = 1/128 (~8 Hz) and the second with a = 1/256 (~4 Hz).
   Each pole is a stage

     A (even stages):   acc += (input - acc) >> k
     B (odd stages):    acc -= (acc - input) >> k

   with input = x·2^F + BIAS in the first one and the previous stage in
   the others; y = acc_last >> F.

2. Dead zone of D counts WITHOUT a counter (deadband): the held output
   only changes when y moves D counts or more away, and then it jumps to
   y. With the pedal at rest, the slow noise the filter lets through
   (probably aliasing of interference near multiples of 10 kHz) does not
   move Position, if its peak-to-peak value is smaller than D. When
   sweeping, it advances D counts at a time without freezing.

History (docs/pedal-lpf.md): low-pass only, 2nd order at 10 Hz and at
2 Hz: it oscillated. 2nd order at 4 Hz + D = 4: it does not oscillate.
2nd order at 2 Hz + D = 2: it oscillates.

- x: average of 32 ADC readings (12 bits, 0..4095) already computed by
  FUN_00002754.
- The routine runs at FS_HZ: PIT channel 0 with LDVAL = clock·100/1e6
  (100 µs) triggers the ADC_ETC -> DMA chain, and the DMA interrupt
  (FUN_0000a96c) calls FUN_00002754 (FUN_0001acd8, static analysis).
- State: acc1 and acc2 in the 32-bit slots that held the channel 1
  counter (0x20004C40, r3) and its last raw value (0x20004C4C, r2); acc3
  and acc4 in the ITCM, next to the code (arm_pedal.STATE). The held
  value is the output the firmware stores (0x20004C7E), already with the
  "< 3 -> 0" clamp of 0x4616.
- ">>" is an arithmetic shift (rounds toward -inf). An A stage arrives
  exactly when going down and stops up to 2^k - 1 units below when going
  up; a B stage, the other way around. With A and B alternating, the last
  stage ends at x·2^F + BIAS ± sum(2^k - 1), and with that sum <= BIAS <
  2^F - sum, y is exactly x in both directions, also 0 and 4095.
  BIAS = half a count.

The model follows the Thumb code of arm_pedal (lowpass_code, stages_code,
deadband_code) instruction by instruction, with 32-bit arithmetic.

Usage:
  pedal_lpf_model.py [--filter N]            frequency response
  pedal_lpf_model.py --vectors V [--zone D] [--filter N]
                                             "x acc1..accN held" vectors
                                             for tools/ghidra/EmuPedal.java
  pedal_lpf_model.py --compare V OUTPUT [--zone D] [--filter N]
                                             compares the emulation with step
"""

import argparse
import cmath
import math
import random
import sys

FS_HZ = 10_000          # rate of FUN_00002754
# Available filters: name -> k of each stage (a = 2^-k). Two stages = one
# 2nd-order section; four = two sections in cascade.
FILTERS = {
    "2nd-8hz": (7, 7),
    "2nd-4hz": (8, 8),          # tested: with D = 4 it does not oscillate
    "2nd-2hz": (9, 9),          # tested: with D = 2 it oscillates
    "4th-3.5hz": (7, 7, 8, 8),  # linear: does not oscillate; exponential: a bit
    "4th-3hz": (7, 8, 8, 8),    # first section with poles at ~8 and ~4 Hz
}
FILTER = "4th-3.5hz"
STAGES = FILTERS[FILTER]
K_RANGE = range(1, 12)
F = 12                  # fractional bits of the accumulator
BIAS = 1 << (F - 1)     # half a count: (x·16 + 8) << 8
X_MAX = 4095
DEADBAND = 3            # default D
DEADBAND_MAX = 128      # 2·D - 2 has to fit in a cmp.w imm8


def stall(ks):
    """Maximum error at rest of the last stage: sum of 2^k - 1."""
    return sum((1 << k) - 1 for k in ks)


def wrap32(v):
    """Signed 32-bit integer (what add.w/sub.w leave in a
    register)."""
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def lowpass(accs, x, ks=STAGES):
    """Low-pass. accs = (acc1, ..., accN). Returns (new accs, y)."""
    inp = wrap32(((x << (F - 8)) + (BIAS >> 8)) << 8)   # lsl.w; adds; lsls
    out = []
    for i, (acc, k) in enumerate(zip(accs, ks)):
        if i % 2 == 0:
            acc = wrap32(acc + (wrap32(inp - acc) >> k))  # subs; add.w asr
        else:
            acc = wrap32(acc - (wrap32(acc - inp) >> k))  # subs; sub.w asr
        out.append(acc)
        inp = acc
    return tuple(out), inp >> F                         # asrs #12


def deadband(y, held, d=DEADBAND):
    """Dead zone: the held value if |y - held| < d, otherwise y.
    Unsigned comparison of (y - held) + (d - 1) with 2·d - 2."""
    u = wrap32(y - held + (d - 1)) & 0xFFFFFFFF   # sub.w; add.w
    return y if u > 2 * d - 2 else held           # cmp.w; bhi; ldrh.w


def firmware_output(out):
    """What the firmware does afterwards (0x4616): values < 3 become 0."""
    return 0 if out < 3 else out


def initial(ks=STAGES):
    """State at power-on: accumulators and held value at 0."""
    return (0,) * (len(ks) + 1)


def step(state, x, d=DEADBAND, ks=STAGES):
    """One call of FUN_00002754 for channel 1.
    state = (acc1, ..., accN, held). Returns (new state, r1 at 0x4616);
    the new held value is firmware_output(r1)."""
    accs, y = lowpass(state[:-1], x, ks)
    out = deadband(y, state[-1], d)
    return (*accs, firmware_output(out)), out


def run(xs, state=None, d=DEADBAND, ks=STAGES):
    """Filters a sequence; returns (final state, stored values)."""
    state = initial(ks) if state is None else state
    outs = []
    for x in xs:
        state, _ = step(state, x, d, ks)
        outs.append(state[-1])
    return state, outs


def run_lowpass(xs, accs=None, ks=STAGES):
    """Only the low-pass; returns (final accumulators, outputs y)."""
    accs = (0,) * len(ks) if accs is None else accs
    outs = []
    for x in xs:
        accs, y = lowpass(accs, x, ks)
        outs.append(y)
    return accs, outs


def response(f_hz, ks=STAGES, fs=FS_HZ):
    """Complex response of the cascaded poles."""
    z = cmath.exp(2j * math.pi * f_hz / fs)
    h = 1
    for k in ks:
        a = 2.0 ** -k
        h *= a / (1 - (1 - a) / z)
    return h


def response_db(f_hz, ks=STAGES, fs=FS_HZ):
    return 20 * math.log10(abs(response(f_hz, ks, fs)))


def group_delay_ms(f_hz, ks=STAGES, fs=FS_HZ, df=1e-3):
    def phase(f):
        return cmath.phase(response(f, ks, fs))
    return -(phase(f_hz + df) - phase(f_hz - df)) / (4 * math.pi * df) * 1e3


def cutoff(ks=STAGES, fs=FS_HZ):
    """-3 dB frequency, by bisection."""
    lo, hi = 0.0, fs / 2
    for _ in range(200):
        f = (lo + hi) / 2
        if response_db(f, ks, fs) > -3.0103:
            lo = f
        else:
            hi = f
    return (lo + hi) / 2


def vectors(d=DEADBAND, ks=STAGES, seed=1):
    """Inputs (x, acc1..accN, held) of a step: steps between the limits,
    random jumps, a ramp, noise around a fixed point, extreme states and
    the edges of the dead zone."""
    rng = random.Random(seed)
    n = len(ks)
    xs = ([X_MAX] * 600 + [0] * 600
          + [rng.randrange(X_MAX + 1) for _ in range(600)]
          + [X_MAX * i // 600 for i in range(600)]
          + [2048 + rng.randrange(-6, 7) for _ in range(600)])
    out, state = [], initial(ks)
    for x in xs:
        out.append((x, *state))
        state, _ = step(state, x, d, ks)
    top = (X_MAX << F) + BIAS
    for x in (0, 1, 2047, X_MAX):
        for acc in (0, 1, top // 2, top):
            for held in (0, 3, 2047, X_MAX):
                for j in range(n):
                    accs = [acc] * n
                    accs[j] = 0
                    out.append((x, *accs, held))
                out.append((x, *([acc] * n), held))
    for held in (3, 100, 2048, X_MAX):
        for y in range(max(0, held - d - 2), min(X_MAX, held + d + 2) + 1):
            acc = (y << F) + BIAS
            out.append((y, *([acc] * n), held))
    return out


def _compare(vs, res, d, ks):
    bad = 0
    n = len(ks)
    for v, r in zip(vs, res):
        x, state = v[0], v[1:]
        new, out = step(state, x, d, ks)
        if tuple(r) != (out, *new[:n]):
            bad += 1
            if bad <= 5:
                print(f"different: x={x} state={state} emulated={r} "
                      f"model={(out, *new[:n])}")
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--vectors", metavar="V")
    ap.add_argument("--compare", nargs=2, metavar=("V", "OUTPUT"))
    ap.add_argument("--zone", type=int, default=DEADBAND, metavar="D")
    ap.add_argument("--filter", choices=sorted(FILTERS), default=FILTER)
    a = ap.parse_args()
    ks = FILTERS[a.filter]
    if a.vectors:
        with open(a.vectors, "w", encoding="utf-8") as f:
            f.writelines(" ".join(map(str, v)) + "\n"
                         for v in vectors(a.zone, ks))
    elif a.compare:
        with open(a.compare[0], encoding="utf-8") as f:
            vs = [tuple(map(int, l.split())) for l in f if l.strip()]
        with open(a.compare[1], encoding="utf-8") as f:
            lines = [l.split() for l in f if l.strip()]
        print("\n".join(" ".join(l[1:]) for l in lines if l[0] == "#"))
        res = [tuple(map(int, l)) for l in lines if l[0] != "#"]
        if len(res) != len(vs):
            sys.exit(f"error: {len(res)} results for {len(vs)} vectors")
        bad = _compare(vs, res, a.zone, ks)
        print(f"{len(vs)} vectors, {bad} differences")
        sys.exit(1 if bad else 0)
    else:
        fc = cutoff(ks)
        print(f"{a.filter}: k = {ks}, fc = {fc:.2f} Hz, dead zone "
              f"{a.zone} counts")
        for f in (1, fc, 50, 60):
            print(f"  {f:6.2f} Hz: {response_db(f, ks):7.2f} dB, delay "
                  f"group {group_delay_ms(f, ks):6.1f} ms")


if __name__ == "__main__":
    main()
