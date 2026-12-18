# Tone Bender MK III: ngspice reference

Schematic of the Sola Sound "ToneBender 3-Knob" according to Fuzz Central and
Coda Effects' analysis of the MkIII (they agree on every value). The netlist
is original work based on them.

| File | Contents |
|---|---|
| `tone_bender.cir` | The circuit, with the knobs as 0..1 parameters (`rf`, `tn`, `vr`); it includes no source or analysis |
| `modelos.lib` | OC44 (Holmes, Holters and van Walstijn, DAFx-17; card by G. Whitehead, MIT), OC44L (Q3, leakier) and 1N270 |
| `ref/caracterizacion.json` | Operating point, small signal, sines, notes and burst (`tools/tb_ref.py`) |
| `ref/ondas.npz` | Waveforms at 44.1 kHz; **not versioned** (11 MB): `tools/tb_ref.py` regenerates it in ~20 s |

Run: `python3 -B tools/tb_ref.py` (needs ngspice).

## Decisions

- **Transistors:** the MK III used unmarked germanium parts (OC75 and
  similar). The OC44 from Holmes et al. is used: the best-documented
  small-signal PNP germanium transistor with measured parameters.
- **Leaky Q3:** Q3 has no base resistor; it is biased by leakage alone
  (which is why the circuit calls for a "leaky" germanium). With the OC44 as
  is, it is almost cut off (collector at −4.17 V). OC44L raises ISC from
  213.5n to 1.12u to bring the collector to −2.0 V (build notes: ~−2 V, base
  near ground). Very sensitive: 1.0u gives −2.29 V and 2u saturates Q3.
- **1N270:** there is no published card; typical small-signal germanium
  values (IS = 200n, N = 1.3, RS = 5, BV = 100).
- **Ideal source** at the input (in the Ampero the guitar has already gone
  through the buffer and the converter) and a 1 MΩ load at the output.

## Results

- Operating point: Q1/Q2 collectors −3.67 V (build notes ~−3.5), Q2 emitter
  −1.29 V, Q3 base −0.107 V, Q3 collector −2.01 V; current draw 1.07 mA.
- Small signal: 43 dB (Fuzz at maximum, Tone in the middle, 1 kHz); with
  Fuzz at minimum, 31 dB.
- The circuit fully saturates Q3 from ~3 mV of input: the output is almost
  square and its level barely depends on the input (50-75 mVrms with Tone
  in the middle). Tone changes the level by ~8 dB between extremes.
- Stage 1 clips with a guitar signal (c12 between −8.7 and −1.0 V with
  1 V) and the Q2 emitter shifts toward ground (−0.90 V) because in
  saturation the base current charges C1.
- After the signal stops, Q3 stays saturated for ~30 ms (C2 discharges
  through D1 and the base).
