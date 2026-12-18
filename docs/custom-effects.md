# Research: custom effects on the Ampero One

Goal: find out how to load a custom algorithm (for example the asymmetric
gate in `effects/gate-asimetrico/`) on the pedal. This document records the
research in the order it was done; it started as a static analysis of
firmware V3.1, and the later sections describe the tests on the device.

## Possible paths

- **A. Replace an existing effect:** change its SHARC module and, in the
  ARM, its parameter names and ranges. The number of parameters stays fixed.
- **B. New effect:** in addition, register it in the ARM tables. Slots
  86–90, which looked empty, are actually Sound Clone (see below). They are
  not free.

## Phase 2: hardware

According to the manufacturer and retailers (there is no public teardown):

- Main DSP: **4th-generation Analog Devices SHARC** (ADSP-2146x/2147x/2148x
  family). Exact model unconfirmed.
- Coprocessor: NXP i.MX RT (Cortex-M7), the ARM already analyzed.
- Audio: **24 bits at 44.1 kHz** (not 48 kHz).
- To confirm the SHARC model: photograph the board or look for the chip
  identifier in the block 1 code (system registers).

## Phase 1: format of the SHARC section

Section 2 of the file: `file[0x4EE090 : 0x4EE090 + 0x494000]` ("sec2+X" is
the offset inside it).

| sec2+ | Size | Contents |
|---|---|---|
| `0x00` | `0x10` | Header: `0x10`, `0x11B9C`, `0x11BAC`, `0x3E8CEC` (header size, block 1 size, block 2 start and size) |
| `0x10` | `0x11B9C` (72 KB) | **Block 1:** probably the core (boot, audio I/O, chain dispatch) |
| `0x11BAC` | `0x3E8CEC` (3.9 MB) | **Block 2:** library of effect modules |
| `0x3FA898` | `0x99768` | Table of 13 offsets and data, unidentified |

The instructions appear to be 48 bits wide (6-byte words). Every module
starts with 30 zero bytes (5 words) followed by code.

### Block 2: module library

```
u32 sum = 0x0E5DEAD7      (V3.1; not a signature, see below)
9 times:  u32 cnt;  cnt × { u32 offset, u32 size }   (offsets from the sum)
module data (contiguous, ending exactly at the end of the block)
```

The 9 groups correspond one-to-one with the blocks of the ARM chain
(`AudioAlgorCun` and the list at `0x200055A4` in the DTCM):

| Type | Block | Effects (ARM) | Modules (SHARC) |
|---|---|---|---|
| 0 | FX1 | 91 | 91 |
| 1 | FX2 | 91 | 91 |
| 2 | AMP | 84 | 84 |
| 3 | NR | 3 | 3 |
| 4 | CAB | 90 | **1** (IR engine? the IRs would be in section 3) |
| 5 | EQ | 7 | 7 |
| 6 | FX3 | 37 | 37 |
| 7 | DLY | 22 | 22 |
| 8 | RVB | 10 | 10 |

Observations:

- **One module per effect and per block:** the 91 FX1 modules and the FX2
  ones are all different even though they are the same effects. Most likely
  each one is linked for the memory addresses of its block
  (non-relocatable code). A custom module has to be linked the same way.
- **Unnamed slots:** FX1 and FX2 (86–90) and AMP (79–83) have 5 modules
  identical to each other (`0x6B50` bytes each, different between blocks).
  In the ARM those effects have no name and declare 5 parameters. They are
  the 5 **Sound Clone** slots (see "The 'empty slots' are the Sound Clone
  engine").

**The first word is a checksum**, not a signature (the "DEAD" is a
coincidence): it equals the 32-bit sum of all the library bytes that follow
it. This holds in V3.1 (`0x0E5DEAD7`) and in V2.1 (`0x22B1AFDA`). At boot,
the base program (`0x124C45`–`0x124E1A`) reads the library from its flash in
256-byte chunks, copies it to `0x640000`, sums the bytes into
`DM(0x98652)` and compares it with the expected value in `DM(0x98651)`.
**If it does not match, it starts over with no limit**: the DSP never boots.
Any change to a module requires recomputing this word.

### Each module is an `.ldr` boot image

Each module is a complete Analog Devices boot image for the ADSP-214xx
(verified on all 346 modules):

1. **Boot kernel:** 256 48-bit instructions (`0x600` bytes) loaded at
   `0x8C000`. It reads the block headers by DMA (registers
   `DM(0x1080)`–`DM(0x1084)`) and dispatches by tag.
2. **Blocks:** a 3-word 32-bit header (tag, count, address) followed by the
   data:

   | Tag | Name | Data |
   |---|---|---|
   | 0 | `FINAL_INIT` | 256 instructions for `0x8C000` (end) |
   | 1 | `ZERO_LDATA` | none (fills with zeros) |
   | 2 | `ZERO_L48` | none |
   | 3 | `INIT_L16` | 2 bytes per word |
   | 4 | `INIT_L32` | 4 bytes per word |
   | 5 | `INIT_L48` | 6 bytes per word (code), padded to pairs |
   | 6 | `INIT_L64` | 8 bytes per word |

   Each block's data is padded to a multiple of 4 bytes.
3. The first `INIT_L48` block (7 words) is not code: it contains the string
   `"eh_ges"` and looks like a Hotone-specific header.

The instructions are little-endian 48-bit words (normal ISA, not VISA).
Tool: `tools/sharc_disasm.py` (see below).

### Memory areas per chain block

Each chain block has its own code window in internal memory (normal 48-bit
word addresses) and its own data areas (internal `0xB2000`–`0xC7000`, short
`0x164000`–`0x178000` and external SDRAM `0x840000`–`0x940000`):

| Block | Code (min.–max. used) |
|---|---|
| FX1 | `0xAC00B`–`0xACF39` |
| FX2 | `0xAD560`–`0xAE48E` |
| AMP | `0xAEAB6`–`0xAF9E4` |
| CAB | `0xAFAB6`–`0xAFCF5` |
| NR | `0xB000B`–`0xB0309` |
| EQ | `0xB0AB6`–`0xB1110` |
| FX3 | `0xB1560`–`0xB1B7D` |
| DLY | `0xB200B`–`0xB24E8` |
| RVB | `0xB2AB6`–`0xB30B8` |

This confirms that the modules are linked for their block's window: a custom
effect for FX1 has to be loaded at `0xAC00B` and must not go past `0xAD560`
(about 5400 instructions).

### Base program (block 1)

Block 1 has the same `.ldr` format as the modules, but with **the bits of
each byte reversed** (SPI boot sending the least significant bit first).
Once reversed, it parses exactly to the end: ~1800 48-bit instructions at
`0x8E2D1`–`0x8E9FE` and ~25,000 VISA code units at `0x124615`–`0x12A800`.
`sharc_disasm.py --core` disassembles it.

The base program **loads the modules with its own loader** (it uses neither
the kernel nor each module's `FINAL_INIT`) and checks that each block falls
inside the allowed areas of its slot. Table at `0x985F8` (32-bit words, one
column per slot):

| Address | Contents | FX1 | FX2 | AMP | NR | (4) | EQ | FX3 | DLY | RVB |
|---|---|---|---|---|---|---|---|---|---|---|
| `0x985F8` | Internal data | `B2000` | `B4000` | `B6000` | `B8000` | `B6000` | `B9000` | `BA000` | `BB000` | `BC000` |
| `0x98602` | VISA, start | `164020` | `168020` | `16C020` | `170020` | `16C020` | `172020` | `174020` | `176020` | `178020` |
| `0x9860C` | VISA, size | `3FE0` | `3FE0` | `3FE0` | `1FE0` | `FE0` | `1FE0` | `1FE0` | `1FE0` | `1FE0` |
| `0x98616` | 48-bit, start | `AC00B` | `AD560` | `AEAB6` | `B000B` | `AEAB6` | `B0AB6` | `B1560` | `B200B` | `B2AB6` |
| `0x98620` | 48-bit, size | `154B` | `154B` | `154A` | `AA0` | `54A` | `AA0` | `AA0` | `AA0` | `AA0` |
| `0x9862A` | Data 2, start | `C0000` | `C1000` | `C2000` | `C3000` | `C3000` | `C4000` | `C5000` | `C6000` | `C7000` |
| `0x98634` | Data 2, size | `1000` | `1000` | `1000` | `1000` | `1000` | `1000` | `1000` | `1000` | `1000` |
| `0x9863E` | SDRAM, start | `840000` | `860000` | `880000` | `883000` | `884000` | `885000` | `886000` | `8C0000` | `940000` |
| `0x98648` | SDRAM, size | `20000` | `20000` | `3000` | `1000` | `1000` | `1000` | `3A000` | `80000` | `C0000` |

A custom effect for FX1 has to fit in those areas: ~5400 48-bit
instructions, ~16,000 VISA units, `0x1000` words at `0xC0000` and `0x20000`
words of SDRAM.

### Module contract (Smart Gate, NR 0)

The first two words of the module's internal data area (`0xB8000` for NR,
`0xB2000` for FX1, …) are **pointers to two functions** in VISA code. This
holds for every module examined. SHARC C calling convention (arguments in
`R4`, `R8`, `R12` and then on the stack; return with `JUMP (M14,I12)` +
`RFRAME`).

- **`[0]` `init(params)`** (Smart Gate: `0x1700CA`). Reads `params[0]` as an
  unsigned integer, converts it to float and multiplies it by `1/255`
  (constant at `0xC3152`). Zeroes the state and computes constants
  (attack/release, for example `0x3B449BA6` ≈ 0.003 and `0x3F7FDF3B` ≈
  0.9995).
- **`[1]` `process(buffer, n, params, …)`** (Smart Gate: `0x17010C`). Reads
  the parameter again and recomputes if it changed. Walks `buffer` 2
  samples at a time (`MODIFY(I5,2)`): detects the level with `ABS`, compares
  it with the threshold, smooths the gain and writes the processed sample to
  both positions. No return value.

The base program calls `process` at `0x1246EC` (and in copies at
`0x12478C`, `0x1247DB`, …): it takes the pointer from a per-slot structure,
passes `R4` = buffer, `R8` = count, `R12` = parameters and 4 more pointers
on the stack that the Smart Gate does not use.

Smart Gate data: a `2^(−k/16)` table at `0xC3128` (dB to gain conversion)
and state variables at `0xC3154`–`0xC3160`.

#### Confirmed with the Custom Gate (FX1 11: Threshold, Attack, Release)

- `params` is an array of integers, **one per parameter, in ARM order**. All
  three are converted to float and scaled by `1/255` (constant at
  `0xC0171`): the SHARC receives values from 0 to 255 even though the ARM
  declares maxima of 100 (the ARM converts them when sending; confirmed
  later). Another module (alg. 33) uses `params[0]` as the index into a
  256-entry table (`(p/255)^2.5`), which confirms the 0–255 range.
- Each parameter has its own recompute function (`0x164041`, `0x164076`,
  `0x1640A1`), which `process` only calls if the value changed since the
  previous call.
- **Buffer in `(x0, x1)` pairs:** the detector uses `|x1|` (gate open if
  `|x1| ≥ threshold`), the gain is smoothed with attack/release
  (`g = g·a + target·(1−a)`) and the output `g·x0` is written **to both
  positions of the pair**. Hypothesis: the pair is the chain signal plus a
  detection signal (or stereo); resolved later by the pair probe.
- **Enable flag:** the first stack argument (`DM(2,I6)`) points to an
  integer; if it is 0, `process` does not touch the buffer.

### The "empty slots" are the Sound Clone engine

Slots FX1/FX2 86–90 and AMP 79–83 (a `0x6B50`-byte module, identical in the
5 slots of each block) **are not empty templates**: they are the **Sound
Clone** engine, added in V3.1 (release notes: *"Added Sound Clone feature,
allowing you to import up to 10 clone files into the FX 1/FX 2/AMP modules.
(Note: A maximum of one clone file can be used)"*; Ampero Editor 1.6.0 adds
*"support for NAM A2 files"*).

- **`init(params, ctx)`** receives a second argument. The base program
  (`0x124F72`–`0x124FCD`, `R13` = slot) passes `ctx = 0x200400` when the FX1
  (`DM(0x990A5)`) or FX2 (`DM(0x990E2)`) algorithm is ≥ 86, or the AMP one
  (`DM(0x9911F)`) is ≥ 79; `DM(0x9904D)` for CAB (IR?); and `0x200000`
  otherwise. `0x200400` would be the loaded clone file.
- `init` stores at `0xC08EE` whether `ctx[25]` and `ctx[27]` are non-zero
  and, in that case, prepares the state in SDRAM (`0x840000`, ~11,000
  words).
- **Parameters** (Gain, VOL, Bass, Middle, Treble): `params[0..1]` are
  brought to 0–100 and used as an index into a 101-entry table (`0xC08F0`);
  `params[2..4]` are converted to ±6 dB (`p·12/255 − 6`) for three filters.
- **`process`**: if `0xC08EE` is 0 (no clone loaded), it **writes silence**.
  Otherwise: it takes `x0` from each pair, applies the input gain, calls the
  main processing `0x16457C(state = 0x840000, buffer, …, 44100)`, applies
  the three filters (`0x164D64`) and the volume, and writes the result to
  both positions of the pair.
- The constant `0xAC44` = **44100** confirms the sample rate.
- There are coefficients of polyphase half-band all-pass filters
  (`0xC0540`…), typical of oversampling.

Consequence: using one of these slots for a custom effect would take away a
Sound Clone slot. The other options are replacing an existing effect or,
without touching the firmware, approximating the effect with a clone file
(NAM). (The current firmware takes a third route: it makes Sound Clone 2-5
share Sound Clone 1's identical bytes and uses the freed space for the
custom modules; see `slots.md`.)

## Effect chosen to replace first: Screamood (FX1 33)

Controls: Gain, Tone, Volume (knobs) and Fat, Air (switches). It matches the
asymmetric gate: 3 knobs and 2 switches.

| Screamood | Index | Asymmetric gate | How the current module reads it |
|---|---|---|---|
| Gain | 0 | Upper threshold | Index into a 256-entry table (0–255) |
| Tone | 1 | Lower threshold | `p/255` |
| Volume | 2 | Pre-Lowpass | `p/255` |
| Fat | 3 | Mode (Gate / Octave Up) | `float(p)`, **unscaled** (0 or 1) |
| Air | 4 | Aggressive (On / Off) | `float(p)`, **unscaled** (0 or 1) |

The switches arrive as 0/1 and the knobs as 0–255 (see `init` at
`0x16438A`–`0x1643C1`).

Resources it uses (all within the FX1 limits):

| Resource | Screamood | FX1 limit |
|---|---|---|
| 48-bit code | `0xAC00B`–`0xAC413` (~1,000 words) | `0x154B` words |
| VISA code | 1,775 parcels | `0x3FE0` |
| Data | `0xC0000`–`0xC031A` | `0x1000` |
| SDRAM | not used | `0x20000` |

The gate (one biquad, comparisons and a DC high-pass) fits easily. To show
the new names, the ARM's 5 entries for alg. 33 in the parameter name table
(`0x80365C6C`) and the effect name in the display list have to be changed.

## Phase 3: disassembler (`tools/sharc_disasm.py`)

Written from the *SHARC Processor Programming Reference* (rev. 2.4,
chapters 10 and 12). It decodes the 48-bit ISA: types 1–22 and 25, the
compute field (fixed and floating-point ALU, multiplier, shifter,
multifunction and MR moves) and the universal registers. It also decodes
VISA (16-, 32- and 48-bit instructions in the `INIT_L16` blocks), where most
of the C-compiled code lives.

```bash
# Complete module (kernel + blocks), by type and number:
python3 tools/sharc_disasm.py firmware.bin --module NR 0
# Base program (block 1):
python3 tools/sharc_disasm.py firmware.bin --core --no-kernel
# Only the code of the blocks:
python3 tools/sharc_disasm.py firmware.bin --module FX1 33 --no-kernel
# Individual words from an offset:
python3 tools/sharc_disasm.py file.bin --offset 0x1E --count 50 --base 0x8C000
```

Result on the 346 modules: 258,460 instructions, 692 undecoded (2 per
module, all in the `"eh_ges"` header, which is data).

## ARM effect table

Table base at `0x803657D8` (ARM section, block 2):

| Offset | Contents |
|---|---|
| `+0x00` | `algorithmParaAlgorCun[12]` (u16): effects per type |
| `+0x3C` | 9 `GetPareNum` pointers per type |
| `+0xA8` | 9 `GetParaMaxVal` pointers per type |

- `GetPareNum` (FX1: `0x18A4C`) reads one byte per effect from the table at
  `0x80366374` (FX1). NR: `0x8036647E`.
- `GetParaMaxVal` is a `switch` on `(effect << 8) | parameter` with a
  default maximum of 100. To change a range, that `switch` (or the
  corresponding case) has to be patched, not a table.
- FX1/FX2 effect names at `0x20006AF0` (DTCM, decompressed), in display
  order (see the correction below).

### Algorithm order (correction)

The name list at `0x20006AF0` is in **display order**, not internal order.
The internal order (the algorithm number used by `GetPareNum`,
`GetParaMaxVal` and the SHARC module index) is that of the **flat parameter
name table at `0x80365C6C`**: 359 entries, equal to the sum of FX1
parameters, grouped by algorithm according to `0x80366374`.

Verified: module FX1 9 is structurally identical to NR's Smart Gate (NR 0)
and FX1 11 to NR's Custom Gate (NR 2).

| Alg. | Parameters | Effect (by parameters) |
|---|---|---|
| 9 | Threshold | Smart Gate |
| 10 | Threshold, Mode | Fast Gate |
| 11 | Threshold, Attack, Release | Custom Gate |
| 27 | Mix, Krush, Bit, Hi Cut, Lo Cut | Bit Krusher (probable) |
| 85 | Range, Position, Mix, Level | Classic PS |
| 86–90 | Gain, VOL, Bass, Middle, Treble | Sound Clone (5 copies) |

### Candidates (FX1, 5 parameters)

| Alg. | Parameters |
|---|---|
| 14 | Sens, Range, Q, Mix, Mode |
| 23 | Hi Pitch, Low Pitch, Dry, Hi Volume, Low Volume |
| 27 | Mix, Krush, Bit, Hi Cut, Lo Cut |
| 33 | Gain, Tone, Volume, Fat, Air |
| 45 | Gain, Volume, Bass, Middle, Treble |
| 49 | Gain, Blend, Volume, Bass, Treble |
| 50 | Gain, Tone, Volume, Mode, Blend |
| 57–59 | Depth, Rate, Pre Delay, Feedback, Sync |
| 70 | Depth, Rate, Volume, Mode, Sync |
| 73 | Gain, Tone, Volume, Attack, Gate |
| 80 | Gain, Volume, Bass, Treble, Mode |
| 81 | Gain, Tone, Volume, Mode, HF Trim |
| 86–90 | Gain, VOL, Bass, Middle, Treble (Sound Clone) |

The asymmetric gate needs 5 (Mode, Aggressive, Upper, Lower, Pre-Lowpass).
Slots 86–90 are Sound Clone (see above), so they are not free. The table
that maps display order to algorithm number is still missing.

## Phase 4: assembler (`tools/sharc_encode.py`, `tools/sharc_asm.py`)

Layers: (1) instruction encoder, (2) assembler with labels and directives,
(3) `.ldr` image builder, (4) firmware patcher.

### Layer 1: encoder (`sharc_encode.py`)

`encode(text, pc)` returns the 48-bit word (ISA, not VISA) of an
instruction written in the disassembler's syntax. The mnemonic tables are
taken from `sharc_disasm.py` (a single source). It accepts upper or lower
case, free spacing and `F` as an alias of `R` in moves.

When a text admits several encodings:

- `JUMP/CALL 0xADDR` without compute uses the 24-bit absolute form; with
  compute, the 6-bit relative one (error if the target is too far).
- `DM(n,Ii)` with a decimal `n` uses the 6-bit immediate modifier; with a
  hexadecimal or out-of-range `n`, the 32-bit offset.

Round-trip test with all the ISA code in the firmware (base program and the
9 module blocks):

```
python3 -B tools/sharc_asm.py --roundtrip firmware.bin   # layer 1
python3 -B -m unittest discover -s tools/tests -v
```

Result: 134,259 words, 31 undecoded, 125,827 bit-identical and 8,401
equivalent, 0 failures. The equivalent ones are relative jumps that the
encoder writes as absolute (same target) and 10 words with bit 30 of type 5
set, which are actually the `eh_ges` header (ASCII text, not code) at the
start of each code window.

Disassembler fixes that came out of this test:

- In `BIT SET/CLR/TGL/TST/XOR` the system register takes 5 bits (36–32),
  not 4. Example: `BIT TST STKYX 0x4000000` (it used to show `MODE2`); bit
  26 of STKYX is LSEM (loop stack empty), and a `POP LOOP` follows.
- Shifts with a negative immediate carry the sign extension in DATAEX.
- `Id = MODIFY(Is, …)` (214xx only) has a destination field that is not
  clear in the manual; those (few) words are shown as unknown and the
  encoder does not generate them.

### Layer 2: source files (`sharc_asm.py`)

```
; comment   // comment
        .equ N_PARAMS, 5
        .code 0xAC100          ; 48-bit instructions
init:   RTS (DB)
        NOP
        NOP
process:
        R1 = 0.5               ; becomes 0x3F000000
        LCNTR = R8, DO end UNTIL LCE
        F2 = F2 * F1
end:    NOP
        .data 0xB2000          ; 32-bit data
        .word init, process    ; module entry pointers
        .data 0xC0000
gain:   .float 1.0
state:  .zero N_PARAMS         ; zeroed variables
```

- Two passes: the first assigns addresses and symbols; the second encodes
  each instruction with its own address (relative jumps and `DO`s are
  computed automatically).
- Operands with symbols, additions and subtractions (`DM(-OFF-1,I6)`,
  `DM(BASE+2)`) and numbers with a decimal point or exponent (`R1 = 0.5`,
  `1e-3`) converted to float.
- Symbols are case-insensitive and cannot clash with reserved words
  (registers, mnemonics, conditions: for example `LOOP` or `LCE`).
- `.include "file"` assembles another file at that point (path relative to
  the including file; it shares symbols and section; errors name the
  included file; circular includes are an error). Used for the gate's
  coefficient table.
- Output: `code`, `data` and `zero` blocks (the latter become `ZERO_LDATA`
  in layer 3). Error if two blocks in the same space overlap. `--list` shows
  each word with its disassembly.
- Integration test: Screamood's 48-bit code (FX1 33), disassembled as
  source, reassembles to an equivalent result.

### Layer 3: `.ldr` image (`sharc_ldr.py`)

```
python3 -B tools/sharc_ldr.py firmware.bin FX1 33 source.asm -o module.ldr
```

- From the module being replaced it takes the boot kernel (identical in all
  346 modules), the 7-word `eh_ges` header at the start of the code window
  (`"eh_ges" 0xFFFFFFFF "pa"`, the same in almost all of them) and the
  `FINAL_INIT` (different in each module, but the base program's loader does
  not use it).
- Blocks: code → `INIT_L48` (padded to an even count), `.word`/`.float` →
  `INIT_L32`, `.zero` → `ZERO_LDATA`.
- The areas are read from the base program's table (`0x985F8`), not written
  by hand.

**How the loader validates** (`0x125050`–`0x125120`): it only looks at the
**start** address of each block; if it does not fall in any area of the
slot, it **discards it silently**. The internal data area is 16 words
(constant `0x10` in the code, not in the table): FX1 has
`0xB2000`–`0xB200F`, exactly the 2 pointers and 14 zero words of every
module.

That is why `sharc_ldr.py` is stricter and fails if:

- any block does not fit **completely** in an area of its slot;
- the code overwrites the header (`0xAC00B`–`0xAC011` in FX1);
- the pointers at `0xB2000`/`0xB2001` are missing or do not point to the
  code.

Tests: all 346 firmware modules are rebuilt byte for byte from their
blocks; FX1 areas read from the firmware; image of a minimal module
(structure, header, padding) and 7 rejected cases.

### Layer 4: firmware patch (`sharc_patch.py`)

```
python3 -B tools/sharc_patch.py firmware.bin FX1 33 source.asm -o output.bin
python3 -B tools/sharc_patch.py --check output.bin
```

It does layers 2 to 4 in one go. The library's 346 modules are contiguous
(no gaps, 4-byte aligned) and the library ends exactly at the last one, so
the replacement is **in place**, without moving anything:

- the new image is written in the original module's space (error if it does
  not fit; Screamood takes 10,604 bytes);
- the size in its module table entry is updated (as in every module, it ends
  exactly at the end of the `FINAL_INIT`);
- the remainder is zero-filled;
- the library sum (its first word) is recomputed;
- the file checksum (byte `0x0E`) is recomputed, in that order.

`--check` verifies both sums.

Before patching, it checks the header of the input firmware (magic, model,
size and both sums). Tests: replacing Screamood with itself gives the
identical firmware; with another program only the module's bytes, its table
entry, the library sum and the checksum change, and the other 345 modules
stay the same.

(Later, `sharc_patch.share_clones` and `sharc_patch.relocate` added the
ability to place larger modules in the space freed by the Sound Clones; see
`slots.md`.)

**Calling convention** (important for the first real module): the base
program does not call with `CALL`, but by saving the frame and the return
address on the data stack (`R2 = I6; I6 = I7; JUMP (M13,I12) (DB);
DM(I7,M7) = R2; DM(I7,M7) = PC`). That is why a module returns like the
originals:

```
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        RFRAME
        NOP
```

Open risk at the time: it was not known how the ARM reads the library to
send a module to the DSP. If it used the next module's offset instead of the
table size, the zero remainder would travel after the `FINAL_INIT`.

### Mini simulator (`sharc_sim.py`)

Runs the 48-bit code of an assembled program to test a module before
flashing it. It interprets the text produced by `sharc_disasm.decode`, so it
simulates the actual bits that go into the firmware. It only covers the
subset our modules use (loads and stores with every addressing mode, float
and integer arithmetic, `COMP`, conditions, jumps with `(DB)`, `DO` loops,
`RFRAME`); any other instruction is an error.

- An instruction with several parts reads everything before writing; two
  writes to the same register in one instruction are an error.
- float32 with round-to-nearest and subnormals flushed to zero. The gate
  model (`gate_model.py`) uses the same function (`sharc_float`).
- Only the fixed-point ALU sets `AZ`/`AN`; the multiplier does not; the
  shifter sets `SZ`.
- `Machine.call()` reproduces the base program's call (arguments in `R4`,
  `R8`, `R12` and on the stack, frame and return) and on return checks the
  ABI: `I6`/`I7` restored, non-scratch registers intact and loop stack
  empty.

Cross-validation: `gain.asm` and `pair_probe.asm` give in the simulator the
same results observed on the pedal. Tests in `tools/tests/test_sharc_sim.py`.

## Parameter names in the ARM (`arm_names.py`)

`GetParaName(type, algorithm, parameter)` (`FUN_0001758c`) jumps to a case
per block type, and each case uses its own table of string pointers:

| Type | Index per algorithm | Table | In the file |
|---|---|---|---|
| 0, FX1 | `0x80366208` | `0x80365C6C`, FX1 order | uncompressed |
| 1, FX2 | `0x20006984` | `0x200063E8` (DTCM), **different order** | compressed (armlink LZ) |

- The strings are shared between effects ("Gain" is used by 36
  parameters): the pointers are changed, not the text.
- **FX2 numbers differently:** Screamood is algorithm **4** of FX2 (in FX1
  it is 33). The SHARC module FX2 4 is Screamood (same size, 10,604 bytes,
  and the same structure as FX1 33, shifted to the FX2 window).
- Space for new strings: the assertion messages of `GetParaName`
  (`0x1763C`–`0x1768F`, 84 bytes in the ITCM). The assertion handler
  (`FUN_00042884`) only shows them on a fatal error screen and hangs. The
  run of zeros at the end of the uncompressed area
  (`0x80499589`–`0x8049A210`) is **not** free: those are variables written
  by `FUN_0000304c`.
- In FX2 the pointers are in the compressed DTCM, almost all of them as LZ
  back-references, and the stream has 1 byte of slack: they cannot be
  changed in place. The code is diverted instead (see below).
- **Effect name:** there are two effect name tables in the DTCM
  (`0x20006300` and `0x20006B00`, one per slot) and both point to the same
  "Screamood" string (`0x8049876C`, uncompressed; no other references). The
  text is edited in place: 11 characters fit.

`arm_names.py` (it first checks that every byte to be changed is the V3.1
one):

| Address | Change |
|---|---|
| `0x1763C`, 44 bytes | The 5 new strings |
| `0x80365E44`, 5 pointers | FX1 33 entries → new strings |
| `0x17668`, 32 bytes | FX2 case routine and its array of 5 pointers |
| `0x176FA`, 2 bytes | `beq 0x17700` → `beq 0x17668` |
| `0x8049876C` | "Screamood" → "Asym Gate" (with `--effect`) |

The FX2 case of `GetParaName` was `cmp r0,#1; beq 0x17700; movs r0,#0;
bx lr`, and at `0x17700` it reads the DTCM table. The new routine:

```
0x17668  cmp   r1, #4                  ; FX2 Screamood?
0x1766A  bne   0x17700                 ; no: original path
0x1766C  adr   r0, 0x17674             ; yes: own array
0x1766E  ldr.w r0, [r0, r2, lsl #2]    ; r2 = parameter (already validated)
0x17672  bx    lr
0x17674  .word new strings (5)
```

**Verification:** `tools/ghidra/EmuNames.java` applies the patch in memory
and emulates `GetParaName` for every type (0–8), algorithm and parameter: of
the 2202 names only the 5 of FX1 33 and the 5 of FX2 4 change. (Ghidra's
emulator fails on `bx`/`bl` when switching modes; the script executes them
by hand, since everything is Thumb.) `test_arm_names.py` checks, by
decompressing the DTCM, that entry 4 of the FX2 index holds Screamood's
parameters.

## Risks when testing a custom module

The recovery path is confirmed and tested (see `docs/recovery.md`): hold
footswitch **2** + **CTRL** + the **MENU/VALUE** knob, connect power and
then USB, and reflash the official firmware with the editor from a **real
Windows PC** (Wine and VMs fail). The mode is decided at power-up, in the
bootloader, which is not part of the `.bin`.

A custom module only changes the SHARC section (neither the ARM nor the
bootloader), so that path remains available. In addition, the module only
runs when the effect is in the chain:

1. Before flashing, leave a preset **without** the replaced effect selected
   (in case the pedal boots into the last preset used; unconfirmed).
2. First test the **passthrough** module (it must sound the same as with the
   effect off) and only then the real effect.
3. Add the effect to an empty preset. If the DSP hangs (silence, noise or a
   frozen display): change preset or power off and on; if that is not
   enough, update mode and the official firmware.
4. Back up the user presets: updating erases them.

## First test: passthrough module

`effects/passthrough/passthrough.asm` replaces Screamood (FX1 33) with a
module whose `init` and `process` return without touching anything (8
instructions). Its output is bit-identical to that of the base program's
48-bit functions (`0x8E454`). Firmware: `work/patched/passthrough.bin` (not
versioned).

```
python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
    effects/passthrough/passthrough.asm -o work/patched/passthrough.bin
```

Procedure (see "Risks when testing a custom module"):

1. Back up the presets and leave one without Screamood selected.
2. Flash from a real Windows PC.
3. In an empty preset, put Screamood in FX1 and play with the effect off and
   on.

| Result | Interpretation |
|---|---|
| Sounds the same on and off | The whole chain works: ready for the gate |
| Silence or noise with the effect on | The module loads but the buffer is not what we think |
| Hangs when selecting the effect | Loading or the call fails (change preset / recover) |
| Sounds like the original Screamood | The ARM does not use the patched library (or there is another copy) |
| The firmware does not load | The pedal checks something beyond the checksum |

### Attempt 1 (2026-12-05): the DSP did not boot

The first `passthrough.bin` (checksum `0x61`) loaded, but the boot screen
took ~1 minute, each preset change ~2 s, no preset made any sound and the
input meter stayed at the minimum, even though the boot preset had no
Screamood. Cause: the patcher did not recompute the library sum (expected
`0x0E5DEAD7`, actual `0x0E567F55`), so the base program retried loading
forever and the ARM waited for DSP responses that never came. The module
never ran: the passthrough was still untested. Fixed in `sharc_patch.py`;
the new firmware has checksum `0x6D` and sum `0x0E567F55`.

### Attempt 2 (2026-12-05): it boots and makes sound

With the fixed `passthrough.bin` the pedal boots normally. Screamood on
sounds the same as off and its controls do nothing: the original module no
longer runs. It remained to tell whether ours runs or the loader discarded
it (both sound clean): hence the gain module.

## Second test: gain module

`effects/gain/gain.asm` (30 instructions): with the effect on, `process`
writes `g·x0` to both positions of each pair, with `g = Gain/255`
(`params[0]`). It copies the Custom Gate's contract (`0x164121`): `R4` =
float buffer, `R8` = `n` samples (`ceil(n/2)` pairs), `R12` = parameters,
`DM(2,I6)` = pointer to the enable flag (if 0, the buffer is not touched).
It only uses ABI scratch registers, so it saves nothing; the tests verify
it. Firmware: `work/patched/gain.bin` (checksum `0x3B`).

```
python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
    effects/gain/gain.asm -o work/patched/gain.bin
```

| Result | Interpretation |
|---|---|
| Gain at minimum = silence, at maximum = same as off, smooth in between | Our code runs; parameters 0 to 255; buffer as we think |
| At maximum it sounds quieter than off (~−8 dB) | The parameter arrives as 0 to 100, not 0 to 255 |
| Turning it on changes nothing | The loader discards the module (or the flag is not what we think) |
| Silence, noise or a hang | The `process` contract is not what we think |
| The stereo image changes | `x1` is not a copy of `x0`: a clue about the pair |

**Result (2026-12-05):** Gain changes only the volume. **Our code runs**:
the loader accepts the module, `process` receives the buffer and the
parameters, and the enable flag works. Gain at 0 gives silence and at 100
sounds the same as off: the ARM converts 0–100 to 0–255 before sending it,
so `params[0]/255` reaches 1.

## Third test: `(x0, x1)` pair probe

`effects/pair-probe/pair_probe.asm`: a single firmware with 4 variants
chosen live with Screamood's switches (any non-zero value counts as on).
Gain is `g`. Firmware: `work/patched/pair_probe.bin` (checksum `0xC0`).

| Fat | Air | Position 0 | Position 1 | Question |
|---|---|---|---|---|
| off | off | `g·x0` | `g·x0` | Reference (same as `gain.asm`) |
| on | off | `g·x1` | `g·x1` | What signal is `x1`? |
| off | on | `g·x0` | `x1` untouched | Does the output come from position 0? |
| on | on | `x0` untouched | `g·x1` | Does the output come from position 1? |

Listen in stereo (headphones), move Gain in each variant and note whether
the volume changes, on which side and whether the sound changes character.
For `x1` to be distinguishable from `x0`, it helps to have something audible
before FX1 (for example a delay or a distortion) if the chain allows it.

| Observation | Interpretation |
|---|---|
| Fat on/Air off sounds the same as the reference | `x1` is the same signal as `x0` (or a copy) |
| Fat on/Air off sounds different (dry, other level, other effect) | `x1` is another signal: possibly the dry input or the detection input |
| Fat on/Air off gives silence | `x1` carries no audio (padding or an unused channel?) |
| Gain only acts with Air on (Fat off) | The output comes from position 0 |
| Gain only acts with Fat on and Air on | The output comes from position 1 |
| In those two variants Gain acts on one side only | The pair is stereo: `x0` = one channel, `x1` = the other |
| Gain acts in both variants, on both sides | The output mixes both positions |

**Result (2026-12-05):** variants 1 and 2 sound the same; 3 sounds the same
as 1 (Gain works); in 4 Gain does nothing (it sounds like Gain at maximum).
Always the same in both ears. Conclusions:

- **The output comes from position 0** (`x0`); what is written to position
  1 is not heard, at least without other blocks after FX1.
- **`x1` carries the same signal as `x0`** (tested without an audible effect
  before FX1). This matches the original gates, which detect on `x1`.
- The output is mono (or the same channel duplicated).
- Rule for custom modules: write the result to **both** positions, like the
  originals, in case a later block reads `x1`.

## Tools

- There is no known SHARC module for Ghidra; hence the custom Python
  disassembler. A SLEIGH module remains an option if cross-reference
  navigation or decompilation is ever needed.
- Analog Devices states that no symbol information can be recovered from an
  `.ldr` file: all the analysis is done without names.

## Open questions

1. Confirm the exact SHARC model (without opening the pedal: from the memory
   map used by the modules and block 1).
2. ~~What each half of the buffer's `(x0, x1)` pair is~~ (answered by the
   pair probe); what the extra `process` pointers are.
3. ~~How the ARM converts parameters from 0–100 to 0–255 when sending them~~
   (confirmed by the gain test: `v·255/100`, truncated).
3b. The table that maps display order to algorithm number.
4. ~~What the empty module does~~: it is Sound Clone. The format of `ctx`
   (`0x200400`) and of the clone file are still unknown.
5. The 13-entry table at `sec2+0x3FA898`.
5b. Whether the ARM detects a hung DSP (watchdog?) and which preset it
   boots into.
6. Compare with V2.1 (the SHARC section was much larger).
7. Parameter names per effect (flat table at `sec1+0x3B0F00`).
