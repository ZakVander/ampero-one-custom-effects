#!/usr/bin/env python3
"""The project's complete firmware, built from the official one (V3.1).

It applies, in order:
1. Pedal (whammy): threshold of the internal expression pedal from 16 to
   4 counts and confirmation counter from 255 to 63 interrupts
   (arm_pedal.py).
2. Custom effects in normal FX1 and FX2 slots, instead of factory effects
   (Screamood and the Sound Clones stay as they come from the factory):

   | Effect | Option | Instead of | FX1 | FX2 |
   |---|---|---|---|---|
   | Asym Gate | (default; --no-gate) | Custom Gate | 11 | 33 |
   | Wave Shaper | (default; --no-wave-shaper) | Behemoth M | 82 | 82 |
   | Bazz Fuss | --bazz | Smart Gate | 9 | 31 |
   | Fuzz Factory | --fuzz | Basshammer 1 | 83 | 83 |
   | Tone Bender | --tone-bender | Basshammer 2 | 84 | 84 |

   SHARC modules (sharc_patch.relocate): Sound Clone 2-5 start using
   Sound Clone 1's bytes (they are identical) and the custom modules go in
   the space they free, because they do not fit in that of the originals.
   ARM (arm_slots.py): count, names, default values, switches (the gate's
   Octave up and Aggressive, the Bazz Fuss's R1 and Transistor: maximum 1,
   "Off"/"On") and effect name, in FX1 and FX2.

Documentation of each effect: effects/asym-gate/description.md,
effects/wave-shaper/description.md, effects/bazz-fuss/model.md,
effects/fuzz-factory/description.md and effects/tone-bender-4x/model.md
(the 4x variant; the 8x one, effects/tone-bender/, stays as a reference).

With --load the load module is also installed in FX1's Sound Clone 4
(alg. 89), to measure the SHARC's free cycles (effects/cpu-load/).

With --pedal-counter N and --pedal-counts N test variants are built with
another confirmation counter (255 = the original) or another pedal
threshold (2, 4, 8 or 16 counts; 16 = the original). With --pedal-lpf,
step 1 is instead the low-pass with a dead zone of D counts without a
counter (--pedal-zone D, default 3; --pedal-filter, default two
2nd-order sections in cascade at ~3.5 Hz; docs/pedal-lpf.md).

With --scenes the scene mode is installed: up to 16 scenes per patch, each
with its audio, loaded with scenes.py (arm_scenes.py, docs/scenes.md).

Each step checks that the bytes it changes are those of the official
firmware.

Usage:
  build_firmware.py "Ampero One_firmware_V3.1.bin" -o ampero_cfw.bin
  build_firmware.py ... --no-pedal | --no-gate | --no-wave-shaper
  build_firmware.py ... --bazz --fuzz --tone-bender
  build_firmware.py ... --pedal-counter 63 | --pedal-counts 4
  build_firmware.py ... --pedal-lpf [--pedal-zone 4] [--pedal-filter 2nd-4hz]
  build_firmware.py ... --load
  build_firmware.py ... --scenes
"""

import argparse
import hashlib
import os
import sys

import arm_pedal
import arm_scenes
import arm_slots
import pedal_lpf_model as lpf
import sharc_core
import sharc_patch as patch
import wave_shaper_model
from sharc_encode import AsmError

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def _modules(folder, fx1, fx2, prefix):
    d = os.path.join(ROOT, "effects", folder)
    return (("FX1", fx1, os.path.join(d, prefix + "_fx1.asm")),
            ("FX2", fx2, os.path.join(d, prefix + "_fx2.asm")))


# Slots (FX1 algorithm, FX2 algorithm) and what they replace.
GATE_SLOT, GATE_REPLACES = (11, 33), "Custom Gate"
WS_SLOT, WS_REPLACES = (82, 82), "Behemoth M"
BZ_SLOT, BZ_REPLACES = (9, 31), "Smart Gate"
FF_SLOT, FF_REPLACES = (83, 83), "Basshammer 1"
TB_SLOT, TB_REPLACES = (84, 84), "Basshammer 2"

GATE_MODULES = _modules("asym-gate", *GATE_SLOT, "gate")
GATE_EFFECT = "Asym Gate"
GATE_PARAMS = ("Upper", "Lower", "Pre-LP", "Octave up", "Aggressive")
GATE_DEFAULTS = (40, 80, 100, 0, 1)      # Screamood's, Pre-LP at 100
GATE_SWITCHES = (3, 4)
WS_MODULES = _modules("wave-shaper", *WS_SLOT, "ws")
WS_EFFECT = "Wave Shaper"
WS_PARAMS = ("Tap -1", "Tap -0.5", "Tap 0", "Tap +0.5", "Tap +1", "Gain",
             "Pre-LP")
BZ_MODULES = _modules("bazz-fuss", *BZ_SLOT, "bz")
BZ_EFFECT = "Bazz Fuss"
BZ_PARAMS = ("Gain", "Volume", "R1", "Transistor")
BZ_DEFAULTS = (50, 50, 0, 0)    # switches at 10 kΩ and MPSA13
BZ_SWITCHES = (2, 3)            # R1 (off 10 kΩ, on 100 kΩ), Transistor
                                # (off MPSA13, on 2N3904)
FF_MODULES = _modules("fuzz-factory", *FF_SLOT, "ff")
FF_EFFECT = "Fuzz Factory"
FF_PARAMS = ("Drive", "Volume", "Gate", "Comp", "Stab")
FF_DEFAULTS = (50, 50, 50, 50, 100)     # Stab fully clockwise: no oscillation
TB_MODULES = _modules("tone-bender-4x", *TB_SLOT, "tb4")
TB_EFFECT = "Tone Bender"
TB_PARAMS = ("Tone", "Volume", "Fuzz")  # tb_sharc_model.P_*
TB_DEFAULTS = (50, 50, 50)
# The Leslie (rotary speaker) in FX3, the stereo block, in place of Dirty
# Octa (FX3 28). FX3 has no Sound Clones: its module goes in the space freed
# in FX2's (sharc_patch.relocate, hosts).
LS_SLOT, LS_REPLACES = 28, "Dirty Octa"
LS_MODULE = ("FX3", LS_SLOT, os.path.join(ROOT, "effects", "leslie",
                                          "leslie_fx3.asm"))
LS_EFFECT = "Leslie"
LS_PARAMS = ("Speed", "Ramp", "Balance", "Depth", "Drive", "Level", "Width",
             "Mix", "Tone")             # leslie_model.PARAMS
LS_DEFAULTS = (25, 50, 50, 60, 20, 50, 100, 100, 50)
# Sustain+ (feedback and sustainer) only in FX1, before any distortion: FX2
# keeps its Fast Gate. Mode is that of Fast Gate (I and II) and needs nothing.
SP_SLOT, SP_REPLACES = 10, "Fast Gate"
SP_MODULES = (("FX1", SP_SLOT, os.path.join(ROOT, "effects", "sustain-plus",
                                            "sustain_plus_fx1.asm")),)
SP_EFFECT = "Sustain+"
SP_PARAMS = ("Amount", "Mode", "Harmonic", "Attack", "Release", "Growl",
             "Wander", "Sens", "Track")     # sustain_plus_model.PARAMS
SP_DEFAULTS = (70, 0, 25, 35, 55, 25, 20, 50, 70)
CPU_LOAD_MODULE = (("FX1", 89, os.path.join(ROOT, "effects", "cpu-load",
                                             "load.asm")),)   # Sound Clone 4
# Tested on the pedal: stable with the pedal at rest and with less latency
# than the original. With 2-16 counts and counter 15, Position oscillated
# in middle positions (docs/pedal-confirm-counter.md).
PEDAL_COUNTS = 4
PEDAL_CONFIRM = 63


def effects(gate=True, wave_shaper=True, bazz=False, fuzz=False,
            tone_bender=False, sustain_plus=False):
    """[(arm_slots.Effect, modules)] of the chosen effects."""
    out = []
    if gate:
        out.append((arm_slots.Effect(GATE_EFFECT, *GATE_SLOT, GATE_PARAMS,
                                     GATE_DEFAULTS, GATE_SWITCHES),
                    GATE_MODULES))
    if wave_shaper:
        out.append((arm_slots.Effect(WS_EFFECT, *WS_SLOT, WS_PARAMS,
                                     tuple(wave_shaper_model.DEFAULTS), ()),
                    WS_MODULES))
    if bazz:
        out.append((arm_slots.Effect(BZ_EFFECT, *BZ_SLOT, BZ_PARAMS,
                                     BZ_DEFAULTS, BZ_SWITCHES), BZ_MODULES))
    if fuzz:
        out.append((arm_slots.Effect(FF_EFFECT, *FF_SLOT, FF_PARAMS,
                                     FF_DEFAULTS, ()), FF_MODULES))
    if tone_bender:
        out.append((arm_slots.Effect(TB_EFFECT, *TB_SLOT, TB_PARAMS,
                                     TB_DEFAULTS, ()), TB_MODULES))
    if sustain_plus:
        out.append((arm_slots.Effect(SP_EFFECT, SP_SLOT, None, SP_PARAMS,
                                     SP_DEFAULTS, ()), SP_MODULES))
    return out


def _sources(modules):
    out = []
    for slot, alg, path in modules:
        with open(path, encoding="utf-8") as f:
            out.append((slot, alg, f.read(), path))
    return out


def build(fw, pedal=True, gate=True, wave_shaper=True, confirm=None,
          counts=None, lowpass=False, deadband=None, lpf_filter=None,
          cpu_load=False, fuzz=False, bazz=False, tone_bender=False,
          scenes=False, leslie=False, sustain_plus=False):
    """Applies the chosen modifications; returns the new firmware.
    confirm: pedal confirmation counter (None = PEDAL_CONFIRM).
    counts: pedal threshold in counts (None = PEDAL_COUNTS).
    lowpass: low-pass instead of threshold and counter.
    deadband: low-pass dead zone in counts (None = the model's,
    pedal_lpf_model.DEADBAND).
    lpf_filter: filter name in pedal_lpf_model.FILTERS (None = the
    model's, pedal_lpf_model.FILTER).
    cpu_load: installs the load module in FX1's Sound Clone 4.
    gate, wave_shaper, bazz, fuzz, tone_bender: the custom effects.
    scenes: the scene mode, with the monitor of GLOBAL.
    leslie: the Leslie in FX3 (instead of Dirty Octa).
    sustain_plus: Sustain+ in FX1 (instead of Fast Gate)."""
    if (confirm is not None or counts is not None or lowpass) and not pedal:
        raise AsmError("the pedal variants require the pedal "
                       "patch")
    if lowpass and (confirm is not None or counts is not None):
        raise AsmError("the low-pass replaces the threshold and the counter")
    if (deadband is not None or lpf_filter is not None) and not lowpass:
        raise AsmError("the dead zone and the filter are part of the low-pass")
    if lpf_filter is not None and lpf_filter not in lpf.FILTERS:
        raise AsmError(f"invalid filter: {lpf_filter} (valid: "
                       f"{sorted(lpf.FILTERS)})")
    if pedal and lowpass:
        fw = arm_pedal.set_lowpass(
            fw, lpf.DEADBAND if deadband is None else deadband,
            lpf.FILTERS[lpf.FILTER if lpf_filter is None else lpf_filter])
    elif pedal:
        fw = arm_pedal.set_threshold(
            fw, PEDAL_COUNTS if counts is None else counts)
        fw = arm_pedal.set_confirm_count(
            fw, PEDAL_CONFIRM if confirm is None else confirm)
    chosen = effects(gate, wave_shaper, bazz, fuzz, tone_bender,
                     sustain_plus)
    modules = [m for _, mods in chosen for m in mods]
    if cpu_load:
        modules += list(CPU_LOAD_MODULE)
    if leslie:
        modules.append(LS_MODULE)
    if modules:
        fw, _ = patch.relocate(fw, _sources(modules), hosts={"FX3": "FX2"})
    fx3 = arm_slots.Fx3Effect(LS_EFFECT, LS_SLOT, LS_PARAMS,
                              LS_DEFAULTS) if leslie else None
    if chosen or fx3:
        fw = arm_slots.install(fw, [e for e, _ in chosen], fx3)
    if scenes:
        fw = arm_scenes.install(fw)
        # MONITOR ON/OFF of GLOBAL needs its part in the base program of the
        # SHARC (docs/direct-monitor.md); the last change, as it moves the
        # library.
        fw = sharc_core.install_monitor(fw)
    return fw


# SHA-256 of the official Ampero One V3.1 firmware (firmware/LATEST_VERSION.md).
OFFICIAL_SHA256 = ("75b8d19728dcd89e506bef6080edd6f6"
                   "17028e9d5478ad98099e5c08de26aea3")


def read_official(path):
    """Contents of the official V3.1 firmware at path; exits with a clear
    message if the file is missing or is not that exact firmware."""
    try:
        with open(path, "rb") as f:
            fw = f.read()
    except OSError as e:
        sys.exit(f"error: cannot read the firmware: {e}")
    digest = hashlib.sha256(fw).hexdigest()
    if digest != OFFICIAL_SHA256:
        sys.exit(f"error: {path} is not the official Ampero One V3.1 "
                 f"firmware\n  SHA-256 {digest}\n  expected "
                 f"{OFFICIAL_SHA256}\n(download it again from Hotone; "
                 "other versions are not supported)")
    return fw


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("firmware", help="official V3.1 firmware")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--no-pedal", action="store_true",
                    help="do not change the pedal threshold")
    ap.add_argument("--no-gate", action="store_true",
                    help="do not install the Asym Gate")
    ap.add_argument("--pedal-counter", type=int, metavar="N",
                    help="test variant: pedal confirmation counter "
                         f"(default {PEDAL_CONFIRM}, original 255)")
    ap.add_argument("--pedal-counts", type=int, metavar="N",
                    help="test variant: pedal threshold in counts "
                         f"(default {PEDAL_COUNTS}, original 16)")
    ap.add_argument("--pedal-lpf", action="store_true",
                    help="test variant: low-pass with a dead zone "
                         "instead of the threshold and the counter")
    ap.add_argument("--pedal-zone", type=int, metavar="D",
                    help="low-pass dead zone in counts (default "
                         f"{lpf.DEADBAND})")
    ap.add_argument("--pedal-filter", choices=sorted(lpf.FILTERS),
                    help="low-pass filter (default "
                         f"{lpf.FILTER})")
    ap.add_argument("--no-wave-shaper", action="store_true",
                    help="do not install the Wave Shaper")
    ap.add_argument("--load", action="store_true",
                    help="install the load module in FX1's Sound Clone 4")
    ap.add_argument("--fuzz", action="store_true",
                    help=f"install the Fuzz Factory (instead of {FF_REPLACES})")
    ap.add_argument("--bazz", action="store_true",
                    help=f"install the Bazz Fuss (instead of {BZ_REPLACES})")
    ap.add_argument("--tone-bender", action="store_true",
                    help=f"install the Tone Bender (instead of {TB_REPLACES})")
    ap.add_argument("--sustain-plus", action="store_true",
                    help=f"install Sustain+ in FX1 (instead of "
                         f"{SP_REPLACES})")
    ap.add_argument("--leslie", action="store_true",
                    help=f"install the Leslie in FX3 (instead of "
                    f"{LS_REPLACES})")
    ap.add_argument("--scenes", action="store_true",
                    help="install the scene mode (docs/scenes.md)")
    a = ap.parse_args()
    fw = read_official(a.firmware)
    try:
        new = build(fw, pedal=not a.no_pedal, gate=not a.no_gate,
                    wave_shaper=not a.no_wave_shaper,
                    confirm=a.pedal_counter, counts=a.pedal_counts,
                    lowpass=a.pedal_lpf, deadband=a.pedal_zone,
                    lpf_filter=a.pedal_filter, cpu_load=a.load,
                    fuzz=a.fuzz, bazz=a.bazz, tone_bender=a.tone_bender,
                    scenes=a.scenes, leslie=a.leslie,
                    sustain_plus=a.sustain_plus)
    except AsmError as e:
        sys.exit(f"error: {e}")
    os.makedirs(os.path.dirname(a.output) or ".", exist_ok=True)
    with open(a.output, "wb") as f:
        f.write(new)
    mods = [m for m, on in (("pedal", not a.no_pedal),
                            (f"counter {a.pedal_counter}",
                             a.pedal_counter is not None),
                            (f"threshold {a.pedal_counts}",
                             a.pedal_counts is not None),
                            ("low-pass", a.pedal_lpf),
                            (f"zone {a.pedal_zone}",
                             a.pedal_zone is not None),
                            (f"filter {a.pedal_filter}",
                             a.pedal_filter is not None),
                            ("gate", not a.no_gate),
                            ("wave shaper", not a.no_wave_shaper),
                            ("load", a.load),
                            ("fuzz", a.fuzz),
                            ("bazz fuss", a.bazz),
                            ("tone bender", a.tone_bender),
                            ("leslie", a.leslie),
                            ("sustain+", a.sustain_plus),
                            ("scenes", a.scenes)) if on]
    print(f"{a.output}: {', '.join(mods) or 'no changes'}, "
          f"checksum 0x{new[patch.CHECKSUM_OFFSET]:02X}")


if __name__ == "__main__":
    main()
