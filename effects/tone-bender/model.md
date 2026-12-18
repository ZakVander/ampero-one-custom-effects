# Tone Bender MK III: model and module

> **Reference implementation.** The firmware installs the 4x variant
> (`effects/tone-bender-4x/`) in the Basshammer 2 slot (`docs/slots.md`);
> this 8x module is kept as a reference. Mentions of Sound Clone slots refer
> to earlier versions.

## Circuit

Germanium PNP, −9 V rail (positive ground). See `spice/README.md`.

1. Input: C1 0.1u, bias R2 220k / R1 47k.
2. Stage 1: Q1+Q2 as a Darlington, collectors tied to R5 10k; R3 10k on the
   Q1 emitter; R4 3.3k ‖ C7 10u on the Q2 emitter; C4 220p from base to
   collector.
3. C2 0.22u and the Fuzz pot (100k in series, 0 Ω = maximum fuzz) to the Q3
   base; D1 (1N270) from the base to ground, reverse-biased.
4. Q3 with emitter to ground, R7 18k to the R6/R8 node (10k/10k).
5. Tone: treble through C3 2.2n/R9 10k from the Q3 collector, bass through
   C5 0.1u from the R6/R8 node; a 100k pot mixes them.
6. R10 220k and Volume 100k.

## Model (`tools/tb_model.py`, float64, pure Python)

Trapezoidal rule at 8x. Structure designed for real time:

- **Stage 1:** Q1 carries almost only the R3 current, so its V_EB is
  constant (V1 = 0.1148 V). The Q2 current is exponential in
  V = e2 − b1 − V1, with the Early effect (VAF = 8.17 V: r_o ≈ 21k, which
  matters against R5). The emitter loop (C7 ‖ R4) is one variable (Newton);
  the collector dependence (C4 and Early) is linearized at the previous
  step. **Saturation:** c12 does not go past e2 − VSAT1 (0.1 V), and the
  emitter current that does not reach the collector leaves through the base
  and charges C1 (secant). Constant Q1 base current (IB1 = 0.99 µA over
  R1 ‖ R2) and an effective Q2 IS (1.371µ) for the operating point.
- **Q3:** base and collector together (2×2 Newton), Gummel-Poon without
  base charge (with leakage and the B-C junction, which conducts ~25 µA in
  saturation and pins the base at −0.14 V), with the Thevenin equivalent of
  the C2/Fuzz side and the linear collector network.
- **Tone and volume:** linear (5-node network solved per knob position).

### Against ngspice (`tools/tb_compare.py`)

- Operating point: all nodes within ≤ 20 mV.
- Level: ±0.7 dB across the 32 sines (3 mV to 1 V, 196 Hz and 1 kHz, Fuzz
  and Tone at several positions).
- Decaying notes (2.5 s, three Fuzz positions): ±0.2 dB over the whole
  decay.
- Burst: Q3's recovery after the cut follows ngspice (7.5/9.8 mV at 30 ms,
  1.87/1.82 mV at 70 ms).
- Sample-by-sample waveform: −4 to −17 dB (the edges of an almost square
  wave shift by a few µs); harmonics 1-5: the fundamental within ±0.7 dB;
  the even ones, which are 30-45 dB below, differ more.

## Real time (`tools/tb_sharc_model.py`)

- **Oversampling:** 8x (352.8 kHz) with the Bazz Fuss's first three
  half-band filters (29, 6 and 4 pairs). `tb_rt_study.py semibanda`
  measures the inharmonic energy of each output (it does not depend on the
  filters' delay): it ends up like Kaiser at 8x, notes within ±0.5 dB;
  low-level 2.5 kHz sines, 2-3 dB worse. Going to 16x or 32x is not worth
  the cost.
- **Fixed iterations:** stage 1 with 2 Newton iterations (SPICE pnjlim
  active), Q3 with 1. Against ngspice (`TB_ITERS=1 TB_ITERS1=2
  tb_compare.py`): the worst level goes from ±0.72 to +0.81 dB; 1 kHz at
  0.3 V ends up at +0.66/+0.59 dB (with 2 iterations, +0.01/−0.10).
- **float32:** the model is reformulated in deviations from rest and the
  emitter loop in z = rs·ie; with `exact=True` (float64) it matches
  `tb_model` to ~1e-11, except near thresholds (below).
- **Sensitivity:** with a lot of fuzz, the sample-by-sample output can drift
  away from the float64 one (up to 70 % RMS error) without the level
  changing (0.03-0.6 dB). The C7/R4 history (time constant of ~11,700
  steps) accumulates ~4e-8 per step of rounding; at a threshold crossing
  that shifts an edge. Injecting 1e-4 into that history in float64 gives
  the same divergence (1e-5 does not); with full Newton, +1e-4 gives 0.003
  and +1e-3 gives 0.13: the circuit is sensitive and the fixed iterations
  amplify it. That is why those cases are compared by level and not sample
  by sample.
- **Knobs per block** from tables (`tb_data.inc`): Fuzz (rf3 and 1/rf3, 256
  entries), Volume (256; 0 = exact silence) and Tone (65 rows of 13
  coefficients, interpolated: < 0.01 dB from 50 Hz to 12.8 kHz). Parameter
  order: Tone, Volume, Fuzz (`P_*`), the order of the pedal's knobs; that
  name array and the default values (50, 50, 50) already exist in the
  firmware, so they do not take up the free space used by the fuzz and the
  bazz.
- **Output:** `OUTPUT_TRIM = 1`: the physical scale; with Volume at maximum
  the peak is around 1.

### Study: 4x instead of 8x (to lower the cost)

On the pedal, the MK III with Fuzz Face, amp, reverb and delay takes the DSP
to its limit: adding the cabinet brings up "System overload". For
reference, counted in the disassembled stock code: Bend Fuzz ~110 cycles
per sample, Face Fuzz ~120 (filters + CLIP at 2x), Screamood ~600-650
(filters + saturation at 4x).

`TB_OS=4 tb_compare.py` (against ngspice) and `tb_rt_study.py semibanda4`:

| Configuration | Worst level against ngspice | Estimated cost |
|---|---|---|
| 8x, stage 1 with 2 iterations, Q3 with 1 (current) | ±0.81 dB | ~4540 |
| 4x, full Newton | ±0.73 dB | (not applicable) |
| 4x, 2 and 1 iterations | +3.10 dB (1 kHz, 0.3 V) | ~2550 |
| 4x, 1 Q3 iteration + predictor limited to ±20 mV | ±1.79 dB | ~2550 |
| **4x, 2 and 2 iterations** | **±0.73 dB** | **~3300** |

- The larger step is not the problem (4x with full Newton follows ngspice).
  What fails is a single Q3 iteration: each step changes more and Newton
  does not get there. More iterations in stage 1 change nothing.
- Predictor (extrapolating b3 and c3 from the two previous steps): without
  a limit it diverges, even at 8x; limited, it improves but not enough.
  Discarded.
- Aliasing at 4x with 2 Q3 iterations: guitar notes stay as at 8x
  (±0.15 dB of level), except low E with Fuzz at maximum and Tone in the
  middle (8 dB more inharmonic energy, +1.15 dB of level). Loud
  high-frequency sines get worse: 2.5 kHz at 0.3 V with Fuzz at maximum goes
  from −14.7 to +5.6 dB of inharmonic energy (−1.7/−2.1 dB of level).
- Conclusion: 4x with 2 Q3 iterations saves ~25 % (~3300 cycles), without
  reaching the ~2000 target of the other fuzzes. Q3 dominates (~200 cycles
  per step and per iteration): to go lower it has to be made cheaper (a
  table or a simpler Q3 model), at 4x or 8x.

Done in `effects/tone-bender-4x/` (Q3 with tables, ~1850 cycles), which is
the one the firmware installs (this 8x version remains as a reference): see
its `model.md`.

## Module (`effects/tone-bender/`)

`tb_fx1.asm`/`tb_fx2.asm` include `tb_data.inc` (generated with
`tb_sharc_model.py --data`), `tb_core.inc` (contract, knobs and filters,
adapted from the Bazz Fuss) and `tb_step.inc` (the circuit step). It matches
`SharcToneBender.process` bit for bit in the simulator, on every branch
(stage 1 saturated and pnjlim unlimited, with log2, with arg ≤ 0 and with
vo ≤ 0). 15 KB image (27 KB fit).

Estimated cost: **~4540 cycles per sample** (instructions plus 2 per branch
without `(DB)`): with a typical chain ~5900 are free. A Tone Bender in FX1
and another in FX2 at the same time do not fit. What weighs the most: Q3
(one 2×2 iteration with 5 exponentials), the stage 1 step, exp2 (in pairs,
interleaved) and the reciprocals.

Tests: `tools/tests/test_tb_sharc_model.py` (tables, reformulation,
start-up, full scale, level against the reference) and
`tools/tests/test_tb_asm.py` (data up to date, bit-exact with irregular and
empty blocks, disable/re-enable, FX2, branches, cost).
