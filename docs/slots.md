# Slots used by the custom effects

The five custom effects replace stock FX1 and FX2 effects. Screamood and the
five Sound Clones are left as shipped (earlier versions put the Asym Gate in
Screamood and the other effects in Sound Clone 2 to 5).

| Effect | build_firmware option | Replaces | FX1 | FX2 | Parameters |
|---|---|---|---|---|---|
| Asym Gate | default (`--no-gate` to omit) | Custom Gate | 11 | 33 | Upper, Lower, Pre-LP, Octave up*, Aggressive* |
| Wave Shaper | default (`--no-wave-shaper` to omit) | Behemoth M | 82 | 82 | Tap −1 … Tap +1, Gain, Pre-LP |
| Bazz Fuss | `--bazz` | Smart Gate | 9 | 31 | Gain, Volume, R1*, Transistor* |
| Fuzz Factory | `--fuzz` | Basshammer 1 | 83 | 83 | Drive, Volume, Gate, Comp, Stab |
| Tone Bender | `--tone-bender` | Basshammer 2 | 84 | 84 | Tone, Volume, Fuzz |

\* Switches: maximum 1 and "Off"/"On" text on the display.

Why these five: of the candidate slots (Smart Gate, Fast Gate, Custom Gate,
Behemoth M, Basshammer 1 and 2), the Fast Gate has a parameter with its own
text ("Mode": I/II) that the ARM resolves per algorithm and parameter; in
the other five, every parameter the effects use is an ordinary knob
(Behemoth M's "Attack" is the 8th and the Wave Shaper uses 7). None of them
has linked parameters (SyncTab).

## SHARC: where the modules go

The custom modules (9-26 KB) do not fit in the space of the original modules
of those slots (7-17 KB), and an in-place replacement cannot grow. The five
Sound Clones of each block are identical, contiguous copies of 27,472 bytes:
`sharc_patch.share_clones` makes Sound Clone 2-5 use the bytes of Sound
Clone 1 (they keep working the same) and frees ~110 KB per block, where
`sharc_patch.relocate` places the custom modules and changes the offset and
size of their table entry. The original modules of the slots stay where they
were, unused. The size of the library does not change (its two checksums are
recomputed).

The base program passes a different context to the Sound Clone slots
(alg ≥ 86), but the effects' `init` routines do not use it: the modules do
not depend on the slot, only on the block (FX1 or FX2).

## ARM (`tools/arm_slots.py`)

- Parameter count, names (FX1: new array through `FX1_INDEX`) and default
  values (new arrays, FX1 and FX2).
- FX2 names: the table lives in the compressed DTCM; the FX2 case of
  GetParaName (`beq` at `0x176FA`) jumps to a routine that, for the FX2
  algorithms of the effects, returns the name of the FX1 algorithm
  (31→9, 33→11, 82-84 unchanged). The `beq` reaches ±256 bytes: the routine
  goes into GetParaName's messages (`0x175E8`-`0x17690`).
- Switches: routines at the entries of GetParaMaxVal (FX1 `0x16DBA`, FX2
  `0x17036`; maximum 1) and of the value text (FX1 `0x17D80`, FX2
  `0x180C8`), which follow the path used by Screamood's Fat and Air (text
  list 0, "Off"/"On"; `FUN_0004a12c`).
- Effect name: the effect name tables (DTCM, `0x2000627C` FX1 and
  `0x20006AF0` FX2) are only read by `FUN_00015a68`, and "Smart Gate" and
  "Custom Gate" are the same strings as those of the NR block, so they are
  not edited: the FX1 (`0x15C38`) and FX2 (`0x15CFA`) cases jump to a
  routine that returns the custom name for the effects' algorithms.
- Space: the assertion messages of the functions in
  algorithmParaNameConstData.c (file path and condition texts, ~1000 bytes
  in chunks of 28 to 84), which are only passed to the assertion handler
  (fatal error screen).

Verification: `tools/ghidra/EmuSlots.java` emulates the ARM with the patch in
memory; across all FX1 and FX2 algorithms (effect name, names, default
values, maxima, texts and links), only the five slots change, with the
expected values.

## Editor

`editor_xml.py` replaces, in `algorithm.xml`, the name and controls of the
same slots (FX1 and FX2), the help text in `description_en.xml` and the
image (thumbnails from `effects/thumbnails/`). The heavy effects (Bazz Fuss,
Fuzz Factory and Tone Bender, ~1800-2000 cycles per sample each) warn in
their help text that, combined with other demanding effects, the pedal may
overload.

## FX3: the Leslie

The Leslie (`--leslie`) replaces Dirty Octa in FX3 (algorithm 28), the
stereo block. FX3 has no Sound Clones: its module goes in the space freed
in FX2's (`sharc_patch.relocate`, `hosts`). On the ARM side,
`arm_slots.install(fw, effects, fx3)` changes its count, names, default
values and effect name; see `effects/leslie/description.md`.

## Only in FX1: Sustain+

Sustain+ (`--sustain-plus`) replaces Fast Gate in FX1 (algorithm 10) and
leaves the one in FX2 (32) as it is: `arm_slots.Effect` with `fx2=None`. Its
second parameter keeps the maximum (1) and the texts (I, II) of Fast Gate's
Mode, which need no routine. Its thumbnail in the editor is, for now, the Wave
Shaper's. See `effects/sustain-plus/description.md`.
