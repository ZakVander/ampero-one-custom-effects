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
| Asym Gate | Asymmetric gate instead of Custom Gate (FX1 11, FX2 33); Octave up and Aggressive as switches (Off/On) | `effects/gate-asimetrico/description.md` |
| Wave Shaper | Degree-4 polynomial distortion (5 taps, Gain and Pre-LP) instead of Behemoth M (FX1 and FX2 82) | `effects/wave-shaper/description.md` |
| Bazz Fuss | Single-transistor fuzz (Gain, Volume, R1 and Transistor switches) instead of Smart Gate (FX1 9, FX2 31) | `effects/bazz-fuss/model.md` |
| Fuzz Factory | 5-knob germanium fuzz instead of Basshammer 1 (FX1 and FX2 83) | `effects/fuzz-factory/description.md` |
| Tone Bender | Tone Bender MK III (4x variant) instead of Basshammer 2 (FX1 and FX2 84) | `effects/tone-bender-4x/model.md` |

Screamood and the Sound Clones are left as shipped (`docs/slots.md`).

Tested on the pedal: 2026-12-17 (all five effects in FX1 and FX2, from the
pedal and from the editor; Screamood and the Sound Clones as shipped: a
clone imported earlier stays in its position). The pedal change was tested
on 2026-12-05.

## Building it

```bash
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
    -o work/patched/ampero_cfw.bin --bazz --fuzz --tone-bender
sha256sum work/patched/ampero_cfw.bin
```

## Fingerprint

| | Value |
|---|---|
| Base | Official Ampero One V3.1 |
| Base SHA-256 | `75b8d19728dcd89e506bef6080edd6f617028e9d5478ad98099e5c08de26aea3` |
| Firmware SHA-256 | `97ca611953ad358677721774d4a55a0ba00cb2eb367e554d1d4a58819e5e0c86` |
| Checksum (byte `0x0E`) | `0x82` |
| Size | 10750288 bytes |

When updating: change the contents, the date and the fingerprint (the test
prints the new values when they do not match).
