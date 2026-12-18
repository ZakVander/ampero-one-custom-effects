# Analysis of the ARM section (V3.1)

Static analysis of section 1 of firmware V3.1 (`file[0x50:0x50+0x4EE040]`).
Ghidra project in `work/arm-ghidra/` (processor `ARM:LE:32:Cortex`).
Addresses are hexadecimal; "sec1+X" is the offset inside the section.

## Memory map

The section sub-header (`sec1+0x00`, words `w1..w4`) describes two
contiguous blocks:

| Block | In the section | Size | Load address | Contents |
|---|---|---|---|---|
| 1 | `sec1+0x1C` | `w2 = 0x4B204` | `0x00000000` (ITCM) | Vectors, boot and most of the control code |
| 2 | `sec1+0x1C+w2` | `w4 = 0x4A2E20` | `0x80000000` (SDRAM) | Code, constants, strings and compressed data |

- The vector table is at the start of block 1: SP `0x20004C00`, reset
  `0x5A9`.
- The base of block 2 was confirmed by string pointers (a clear peak at
  `0x80000000`) and then by the boot region table.

## Boot and initialized data (`armlink`)

`Reset_Handler` (`0x5A8`) jumps to `__main` (`0x400`), which runs
`__scatterload` with the region table at `0x4B174`–`0x4B204` (16-byte
entries: source, destination, size, routine):

| Source | Destination | Size | Routine | Action |
|---|---|---|---|---|
| `0x80000000` | `0x80000000` | `0x49A210` | `0x416` | Nothing (source = destination) |
| `0x8049A210` | `0x81C10000` | `0x65F4` | `0x498` | Copy |
| `0x804A0804` | `0x20200000` (OCRAM) | `0x32F8` | `0x43C` | **Decompression** |
| `0x804A0A14` | `0x20004C00` (DTCM) | `0x4520` | `0x43C` | **Decompression** |
| several | `0x8049A210`, `0x202032F8`, `0x81D00000`, `0x20009120` | — | `0x4B4` | Zero fill (BSS) |

The decompressor (`0x43C`) is the `armlink` LZ. For every token `b`:

- `lit = b & 7` (if 0, the next byte is read); `lit − 1` literals are
  copied.
- `run = b >> 4` (if 0, the next byte is read).
- If `b & 8`: `off` is read and `run + 2` bytes are copied from
  `output − off`. Otherwise: `run` zeros are written.

Both compressed regions end exactly where the next one starts
(`0x804A0A14` and `0x804A2E20`, the end of the section), which validates
the decompression. That is why the effect names had no references in the
file: the pointers only exist in RAM, once decompressed.

## Effects and parameters

- Source files according to the assertions: `Drivers\audio\audio.c`,
  `algorithmParaNameConstData.c`, `AlgorEncodeNumber.c`, `SyncTab.c`.
- There are 12 algorithm types (`MAX_ALGOR_NUM`). `AudioAlgorCun`
  (`0x803655C0`) gives the number of effects per type:
  `[91, 91, 84, 3, 90, 7, 37, 22, 10, 1, 1, 1]`.
- Name lists per type in DTCM, used by `FUN_00015a68` (effect name):
  - `0x2000627C`: 91 entries (86 used + 5 empty). **Classic PS = 85.**
  - `0x20006AF0`: 91 entries. **Classic PS = 85.**
  - `0x20007C10`: 37 entries, starts with chorus (modulation?).
    **Classic PS = 36.**
- Flat table of parameter names at `sec1+0x3B0F00`. `Hi Pitch` and
  `Low Pitch` seem to belong to the **Pitch Shift** effect.

Identified functions:

| Function | Probable role |
|---|---|
| `FUN_0000f774(type, effect, paraNum, value, preset)` | Sets a parameter, validates ranges and sends it to the DSP (`FUN_00026184`) |
| `FUN_00018954(type, effect)` | `GetPareNum` (number of parameters) |
| `FUN_000168cc(type, effect, para)` | `GetParaMaxVal` |
| `FUN_00016120` / `FUN_0002a0e4` | Reads / writes the EXP `Min`, `Max` and `Curve` (2 pedals, 2 control modes, 4 assignments) |
| `FUN_0002a274(exp, Paratype[4], Effect[4], ParaNum[4])` | Stores the EXP assignments and **sends them to the DSP** |

## EXP control

- `EXP_NUM = 2`. `EXPControlType`: 0 = volume?, 1 = algorithm parameter
  (`EXP_CONTROL_TYPE_ALGOR_PARA`), with 4 assignments.
- `Min` and `Max` range from 0 to 100 (%). `Curve` ranges from 0 to 2 (the
  last one is `EXP_CURVE_LOG`).
- `FUN_0002a274` sends each assignment with `FUN_0002c0fc` to address
  `0x100 + exp·0x200 + i·3`, in 4 bytes: `type + 1`, encoded parameter
  (2 bytes, `FUN_00004a8c`) and curve.

(That configuration is sent to the DSP, but the real-time computation is
done by the ARM; see below.)

### Reading the pedal

- ADC: `ADC1 = 0x400C4000`, initialized in `FUN_000026a0` (4 channels) and
  `FUN_0001acd8`.
- `FUN_00002754` (ADC interrupt): 32-sample moving average per channel and a
  different hysteresis per channel. It leaves the values at
  `0x20004C7C + 2·channel`.
- `FUN_000159d0(channel)` returns the value. **Channel 1 is EXP 1** (it is
  the one the pedal functions use).

### From the pedal to the parameter (done by the ARM)

`FUN_0000be14(adc, exp)` is the real-time handler (`FUN_0002386c` does the
same when a preset is loaded and applies the value with `FUN_0000f774`):

1. Clamps `adc` to the calibration (`FUN_00016244`) and converts it to a
   position `pos` from 0 to 255 (`FUN_00049c7c`, in floating point).
2. For each of the 4 assignments `(type, effect, para)` that match the
   loaded effect:
   - `c = curve(pos)` (`FUN_0000a8f4`: linear, or a table for Exp/Log, 0 to
     255);
   - `max = GetParaMaxVal(type, effect, para)` (`FUN_000168cc`);
   - `v = max·Min/100 + (max·Max/100 − max·Min/100)·c/255`, clamped to
     `max`;
   - if `v` changed, `FUN_0002aeec(type, effect, para, v)` stores it and
     sends it to the DSP (`FUN_00026184` / `FUN_00003cb4`).

`FUN_00049c7c` also applies a rate limiter: if the new position is more
than 10 (out of 255) away from the current one, it only moves 10 per call.
Constants at `0x49D10`–`0x49D24`: `pos = (f − 0.174)·255/1.176`, with a
limit of ±10.

**Intervention point:** the computation of `v` in `FUN_0000be14` (and in
`FUN_0002386c`) and the transmission in `FUN_0002aeec`, when the assignment
is Classic PS Position.

## Classic PS

It appears as type 0 / effect 85, type 1 / effect 85 and type 6 / effect 36
(`0x24`). Type 6 data:

| No. | Parameter | Maximum | Notes |
|---|---|---|---|
| 0 | Range | 5 | `−2 Oct`, `−1 Oct`, `+1 Oct`, `+2 Oct`, `±1 Oct`, `±2 Oct` (text list 0xF, `FUN_0004a12c`) |
| 1 | **Position** | 100 | Pitch sweep: the parameter moved by the pedal |
| 2 | Mix | 100 | |
| 3 | Level | 100 | |

Type 6 functions (cases of the jump tables at `0x803657D8`):
`GetParaName` = `FUN_0001758c` (table `0x20007B7C[effect][para]`),
`GetPareNum` = byte table `0x803664E2`, `GetParaMaxVal` = `0x172B8`
(`switch` on `effect << 8 | para`), value text = `0x18410`.

## Goal and possible causes of the jumps

**Goal:** when moving the pedal, the Classic PS pitch rises **in large
jumps, almost a semitone each**. The aim is a **continuous sweep
(glissando)**, as on a real Whammy.

Candidate causes, not yet confirmed:

1. **Position resolution:** it is an integer from 0 to 100. With `±2 Oct`,
   each unit can be worth about half a semitone.
2. **Update rate:** the transmission (`FUN_0002aeec`) retries with 5 ms
   waits (`FUN_0001ac50(5)`) and also resends linked parameters. If few
   updates are sent per second, the pitch moves in jumps.
3. **The DSP does not smooth:** if it applies each new value at once,
   without interpolating, every change is heard as a jump.
4. Hysteresis or limiters in the ADC and in `FUN_00049c7c` (less likely:
   they are small steps).

**Proposed measurement (without modifying anything):** record a slow pedal
sweep with Mix 100 and a sustained note, and analyze the pitch over time.
If the jump size is constant, the cause is the resolution (1). If the jumps
are irregular in time, the cause is the update rate (2). If each jump is a
clean step, the DSP does not interpolate (3).

## Cause of the jumps: internal pedal hysteresis (2026-12-04)

Observation on the device (internal pedal, linear curve, slow movement):
Position advances 10, 23, 36, 49, 67… (~13 per step). The value already
arrives stepped from the ARM, so the main cause is not the DSP.

In the ADC interrupt (`FUN_00002754`), **channel 1 (internal pedal)** uses
the 32-sample average at 12 bits and applies:

```
000045b0  subs.w r1,r12,r2      ; Δ = held − new
000045b6  rsbs   r1,r1          ; |Δ|
000045b8  asrs   r1,r1,#0x4     ; |Δ| < 16  → no change
000045bc  adds   r3,r3,#0x1     ; |Δ| ≥ 16 → counter
000045be  cmp    r3,#0xff       ; updates only after 256 consecutive interrupts
```

So small movements are ignored and the value jumps at once when the
accumulated change exceeds 16 counts. In addition, the internal pedal goes
through an `atan` (`FUN_00049c7c` → `FUN_0004291c` = `atanf`), so the step
size changes along the travel. The external EXP (channel 3) drops to 8 bits
and uses a threshold of 2 (about 8 times finer).

### Experimental `exp4` patch

- `0x45b8`: `asrs r1,r1,#4` (`09 11`) → `asrs r1,r1,#2` (`89 10`):
  threshold from 16 to 4 counts. File offset: `0x6C + 0x45b8 = 0x4624`.
- The result of `asrs` is only used by the following `beq`: `r1` is
  overwritten on both paths (`uxth r1,r2` / `mov r1,r12`).
- Checksum `0x0E`: `0xE3` → `0x62` (`fwtool.py checksum --fix`). The file
  differs from the original in 3 bytes.

### Checks before flashing

- **No code self-verification:** there is no CRC or sum over the ARM image.
  The CRC32 table in `blob2` has no references.
- `FUN_0000aedc` (at boot) is an **anti-copy check**: it reads 0x88 bytes of
  flash at `0x7FF000`, mixes them with a table at `0x8000013F` and compares
  8 bytes with `FUN_0000fec8` (probably the chip ID). If they do not match,
  it resets (`SRC_SCR |= 0x2000`). It does not use the patched code.
- SysEx command `0x100` of the dispatcher (`FUN_0002c18c`) resets the device
  the same way (entering update mode from the editor).
- The bootloader is not in the `.bin`; what it verifies when receiving the
  file is still unknown. Recovery: see `recovery.md`.

### Results on the device

| Patch | Threshold | Checksum `0x0E` | Position (internal pedal, linear) | Listening |
|---|---|---|---|---|
| Original | 16 counts (`asrs #4`, `09 11`) | `0xE3` | 10, 23, 36, 49, 67… (~13) | Large jumps |
| `exp4` | 4 counts (`asrs #2`, `89 10`) | `0x62` | 0, 7, 13, 19, 25, 33, 40… (~6–7) | Better, especially with the exponential curve; still not a glissando |
| `exp2` | 2 counts (`asrs #1`, `49 10`) | `0x22` | not measured | Much closer to a glissando |
| `exp2` + `cnt15` | 2 counts and counter > 15 (`cmp r3,#0x0f`, `0f 2b` at `0x45BE`) | `0xE7` (with the gate) | not measured | Very good and lower latency, but Position oscillates with the pedal still in middle positions |
| `exp4` + `cnt63` | 4 counts and counter > 63 (`cmp r3,#0x3f`) | `0x57` (with the gate) | not measured | No oscillation and lower latency than the original; **adopted** (see `pedal-confirm-counter.md`) |

Lowering the threshold 4 times only halved the step: the counter of 256
consecutive interrupts (`0x45be`, `cmp r3,#0xff`) also groups the movement
and is the next candidate. Do not use `asrs #0`: in Thumb, an immediate
shift of 0 in `ASR` means 32.

Flashed from a real Windows PC (see `recovery.md`).

With `exp2`: the pitch is stable with the pedal still (no ADC noise shows
up) and, after recalibrating the pedal, it reaches both ends well.
