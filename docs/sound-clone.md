# Study: a custom effect in a Sound Clone slot

Goal: add an effect without removing any of the stock effects, by using one
of the Sound Clone slots (FX1/FX2 86–90, AMP 79–83). Static analysis of
firmware V3.1 and Ampero Editor V1.6.0 (2026-12-05); nothing tested on the
device at the time of the analysis.

> The current firmware no longer uses Sound Clone slots for effects (see
> `slots.md`), but it still relies on the Sound Clone modules being
> identical to free space for the custom DSP modules.

## Conclusion

**It is feasible and the risk is moderate.** For the firmware, a Sound
Clone slot is almost a normal effect: it has 5 parameters in the usual
tables and its own module on the SHARC. What is special comes down to three
things:

1. the **name** comes from the clone file stored in flash;
2. when it is selected, the ARM **sends the clone data to the DSP** (8 KB);
3. the **editor** has its own screen to import clones.

None of the three prevents putting another module there. Using **Sound
Clone 5** of FX (FX1 90 and FX2 90) costs **one of the 5 FX clone
positions**. The 5 AMP positions (6–10) are not touched.

## The 10 clone positions

- In flash, at `0x660000 + n · 0x2020` (`n` = 0–9): 32 bytes of name and
  8 KB of data (`FUN_000254e0` reads the name; `FlashDataProcess.c`).
- **FX1 and FX2 share positions 1–5:** slot `86 + k` of either block uses
  position `k`. **AMP uses 6–10:** slot `79 + k` uses position `5 + k` (the
  code subtracts `0x4A`).
- The editor erases a position over SysEx (`FUN_0000b314`, called from the
  dispatcher `FUN_0002c18c`).

## ARM

### Effect name (`FUN_00015a68`)

It dispatches by block type (table at `0x803657D8 + 0xCC`). Cases: FX1
`0x15C28`, FX2 `0x15CE8`, AMP `0x15B24`.

```
if algorithm < 86 (AMP: < 79):  name = name table [algorithm]
else:
    read the 32 name bytes of the clone position
    if the first byte is 0xFF (empty position):
        name = "Sound Clone k"         (strings in the ITCM, next to the code)
    else:
        name = the one from the clone file  (bytes 0xFF → 0)
```

"Sound Clone 1…5" strings (16 bytes each): FX1 at `0x15C98`, FX2 at
`0x15D5C`; AMP ("Sound Clone 6…10") at `0x15B98`.

### Selecting the effect or loading a preset

`FUN_00004b54` (select algorithm), `FUN_00029234` (also called by the SysEx
dispatcher) and `FUN_00023fb4` (load preset) do the usual work: store the
algorithm, prepare the parameters and send them to the DSP. In addition, if
the algorithm is ≥ 86 (FX) or ≥ 79 (AMP), they call `FUN_00029cf4`:

- it copies the 8 KB of data of the clone position to a buffer, or zeros if
  the position is empty;
- if the effect is on, it sends them to the DSP (`FUN_0000304c`, with
  retries).

`FUN_00029234` repeats the transmission even if the algorithm did not
change.

### Parameters

No special cases: 5 parameters (Gain, VOL, Bass, Middle, Treble) in the
flat name table, count at `0x80366374` and default maximum (100). The names
are changed the same way as Screamood's (`arm_names.py`: FX1 pointers and
the FX2 case routine, which would have to be extended to another
algorithm).

## DSP (SHARC)

- Each slot has its own module (`0x6B50` bytes, identical in the 5 slots of
  each block), with the same memory areas as the rest of its block. The gate
  takes 9172 bytes: it fits easily.
- The base program passes `init` a second argument `ctx = 0x200400` (the
  clone data) instead of `0x200000`. A custom module can ignore it.
- The 8 KB sent by the ARM do not go to the module area.

## Ampero Editor

- `algorithm.xml`: "Sound Clone 1…5" are FX1/FX2 `Index` 86–90 with the 5
  knobs. They can be renamed as was done with Screamood.
- The executable has **its own logic** for clones, which does not come from
  the XML: the "Import Sound Clone File" button (`.clo`, `.nam`, `.tone`),
  the "Select a position to import your sound clone file" dialog, which
  builds the list of positions per block (FX1, FX2, AMP) with the prefix
  `"Sound Clone "`, and the fixed image `/Sound Clone.png`.
- Untested at the time: whether, after renaming entry 90, the editor still
  treats it as a clone (image, import button), and whether the import
  dialog still offers position 5.

## Test variant: copy of the gate in Sound Clone 5

Implemented to validate the slot with a module that already worked. It is
no longer in the tools: the slot was later taken by the Wave Shaper (see
`effects/wave-shaper/description.md`), and today no effect uses Sound Clone
slots.

- **DSP:** the same `gate_fx1.asm`/`gate_fx2.asm` in FX1 90 and FX2 90 (the
  memory areas belong to the block, not to the algorithm). The image keeps
  the Sound Clone `eh_ges` header and `FINAL_INIT`: the header differs from
  Screamood's in one word (`0x10` instead of `0x20`), of unknown meaning.
- **ARM:**
  - name "Asym Gate 2" in the "Sound Clone 5" strings of FX1 and FX2;
  - FX1 90 entries → the same strings as FX1 33;
  - the FX2 routine accepts algorithms 4 and 90 (36 of the 40 free bytes):

    ```
    cmp r1,#4 ; beq table ; cmp r1,#90 ; bne 0x17700 ; table: adr ; ldr.w ; bx lr
    ```

  Verified in the Ghidra emulator (`EmuNames.java`, which now also executes
  `pop {…, pc}` by hand): out of 2202 names only those of FX1 33 and 90 and
  FX2 4 and 90 change.
- **Parameter range** (emulating `GetParaMaxVal`): in Sound Clone 5 all 5
  go from 0 to 100. In Screamood, Fat and Air have a maximum of 1
  (switches). That is why Octave up and Aggressive showed up as **knobs** in
  slot 90: the module treats them as off at 0 and on at any other value.
- **Editor:** "Asym Gate 2" with 5 knobs, its own help text and image.

### What to test

1. Normal boot; Asym Gate (Screamood) still works in FX1 and FX2.
2. In the FX1 and FX2 lists, "Sound Clone 5" is called "Asym Gate 2" (with
   clone position 5 empty) and its parameters have the new names.
3. Asym Gate 2 sounds the same as Asym Gate; Octave up and Aggressive turn
   on with any value greater than 0.
4. Sound Clone 1–4 still work, and so do the AMP clones.
5. Editor: how Asym Gate 2 looks, whether it keeps the clone image or
   button, and what the import dialog offers for position 5.

### Result (2026-12-05)

`ampero_cfw_clone5.bin` (checksum `0xD8`) on the pedal and
`editor-asym-gate-clone5` in the editor:

1. Normal boot; Asym Gate still works in FX1 and FX2. **OK.**
2. "Asym Gate 2" shows up in FX1 and FX2 with the new names. **OK.**
3. It sounds the same as Asym Gate. **OK.**
4. Sound Clone 1–4 and the AMP clones still work. **OK.**
5. Editor:
   - it shows the image (the copy of Screamood's) and **still shows the
     "Import Sound Clone File" button**: that logic goes by slot number, in
     the executable;
   - the import dialog **still offers position 5**;
   - moving a knob from the editor changes it on the pedal.

Conclusion: **the slot works** for a custom effect. The only open issue is
that the editor allows importing a clone into position 5. If that is done,
the display would show the clone's name (the sound would still be the
custom module's).

## Proposed plan (FX Sound Clone 5)

| Part | What to do | Tool |
|---|---|---|
| DSP | Custom module in FX1 90 and FX2 90 | `sharc_patch.py` (like the gate) |
| ARM: parameters | Names of FX1 90 and FX2 90 | `arm_names.py`, generalized |
| ARM: effect name | Change the "Sound Clone 5" string of FX1 and FX2 (max. 15 characters) | In-place edit |
| Editor | Rename the `Index` 90 entry of FX1 and FX2 | `editor_xml.py`, generalized |

What remained to decide or test:

- **If a clone is imported into position 5**, the display would show its
  name instead of ours, although the sound would still be the custom
  module's. It can be avoided with a code detour (like the FX2 one) that
  ignores the clone in slot 90, or simply by not using that position.
- Presets that contain Sound Clone 5 would start sounding with the new
  effect.
- How the renamed slot looks in the editor and what the import dialog
  offers had to be tested.
