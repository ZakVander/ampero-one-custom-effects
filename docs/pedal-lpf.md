# Low-pass filter and dead zone for the internal pedal (in progress)

Goal: remove the channel 1 hysteresis (16-count dead zone + confirmation
counter, see `pedal-confirm-counter.md`), which freezes the value and then
jumps, so that Classic PS follows the pedal continuously (glissando).

Current version: **two cascaded second-order sections (fourth order, -3 dB
at ~3.5 Hz) + a 3-count dead zone without a counter**. This is an optional
build (`--pedal-lpf`); the released firmware still uses the threshold of 4
and counter 63.

## Routine rate: 10 kHz

Static analysis (`FUN_0001acd8`, firmware V3.1):

- PIT (`0x40084000`) channel 0: `LDVAL0 = clock·100 / 1 000 000`, that is, a
  100 µs period, independent of the clock.
- The PIT trigger goes through XBAR (`0x403BC000`) to ADC_ETC
  (`0x403B0000`), which converts the 4 channels of ADC1 (`0x400C4000`). The
  DMA (`0x400E8000`, DMAMUX `0x400EC000`) copies the results to
  `0x20004C74`.
- The DMA interrupt (`FUN_0000a96c`) calls `FUN_00002754` (it is not an ADC
  interrupt, as previously believed).

Therefore `FUN_00002754` runs at **10 kHz**. With that:

| Counter | Freeze |
|---|---|
| original (> 255) | 25.6 ms |
| `cnt63` (adopted) | 6.4 ms |
| `cnt15` | 1.6 ms |

## History and diagnosis

| Version | Firmware | Result with the pedal still |
|---|---|---|
| 10 Hz low-pass | `ampero_cfw_lpf.bin`, `0x65` | Oscillates very slightly |
| 2 Hz low-pass | `ampero_cfw_lpf2.bin`, `0xF5` | Still oscillates: 1-2 Position units, in every position, with linear and exponential curves |
| 2nd order 4 Hz + D = 4 | `ampero_cfw_lpf4_z4.bin`, `0x0A` | **Does not oscillate** |
| 2nd order 2 Hz + D = 2 | `ampero_cfw_lpf2_z2.bin`, `0x84` | Oscillates |

At 2 Hz, 50/60 Hz hum drops by 48-51 dB: ±40 counts would become ±0.15.
The fact that it still oscillates in every position points to **slow
noise** (below a few Hz) at the filter output, a few counts in size. A
likely cause is aliasing: the ADC samples at 10 kHz, and interference near
a multiple of 10 kHz folds down to very low frequencies, which no digital
filter can separate from the pedal movement. The experiments with the
original hysteresis bound it: with threshold 4 + counter 63 it did not
oscillate; with threshold 2 or counter 15, it did. Slow noise of about ±2-4
counts.

Conclusion: more filtering only adds delay. What is needed is a dead zone
**without a counter**, after a low-pass filter that removes the fast noise.

## Design

Model: `tools/pedal_lpf_model.py` (`lowpass`, `deadband`, `step`;
`FILTERS` with the variants).

1. Low-pass: four cascaded real poles, grouped in two second-order sections
   (each with a double pole, Q = 0.5, no overshoot):

   ```
   input = x·4096 + 2048
   acc1 += (input - acc1) >> 7       \  section 1: a = 1/128 (~8 Hz)
   acc2 -= (acc2 - acc1) >> 7        /
   acc3 += (acc2 - acc3) >> 8        \  section 2: a = 1/256 (~4 Hz)
   acc4 -= (acc4 - acc3) >> 8        /
   y = acc4 >> 12
   ```

2. Dead zone: if |y − held| < D (D = 3), the output stays at the held
   value; otherwise it jumps to y.

Low-pass:

- `x`: average of 32 readings (12 bits) that the routine already computes.
- Each stage is a shift (no multiplication). With a = 1/128 or 1/256, this
  is the fourth-order filter closest to 4 Hz (3.5 Hz); exactly 4 Hz would
  need a = 1/173 and a multiplication.
- Response: -0.3 dB at 1 Hz, -3 dB at 3.5 Hz, -61 dB at 50 Hz, -67 dB at
  60 Hz. Group delay: 76 ms at DC, 75 ms at 1 Hz, 62 ms at the cutoff. It
  reaches 90 % of a step in about **130 ms**. It does not overshoot the
  input and reaches 0 and 4095 exactly.
- `>>` rounds toward -inf: the `+=` stages stop up to 2^k − 1 units below
  when rising and the `-=` stages up to 2^k − 1 above when falling.
  Alternating, the final error stays between −(127 + 255) and +(127 + 255)
  units (the model and the tests use the looser bound, the sum of all four:
  764), and the half-count bias (2048 out of 4096) leaves y at x in both
  directions.
- State: `acc1` at `0x20004C40` (channel 1 counter, `r3`) and `acc2` at
  `0x20004C4C` (last raw value of channel 1, `r2`): 32-bit words used only
  by `FUN_00002754` (it loads them before the loop, `0x4586`/`0x458e`, and
  stores them afterwards, `0x462c`/`0x4630`). `acc3` and `acc4` in the ITCM,
  at `0x4B10`/`0x4B14`, right after the code. The MPU (`FUN_000057d0`,
  region 4: `0x0`, 512 KB, AP = full access) allows writing there.
  Everything starts at 0, so the pedal rises from 0 for ~0.15 s at power-up.

Dead zone:

- The held value is the output the firmware already stores for channel 1
  (`[r10,#2]` = `0x20004C7E`), after the "< 3 → 0" clamp at `0x4616`, which
  is kept.
- There is no counter: as soon as y moves D counts away, the output follows
  it. When sweeping it moves D counts at a time, never more than D−1 from y.
- **What matters is the peak-to-peak noise**, not the amplitude: when
  stopping, the held value can be up to D−1 counts off. If the peak-to-peak
  noise at the filter output is smaller than D, the output changes at most
  once and then stays put. If it is greater or equal, it may keep
  oscillating: raise D.
- End stops: the output stays within D counts of the end.

Channel 1 block (`0x45AA`–`0x45CB`, 34 bytes; 22 are used and the rest are
unreachable `nop`s). `r12` is a temporary at that point:

```
045aa  lsl.w  r1,r12,#4
045ae  adds   r1,#8
045b0  lsls   r1,r1,#8           ; input
045b2  subs   r1,r1,r3
045b4  add.w  r3,r3,r1,asr #7    ; acc1
045b8  subs   r1,r2,r3
045ba  sub.w  r2,r2,r1,asr #7    ; acc2
045be  b      0x4ad4
```

`0x4AD4`–`0x4B17` (68 bytes): the file name
("..\..\Drivers\audio\AlgorEncodeNumber.c") and a message ("Paratype <
MAX_ALGOR_NUM") from the assertions of `FUN_00004a8c`. They are only used as
arguments of the assertion handler (`0x4a92`, `0x4a98`, `0x4aaa`,
`0x4ac4`), which shows the fatal error screen. The literal at `0x4B18` is
not touched. Same criterion as the space for the names (`0x1763C`).

Only `r1` and `r12` are free; `r0` is the channel index and is 1 on this
path, so it is used as a temporary and restored.

```
04ad4  adr.w  r12,0x4b10
04ad8  ldr.w  r0,[r12]           ; acc3
04adc  subs   r1,r2,r0
04ade  add.w  r0,r0,r1,asr #8
04ae2  str.w  r0,[r12]
04ae6  ldr.w  r1,[r12,#4]        ; acc4
04aea  subs   r0,r1,r0
04aec  sub.w  r1,r1,r0,asr #8
04af0  str.w  r1,[r12,#4]
04af4  asrs   r1,r1,#12          ; y
04af6  movs   r0,#1              ; channel 1 index
04af8  ldrh.w r12,[r10,#2]       ; held
04afc  sub.w  r12,r1,r12         ; y - held
04b00  add.w  r12,r12,#D-1
04b04  cmp.w  r12,#2D-2          ; unsigned: |y - held| < D ?
04b08  bhi    0x4b0e             ; no: exit with y
04b0a  ldrh.w r1,[r10,#2]        ; yes: exit with the held value
04b0e  b      0x4616
04b10  .word  0                  ; acc3
04b14  .word  0                  ; acc4
```

With a second-order filter (`--pedal-filter 2nd-4hz`, etc.), `0x4AD4`
starts with `asrs r1,r2,#12`, followed by the dead zone, and the rest is
`nop`.

Only `0x459e` jumps to `0x45AA`. The internal jumps (`0x45b8`, `0x45c8`)
disappear with the block. This patch replaces `exp4` and `cnt63`, which are
inside the same block. Earlier versions of the dead zone used the message at
`0x4B1C`; this one leaves it untouched.

## Implementation and verification

- `tools/arm_pedal.py`: `lowpass_code`, `stages_code`, `deadband_code` and
  `cave_code` encode the Thumb code; `set_lowpass(fw, d, ks)` writes both
  pieces (it first checks the original bytes of both; it rejects firmware
  with `exp4`/`cnt63` or that is already patched).
- `tools/build_firmware.py --pedal-lpf [--pedal-zone D] [--pedal-filter N]`:
  complete firmware with the low-pass filter and dead zone instead of the
  threshold and counter. Not the default until it is tested on the pedal.
- Emulation in Ghidra (`tools/ghidra/EmuPedal.java`): writes both pieces,
  disassembles them and runs from `0x45AA` to `0x4616` with `acc3`/`acc4`
  and the held value in memory; checks that `r0` comes back as 1. Vectors:
  steps, random jumps, ramp, noise around a fixed point, extreme states and
  the edges of the dead zone. **0 differences** with
  `pedal_lpf_model.step`: 4th order with D = 3 (3357 vectors) and D = 8
  (3387), and 2nd order at 4 Hz with D = 4 (3235).

```bash
S=work/emu; D=3; N=4th-3.5hz; E=4; mkdir -p $S   # E: stages (2 or 4)
python3 -B tools/pedal_lpf_model.py --vectors $S/vec.txt --zone $D --filter $N
python3 -B -c "import sys; sys.path.insert(0,'tools'); import arm_pedal as p, \
  pedal_lpf_model as m; ks = m.FILTERS['$N']; \
  print(f'{p.LPF_START:x} {p.lowpass_code(ks).hex()}'); \
  print(f'{p.CAVE:x} {p.cave_code(ks, $D)[:p.STATE - p.CAVE].hex()}')" \
  > $S/patch.txt
/opt/ghidra/support/analyzeHeadless work/arm-ghidra ampero_arm -process \
  -noanalysis -readOnly -scriptPath tools/ghidra -postScript EmuPedal.java \
  "$PWD/$S/vec.txt" "$PWD/$S/emu.txt" "$PWD/$S/patch.txt" $E
python3 -B tools/pedal_lpf_model.py --compare $S/vec.txt $S/emu.txt \
  --zone $D --filter $N
```

## Test on the pedal

| Firmware | Filter | Dead zone | Checksum |
|---|---|---|---|
| `work/patched/ampero_cfw_lpf4o_z3.bin` | 2 × 2nd order, 3.5 Hz | 3 counts | `0xB8` |
| `work/patched/ampero_cfw_lpf4o3_z3.bin` | 4th order (K 7,8,8,8), 3.0 Hz | 3 counts | `0x08` |
| `work/patched/ampero_cfw_lpf4o3_z4.bin` | 4th order (K 7,8,8,8), 3.0 Hz | 4 counts | `0x0B` |
| `work/patched/ampero_cfw_lpf4o_z4.bin` | 2 × 2nd order, 3.5 Hz | 4 counts | `0xBB` |

With the gate and the Wave Shaper. Recalibrate the pedal after flashing.

1. Pedal still in several positions for a few seconds: Position must not
   oscillate (it may change once when released).
2. End stops: reach 0 and 100.
3. Slow sweep with Classic PS (Mix 100, sustained note): continuous
   glissando, without audible steps.
4. Fast sweep: the latency should not be annoying (~130 ms to 90 %).
5. Volume or wah assigned to the pedal: still work.

If it oscillates, go back to D = 4 (`--pedal-zone 4`); the tested reference
is `--pedal-filter 2nd-4hz --pedal-zone 4`.

## Result

- 10 Hz without dead zone (`0x65`): oscillates very slightly.
- 2 Hz without dead zone (`0xF5`): still oscillates 1-2 units in every
  position.
- 4 Hz + dead zone 4 (`0x0A`): **no longer oscillates** (2026-12-06).
- 2 Hz + dead zone 2 (`0x84`): oscillates.
- 2 × 2nd order at 3.5 Hz + dead zone 3 (`0xB8`): with the linear curve it
  does not oscillate; with the exponential one, slightly (more Position
  units per count in the steep part of the curve).
- 4th order at 3.0 Hz (K 7,8,8,8: -0.36 dB at 1 Hz, -67 dB at 50 Hz, 89 ms
  group delay, 151 ms to 90 %) + dead zone 3 (`0x08`): with the
  exponential curve it still alternates between two neighboring values.
  Lowering the cutoff from 3.5 to 3 Hz changed nothing: the noise is below
  the cutoff and sometimes reaches 3 counts peak to peak. Emulation: 0
  differences in 3357 vectors.
- 4th order at 3.0 Hz + dead zone 4 (`0x0B`) and 3.5 Hz + dead zone 4
  (`0xBB`): pending.
