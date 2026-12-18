# Fuzz Factory: notes for picking the work back up

Paused on 2026-12-14, while the effect still lived in Sound Clone 4. The
effect has since been moved to the Basshammer 1 slot (see `docs/slots.md`);
the open questions below still apply.

## Status at the time

- SHARC module installed in Sound Clone 4 (alg 89), in FX1 and FX2, with
  names on the display ("Fuzz Factory": Drive, Volume, Gate, Comp, Stab) and
  support in the Ampero Editor (`tools/editor_xml.py --fuzz`).
- Sound Clone knobs: Gain=Drive, VOL=Volume, Bass=Gate, Middle=Comp,
  Treble=Stab.
- Firmware builds (`build_firmware.py --fuzz`):
  - `work/patched/ampero_cfw_fuzz.bin`: compact 6x6x3x2 tables, checksum
    0x6D.
  - `work/patched/ampero_cfw_fuzz_fina.bin`: fine 9x9x5x2 tables in two
    slots (88 and 89), checksum 0x96.
- Cost: ~1925 cycles/sample (target <= 2000; ~5900 free with a typical
  chain).
- Test on the pedal: see `description.md`, "Test on the pedal".

## Open problem: "it does not sound like the demos"

Diagnosis with a synthetic DI (ngspice vs. hybrid model):

| Setting                               | ngspice  | model                |
|---------------------------------------|----------|----------------------|
| All knobs fully clockwise             | ~-64 dB  | -27 dB, bright       |
| Gate 0 (Comp/Stab fully clockwise)    | -64 dB   |                      |
| Gate 0.05                             | -38 dB   |                      |
| Gate 0.2                              | -18 dB   |                      |
| Gate 1                                | -3 dB    |                      |

- The model follows ngspice reasonably in other settings (level ±1 dB,
  bands ±3 dB; -7 dB at 125-250 Hz with Gate in sputter).
- Suspicion: the **direction of Gate** is inverted, or the **reference
  circuit** is not the real pedal's (2N3904 stage from the Rev 1.1 trace,
  BR=2 for the AC128). Removing Q1 changes the sound a lot.

## Next step

1. Review demos of the real pedal and note:
   - With **all knobs fully clockwise**, is it loud and free of squeals?
   - At which **Gate** position does it sound gated or sputtery?
2. Depending on that: invert Gate and/or revise the reference (remove the
   2N3904 stage, AC128 BR). Do this **before** any LUT-based solver.
3. LUT/K-method idea: not viable directly (M=6 -> 6D table that depends on
   the knobs); viable as a Q2+Q3 core (M=4) with the table as a Newton seed.

## Diagnosis scripts (lost, must be rewritten)

They were in a scratch folder (`diag_fuzz.py`, `analyze.py`). To redo them:

- 8.4 s Karplus-Strong synthetic DI, 0.15 V peak.
- ngspice with an XSPICE filesource: `AG %v([gtr]) src`.
- 4 settings x 4 engines (ngspice, DK, float64 hybrid, float32 SHARC).
- Metrics with a 20 Hz high-pass (RMS level and octave bands).
- Pending: repeat with a real DI recorded from the Ampero. This time, keep
  them under version control in `tools/`.

## Known limitations

- The compact table is inaccurate at the extremes: Gate/Comp near fully
  clockwise (0 ohm) and Drive between grid points.
- First module with data in SDRAM; the fine variant exceeds 0x6B50 bytes
  (it uses `sharc_patch.merge_slots`).
- 3 old hybrid tests fail: level sweep (0.5,1,0), consistency (1,1,0) and
  H9 (+3 %).

## Another pending item (pedal low-pass filter)

No result yet: `ampero_cfw_lpf4o_z4.bin` (4th order 3.5 Hz, D=4, 0xBB) and
`ampero_cfw_lpf4o3_z4.bin` (3 Hz, D=4, 0x0B). Test with the exponential
curve and the pedal still. Details in `docs/pedal-lpf.md`.
