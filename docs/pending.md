# Pending work

What is left to do before recommending the scene mode (`docs/scenes.md`,
`build_firmware.py --scenes`) to other people. Last review: 2026-12-20,
firmware version 29 (on the pedal).

## 1. The hang, not seen since version 25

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

A fault that could have to do with it was found later: the queue of messages
for the USB got damaged when it went round ("Version 23" in
`docs/scenes.md`). It is fixed, but nothing proves that it was the cause.

To do: more hours of normal use on several days, also without a computer.

**Version 25 seems to solve it** ("Version 25" in `docs/scenes.md`): the SAVE
that froze version 24 again and again no longer does. Some days of normal use
are needed before playing live with scenes.

## 2. Left to try on the pedal

Version 23 starts on the pedal, with its scenes, and files are loaded in the
safe gap. The low-pass and the balance of version 24 sound right. "Copiar
desde" works. The order of each scene (version 26) works. The rest, only tested in the emulator, in this order:

1. (Done.) Version 25 starts, and the scenes and files of version 23 are
   still there.
2. One audio file in the place of the sounds of the firmware: it sounds, and
   the pedal starts again after turning it off and on.
3. A file split in pieces, and one in each of the other gaps.
4. (Done 2026-12-20, version 29.) Save a copy, and restore it.
5. Which gaps an update erases, and get the files back from the copy.
6. (Done 2026-12-20.) The filters of version 29.

## 3. Import all the patches on the pedal

That an import drops the scenes of the patches it replaces (version 19) is
tested in the emulator only, with 99 patches in a row. To be tried on the
pedal, after saving a copy of its scenes.

## Asked by the user, not started

**Mono for all the scenes** (2026-12-20): a button on the page, for the whole
patch, that makes the audio mono in every scene, as the filters and the balance
for all. In the chain it goes just before the balance, which is the last step:

    file -> "Mono" of the scene -> HPF and LPF of the scene
         -> HPF and LPF for all -> MONO FOR ALL -> volume and balance -> mix

The volumes and the balance are a single gain per side (`set_gain`), applied in
`scenes_audio` after the filters: the mono goes between both. With it, a
stereo file with the balance to one side loses nothing of the other. It needs a
new firmware; a free bit of `config_t.flags` can store it.

## Smaller things

- Saving from Ampero Editor over a patch with scenes does not ask first; the
  SAVE screen of the pedal does.
- `scenes.py` and `flash.py` are for Linux only, and the page is in Spanish.
- Ampero Editor shows an asterisk on entering a patch with scenes, with
  nothing edited. Known and left as it is: avoiding it could make the editor
  show wrong values ("The asterisk of the editor" in `docs/scenes.md`).
