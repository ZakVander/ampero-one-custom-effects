# Latest firmware version

The binary itself is not versioned: it is almost entirely Hotone code (see
`.gitignore`). What is versioned is how to build it and its fingerprint.
`tools/tests/test_firmware_version.py` builds the firmware and checks this
fingerprint: if a modification changes and this file is not updated, the
tests fail.

## Contents

| Modification | Detail | Documentation |
|---|---|---|
| Pedal (whammy) | Internal expression pedal: threshold from 16 to 4 counts and confirmation counter from 256 to 64 interrupts | `docs/arm-analysis.md`, `docs/pedal-confirm-counter.md` |
| Asym Gate | Asymmetric gate instead of Custom Gate (FX1 11, FX2 33); Octave up and Aggressive as switches (Off/On) | `effects/asym-gate/description.md` |
| Wave Shaper | Degree-4 polynomial distortion (5 taps, Gain and Pre-LP) instead of Behemoth M (FX1 and FX2 82) | `effects/wave-shaper/description.md` |
| Bazz Fuss | Single-transistor fuzz (Gain, Volume, R1 and Transistor switches) instead of Smart Gate (FX1 9, FX2 31) | `effects/bazz-fuss/model.md` |
| Fuzz Factory | 5-knob germanium fuzz instead of Basshammer 1 (FX1 and FX2 83) | `effects/fuzz-factory/description.md` |
| Tone Bender | Tone Bender MK III (4x variant) instead of Basshammer 2 (FX1 and FX2 84) | `effects/tone-bender-4x/model.md` |
| Leslie | Stereo rotary speaker (9 controls) instead of Dirty Octa (FX3 28) | `effects/leslie/description.md` |
| Scene mode | Version 40: up to 16 scenes per patch with audio files, sequences of them and what the external footswitches 4 and 5 do in each, set up on the pedal or from the page (`tools/scenes.py`) | `docs/scenes.md` |

Screamood and the Sound Clones are left as shipped (`docs/slots.md`).

Tested on the pedal: version 39 of the scene mode on 2026-12-24, in a build
that also had Sustain+ (version 40, not yet); version 35 and the Leslie on 2026-12-21. The five effects in FX1 and FX2 were tested on 2026-12-17,
from the pedal and from the editor (Screamood and the Sound Clones as
shipped: a clone imported earlier stays in its position); the pedal change
on 2026-12-05.

## Building it

```bash
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
    -o work/patched/ampero_cfw.bin --bazz --fuzz --tone-bender --leslie --scenes
sha256sum work/patched/ampero_cfw.bin
```

Without `--scenes` (no scene mode) the result is different: its fingerprint
is the last row of the table below.

## Fingerprint

| | Value |
|---|---|
| Base | Official Ampero One V3.1 |
| Base SHA-256 | `75b8d19728dcd89e506bef6080edd6f617028e9d5478ad98099e5c08de26aea3` |
| Firmware SHA-256 | `9dc2d1ce4f13d8c1254d85ef759bca7b6523f485eb73cec5b0c305bc288e6c33` |
| Checksum (byte `0x0E`) | `0x35` |
| Size | 10750288 bytes |
| Firmware SHA-256 without `--scenes` | `8fa164f074aecd200232ec74088b52e63bda2eb57490cfe12e0302cd2d0d2a27` |

When updating: change the contents, the date and the fingerprint (the test
prints the new values when they do not match).
