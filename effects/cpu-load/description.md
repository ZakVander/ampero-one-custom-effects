# Load module (Fuzz Factory Phase 0)

Measures how many cycles per sample the SHARC has left, to find out whether
the Fuzz Factory circuit simulation fits (see
`effects/fuzz-factory/spice/README.md`). It is a temporary measuring tool.

- **Slot:** FX1, **Sound Clone 4** (alg. 89). On the display it is still
  called "Sound Clone 4" (or the name of the clone stored in position 4)
  with the knobs Gain, VOL, Bass, Middle, Treble. The sound is always that
  of the module, even if there is a clone in that position.
- **Audio:** passes through unchanged.
- **Load:** for every sample it spends K iterations of a loop of 4 `NOP`s,
  with `K = 10·Gain + VOL` (0-255 values that reach the DSP; the ARM
  truncates `v·255/100`).
- **Safety:** it only burns cycles with **Treble = 100**. With any other
  value, or with the effect off, it does nothing. Bass and Middle are not
  used.

Building the firmware (the usual one plus the module):

```
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" --carga \
    -o work/patched/ampero_cfw_carga.bin
```

## Cycles per sample

`cycles ≈ 4·(10·g + v) + 5`, with `g = trunc(Gain·2.55)` and
`v = trunc(VOL·2.55)`. The simulator counts exactly `4·K + 3` instructions
per sample (plus 26 fixed per block); the `+5` adds 2 estimated cycles for
the branch of the sample loop on the hardware.

| Gain (VOL 0) | g | cycles/sample |
|---|---|---|
| 10 | 25 | 1005 |
| 20 | 51 | 2045 |
| 30 | 76 | 3045 |
| 40 | 102 | 4085 |
| 50 | 127 | 5085 |
| 60 | 153 | 6125 |
| 70 | 178 | 7125 |
| 80 | 204 | 8165 |
| 90 | 229 | 9165 |
| 100 | 255 | 10205 |

Each unit of VOL adds ~10 cycles (VOL 10 = 100 cycles, VOL 100 = 1020).

Assumption: each `(x0, x1)` pair of the buffer is one sample at 44.1 kHz (as
indicated by the pair probe). If it were not, the count would change by a
factor of 2.

## Test on the pedal

1. Back up the presets. Flash `work/patched/ampero_cfw_carga.bin` from
   Windows.
2. **Typical chain (0.1):** load a normal-use preset (amp, cabinet, delay,
   reverb...). Put **Sound Clone 4 in FX1** and turn it on. Knobs: Gain 0,
   VOL 0, Bass and Middle do not matter, **Treble 100 last** (arms the
   load).
3. Play sustained notes (or use the looper) and **raise Gain in steps of
   10** until the audio fails (clicks, dropouts or silence). Go back to the
   last clean value and raise **VOL** little by little to find the fine
   limit.
4. Write down Gain and VOL of the **last value without failures** and how
   it failed (click, silence, frozen display...).
5. **Empty chain (0.2):** the same with a preset with only FX1 = Sound
   Clone 4 (everything else off).
6. When done: lower Treble or turn the effect off. **Do not save the preset
   with Treble at 100.**

If the pedal freezes when the limit is exceeded (the DSP might stop
responding): lower Treble or turn the effect off; if it does not respond,
power it off and on (the preset was not saved, so it boots fine). The last
resort is recovery mode (`docs/recovery.md`).

## Result

The official firmware has its own detector: when exceeded, the "System
overload!" warning appears, a click is heard and the audio sounds wrong. A
click can be heard a little before the warning, so the useful limit is the
last value without a click. The audio recovers when the effect is turned
off (or on reboot); nothing is damaged.

| Chain | Last clean value | Failure | Free cycles per sample |
|---|---|---|---|
| Normal use (amp, compressor, reverb) | Gain 50, VOL 80 (~5901) | click at VOL 90 (~6001); warning at VOL 94 (~6041) and at Gain 60 | **~5900** |
| Empty (FX1 only) | Gain 76, VOL 10 (~7825) | glitch and warning at Gain 76 + VOL 20 (~7929); click at Gain 80 (~8165), warning at Gain 84 (~8565) | **~7800** |

With VOL 0, Gain 76 gives g = 193, and Gain 76 + VOL 10, K = 1955 (assumed
clean: it was raised in steps of 10).

Conclusions:

- Ceiling for a custom effect with an empty chain: **~7800 cycles per
  sample** (±100).
- The amp, compressor and reverb of the normal-use chain consume **~1900
  cycles per sample** (7800 − 5900).
- Exceeding the limit damages nothing: the audio comes back when the effect
  is turned off.
