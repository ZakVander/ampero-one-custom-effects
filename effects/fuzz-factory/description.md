# Fuzz Factory (hybrid model) on the SHARC

> **Current slot:** replaces Basshammer 1 (FX1 83, FX2 83); see
> `docs/slots.md`. Whatever this document says about Screamood or Sound
> Clone refers to the previous version.

Emulation of the ZVex Fuzz Factory for the Ampero One, plan B (hybrid model;
see `spice/README.md`, phases B0 and B1). It originally went in the **Sound
Clone 4** slot (algorithm 89) of FX1 and FX2, so it did not replace any
stock effect or the Wave Shaper (Sound Clone 5).

## Knobs

On the display the effect is called "Fuzz Factory" and its knobs carry the
pedal's names (`arm_params.name_clone`; for the DSP they are still the 5
Sound Clone knobs, in this order):

| Display | Sound Clone | Effect | Default |
|---|---|---|---|
| Drive | Gain | Drive wiper position | 50 |
| Volume | VOL | output volume (curve measured in ngspice) | 50 |
| Gate | Bass | fully clockwise, 0 Ω: removes the squeals | 50 |
| Comp | Middle | fully clockwise, 0 Ω: compresses (Drive stops acting) | 50 |
| Stab | Treble | fully clockwise, 0 Ω: stable; counterclockwise, oscillates | 100 |

The FX2 names come from the FX1 ones through the `arm_names` routine (range
89-90 of the FX1 index). Verified by emulating the ARM in Ghidra
(`EmuNames.java`): across all blocks, algorithms and parameters only FX1 89
and FX2 89 change.

As on the pedal (see its manual), with the knobs at noon the circuit
oscillates without a signal (ngspice: 764 Hz, at the fuzz level) and playing
a note kills the oscillation; for a normal fuzz, Stab fully clockwise (the
default).

The knobs are smoothed with τ = 20 ms (like the model) and the parameters
are recomputed every 32 samples.

## Signal chain (per sample, at 4x)

```
x → ↑2 (Kaiser, 111) → ↑2 (Blackman, 47) → input (2 HP + 2 LP, 1st order)
  → envelope → core (clamping, asymmetric tanh clipping with ADAA)
  → output LP and HP → DC HPF → + Stab oscillator (polyBLEP)
  → ↓2 → ↓2 → × Volume
```

Every 32 samples: interpolation of the tables in (Gate, Comp, Drive, Stab)
and in the note level, locking, filter coefficients, parameters of the core
and of the oscillator (which the note kills).

## Locking (the Stab "sustain")

With Stab, when the note decays the oscillation locks onto its pitch and
sustains it at the fuzz level; only when the note is very weak does it let
go and oscillate at its own pitch (ngspice, stages `osc_lock` and
`lock_grid` of `tools/fuzz_char.py`; report with
`tools/fuzz_lock_report.py`).

Model (`fuzz_hybrid_model.lock_gain`): between the release threshold
`l_rel` and `LOCK_HOLD` (30 mV) the core sees the note as if it were at
`LOCK_HOLD`; below `l_rel` the gain drops (power 4) and the oscillation lets
go. `l_rel` comes from a table over Stab (0.02, 0.05, 0.3, 0.5, 1.0) × Gate
× Comp × Drive, at 4 bits in log (630 values), which in the module goes into
the **padding** of the table records (bits 16-31 of word 11; 4 values per
record): it takes no memory of its own. On the DSP the gain is computed
without branches in log2: `max(0, min(H − l, (H − R) + 4·(l − R)))`.

Against ngspice, in the locked stretches (pitch and level within ±3 dB),
with random knob settings that were not used for the table: 80 % with a
note decaying with τ = 0.67 s (previously 23 %) and 71 % with τ = 0.2 s
(previously 22 %).

### Result on the pedal: goal not reached (2026-12-17)

With the fine variant and locking, the behavior of the demos (oscillation
and sustained note together, the oscillation following the note's pitch)
was not achieved. On the pedal:

- the oscillation only kicks in when the guitar is **barely audible**;
- its frequency is **fixed**: it does not follow the note's pitch.

What is known:

- In ngspice, with the guitar as an ideal source, locking shows up with the
  input between ~-50 dB and ~-60 dB (≈3 mV to 1 mV), and the mix of note
  and oscillation takes up only 2-5 % of the stretches. The model
  reproduces that, but at those levels the locked stretch is almost
  inaudible or gets cut by a noise gate.
- The model's oscillator has its own frequency: locking only sustains the
  note level, it does not pull the oscillation frequency.
- Unverified hypotheses: in the demos the guitar goes straight into the
  pedal (the guitar's pickup and volume knob interact with the input; in
  the Ampero the signal arrives after the buffer and the converter), and
  the assumed input scale (1.0 = 1 V) may be off.

Possible paths, if picked up again: calibrate the Ampero's input full
scale, simulate the pickup at the input (ngspice and model), and model the
pulling of the oscillator frequency by the note.

## Files

| File | Contents |
|---|---|
| `ff_fx1.asm`, `ff_fx2.asm` | memory areas of each block |
| `ff_core.inc` | `init`, `process`, state and memory |
| `ff_sample.inc` | half-band filters, core, ADAA and oscillator (per sample) |
| `ff_block.inc` | per-block recomputation (tables, coefficients) |
| `ff_math.inc` | log2, exp2, 1/x, 1/√x, tan, tanh and the clipping table |
| `ff_data.inc` | tables and constants, **generated**: `tools/fuzz_sharc_model.py --data` |
| `ff_fx1_fina.asm`, `ff_fx2_fina.asm`, `ff_data_fina.inc` | test variant with the fine tables (`--fina`) |

Reference model: `tools/fuzz_sharc_model.py` (float32, B2). The module
matches it **bit for bit** in the simulator (`tools/sharc_sim.py`; tests in
`tools/tests/test_fuzz_sharc.py`).

## Memory

- Code: ~1100 48-bit instructions.
- Tables in SDRAM (`0x840000` in FX1, `0x860000` in FX2): one 12-word record
  per point of the compact 6 × 6 × 3 × 2 grid (Gate, Comp, Drive, Stab),
  with 45 8-bit fields (9 that depend only on the knobs and 6 for each of
  the 6 levels), plus 625 oscillator words (5 × 5 × 5 × 5 grid).
- Constants and state in internal memory (`0xC0000` / `0xC1000`).
- Module image: 26,340 of the slot's 27,472 bytes (with locking).
- The inverses of the grid steps are computed (`recipf` in `bracket`):
  there are no tables of inverses.

### Variant with fine tables (test)

With the full fitting grid (9 × 9 × 5 × 2) the table record takes 39 KB:
the image is 54,884 bytes (with locking; 60 of the two slots' 54,944 bytes
are left) and does not fit in one slot. `sharc_patch.merge_slots` also
gives it Sound Clone 3's space: the five Sound Clone modules are
byte-for-byte identical, so Sound Clone 3 starts using Sound Clone 2's bytes
and keeps working the same; the library does not change size. Same code
and same cost; bit-exact with its model in the simulator.

Level error against ngspice (90 % of cases): random knobs 3.8 → 2.9 dB,
fine grid points (including the extremes) 20 → 4 dB, intermediate Stab
15 → 9 dB.

Risk: a module larger than the originals (0x6B50 bytes) had never been
tested. If the loader rejects it, the effect sounds clean or silent.

## Cost (H10)

~1800 instructions per sample (with the per-block recomputation spread out)
and ~40 branches without `(DB)`: about 1970 estimated cycles with locking
(1925 without it; test H10 with a 2000 cap), out of the ~5900 free with a
normal chain.

## Firmware

```
python3 -B tools/fuzz_sharc_model.py --data effects/fuzz-factory/ff_data.inc
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
    -o ampero_cfw.bin --fuzz
# test variant with the fine tables:
python3 -B tools/fuzz_sharc_model.py --fina --data effects/fuzz-factory/ff_data_fina.inc
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
    -o ampero_cfw_fina.bin --fuzz-fina
```

## Test on the pedal (B4)

1. Flash the firmware and choose **Fuzz Factory** in FX1 with the guitar
   connected. If it sounds clean or silent with the effect on, the loader
   discarded the module (for example, because of the tables in SDRAM).
2. Drive and Volume at noon, Gate and Comp at noon, Stab at maximum: stable
   fuzz (with Stab at noon it oscillates when you stop playing, like the
   original).
3. Lower Stab: with the strings still, the oscillation must appear, and
   playing a note must kill it.
4. Gate counterclockwise: the note is cut earlier as it decays.
5. Move the knobs quickly while it plays: no clicks.
6. With FX1 and FX2 both on Fuzz Factory: no dropouts (SHARC load).
