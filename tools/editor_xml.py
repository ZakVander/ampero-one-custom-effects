#!/usr/bin/env python3
"""Adapts the Ampero Editor (V1.6.0) files to the custom effects.

The editor does not carry the effects in its executable: it reads them
from XML in its installation folder (Resource/Ampero/):

- File/algorithm.xml: Ampero One effects per block ("Module") and internal
  number ("Index"; Screamood = FX1 33 and FX2 4), with their knobs and
  switches.
- File/description_en.xml: help text, per block ("Catalog") and "ID" (the
  same number).
- Image/<block>/<name>.png: the effect image, looked up by name.

The XML files belong to Hotone and are not in the repository: they are
read from the ZIP downloaded from Hotone, the installer or an installed
editor (editor_installer.py). They are not strict XML (there are duplicate
attributes), so they are not rewritten: the text is changed in place and
the format is kept. Nothing is installed: the output folder gets the two
folders File/ and Image/, to be pasted into the editor's Resource/Ampero/
folder.

Each custom effect replaces, in FX1 and FX2, the same effect as in the
firmware (build_firmware.py): Asym Gate for Custom Gate, Wave Shaper for
Behemoth M, Bazz Fuss for Smart Gate, Fuzz Factory for Basshammer 1 and
Tone Bender for Basshammer 2; Sustain+ replaces Fast Gate only in FX1, and
the Leslie, Dirty Octa in FX3. The name, the knobs and switches (with their
default values), the help and the image are replaced (custom thumbnails
from effects/thumbnails/). Screamood and the Sound Clones stay as they
come from the factory.

Usage:
  editor_xml.py "Ampero Editor Setup V1.6.0 for Windows....zip"
  editor_xml.py <installer .exe or Resource/Ampero folder> -o <output folder>
  editor_xml.py ... --no-gate --no-wave-shaper --bazz --fuzz --tone-bender
  (the same options as the firmware; output by default in work/editor)

"""

import argparse
import os
import re
import shutil
import sys

from build_firmware import (BZ_DEFAULTS, BZ_EFFECT, BZ_PARAMS, BZ_REPLACES,
                            BZ_SLOT, FF_DEFAULTS, FF_EFFECT, FF_PARAMS,
                            FF_REPLACES, FF_SLOT, GATE_DEFAULTS, GATE_EFFECT,
                            GATE_PARAMS, GATE_REPLACES, GATE_SLOT,
                            LS_DEFAULTS, LS_EFFECT, LS_PARAMS, LS_REPLACES,
                            LS_SLOT, SP_DEFAULTS, SP_EFFECT, SP_PARAMS,
                            SP_REPLACES, SP_SLOT,
                            TB_DEFAULTS, TB_EFFECT, TB_PARAMS, TB_REPLACES,
                            TB_SLOT, WS_EFFECT, WS_PARAMS, WS_REPLACES,
                            WS_SLOT)
from editor_installer import InstallerError, read_originals
from wave_shaper_model import DEFAULTS as WS_DEFAULTS



def _slots(slot):
    return (("FX1", str(slot[0])), ("FX2", str(slot[1])))


# Original controls of the slots (those of editor V1.6.0).
OLD_CONTROLS = {
    GATE_REPLACES: ("Threshold", "Attack", "Release"),
    WS_REPLACES: ("Gain", "Blend", "Volume", "Low", "Low Mid", "High Mid",
                  "Treble", "Attack"),
    BZ_REPLACES: ("Threshold",),
    FF_REPLACES: ("Gain", "Master", "Bass", "Middle", "Mid Freq", "Treble"),
    TB_REPLACES: ("Gain", "Master", "Bass", "Middle", "Mid Freq", "Treble"),
    LS_REPLACES: ("Oct 1", "Oct 2", "Dry"),         # the FX3 one
    SP_REPLACES: ("Threshold", "Mode"),             # only the FX1 one
}
# Like Screamood: 3 knobs on top and 2 switches below.
GATE_POSITIONS = ((83, 70), (228, 70), (373, 70), (156, 188), (302, 188))
GATE_KINDS = ("knob",) * 3 + ("switch",) * 2
# Wave Shaper knobs: (DisplayMin, DisplayMax) and position (that of
# Squeezer, another 7-knob effect: 4 on top and 3 below). The real value
# goes from 0 to 100 (Min/Max, like the "Fine" knob of the factory
# effects): without Min/Max the editor takes the displayed scale as the
# real value. The editor only shows integers (tested): taps in % (-100 to
# 100) and Gain in tenths (10 to 50 = x1.0 to x5.0).
WS_DISPLAY = ((-100.0, 100.0),) * 5 + ((10.0, 50.0), (0.0, 100.0))
WS_POSITIONS = ((72, 70), (176, 70), (280, 70), (384, 70),
                (72, 188), (176, 188), (280, 188))
# Like Screamood: knobs on top, switches below.
BZ_POSITIONS = ((83, 70), (228, 70), (156, 188), (302, 188))
BZ_KINDS = ("knob", "knob", "switch", "switch")
FF_POSITIONS = ((83, 70), (228, 70), (373, 70), (156, 188), (302, 188))
TB_POSITIONS = ((83, 133), (228, 133), (373, 133))  # like Green Drive
# Leslie: 9 small knobs (52 px, like Dual Eko), 5 on top and 4 below.
LS_POSITIONS = ((52, 70), (139, 70), (226, 70), (313, 70), (400, 70),
                (95, 188), (182, 188), (269, 188), (356, 188))
LS_KNOB_SIZE = 52
# Sustain+: Mode (the I/II menu of Fast Gate, drawn as a tall switch) in the
# middle, with four small knobs on each side. The switch is drawn towards the
# left of its box and has its name below: hence (235, 121), not (226, 129).
SP_POSITIONS = ((52, 70), (235, 121), (139, 70), (313, 70), (400, 70),
                (52, 188), (139, 188), (313, 188), (400, 188))
SP_KINDS = ("knob", "menu") + ("knob",) * 7
MENU = ("I", "II")
MENU_SIZE = (80, 90)                # Fast Gate's is 100 x 90
# Custom thumbnails (140 px, like the factory ones), by effect name.
THUMBNAILS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                          "effects", "thumbnails", "140px")
ALGORITHMS = "File/algorithm.xml"
DESCRIPTIONS = "File/description_en.xml"
OUTPUT = os.path.join("work", "editor")
# In English, like the rest of the editor descriptions.
DESCRIPTION = (
    "Asym Gate is an asymmetric gate (a custom effect that replaces "
    "Custom Gate). Each half of the waveform has its own threshold: "
    "everything between the two thresholds is removed, which turns the "
    "gate into a tool for sputtering, rectified and octave-up "
    "textures.\r\n\r\n"
    "Controls:\r\n\r\n"
    "Upper: Sets the threshold for the positive half of the signal\r\n"
    "Lower: Sets the threshold for the negative half of the signal\r\n"
    "Pre-LP: Low-pass filter before the thresholds (1 kHz to 20 kHz)\r\n"
    "Octave up: Off for a regular gate; on to flip the lower half and "
    "get an octave up\r\n"
    "Aggressive: Keeps the full level of what passes the thresholds for "
    "a harsher sound")
# Warning for the heavy effects (Bazz Fuss, Fuzz Factory and Tone Bender:
# about 2000 cycles per sample each, out of some 5900 free with a typical
# chain; effects/cpu-load/description.md).
HEAVY_NOTE = (
    "\r\n\r\nCaution: this is a heavy effect that uses a large part of the "
    "DSP. Use it with care together with other demanding effects (amps, "
    "cabs, delays, reverbs or another heavy effect in FX1 or FX2): the "
    "pedal can overload and the sound can drop out. Turning an effect off "
    "brings the sound back.")
DESCRIPTION_WS = (
    "Wave Shaper is a custom waveshaping distortion (it replaces Behemoth "
    "M). Each sample is mapped through the smooth curve (a polynomial of "
    "degree 4) that passes through five points: the output for inputs of "
    "-1, -0.5, 0, +0.5 and +1. By default the curve is a straight line and "
    "the sound is unchanged.\r\n\r\n"
    "Controls:\r\n\r\n"
    "Tap -1 / Tap -0.5 / Tap 0 / Tap +0.5 / Tap +1: Output level for each "
    "of the five input levels, from -100% to +100% of full scale (the "
    "pedal shows 0 to 100)\r\n"
    "Gain: Input gain before the curve, from 10 (x1.0) to 50 (x5.0). The "
    "output is lowered by its square root, to keep the level more "
    "even\r\n"
    "Pre-LP: Low-pass filter before the curve (1 kHz to 20 kHz)\r\n\r\n"
    "The output is limited to the -1 to 1 range and its DC offset is "
    "removed.")

DESCRIPTION_FF = (
    "Fuzz Factory is a custom emulation of the classic five-knob germanium "
    "fuzz with gate, compression and self-oscillation (it replaces "
    "Basshammer 1; a hybrid model fitted to a circuit simulation)."
    "\r\n\r\n"
    "Controls:\r\n\r\n"
    "Drive: Amount of fuzz (it does little with Comp all the way up)\r\n"
    "Volume: Output level\r\n"
    "Gate: Turn up to cut the decay and remove squeals\r\n"
    "Comp: Turn up for a softer, compressed fuzz\r\n"
    "Stab: All the way up for a stable fuzz; turn down for squeals and "
    "self-oscillation (lower = lower pitch). Playing a note stops the "
    "oscillation" + HEAVY_NOTE)
DESCRIPTION_BZ = (
    "Bazz Fuss is a custom fuzz (it replaces Smart Gate): a circuit model "
    "of the Home Brew Electronics Bazz Fuss (one transistor with a diode "
    "from collector to base), run at 16x oversampling.\r\n\r\n"
    "Controls:\r\n\r\n"
    "Gain: Input gain, from x0.05 to x5 (x1 at about 65)\r\n"
    "Volume: Output level\r\n"
    "R1: Collector resistor: off = 10k, on = 100k\r\n"
    "Transistor: off = MPSA13 (Darlington), on = 2N3904\r\n\r\n"
    "Switching R1 or Transistor mutes the effect for a few milliseconds while "
    "the new circuit is loaded." + HEAVY_NOTE)
DESCRIPTION_TB = (
    "Tone Bender is a custom circuit model of the three-knob germanium "
    "MK III fuzz (it replaces Basshammer 2): a Darlington first stage "
    "into a leaky germanium transistor, with the bass/treble tone "
    "control, run at 4x oversampling with lookup tables.\r\n\r\n"
    "Controls:\r\n\r\n"
    "Tone: Bass (left) to treble (right)\r\n"
    "Volume: Output level (off at 0)\r\n"
    "Fuzz: Amount of fuzz\r\n\r\n"
    "It is silent for a few milliseconds when switched on, while it "
    "prepares its tables, and moving Fuzz takes about a quarter of a "
    "second to settle." + HEAVY_NOTE)


DESCRIPTION_LS = (
    "Leslie is a custom rotary speaker (it replaces Dirty Octa in FX3, "
    "the stereo block): a horn for the highs and a drum for the lows "
    "spin, and the sound swirls and moves from side to side. Based on "
    "setBfree's rotary speaker.\r\n\r\n"
    "Controls:\r\n\r\n"
    "Speed: Rotation speed: 0 stopped, about 25 slow (chorale), about 85 "
    "fast (tremolo). Put it on the expression pedal\r\n"
    "Ramp: How long the rotors take to speed up and slow down (left "
    "almost instant, middle like a real cabinet, right very slow)\r\n"
    "Balance: Drum (left) to horn (right); both in the middle\r\n"
    "Depth: Amount of swirl\r\n"
    "Drive: Overdrive of the cabinet's amplifier\r\n"
    "Level: Output level\r\n"
    "Width: Stereo width (0 = mono)\r\n"
    "Mix: Dry signal (left) to effect (right)\r\n"
    "Tone: Darker (left) or brighter (right) horn")


DESCRIPTION_SP = (
    "Sustain+ is custom guitar feedback and an endless sustainer (it "
    "replaces Fast Gate in FX1). It finds the note you play and keeps it "
    "sounding on the harmonic you choose. For single notes; with chords it "
    "follows the strongest string. Put it before any distortion or amp."
    "\r\n\r\n"
    "Controls:\r\n\r\n"
    "Amount: Level of the feedback (mode I) or how much of the note is held "
    "(mode II)\r\n"
    "Mode: I = feedback that grows, like in front of an amp; II = sustain, "
    "right away, like a magnetic sustainer\r\n"
    "Harmonic: The same note (left), its octave (middle), the fifth above it "
    "(75) and higher harmonics (right). In mode I low notes answer one or two "
    "octaves up\r\n"
    "Attack: How long it takes to come in\r\n"
    "Release: How long it lasts after the string dies out; stopping the "
    "string with the hand cuts it. All the way up in mode II it holds until "
    "the next note, or until you turn the effect off\r\n"
    "Growl: Clean (left) to rough (right)\r\n"
    "Wander: Slow changes of pitch and level\r\n"
    "Sens: How softly you can play and still start it\r\n"
    "Track: How closely it follows bends and vibrato")


class Target:
    """An editor effect to change: blocks, old and new names."""

    def __init__(self, slots, old_name, old_params, new_name, description,
                 new_params, knobs=None, defaults=None):
        """knobs: if given, the knobs are replaced by these
        (name, default, (DisplayMin, DisplayMax), (x, y)); otherwise, only
        the names (new_params) and the default values of `defaults`
        ({new name: value}) are changed."""
        self.slots, self.old_name, self.old_params = slots, old_name, \
            old_params
        self.new_name, self.description = new_name, description
        self.new_params, self.knobs = new_params, knobs
        self.defaults = defaults or {}
        self.knob_size = 83
        self.thumbnail = new_name


def _target(slot, replaces, name, description, params, defaults,
            positions, display=None, kinds=None, slots=None):
    n = len(params)
    return Target(slots or _slots(slot), replaces, OLD_CONTROLS[replaces],
                  name, description, params,
                  tuple(zip(params, defaults, display or ((0.0, 100.0),) * n,
                            positions, kinds or ("knob",) * n)))


GATE = _target(GATE_SLOT, GATE_REPLACES, GATE_EFFECT, DESCRIPTION,
               GATE_PARAMS, GATE_DEFAULTS, GATE_POSITIONS, kinds=GATE_KINDS)
WAVE_SHAPER = _target(WS_SLOT, WS_REPLACES, WS_EFFECT, DESCRIPTION_WS,
                      WS_PARAMS, WS_DEFAULTS, WS_POSITIONS, WS_DISPLAY)
BAZZ = _target(BZ_SLOT, BZ_REPLACES, BZ_EFFECT, DESCRIPTION_BZ, BZ_PARAMS,
               BZ_DEFAULTS, BZ_POSITIONS, kinds=BZ_KINDS)
FUZZ = _target(FF_SLOT, FF_REPLACES, FF_EFFECT, DESCRIPTION_FF, FF_PARAMS,
               FF_DEFAULTS, FF_POSITIONS)
TONE_BENDER = _target(TB_SLOT, TB_REPLACES, TB_EFFECT, DESCRIPTION_TB,
                      TB_PARAMS, TB_DEFAULTS, TB_POSITIONS)
LESLIE = _target(None, LS_REPLACES, LS_EFFECT, DESCRIPTION_LS, LS_PARAMS,
                 LS_DEFAULTS, LS_POSITIONS, slots=(("FX3", str(LS_SLOT)),))
LESLIE.knob_size = LS_KNOB_SIZE
SUSTAIN_PLUS = _target(None, SP_REPLACES, SP_EFFECT, DESCRIPTION_SP,
                       SP_PARAMS, SP_DEFAULTS, SP_POSITIONS, kinds=SP_KINDS,
                       slots=(("FX1", str(SP_SLOT)),))
SUSTAIN_PLUS.knob_size = LS_KNOB_SIZE
SUSTAIN_PLUS.thumbnail = "Wave Shaper"      # until it has its own

# Opening tag; the quoted values may contain ">".
_TAG = re.compile(r'<(Algorithm|Catalog)\b((?:[^>"]|"[^"]*")*)>')
_ATTR = re.compile(r'(\w+)\s*=\s*"([^"]*)"')


class EditorError(Exception):
    pass


def _attrs(text):
    """Attributes of a tag (if one is repeated, the first one counts)."""
    out = {}
    for k, v in _ATTR.findall(text):
        out.setdefault(k, v)
    return out


def algorithms(xml):
    """[(catalog, attributes, start, end)] of each <Algorithm>...</Algorithm>
    (start and end span the whole element)."""
    out, catalog = [], None
    for m in _TAG.finditer(xml):
        attrs = _attrs(m.group(2))
        if m.group(1) == "Catalog":
            catalog = attrs.get("Name")
            continue
        end = xml.find("</Algorithm>", m.end())
        if end < 0:
            raise EditorError("unclosed <Algorithm>")
        out.append((catalog, attrs, m.start(), end + len("</Algorithm>")))
    return out


def _find(xml, catalog, key, value):
    hits = [a for a in algorithms(xml)
            if a[0] == catalog and a[1].get(key) == value]
    if len(hits) != 1:
        raise EditorError(f"expected one {catalog} effect {key}={value}, "
                          f"there are {len(hits)}")
    return hits[0]


def controls(block):
    """[(kind, name)] of the knobs, switches and menus."""
    return [(m.group(1), _attrs(m.group(2)).get("Name"))
            for m in re.finditer(r'<(Knob|Switch|Combox)\b([^>]*)>', block)]


def _rename_attr(tag, old, new):
    """Changes the value of Name in a tag, keeping the format."""
    m = re.search(r'(Name\s*=\s*")' + re.escape(old) + '"', tag)
    if not m:
        raise EditorError(f"Name=\"{old}\" not found")
    return tag[:m.start()] + m.group(1) + new + '"' + tag[m.end():]


def patch_algorithms(xml, target=GATE):
    for module, index in target.slots:
        _, attrs, start, end = _find(xml, module, "Index", index)
        block = xml[start:end]
        if attrs.get("Module") != module or \
                attrs.get("Name") != target.old_name or \
                [n for _, n in controls(block)] != list(target.old_params):
            raise EditorError(f"{module} {index} is not the expected "
                              f"{target.old_name} (another version or "
                              "already modified?)")
        head_end = _TAG.match(block).end()
        new = _rename_attr(block[:head_end], target.old_name,
                           target.new_name)
        rest = block[head_end:]
        if target.knobs is not None:
            xml = xml[:start] + new + _knob_lines(
                rest, target.knobs, module, target.knob_size) + xml[end:]
            continue
        for old, name in zip(target.old_params, target.new_params):
            m = re.search(r'<(?:Knob|Switch)\b[^>]*Name\s*=\s*"'
                          + re.escape(old) + '"[^>]*>', rest)
            tag = _rename_attr(m.group(0), old, name)
            if name in target.defaults:
                tag = _set_default(tag, *target.defaults[name])
            new += rest[:m.start()] + tag
            rest = rest[m.end():]
        xml = xml[:start] + new + rest + xml[end:]
    return xml


def _set_default(tag, old, new):
    m = re.search(r'(DefaultValue\s*=\s*")' + str(old) + '"', tag)
    if not m:
        raise EditorError(f"DefaultValue=\"{old}\" not found")
    return tag[:m.start()] + m.group(1) + str(new) + '"' + tag[m.end():]


def _knob_lines(rest, knobs, module="FX1", size=83):
    """Replaces the knobs of `rest` (the block without its opening tag)
    with `knobs`, with the original format and indentation."""
    m = re.match(r'(\r\n)([ \t]*)<Knob\b', rest)
    if not m:
        raise EditorError("the first knob was not found")
    nl, indent = m.groups()
    close = rest.rindex(nl, 0, rest.index("</Algorithm>"))
    lines = []
    for k, (name, default, (lo, hi), (x, y), *kind) in enumerate(knobs):
        if kind == ["switch"]:      # like Screamood's Fat and Air
            lines.append(f'{indent}<Switch Name     ="{name}" DefaultValue='
                         f'"{default}"  ID="{k + 1}"  CenterX="{x}" '
                         f'CenterY="{y}" SizeW="67" SizeH="100" '
                         'On="Switch/switch_on.png" '
                         'Off="Switch/switch_off.png"  />')
            continue
        if kind == ["menu"]:        # like Fast Gate's Mode
            w, h = MENU_SIZE
            lines.append(f'{indent}<Combox  DefaultValue="{default}"  '
                         f'ID="{k + 1}" CenterX="{x}" CenterY="{y}" '
                         f'SizeW="{w}" SizeH= "{h}" Name     ="{name}">')
            lines += [f'{indent}    <Menu Name      = "{m}"/>' for m in MENU]
            lines.append(f'{indent}</Combox>')
            continue
        lines.append(f'{indent}<Knob Name     ="{name}" DefaultValue='
                     f'"{default}"  ID="{k + 1}" CenterX="{x}" CenterY="{y}" '
                     f'SizeW="{size}" SizeH= "{size}" DisplayMax="{hi:.1f}" '
                     f'DisplayMin="{lo:.1f}" Max="100.0" Min="0.0" '
                     f'Image="Knob/{module}.png" Frames="101"/>')
    return nl + nl.join(lines) + rest[close:]


def patch_descriptions(xml, target=GATE):
    for module, index in target.slots:
        _, attrs, start, end = _find(xml, module, "ID", index)
        if attrs.get("Name") != target.old_name:
            raise EditorError(f"the description {module} {index} is not "
                              f"that of {target.old_name} (another version "
                              "or already modified?)")
        block = xml[start:end]
        block = _rename_attr(block, target.old_name, target.new_name)
        block = re.sub(r'(description\s*=\s*")[^"]*"',
                       lambda m: m.group(1) + target.description + '"',
                       block, count=1)
        xml = xml[:start] + block + xml[end:]
    return xml


def thumbnail(name):
    """Path of the effect's custom thumbnail, or None."""
    path = os.path.join(THUMBNAILS, name + ".png")
    return path if os.path.isfile(path) else None


def _write(out, rel, text):
    path = os.path.join(out, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def build(originals, out, wave_shaper=True, fuzz=False, bazz=False,
          tone_bender=False, gate=True, leslie=False, sustain_plus=False):
    """Writes the changed files to `out` (File/ and Image/); originals:
    {ALGORITHMS: text, DESCRIPTIONS: text} (editor_installer). Returns the
    written paths, relative to `out`."""
    targets = tuple(t for t, on in ((GATE, gate), (WAVE_SHAPER, wave_shaper),
                                    (BAZZ, bazz), (FUZZ, fuzz),
                                    (TONE_BENDER, tone_bender),
                                    (LESLIE, leslie),
                                    (SUSTAIN_PLUS, sustain_plus)) if on)
    algorithms, descriptions = originals[ALGORITHMS], originals[DESCRIPTIONS]
    for target in targets:
        algorithms = patch_algorithms(algorithms, target)
        descriptions = patch_descriptions(descriptions, target)
    written = [ALGORITHMS, DESCRIPTIONS]
    _write(out, ALGORITHMS, algorithms)
    _write(out, DESCRIPTIONS, descriptions)
    for target in targets:
        src = thumbnail(target.thumbnail)
        if src is None:
            raise EditorError(f"missing thumbnail for {target.new_name}")
        for module, _ in target.slots:
            # The editor looks the image up by the effect name.
            rel = f"Image/{module}/{target.new_name}.png"
            os.makedirs(os.path.join(out, "Image", module), exist_ok=True)
            shutil.copyfile(src, os.path.join(out, *rel.split("/")))
            written.append(rel)
    return written


INSTRUCTIONS = """
Done. Paste the folders File and Image from {out}
into the editor's Resource{sep}Ampero folder, replacing the files (back up
File{sep}algorithm.xml and File{sep}description_en.xml first). On Windows,
the editor's folder opens with right-click on its shortcut > Open file
location; Resource is inside it."""


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("editor", help="the ZIP downloaded from Hotone, the "
                    "installer (.exe) or the editor's Resource/Ampero folder")
    ap.add_argument("-o", "--output", default=OUTPUT,
                    help=f"output folder (default {OUTPUT})")
    ap.add_argument("--no-gate", action="store_true",
                    help="without the Asym Gate")
    ap.add_argument("--no-wave-shaper", action="store_true",
                    help="without the Wave Shaper")
    ap.add_argument("--fuzz", action="store_true",
                    help="also the Fuzz Factory")
    ap.add_argument("--bazz", action="store_true",
                    help="also the Bazz Fuss")
    ap.add_argument("--tone-bender", action="store_true",
                    help="also the Tone Bender")
    ap.add_argument("--leslie", action="store_true",
                    help="also the Leslie (FX3)")
    ap.add_argument("--sustain-plus", action="store_true",
                    help="also Sustain+ (FX1)")
    a = ap.parse_args()
    try:
        originals = read_originals(a.editor)
        written = build(originals, a.output, not a.no_wave_shaper, a.fuzz,
                        a.bazz, a.tone_bender, not a.no_gate, a.leslie,
                        a.sustain_plus)
    except (EditorError, InstallerError, OSError) as e:
        sys.exit(f"error: {e}")
    for rel in written:
        print(os.path.join(a.output, *rel.split("/")))
    print(INSTRUCTIONS.format(out=a.output, sep=os.sep))


if __name__ == "__main__":
    main()
