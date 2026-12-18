# Bazz Fuss: model and test plan

> **Current slot:** replaces Smart Gate (FX1 9, FX2 31); see
> `docs/slots.md`. Whatever this document says about Screamood or Sound
> Clone refers to the previous version.

Original slot: Sound Clone 2 (alg 87).

## Circuit

MPSA13 Darlington in common emitter, 1N914 diode from collector to base
(feedback), C1 = 2.2 uF at the input, R1 = 10 kOhm to Vcc = 9 V, C2 = 0.1 uF
at the output and a volume potentiometer Rp = 100 kOhm.

Ideal input source (A·Vi, no series resistance). This is realistic because
in the Ampero the guitar has already gone through the buffer and the ADC.

## Changes from the original equations

1. **Saturation (Ebers-Moll).** With an unlimited `I_C = β·I_B`, V_C can
   reach −91 V. Q1's base-collector junction is added to the equivalent
   model.
2. **Output.** `I_C2 = −V_A/R_p` and `V_o = α·V_A`. The form
   `α·I_C2 = −V_o/R_p` degenerates with α = 0.
3. **Diode emission coefficient** (n_D ≈ 1.75).
4. **Knobs:** gain `A = 0.01·1000^(φ/100)` (0.01 to 10; 0.316 at the
   center; previously 0.1–10, widened because the circuit clips from
   ~4 mV); volume `α = φ/100`.

## Device model

Darlington as a single equivalent transistor (Ebers-Moll):

```
I_F = I_SF·(exp(V_B/(n_F·vT)) − 1)          compound B-E junction
I_R = I_SR·(exp((V_B − V_C)/(n_R·vT)) − 1)  Q1 B-C junction (saturation)
I_C = I_F − I_R·(1 + 1/β_R)
I_B = I_F/β_F + I_R/β_R
```

Diode: `I_D = I_DS·(exp((V_C − V_B)/(n_D·vT)) − 1)`.

| Parameter | Initial value | Source |
|---|---|---|
| n_F | 2 | two junctions in series; datasheet ~2.2 (5–10 mA); macromodel 2.0 at 1 mA |
| I_SF | anchored to the operating point | `tools/bazz_fit.py` (1.82e-12 A) |
| β_F | 10,000 | datasheet (min. 5000 at 10 mA) |
| n_R, I_SR, β_R | 1, ~1e-14 A, ~1 | fit for V_CE(sat) ≈ 0.6–0.9 V |
| n_D, I_DS | 1.752, 2.52e-9 A | common SPICE model of the 1N4148/1N914 |

All of them are calibrated against the ngspice reference (test M2).

## Discretization (trapezoidal, step T)

Capacitor: `i[n] = G·v[n] − h[n]`, with `G = 2C/T` and
`h[n] = G·v[n−1] + i[n−1]`.

```
s   = G1·A·Vi − h1
t   = Vcc/R1 − h2/(1 + G2·Rp)
G_c = 1/R1 + G2/(1 + G2·Rp)

Base:       I_B(V_B,V_C) − I_D(V_C − V_B) + G1·V_B = s
Collector:  I_D(V_C − V_B) + I_C(V_B,V_C) + G_c·V_C = t

I_C2 = −(G2·V_C + h2)/(1 + G2·Rp),   V_A = −Rp·I_C2,   V_o = α·V_A
```

The nonlinear part depends only on (s, t): `(V_B, V_C) = g(s, t)`, the same
for any knob position.

## Proposed implementation

- Reference: 2×2 Newton in float64 (limited step in the exponentials).
- Real time: a 2D table g(s, t) computed offline with bilinear
  interpolation (~50–80 cycles), or 2×2 Newton seeded with the previous
  sample if the table does not reach the required accuracy. Oversampling
  according to the measured aliasing.
- Start-up at the DC operating point (capacitors open).

## Test plan

Two references:

- **The equations** (float64 Newton with high oversampling) are the source
  of truth for the implementation: table, float32 and assembly are compared
  against them with strict tolerances (M7–M12).
- **ngspice** with the two-NPN Darlington is informative: it is not
  expected to match, because the equations assume a single equivalent
  transistor. It serves to calibrate the parameters (M2) and to report the
  differences (M1, M3–M6), without pass/fail.

| Id | Test | Proposed criterion |
|---|---|---|
| M1 | DC operating point (V_B, V_C, I_C) | ±5 mV, ±2 % |
| M2 | Device curves: Ic(V_BE) from 1 uA to 10 mA, V_CE(sat) | ±20 mV on V_BE; ±50 mV on V_CE(sat) |
| M3 | Frequency response at 10 mV (20 Hz–20 kHz) | ±0.5 dB |
| M4 | 100 and 500 mV sines at 100 Hz and 1 kHz, A ∈ {0.1, 1, 10} | RMS error < 5 %; harmonics 2–10 ±1 dB |
| M5 | Clipping level: minimum and maximum of V_C | ±50 mV |
| M6 | Bias shift after a burst (C1 charge) | time constant ±10 % |
| M7 | Knobs: α = 0 gives exact silence; mapping of A at 0, 50 and 100 | exact |
| M8 | Robustness: full scale with A = 10 without NaN or divergence | no failures |
| M9 | Table or float32 against float64 Newton | RMS error < 1 % |
| M10 | Aliasing (high-level 2.5 kHz sine) | < −60 dB |
| M11 | Start-up without a thump (first 100 ms) | no transient > −60 dB |
| M12 | Cost in the SHARC simulator | ≤ 2000 cycles/sample |

## Phases

1. ngspice reference (.cir) and characterization.
2. float64 Python model + tests M1–M8.
3. Table or float32, oversampling and cost (M9–M12).
4. SHARC assembly, bit-exact against the model in the simulator.
5. Firmware and test on the pedal.

## Decisions

Decided (2026-12-14): scale 1.0 = 0.5 V; Vcc = 9 V; Sound Clone 2 (alg 87);
recommendations accepted; MPSA13 model for ngspice.

- MPSA13 SPICE model: no accessible official one was found (onsemi lists it
  as obsolete; copies on forums could not be downloaded).
- Check that the fine Fuzz Factory variant (`merge_slots`, slots 88 and 89)
  does not use bytes from slot 87.

## Phase 1 results (ngspice, informative)

`tools/bazz_ref.py` (≈6 s, cases in parallel) →
`spice/ref/caracterizacion.json` and `spice/ref/ondas.npz`.

- **Operating point:** V_B = 1.028 V, V_C = 1.182 V, I_C ≈ 0.78 mA. The
  diode drops 0.154 V because it only carries I_B.
- **Device (circuit range, 1 uA–0.9 mA):** n ≈ 1.46–1.52,
  Is ≈ 1.5e-15–3.8e-15 A (error on V_BE ≤ 7 mV). β varies from 263 (2 uA)
  to 13,000 (1 mA). V_CE(sat) ≈ 0.45–0.70 V with V_B ≈ 1.03 V.
- **Small signal:** 42 dB (×126), flat up to 20 kHz; −10 dB at 10 Hz.
- **Clipping:** with any A in the range, V_C stays between ~0.42 V and
  ~1.53 V (the diode clamps it to V_B + V_D): the output is ~1.1 Vpp even
  with 10 mV of input. The circuit clips from ~4 mV of input at the base.
- **Bias shift:** strong with large signals (mean V_B down to −0.15 V with
  A = 10); at 1 kHz, 500 mV and A = 1, H2 exceeds the fundamental
  (+9.5 dBc). After a burst, V_C returns to the operating point in
  ~20–50 ms.
- **Extreme case (A = 10):** V_C drops to −1.31 V and ~66 mA flow through
  the macromodel's internal C-E diode and the 1N914 (the ideal source pushes
  through C1). The equations do not have that diode; it is not clear that
  the real MPSA13 has it (it is part of the MODPEX template).
- Tolerances: `reltol=1e-6` with default abstol/vntol; `abstol=1e-15` makes
  the burst get stuck after the cut.

## Phase 2 results (float64 model)

- `tools/bazz_fuss_model.py` (pure Python): 2×2 Newton with an expanded
  determinant (no g_d² cancellation), base predictor (follows the input
  through C1), maximum step 0.2 V and linear extension of the exponential
  above arg = 40. It starts at the operating point.
- `tools/bazz_fit.py` → `parametros.json`: n_f = 1.446, is_f = 1.18e-15,
  β_f = 11,259, n_r = 1.274, is_r = 1.23e-11, β_r = 6.28; diode
  n_d = 1.752, is_d = 2.52e-9. Saturation: residual ≤ 11 mV.
- `tools/tests/test_bazz_fuss_model.py`: 13 tests (M2, M7, M8, M11,
  residual, linear gain ±0.05 dB, 4x/16x convergence).
- `tools/bazz_report.py` (informative, ~3 s in parallel), against ngspice:
  - Operating point: −10 mV on V_B and V_C.
  - Small signal: +3.3 dB (45.5 versus 42.1). ngspice is equivalent to
    n ≈ 2.1 at the operating point (high injection, IKF = 1 mA); with n_f
    fitted only over 0.1–0.9 mA it drops to +2.1 dB.
  - Sines with A ≤ 1: RMS ±5 %, V_C range ±30 mV, mean V_B ±15 mV, H3
    ±2–5 dB. H2 differs a lot at low levels (−22 versus −44 dBc).
  - A = 10 with 500 mV and the burst: the model lets V_C go down to −8 V;
    ngspice clamps it at −1.3 V with the macromodel's internal C-E diode.
  - Newton iterations at 8x: mean 3–7, maximum 15 (10 V square wave: 76).

## Decisions after reviewing the datasheet (2026-12-14)

onsemi MPSA13/D datasheet: internally just two NPNs in a Darlington, with
no B-E resistors or C-E diode. The graphs start at 5 mA (the circuit works
at 0–0.9 mA, where the macromodel extrapolates its fit).

- **No C-E diode** in the equations (it is part of the MODPEX template).
  With an A·Vi of several volts the real transistor would reach Q2's B-E
  reverse breakdown, which no model includes; outside the pedal's use.
- **n_F = 2** with is_f anchored to the ngspice operating point. No
  high-injection knee: the macromodel's IKF = 1 mA has no support in the
  datasheet (hFE rises up to ~100 mA).
- Result: exact operating point (V_B ±0.01 mV, V_C −1.4 mV), small-signal
  gain 42.6 dB (ngspice 42.1), saturation ±2 mV; V_BE ±2.8 mV between 0.3
  and 0.9 mA but up to 88 mV at 1 µA. Sine RMS −1 to −8 %.
- H2 at low levels still differs (−20 to −10 dBc versus −44 to −40): a
  known difference, probably due to the macromodel's variable β.

## Phase 3: real-time study (`tools/bazz_rt_study.py`)

Oversampling with a polyphase Kaiser FIR (16 coefficients per phase,
β = 8).

**Ranges (synthetic notes and sines, 8x):** u = s/g1 between −11 and
+2.6 V; t between 0.867 and 0.912 mA (the output load is light). float64
Newton: mean 3–7 iterations, maximum 33 with A = 10.

**Aliasing** (500 mV sines; inharmonic components of the difference with
32x, dB relative to the fundamental). Level and bias are identical from 2x
to 64x; what changes is the aliasing:

| f0 | A | 4x | 8x | 16x | circuit's own inharmonic content |
|---|---|---|---|---|---|
| 1 kHz | 0.1 | −60 | −68 | −77 | −58 |
| 1 kHz | 1 | −25 | −40 | −51 | −34 |
| 1 kHz | 10 | −48 | −57 | −67 | −62 |
| 2.5 kHz | 0.1 | −50 | −65 | −77 | −57 |
| 2.5 kHz | 1 | −7 | −18 | −34 | −32 |
| 2.5 kHz | 10 | −44 | −51 | −58 | −56 |

With A ≈ 1 the output has almost vertical edges; −60 dB (M10) is not
reached even at 16x in that case. With decaying notes the measurement is not
valid (the edge error spreads outside the harmonics).

**Table g(u, t):**
- Bilinear with a uniform step does not work: V_C crosses the whole
  clipping range in ~9 mV of u (gain ×126) and the corners (saturation,
  diode) fall within one cell.
- Tabulating i1 = I_B − I_D instead of V_B gives exactly the same result
  (i1 = g1·(u − V_B), linear); the history does get simpler:
  h1 ← h1 + 2·i1.
- Hermite in u (exact derivatives via the implicit function) with a 1 mV
  step for u ∈ [0.98, 1.08] and coarser outside, linear in t:

| points in t | size (float32) | worst-case RMS error | A = 1 | A = 10 |
|---|---|---|---|---|
| 2 | 9.8 KB | 4.3 % | 0.47 % | 0.11 % |
| 3 | 14.6 KB | 2.1 % | 0.22 % | 0.05 % |
| 5 | 24.4 KB | 0.77 % | 0.09 % | 0.02 % |
| 9 | 43.9 KB | 0.12 % | 0.02 % | 0.003 % |

The worst case is always A = 0.1 (high gain in the linear region). The
table depends on the internal rate (g1, gc): one table per oversampling
factor.

**Estimated cost** (cycles per 44.1 kHz sample): table ~70 per internal
sample; filters ~260–520 (16 coefficients per phase, up and down).
8x ≈ 800–1100; 16x ≈ 1400–1650. float32 Newton (~150 per iteration ×
3–7) does not fit even at 4x.

## Phase 3: real-time model (`tools/bazz_sharc_model.py`)

This is the module's specification: float32 with the assembly's order of
operations. Decisions: 16x and a new M10 criterion ("at 16x, the aliasing
does not exceed the circuit's own inharmonic content + 3 dB"). Two slots had
been approved, but **one** is enough (Sound Clone 2, alg 87).

**Output level (decided):** maximum A = 2 (`A = 0.01·200^(φ/100)`; with the
input at full scale and A > 2, V_C drops below 0 V, outside the physical
model) and a fixed output trim of 2/3 (−3.5 dB): typical peak ~1.0 with the
volume at maximum.

- **Oversampling:** four cascaded Kaiser half-band filters
  (`tools/sharc_halfband.py`, shared): 115/23/15/15 coefficients (β 8.2,
  7.86, 7.2, 7.86), 29/6/4/4 pairs; ≥ 80 dB rejection per stage (stage 2
  gives −83 dB with β 7.2) and ripple < 0.01 dB up to 20 kHz. With 4 pairs,
  stages 2 and 3 keep the coefficients in registers.
- **State reduced to two variables, as deviations from rest:**
  e = d1 + i1p/g1 (C1) and s2 = g2·d2 + i2p (C2). In float32, h1 ≈ 3 cannot
  accumulate increments of 1e-7 (the C1 charge); a deviation close to zero
  can. Per step:
  `d = (A·Vi + cd − e) + k2·β·s2`, `w = 1 − (k2/Δt)·s2` clipped to
  [0, 1], `(p, q) = table(d, w)`, `r = q + s2`, `V_A = Rp·k2·r`,
  `s2 ← k2·(g2·Rp − 1)·r − q`, `e ← e + p`.
- **Circuit table, 10.6 KB:** at each node the circuit is solved and
  p = 2·i1/g1 and q = g2·(V_C − V_C,op) are stored (what the step uses
  directly) with their exact derivatives.
  - **Shear:** u′ = u − β·(t − t_op), β = 66 V/A. t shifts the steep band
    of the transition (~1 mV every 15 uA); without the shear, interpolating
    in t mixes different sides of the curve (that was the 1.5 % error with
    A = 0.01). With the shear, two points in t are enough (t0 and t_op,
    60 uA), linear between them.
  - **Logarithmic cells around rest:** z = |d| + 2⁻⁹ V; the cell comes
    from the bits of z in float32 (exponent and 3 mantissa bits: 8 cells per
    octave), with no segment search. They are 0.24 mV wide next to rest and
    ~9 % of |d| far away. |d| is clipped to 3 V. Two sides (d < 0, d ≥ 0)
    of 84 cells plus one padding cell.
  - **Per cell,** the cubic Hermite as coefficients (c3, c2, c1, c0) of
    p(t0), p(t_op), q(t0) and q(t_op), evaluated with Horner: 16 words.
  - **Rest:** d = 0 is a cell edge, and cd comes from a float32 bisection
    (p = 0), so the effect starts silent.
- **Knobs:** a table of 256 gains (no exp2 in the module); linear volume.
- **M9:** RMS error against float64 with Newton and the same filters
  ≤ 0.027 % (15 cases: sines and notes, gain knob 0–255).
- **M10:** passes in all 6 cases (aliasing vs. circuit, A = 0.058, 0.342,
  2: 1 kHz −80.2/−75.0, −52.1/−46.6, −47.9/−43.5; 2.5 kHz −58.1/−42.4,
  −54.9/−54.5, −46.7/−32.9 dB).
- **M11:** silent rest (≤ −80 dB).
- Tests: `tools/tests/test_bazz_sharc_model.py` (10, ~5 s).

## Phase 4: assembly module (`effects/bazz-fuss/`)

- `bz_fx1.asm` / `bz_fx2.asm`: addresses of each block (code in the
  effect's slot, data at 0xC0000/0xC1000, table from +0x300).
- `bz_core.inc`: the `process` contract (the gate's), knobs, upsampling and
  downsampling. Linear histories: each stage reads the M − 1 old samples
  and the new ones, which the previous stage writes directly, and at the
  end moves the old ones to the beginning. Stage 0 with the Fuzz Factory's
  circular routines (`effects/common/halfband.inc`), stage 1 with a loop,
  stages 2 and 3 with templates of 13 and 14 instructions per output.
- `bz_step.inc`: the 16 circuit steps, 45 instructions each
  (multifunction instructions: product, sum and load in parallel).
- `bz_data.inc`: generated (`bazz_sharc_model.py --data`).
- Size: 377 code instructions; state in 0x1BF words and table and constants
  in 0xC0B words (out of 0x1000).
- **Bit-exact** against `SharcBazz` in the simulator (`sharc_sim.py`, which
  now understands `FLOAT R BY R`), with blocks of different lengths, a long
  note, turning off and on again.
- **M12:** an estimated 1818 cycles per sample (instructions plus 2 per
  branch without (DB)); target ≤ 2000.
- Tests: `tools/tests/test_bazz_asm.py` (7, ~4 s).

## Phase 5: firmware (`tools/build_firmware.py --bazz`)

- Module in Sound Clone 2 of FX1 and FX2 (algorithm 87), on top of the
  complete firmware (pedal, gate and Wave Shaper).
- Knobs: Sound Clone already has Gain and VOL as parameters 0 and 1 (the
  ones the module reads); the count for 87 drops from 5 to 2 so that Bass,
  Middle and Treble are not shown. A `--bazz-5-perillas` variant keeps all
  5 in case the reduced count caused display problems.
- Effect name: "Bazz Fuss" instead of "Sound Clone 2".
- Firmware builds: `work/patched/ampero_cfw_bazz.bin` (checksum 0x61) and
  `work/patched/ampero_cfw_bazz5.bin` (0x67).

## Version 2: C1 = 22 µF and C2 = 1 µF

- Requested for more bass. Small signal: the cutoff drops from 23 Hz to
  2.3 Hz (at 41 Hz it goes from −1.0 dB to 0 dB). C1's recovery after a
  strong attack is 10 times slower.
- Table regenerated; same ranges (T_STEP, D_MAX, shear) and same cost (1818
  cycles). M9: worst 0.028 %; 1 s note plus 1 s of silence: worst 0.048 %,
  no drift (the tail matches the reference). M10 passes.
- Firmware: `work/patched/ampero_cfw_bazz_v2.bin`.

## Version 3: A from 0.05 to 5 and an R1 switch

- **A from 0.05 to 5** (requested). From A ≈ 2, with the input at full
  scale, V_C drops below 0 V and the table input reaches ~4 V: D_MAX rises
  from 3 to 10 V and, so that several tables fit, the cells become 4 per
  octave. M9: worst 0.04 % over the whole range (including full scale with
  A = 5); ~10 mV signals: 0.3 % (previously 0.01 %).
- **Open issues at A = 5:** M10 at 2.5 kHz fails by 0.9 dB (aliasing
  −56.2 dB versus −60.1 + 3 dB from the circuit); the output reaches peaks
  of 4.5 to 8 times full scale (the volume has to be lowered).
- **Switches** (Sound Clone knobs 2 and 3; 1 from p = 127, that is, the knob
  at 50 or higher): position = R1 + 2·transistor. Each position has its own
  circuit and table (T_STEP scaled to the rest current: 60 µA with 10 kΩ,
  6 µA with 100 kΩ; M9 with 100 kΩ: worst 0.10 %).
- **Memory:** the block's internal data area is only 0xC0000 (0x1000
  words; at 0xB2000 the loader allows 16 words). The tables go in the
  block's SDRAM (0x840000 / 0x860000) and the chosen one is copied to the
  internal work area (kconst and rows, where they were): the circuit step
  does not change. When a switch moves: silence while copying (32 words per
  pair of each block) and the state zeroed when done.
- **Image size:** the SDRAM data travels in the image, which has to fit in
  the original module's space (27,472 bytes). With 2 different tables it
  takes 26,684. For the 2N3904 (4 tables) they will have to be compacted
  (store nodes and expand to cubics while copying).
- **Firmware:** `work/patched/ampero_cfw_bazz_v3.bin`; knobs Gain, VOL and
  "Bass" (R1), with 87's own default values (50, 50, 0) in the free space
  after the Wave Shaper's.

## Version 4: transistor switch (MPSA13 / 2N3904)

- **2N3904:** the same Ebers-Moll single equivalent transistor, with
  n_f = 1. Fitted like the MPSA13 against ngspice with Fairchild's Q2N3904
  model (`bazz_ref.py --device 2N3904`, `bazz_fit.py --device 2N3904`):
  is_f = 6.67 fA, effective β 135 at the operating point, saturation
  residual 7 mV. Rest with 10 kΩ: V_B = 0.66 V, V_C = 1.01 V (ngspice:
  1.013 V).
- **Table:** BIAS of 2⁻¹⁰ V (~1 mV) in every position, because of the
  2N3904's sharper knee (with 2⁻⁹, a 10 mV sine gave 1.1 %); D_MAX stays at
  10 V (with the 2N3904 |d| reaches 7.7 V): 53 cells per side.
- **Compaction:** in SDRAM each position stores kconst and the nodes (value
  and derivative of the 4 curves and du: 9 words, plus the final node
  repeated for the padding cell); when switching, the DSP computes the
  cubics in float32 (`expand_row`, same as `cubic32`) at 2 rows per pair.
  The work area starts empty (position −1): the first block already
  computes. Image: 23,704 of 27,472 bytes.
- **Knobs:** Gain, VOL, "Bass" (R1: 0-49 10 kΩ, 50-100 100 kΩ) and "Middle"
  (transistor: 0-49 MPSA13, 50-100 2N3904); defaults 50, 50, 0, 0.
- **Verification:** M9 in all 4 positions (sines, plucks, full scale,
  10 mV; knobs 0 to 255): worst 0.22 %. M12: 1769 cycles per sample. M10
  measured only with MPSA13 and 10 kΩ (same as version 3; the A = 5 case
  was accepted).
- **Firmware:** `work/patched/ampero_cfw_bazz_v4.bin` (checksum 0x55).

## Version 5: real switches

- R1 and Transistor change from knobs to switches (maximum 1, like
  Screamood's Fat and Air; the DSP receives 0 or 1 and treats any non-zero
  value as on).
- **ARM:** `GetParaMaxVal` (FUN_000168CC) dispatches by block type to a
  switch over (effect << 8 | parameter) compiled as a comparison tree (100
  by default). The entry of the FX1 (0x16DBA) and FX2 (0x17036) cases is
  diverted with a b.w to a 24-byte routine (over the assertion messages at
  0x1697C and 0x169A8, which only the assertion handler uses): if the
  effect is 87 and the parameter 2 or 3 it returns 1; otherwise it repeats
  the 2 overwritten instructions and returns
  (`arm_params.set_clone2_switches`). Verified with
  `tools/ghidra/EmuNames.java`: of ~2440 parameters only those 4 change (FX1
  and FX2).
- **Editor:** `<Switch>` as in Screamood (knobs on top, switches below).
- **Firmware:** `work/patched/ampero_cfw_bazz_v5.bin` (checksum 0x08);
  editor in `work/editor-bazz`.

## Version 6: parameter names on the pedal

- The pedal showed the Sound Clone names (Gain, VOL, Bass, Middle). Now it
  shows Gain, Volume, R1 and Transistor, like the editor.
- **FX1:** a new array of 4 pointers at the end of the space of
  `GetParaMaxVal`'s FX2 routine (0x169C0) and `FX1_INDEX[87]` pointing to
  it. "Gain" and "Volume" reuse existing strings; "R1" and "Transistor" go
  at the end of the FX1 routine's space (0x16994)
  (`arm_params.set_clone2_names`).
- **FX2:** its name table is compressed in the DTCM. The routine of
  `GetParaName`'s FX2 case (the gate's) already diverted 4 and 90; with 87
  the previous form (one literal per algorithm) takes 44 bytes and 40 fit.
  With the Bazz a shorter form is used (`arm_names.fx2_stub`): for 90 and 87
  it reads `FX1_INDEX[r1][r2]` at run time. Without the Bazz the previous
  routine is still generated, so the normal firmware (0x2F) does not change.
- It requires the gate (`build_firmware.py` enforces it). With
  `--bazz-5-perillas` the Sound Clone names remain.
- Verified with `tools/ghidra/EmuNames.java` and the complete ARM patch:
  only the names of FX1 33, FX2 4, FX1/FX2 90 and FX1/FX2 87 change. FX1
  and FX2 87 show Gain, Volume, R1 and Transistor, with defaults 50, 50, 0,
  0 and maxima 100, 100, 1, 1. The links do not change.
- **Firmware:** `work/patched/ampero_cfw_bazz_v6.bin` (checksum 0x32).

## With the Fuzz Factory (`--bazz --fuzz`)

- Both used the same free space left by `install_slot` (26 bytes per
  block): the Bazz puts its default values there (10 bytes per block) and
  the fuzz its name pointers (20), the strings "Drive", "Comp" and "Stab"
  and its default values (10).
- **Fix:** the Bazz is installed first and stays where it was. The fuzz
  (`arm_params.name_clone`) spreads its data over what is left. If that is
  not enough, it also uses the assertion message
  "algorType < MAX_ALGOR_NUM" of `GetParaMaxVal` (0x1695C, 28 bytes;
  `arm_params.SPARE_CAVE`), which is only passed to the assertion handler
  (verified with `Refs.java`). Combined, the fuzz's pointers go there.
- **FX2 names:** for 87, 89 and 90 the comparison list does not fit (44
  bytes in 40). The range 87-90 is used, reading `FX1_INDEX`. 88 (Sound
  Clone 3) falls inside the range, but its names in FX1 and FX2 are the same
  (`arm_names.choose_fx2_stub`).
- **Existing firmware builds:** come out byte-for-byte identical.

  | Variant | Checksum |
  |---|---|
  | normal | 0x2F |
  | `--fuzz` | 0x6D |
  | `--fuzz-fina` | 0x96 |
  | `--carga` | 0xB3 |
  | `--bazz` | 0x32 |

- **`--fuzz-fina`:** can also be combined. That variant also takes Sound
  Clone 3's space, which then uses the bytes of another identical Sound
  Clone module. It used to always take Sound Clone 2's, which with the Bazz
  is no longer stock. Now `sharc_patch.merge_slots` takes the previous one
  if it is still identical and, if not, the first identical one in the
  table: Sound Clone 1. The ARM of `--bazz --fuzz-fina` is the same as that
  of `--bazz --fuzz`, so the emulation is valid for both. Firmware:
  `work/patched/ampero_cfw_bazz_fuzzfina.bin` (checksum 0xFF).
- **Verification:** `tools/ghidra/EmuNames.java` with the combined firmware
  (0xC4). Only the names of FX1 33, FX2 4 and FX1/FX2 87, 89 and 90 change,
  with the default values and maxima of each effect. 88 and the links do not
  change.
- **Pending:** on the pedal, switching between Bazz and Fuzz in the same
  block. Both use the same slot SDRAM (0x840000/0x860000) and 0xC0000; the
  loader is assumed to fill it when the effect is selected.
