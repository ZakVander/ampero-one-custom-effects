#!/usr/bin/env python3
"""Adapta los archivos del Ampero Editor (V1.6.0) al Asym Gate y al wave
shaper.

El editor no trae los efectos en el ejecutable: los lee de XML en su
carpeta de instalación (Resource/Ampero/):

- File/algorithm.xml: efectos de la Ampero One por bloque ("Module") y
  número interno ("Index"; Screamood = FX1 33 y FX2 4), con sus perillas e
  interruptores.
- File/description_en.xml: texto de ayuda, por bloque ("Catalog") e "ID"
  (el mismo número).
- Image/<bloque>/<nombre>.png: la imagen del efecto, buscada por nombre.

Los XML no son XML estricto (hay atributos duplicados), así que no se
reescriben: se cambia el texto en su lugar y se conserva el formato. No se
modifica la instalación: se escribe una carpeta con los archivos cambiados,
con la misma estructura, para copiarla sobre Resource/Ampero/.

Cada efecto propio reemplaza, en FX1 y FX2, al mismo efecto que en el
firmware (build_firmware.py): Asym Gate a Custom Gate, Wave Shaper a
Behemoth M, Bazz Fuss a Smart Gate, Fuzz Factory a Basshammer 1 y Tone
Bender a Basshammer 2. Se reemplazan el nombre, las perillas e
interruptores (con sus valores por defecto), la ayuda y la imagen
(miniaturas propias de effects/miniaturas/). Screamood y los Sound Clone
quedan como en fábrica.

Uso:
  editor_xml.py <Resource/Ampero del editor> -o <carpeta de salida>
  editor_xml.py ... --sin-gate --sin-wave-shaper --bazz --fuzz --tone-bender
  (las mismas opciones que el firmware)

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
                            TB_DEFAULTS, TB_EFFECT, TB_PARAMS, TB_REPLACES,
                            TB_SLOT, WS_EFFECT, WS_PARAMS, WS_REPLACES,
                            WS_SLOT)
from wave_shaper_model import DEFAULTS as WS_DEFAULTS



def _slots(slot):
    return (("FX1", str(slot[0])), ("FX2", str(slot[1])))


# Controles originales de las ranuras (los del editor V1.6.0).
OLD_CONTROLS = {
    GATE_REPLACES: ("Threshold", "Attack", "Release"),
    WS_REPLACES: ("Gain", "Blend", "Volume", "Low", "Low Mid", "High Mid",
                  "Treble", "Attack"),
    BZ_REPLACES: ("Threshold",),
    FF_REPLACES: ("Gain", "Master", "Bass", "Middle", "Mid Freq", "Treble"),
    TB_REPLACES: ("Gain", "Master", "Bass", "Middle", "Mid Freq", "Treble"),
}
# Como Screamood: 3 perillas arriba y 2 interruptores abajo.
GATE_POSITIONS = ((83, 70), (228, 70), (373, 70), (156, 188), (302, 188))
GATE_KINDS = ("knob",) * 3 + ("switch",) * 2
# Perillas del wave shaper: (DisplayMin, DisplayMax) y posición (la de
# Squeezer, otro efecto de 7 perillas: 4 arriba y 3 abajo). El valor real
# va de 0 a 100 (Min/Max, como la perilla "Fine" de los efectos de
# fábrica): sin Min/Max el editor toma la escala mostrada como valor real.
# El editor solo muestra enteros (probado): taps en % (-100 a 100) y Gain
# en décimas (10 a 50 = x1.0 a x5.0).
WS_DISPLAY = ((-100.0, 100.0),) * 5 + ((10.0, 50.0), (0.0, 100.0))
WS_POSITIONS = ((72, 70), (176, 70), (280, 70), (384, 70),
                (72, 188), (176, 188), (280, 188))
# Como Screamood: perillas arriba, interruptores abajo.
BZ_POSITIONS = ((83, 70), (228, 70), (156, 188), (302, 188))
BZ_KINDS = ("knob", "knob", "switch", "switch")
FF_POSITIONS = ((83, 70), (228, 70), (373, 70), (156, 188), (302, 188))
TB_POSITIONS = ((83, 133), (228, 133), (373, 133))  # como Green Drive
# Miniaturas propias (140 px, como las de fábrica), por nombre de efecto;
# si falta una, se copia la imagen de fábrica del Target.
THUMBNAILS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                          "effects", "miniaturas", "140px")
ALGORITHMS = os.path.join("File", "algorithm.xml")
DESCRIPTIONS = os.path.join("File", "description_en.xml")
# En inglés, como el resto de las descripciones del editor.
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
# Aviso para los efectos pesados (Bazz Fuss, Fuzz Factory y Tone Bender:
# cerca de 2000 ciclos por muestra cada uno, de unos 5900 libres con una
# cadena típica; effects/cpu-load/description.md).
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


class Target:
    """Un efecto del editor a cambiar: casillas, nombres viejos y nuevos."""

    def __init__(self, slots, old_name, old_params, new_name, description,
                 new_params, knobs=None, defaults=None, image=None):
        """knobs: si se da, las perillas se reemplazan por estas
        (nombre, defecto, (DisplayMin, DisplayMax), (x, y)); si no, solo
        se cambian los nombres (new_params) y los valores por defecto de
        `defaults` ({nombre nuevo: valor})."""
        self.slots, self.old_name, self.old_params = slots, old_name, \
            old_params
        self.new_name, self.description = new_name, description
        self.new_params, self.knobs = new_params, knobs
        self.defaults = defaults or {}
        self.image = image or old_name


def _target(slot, replaces, name, description, params, defaults,
            positions, display=None, kinds=None):
    n = len(params)
    return Target(_slots(slot), replaces, OLD_CONTROLS[replaces], name,
                  description, params,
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

# Etiqueta de apertura; los valores entre comillas pueden contener ">".
_TAG = re.compile(r'<(Algorithm|Catalog)\b((?:[^>"]|"[^"]*")*)>')
_ATTR = re.compile(r'(\w+)\s*=\s*"([^"]*)"')


class EditorError(Exception):
    pass


def _attrs(text):
    """Atributos de una etiqueta (si se repite uno, vale el primero)."""
    out = {}
    for k, v in _ATTR.findall(text):
        out.setdefault(k, v)
    return out


def algorithms(xml):
    """[(catálogo, atributos, inicio, fin)] de cada <Algorithm>...</Algorithm>
    (inicio y fin abarcan el elemento completo)."""
    out, catalog = [], None
    for m in _TAG.finditer(xml):
        attrs = _attrs(m.group(2))
        if m.group(1) == "Catalog":
            catalog = attrs.get("Name")
            continue
        end = xml.find("</Algorithm>", m.end())
        if end < 0:
            raise EditorError("<Algorithm> sin cerrar")
        out.append((catalog, attrs, m.start(), end + len("</Algorithm>")))
    return out


def _find(xml, catalog, key, value):
    hits = [a for a in algorithms(xml)
            if a[0] == catalog and a[1].get(key) == value]
    if len(hits) != 1:
        raise EditorError(f"se esperaba un efecto {catalog} {key}={value}, "
                          f"hay {len(hits)}")
    return hits[0]


def controls(block):
    """[(tipo, nombre)] de las perillas, interruptores y menús."""
    return [(m.group(1), _attrs(m.group(2)).get("Name"))
            for m in re.finditer(r'<(Knob|Switch|Combox)\b([^>]*)>', block)]


def _rename_attr(tag, old, new):
    """Cambia el valor de Name en una etiqueta, conservando el formato."""
    m = re.search(r'(Name\s*=\s*")' + re.escape(old) + '"', tag)
    if not m:
        raise EditorError(f"no se encontró Name=\"{old}\"")
    return tag[:m.start()] + m.group(1) + new + '"' + tag[m.end():]


def patch_algorithms(xml, target=GATE):
    for module, index in target.slots:
        _, attrs, start, end = _find(xml, module, "Index", index)
        block = xml[start:end]
        if attrs.get("Module") != module or \
                attrs.get("Name") != target.old_name or \
                [n for _, n in controls(block)] != list(target.old_params):
            raise EditorError(f"{module} {index} no es el {target.old_name} "
                              "esperado (¿otra versión o ya modificado?)")
        head_end = _TAG.match(block).end()
        new = _rename_attr(block[:head_end], target.old_name,
                           target.new_name)
        rest = block[head_end:]
        if target.knobs is not None:
            xml = xml[:start] + new + _knob_lines(rest, target.knobs,
                                                  module) + xml[end:]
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
        raise EditorError(f"no se encontró DefaultValue=\"{old}\"")
    return tag[:m.start()] + m.group(1) + str(new) + '"' + tag[m.end():]


def _knob_lines(rest, knobs, module="FX1"):
    """Reemplaza las perillas de `rest` (el bloque sin su etiqueta de
    apertura) por `knobs`, con el formato y la sangría originales."""
    m = re.match(r'(\r\n)([ \t]*)<Knob\b', rest)
    if not m:
        raise EditorError("no se encontró la primera perilla")
    nl, indent = m.groups()
    close = rest.rindex(nl, 0, rest.index("</Algorithm>"))
    lines = []
    for k, (name, default, (lo, hi), (x, y), *kind) in enumerate(knobs):
        if kind == ["switch"]:      # como Fat y Air de Screamood
            lines.append(f'{indent}<Switch Name     ="{name}" DefaultValue='
                         f'"{default}"  ID="{k + 1}"  CenterX="{x}" '
                         f'CenterY="{y}" SizeW="67" SizeH="100" '
                         'On="Switch/switch_on.png" '
                         'Off="Switch/switch_off.png"  />')
            continue
        lines.append(f'{indent}<Knob Name     ="{name}" DefaultValue='
                     f'"{default}"  ID="{k + 1}" CenterX="{x}" CenterY="{y}" '
                     f'SizeW="83" SizeH= "83" DisplayMax="{hi:.1f}" '
                     f'DisplayMin="{lo:.1f}" Max="100.0" Min="0.0" '
                     f'Image="Knob/{module}.png" Frames="101"/>')
    return nl + nl.join(lines) + rest[close:]


def patch_descriptions(xml, target=GATE):
    for module, index in target.slots:
        _, attrs, start, end = _find(xml, module, "ID", index)
        if attrs.get("Name") != target.old_name:
            raise EditorError(f"la descripción {module} {index} no es la de "
                              f"{target.old_name} (¿otra versión o ya "
                              "modificada?)")
        block = xml[start:end]
        block = _rename_attr(block, target.old_name, target.new_name)
        block = re.sub(r'(description\s*=\s*")[^"]*"',
                       lambda m: m.group(1) + target.description + '"',
                       block, count=1)
        xml = xml[:start] + block + xml[end:]
    return xml


def thumbnail(name):
    """Ruta de la miniatura propia del efecto, o None."""
    path = os.path.join(THUMBNAILS, name + ".png")
    return path if os.path.isfile(path) else None


def _read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def build(resource, out, wave_shaper=True, fuzz=False, bazz=False,
          tone_bender=False, gate=True):
    """Escribe en `out` los archivos cambiados; devuelve sus rutas."""
    targets = tuple(t for t, on in ((GATE, gate), (WAVE_SHAPER, wave_shaper),
                                    (BAZZ, bazz), (FUZZ, fuzz),
                                    (TONE_BENDER, tone_bender)) if on)
    algorithms = _read(os.path.join(resource, ALGORITHMS))
    descriptions = _read(os.path.join(resource, DESCRIPTIONS))
    for target in targets:
        algorithms = patch_algorithms(algorithms, target)
        descriptions = patch_descriptions(descriptions, target)
    written = []
    for rel, text in ((ALGORITHMS, algorithms),
                      (DESCRIPTIONS, descriptions)):
        _write(os.path.join(out, rel), text)
        written.append(rel)
    for target in targets:
        for module, _ in target.slots:
            # La imagen se busca por nombre: la miniatura propia o, si no
            # hay, una copia de la de fábrica.
            rel = os.path.join("Image", module, target.new_name + ".png")
            src = thumbnail(target.new_name) or os.path.join(
                resource, "Image", module, target.image + ".png")
            os.makedirs(os.path.join(out, "Image", module), exist_ok=True)
            shutil.copyfile(src, os.path.join(out, rel))
            written.append(rel)
    return written


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("resource", help="carpeta Resource/Ampero del editor")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--sin-gate", action="store_true",
                    help="sin el Asym Gate")
    ap.add_argument("--sin-wave-shaper", action="store_true",
                    help="sin el Wave Shaper")
    ap.add_argument("--fuzz", action="store_true",
                    help="también el Fuzz Factory")
    ap.add_argument("--bazz", action="store_true",
                    help="también el Bazz Fuss")
    ap.add_argument("--tone-bender", action="store_true",
                    help="también el Tone Bender")
    a = ap.parse_args()
    try:
        written = build(a.resource, a.output, not a.sin_wave_shaper, a.fuzz,
                        a.bazz, a.tone_bender, not a.sin_gate)
    except (EditorError, OSError) as e:
        sys.exit(f"error: {e}")
    for rel in written:
        print(os.path.join(a.output, rel))


if __name__ == "__main__":
    main()
