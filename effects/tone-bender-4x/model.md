# Tone Bender MK III at 4x: lightweight variant

> **Current slot:** replaces Basshammer 2 (FX1 84, FX2 84); see
> `docs/slots.md`. Whatever this document says about Screamood or Sound
> Clone refers to the previous version.

The same circuit, knobs and name as `effects/tone-bender/` (8x), at a cost
of **~1850 cycles per sample (worst block < 2000) versus ~4470**. On the
pedal it sounds practically the same as the 8x version (compared side by
side). It is **the firmware's Tone Bender** (`build_firmware.py ...
--tone-bender`, name "Tone Bender"); the 8x one (`effects/tone-bender/`)
remains as a reference and is no longer installed.

Reference model: `tools/tb4_sharc_model.py` (`SharcToneBender4`, float32
with the same order of operations as the assembly).

## Why the 8x version is expensive and what changes

At 4x, Newton starting from the previous step is not enough: with 1-2 Q3
iterations, inharmonic noise appears and more than 15 are needed on the
edges (study in `effects/tone-bender/model.md`). Instead of iterating, Q3
is solved with tables:

1. **Decoupled Q3 base.** The base equation leaves out the exponential
   current of the B-C junction (not the constant leakage IS/BR + ISC3). The
   level changes by less than 0.3 dB, and b3 then depends only on the
   Thevenin equivalent (vth, rth): `b3 + rth·i(b3) = vth`.
2. **Base tables per Fuzz knob position.** 512 uniform points in vth
   ∈ [−12, 12] V with (b3, hb·db3/dvth) and Hermite interpolation (error
   < 2.3e-5 V). There are two tables: `tab_n` (rth = q_nom + rf3, with a
   first-order correction for the actual q) and `tab_s` (rth = rf3, stage 1
   saturated). They are built on the pedal by continuation (three Newton
   steps per point starting from the previous one): at power-up, 4 steps
   per sample with the output muted (~35 ms); when Fuzz moves, one step
   every 4 samples without muting (~280 ms: the sound gradually changes to
   the new Fuzz setting).
3. **Collector given b3.** In the active region it has a closed form.
   Saturated, one Newton step on the B-C excess current X, with
   w = c3 − b3 = W(X) tabulated and the final w linear (w + dw·ΔX, without
   another search): with real inputs, error < 1.5e-5 V in 99 % of the
   steps. The collector is solved once, after deciding on saturation.
4. **Stage 1 emitter loop in closed form** (Lambert W0: series for small
   arguments and a table, relative error 1e-4).
5. **Stage 1 saturation decided afterwards**, after solving the base
   unsaturated: `(dp − lim)·rth > q·(vth − b3)` (without dividing) redoes
   the step as saturated. At 4x, deciding with the previous step's current
   destabilizes it.

The W(X) and W0 tables are indexed by exponent + mantissa of the float bits
(every half octave) and store the cubic coefficients per interval (in W,
also those of the derivative).

Other differences from the 8x version that make it cheaper without changing
the sound: the first half-band filter has 79 coefficients instead of 115
(flat up to 19 kHz and −78 dB rejection for everything coming from inputs up
to 19 kHz), and 2^x uses a degree-4 polynomial (relative error 7e-6).

## Fidelity

The 4x version follows the **fully solved circuit** (tb_model at 8x with
Newton run to convergence, which is the one that matches ngspice): it stays
within ±1 dB across the whole bank of sines, notes and attacks.

The 8x firmware version does a single Q3 iteration per step. With soft
signals it matches the 4x version (±0.5 dB). With strong, bright attacks
(hard pick and high Fuzz, 2.5 kHz full-scale sines) it ends up to **~3.5 dB
louder** than the solved circuit, and the 4x version does not reproduce that
difference. On the bank's guitar notes the level difference is ±0.5 dB, and
on the pedal they cannot be told apart.

## Module (`effects/tone-bender-4x/`)

`tb4_fx1.asm`/`tb4_fx2.asm` include `tb4_data.inc` (generated with
`tb4_sharc_model.py --data`), `tb4_core.inc` (contract, knobs, table
building and half-band filters, adapted from the 8x version) and
`tb4_step.inc` (the step, the tables and the functions). It matches
`SharcToneBender4.process` bit for bit in the simulator, including during
table building and rebuilding. The block's internal data area holds the
state, the W/W0 tables and the base tables (2048 words); the knob tables go
in SDRAM. The stage 1 histories are windows that advance inside long
buffers (no per-sample copies).

Estimated cost (instructions plus 2 per branch without `(DB)`), in blocks
of 16 samples:

| Situation | Average | Worst block |
|---|---|---|
| Idle | ~1550 | |
| Heavy fuzz (sines and notes) | ~1830-1870 | ~1955 |
| Full-scale square wave or noise | ~1860 | ~1975 |
| Heavy fuzz while the tables are rebuilt | ~1900 | ~1985 |

Tests: `tools/tests/test_tb4_sharc_model.py` (tables against the exact
functions, muted start-up, rebuilding, full scale, level against the solved
circuit and against the 8x version) and `tools/tests/test_tb4_asm.py` (data
up to date, placement of temporaries, bit-exact with irregular blocks and
knob changes, FX2, off/on, branches, cost < 2000).

## Pending

Test on the pedal the load with the full chain, the cabinet and an effect in
FX2.
