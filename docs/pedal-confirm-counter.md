# Internal pedal confirmation counter

Status: **adopted**: threshold of 4 counts and counter 63
(`build_firmware.py`). Counter 15 was adopted first, but it made Position
oscillate (see below).

## Result (2026-12-05)

With `cnt15` (`cmp r3,#0x0f`, 16 interrupts) the pedal works **stably** and
"very well"; it feels like it has **lower latency** when moved. It became
the default of the project firmware (checksum `0xE7`).

## Position oscillation with `exp2` + `cnt15` (2026-12-05)

With the pedal still in a middle position, Position **oscillates**: with
the counter at 15, ADC noise that exceeds the 2-count threshold for 16
interrupts is already enough to change the value. Tests on the pedal (all
with the gate):

| Threshold | Counter | Checksum | Pedal still in middle position |
|---|---|---|---|
| 2 | 15 | `0xE7` | Oscillates |
| 4 | 15 | `0x27` | Oscillates less |
| 16 (original) | 15 | `0xA8` | Still oscillates |
| 4 | 63 | `0x57` | **Does not oscillate** (adopted) |

With the original threshold the oscillation remained, so the cause is the
short counter, not the threshold. Hypothesis: a slow, large disturbance,
probably mains hum (50/60 Hz) picked up by the potentiometer, which picks
up more in the middle position (maximum impedance). Half a cycle of the hum
lasts longer than 16 interrupts but not longer than 64. A larger threshold
reduces the amplitude that gets through (which is why 4 helped). The ADC
interrupt rate was not measured. Proper fix, if ever needed: a low-pass
filter instead of the dead zone and counter (see "More ambitious
alternative").

## Test variants

Variants built with `tools/build_firmware.py --pedal-contador N` (complete
firmware: gate, exp2 and the counter; `arm_pedal.set_confirm_count`):

| File | Counter | Checksum |
|---|---|---|
| `ampero_cfw_cnt63.bin` | > 63 (64 interrupts) | `0x17` |
| `ampero_cfw_cnt15.bin` | > 15 (16 interrupts) | `0xE7` |

Original idea: a possible improvement of the Classic PS glissando after the
`exp2` patch (2-count threshold). Context: `arm-analysis.md`, section
"Cause of the jumps".

## What the code does today

In the ADC interrupt (`FUN_00002754`) every channel goes through a filter
with a **dead zone** and a **confirmation counter**. Disassembly (Ghidra,
firmware V3.1, already with `exp2`), channel 1 = internal pedal:

```
000045aa  62 46        mov    r2,r12             ; r2  = new (average of 32, 12 bits)
000045ac  ba f8 02 c0  ldrh.w r12,[r10,#0x2]     ; r12 = held value
000045b0  bc eb 02 01  subs.w r1,r12,r2          ; Δ = held − new
000045b4  00 d5        bpl    0x45b8
000045b6  49 42        rsbs   r1,r1              ; |Δ|
000045b8  49 10        asrs   r1,r1,#0x1         ; exp2 (original: 09 11, #4)
000045ba  05 d0        beq    0x45c8             ; |Δ| < threshold → counter = 0, hold
000045bc  5b 1c        adds   r3,r3,#0x1         ; counter++
000045be  ff 2b        cmp    r3,#0xff
000045c0  28 dd        ble    0x4614             ; counter ≤ 255 → hold
000045c2  91 b2        uxth   r1,r2              ; accept the new value
000045c4  00 23        movs   r3,#0x0            ; counter = 0
...
000045c8  00 23        movs   r3,#0x0            ; counter reset
000045ca  23 e0        b      0x4614
...
00004614  61 46        mov    r1,r12             ; output = held
00004616  03 29        cmp    r1,#0x3            ; values < 3 → 0
0000461c  2a f8 10 10  strh.w r1,[r10,r0,lsl #1] ; store the channel value
```

Logic in pseudocode:

```c
if (abs(held - new) >= threshold) {
    if (++counter > 255) { held = new; counter = 0; }
} else {
    counter = 0;                 // a single sample inside the threshold resets
}
```

The new value is only accepted if the pedal stays **outside the threshold
for 256 consecutive interrupts**. Meanwhile the output stays frozen and then
jumps at once to the current value. That jump is the step you hear.
Lowering the threshold (`exp4`, `exp2`) makes the counter start earlier, but
the 256-interrupt freeze is still there.

The other channels use the same scheme:

| Channel | Use | Resolution | Threshold | Counter | `cmp` address |
|---|---|---|---|---|---|
| 1 | Internal pedal | 12 bits | 16 → 2 (`exp2`) | > 255 (`0xff`) | `0x45be` |
| 2 | (unidentified) | 8 bits | > 1 | > 49 (`0x31`) | `0x45e2` |
| 3 | External EXP | 8 bits | > 1 | > 255 (`0xff`) | `0x4606` |

Channel 2 already uses a counter of 50, which suggests that a lower value is
viable on this hardware.

## Proposed patch

Change the immediate of `cmp r3,#0xff` (Thumb T1: `imm8 2b`). Only the first
byte changes.

- Address `0x45be` → file offset `0x6C + 0x45be = 0x462A`.
- Current bytes: `ff 2b`. Candidates:

| Variant | Bytes | Counter | Comment |
|---|---|---|---|
| `cnt64` | `3f 2b` | > 63 | 4 times faster; suggested first test |
| `cnt16` | `0f 2b` | > 15 | 16 times faster |
| `cnt0` | `00 2b` | > 0 | Almost no confirmation; highest noise risk |

Checksum: `0x0E = sum(file[0x30:0x30+size]) & 0xFF`. Lowering the byte from
`0xff` to `X` subtracts `0xff − X` from the sum; use
`fwtool.py checksum --fix`. Start from `Ampero One_firmware_V3.1_exp2.bin`
(checksum `0x22`).

## Risks and what to watch

- **Pitch noise / jitter** with the pedal still: the counter is what
  discards isolated ADC spikes. With `exp2` it is stable today; a smaller
  counter can break that. If it shows up, raise the counter or go back to
  threshold 4.
- **End stops:** check that it reaches 0 and 100 after recalibrating the
  pedal (with `exp2`, recalibration was needed).
- **Other consumers of channel 1:** the value stored at `0x461c` is used by
  everything that reads the internal pedal (not only Classic PS). Also test
  volume/wah with the pedal.
- The ADC interrupt rate is unknown, so it is not known how long 256
  interrupts take. Measuring it (or finding the timer/ADC configuration)
  would help to choose the value on solid grounds.

## Suggested test plan

1. Flash `cnt64` from the Windows PC and recalibrate the pedal.
2. Pedal still: does the pitch stay stable?
3. Slow sweep with the linear curve: write down the Position values (compare
   with `exp4`: 0, 7, 13, 19, 25, 33, 40…).
4. Listen to the glissando; if it improves and stays stable, try `cnt16`.
5. Record the results in the table of `arm-analysis.md`.

## More ambitious alternative

Replace the dead zone + counter with a low-pass filter (for example
`y += (x − y) >> k`), which gives continuous movement without steps and
filters the noise. It needs more instructions than fit in place, so a
"code cave" (free space in the image) would have to be found and jumped to,
plus an ARM assembler (`arm-none-eabi`, not installed yet).

Even with a clean ADC, Position still has 101 steps: ~0.24 semitones per
step with Range +2 Oct and ~0.48 with ±2 Oct. That is the next limit.
