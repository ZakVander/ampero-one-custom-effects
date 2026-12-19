# Pending work

What is left to do before recommending the scene mode (`docs/scenes.md`,
`build_firmware.py --scenes`) to other people. Last review: 2026-12-18,
firmware version 22.

## 1. The hang, cause not known

Seen once with version 20 (and, with other symptoms, in versions up to 16):
right after the editor put another effect in FX3, the screen stayed normal
and the guitar sounded, but the buttons and the USB were dead. It needed a
power cycle; nothing stored was lost.

- Not seen with versions 21 and 22. This does not mean that it is solved:
  version 21 only adds a notice, and nothing in it should have fixed it.
- The same steps, repeated with version 21, did not cause it. The effect
  changes do not fail in the emulator, which has neither the DSP nor the real
  flash.
- It is not known whether the scene mode causes it: it has not been compared
  with the official firmware, nor with the other modifications alone.

If it happens: leave the pedal on, connect it over USB and listen for the
notices of ops 12 and 13 ("Version 17" and "Version 21" in `docs/scenes.md`).
No notice at all is also a clue: it would not be a processor fault.

To do: more hours of normal use on several days, also without a computer.

## 2. Save and restore the scenes in a file

A `.prst` file has no scenes, so importing a backup of the patches removes
them. `scenes.py backup` copies the data to the PC, but nothing puts it back.
The page needs buttons to save the scenes, and their audio files, and to
restore them.

## 3. Import all the patches on the pedal

That an import drops the scenes of the patches it replaces (version 19) is
tested in the emulator only, with 99 patches in a row. To be tried on the
pedal, after saving a copy of its scenes.

## 4. Explain the scenes in the README

How to build and install the firmware with scenes, use the page, choose the
audio files, and what an import or a SAVE over another patch removes.

## Smaller things

- Saving from Ampero Editor over a patch with scenes does not ask first; the
  SAVE screen of the pedal does.
- `scenes.py` and `flash.py` are for Linux only.
