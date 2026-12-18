#!/usr/bin/env python3
"""Firmware completo del proyecto a partir del oficial (V3.1).

Aplica, en orden:
1. Pedal (whammy): umbral del pedal de expresión interno de 16 a 4 cuentas
   y contador de confirmación de 255 a 63 interrupciones (arm_pedal.py).
2. Efectos propios en ranuras normales de FX1 y FX2, en lugar de efectos
   de fábrica (Screamood y los Sound Clone quedan como en fábrica):

   | Efecto | Opción | En lugar de | FX1 | FX2 |
   |---|---|---|---|---|
   | Asym Gate | (por defecto; --sin-gate) | Custom Gate | 11 | 33 |
   | Wave Shaper | (por defecto; --sin-wave-shaper) | Behemoth M | 82 | 82 |
   | Bazz Fuss | --bazz | Smart Gate | 9 | 31 |
   | Fuzz Factory | --fuzz | Basshammer 1 | 83 | 83 |
   | Tone Bender | --tone-bender | Basshammer 2 | 84 | 84 |

   Módulos del SHARC (sharc_patch.relocate): Sound Clone 2-5 pasan a usar
   los bytes de Sound Clone 1 (son idénticos) y los módulos propios van en
   el lugar que liberan, porque no caben en el de los originales. ARM
   (arm_slots.py): cantidad, nombres, valores por defecto, interruptores
   (Octave up y Aggressive del gate, R1 y Transistor del Bazz Fuss:
   máximo 1, "Off"/"On") y nombre del efecto, en FX1 y FX2.

Documentación de cada efecto: effects/gate-asimetrico/descripcion.md,
effects/wave-shaper/descripcion.md, effects/bazz-fuss/modelo.md,
effects/fuzz-factory/descripcion.md y effects/tone-bender-4x/modelo.md (la
variante a 4x; la de 8x, effects/tone-bender/, queda como referencia).

Con --carga se instala además el módulo de carga en Sound Clone 4 de FX1
(alg. 89), para medir los ciclos libres del SHARC (effects/cpu-load/).

Con --pedal-contador N y --pedal-cuentas N se generan variantes de prueba
con otro contador de confirmación (255 = el original) o con otro umbral
del pedal (2, 4, 8 o 16 cuentas; 16 = el original). Con --pedal-lpf, el
paso 1 es en cambio el pasa-bajos con una zona muerta de D cuentas
sin contador (--pedal-zona D, por defecto 3; --pedal-filtro, por defecto
dos secciones de 2.º orden en cascada a ~3.5 Hz; docs/pedal-lpf.md).

Cada paso comprueba que los bytes que cambia sean los del firmware oficial.

Uso:
  build_firmware.py "Ampero One_firmware_V3.1.bin" -o ampero_cfw.bin
  build_firmware.py ... --sin-pedal | --sin-gate | --sin-wave-shaper
  build_firmware.py ... --bazz --fuzz --tone-bender
  build_firmware.py ... --pedal-contador 63 | --pedal-cuentas 4
  build_firmware.py ... --pedal-lpf [--pedal-zona 4] [--pedal-filtro 2o-4hz]
  build_firmware.py ... --carga
"""

import argparse
import os
import sys

import arm_pedal
import arm_slots
import pedal_lpf_model as lpf
import sharc_patch as patch
import wave_shaper_model
from sharc_encode import AsmError

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def _modules(folder, fx1, fx2, prefix):
    d = os.path.join(ROOT, "effects", folder)
    return (("FX1", fx1, os.path.join(d, prefix + "_fx1.asm")),
            ("FX2", fx2, os.path.join(d, prefix + "_fx2.asm")))


# Ranuras (algoritmo de FX1, de FX2) y lo que reemplazan.
GATE_SLOT, GATE_REPLACES = (11, 33), "Custom Gate"
WS_SLOT, WS_REPLACES = (82, 82), "Behemoth M"
BZ_SLOT, BZ_REPLACES = (9, 31), "Smart Gate"
FF_SLOT, FF_REPLACES = (83, 83), "Basshammer 1"
TB_SLOT, TB_REPLACES = (84, 84), "Basshammer 2"

GATE_MODULES = _modules("gate-asimetrico", *GATE_SLOT, "gate")
GATE_EFFECT = "Asym Gate"
GATE_PARAMS = ("Upper", "Lower", "Pre-LP", "Octave up", "Aggressive")
GATE_DEFAULTS = (40, 80, 100, 0, 1)      # los de Screamood, Pre-LP en 100
GATE_SWITCHES = (3, 4)
WS_MODULES = _modules("wave-shaper", *WS_SLOT, "ws")
WS_EFFECT = "Wave Shaper"
WS_PARAMS = ("Tap -1", "Tap -0.5", "Tap 0", "Tap +0.5", "Tap +1", "Gain",
             "Pre-LP")
BZ_MODULES = _modules("bazz-fuss", *BZ_SLOT, "bz")
BZ_EFFECT = "Bazz Fuss"
BZ_PARAMS = ("Gain", "Volume", "R1", "Transistor")
BZ_DEFAULTS = (50, 50, 0, 0)    # interruptores en 10 kΩ y MPSA13
BZ_SWITCHES = (2, 3)            # R1 (off 10 kΩ, on 100 kΩ), Transistor
                                # (off MPSA13, on 2N3904)
FF_MODULES = _modules("fuzz-factory", *FF_SLOT, "ff")
FF_EFFECT = "Fuzz Factory"
FF_PARAMS = ("Drive", "Volume", "Gate", "Comp", "Stab")
FF_DEFAULTS = (50, 50, 50, 50, 100)     # Stab a la derecha: no oscila
TB_MODULES = _modules("tone-bender-4x", *TB_SLOT, "tb4")
TB_EFFECT = "Tone Bender"
TB_PARAMS = ("Tone", "Volume", "Fuzz")  # tb_sharc_model.P_*
TB_DEFAULTS = (50, 50, 50)
CPU_LOAD_MODULE = (("FX1", 89, os.path.join(ROOT, "effects", "cpu-load",
                                             "carga.asm")),)   # Sound Clone 4
# Probado en la pedalera: estable con el pedal quieto y con menos latencia
# que el original. Con 2-16 cuentas y contador 15, Position oscilaba en
# posiciones medias (docs/idea-contador-pedal.md).
PEDAL_COUNTS = 4
PEDAL_CONFIRM = 63


def effects(gate=True, wave_shaper=True, bazz=False, fuzz=False,
            tone_bender=False):
    """[(arm_slots.Effect, módulos)] de los efectos elegidos."""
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
    return out


def _sources(modules):
    out = []
    for slot, alg, path in modules:
        with open(path, encoding="utf-8") as f:
            out.append((slot, alg, f.read(), path))
    return out


def build(fw, pedal=True, gate=True, wave_shaper=True, confirm=None,
          counts=None, lowpass=False, deadband=None, lpf_filter=None,
          cpu_load=False, fuzz=False, bazz=False, tone_bender=False):
    """Aplica las modificaciones elegidas; devuelve el firmware nuevo.
    confirm: contador de confirmación del pedal (None = PEDAL_CONFIRM).
    counts: umbral del pedal en cuentas (None = PEDAL_COUNTS).
    lowpass: pasa-bajos en lugar de umbral y contador.
    deadband: zona muerta del pasa-bajos en cuentas (None = la del
    modelo, pedal_lpf_model.DEADBAND).
    lpf_filter: nombre del filtro en pedal_lpf_model.FILTERS (None = el
    del modelo, pedal_lpf_model.FILTER).
    cpu_load: instala el módulo de carga en Sound Clone 4 de FX1.
    gate, wave_shaper, bazz, fuzz, tone_bender: los efectos propios."""
    if (confirm is not None or counts is not None or lowpass) and not pedal:
        raise AsmError("las variantes del pedal requieren el parche del "
                       "pedal")
    if lowpass and (confirm is not None or counts is not None):
        raise AsmError("el pasa-bajos reemplaza al umbral y al contador")
    if (deadband is not None or lpf_filter is not None) and not lowpass:
        raise AsmError("la zona muerta y el filtro son parte del pasa-bajos")
    if lpf_filter is not None and lpf_filter not in lpf.FILTERS:
        raise AsmError(f"filtro inválido: {lpf_filter} (válidos: "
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
    chosen = effects(gate, wave_shaper, bazz, fuzz, tone_bender)
    modules = [m for _, mods in chosen for m in mods]
    if cpu_load:
        modules += list(CPU_LOAD_MODULE)
    if modules:
        fw, _ = patch.relocate(fw, _sources(modules))
    if chosen:
        fw = arm_slots.install(fw, [e for e, _ in chosen])
    return fw


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("firmware", help="firmware oficial V3.1")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--sin-pedal", action="store_true",
                    help="no cambiar el umbral del pedal")
    ap.add_argument("--sin-gate", action="store_true",
                    help="no instalar el Asym Gate")
    ap.add_argument("--pedal-contador", type=int, metavar="N",
                    help="variante de prueba: contador de confirmación del "
                         f"pedal (por defecto {PEDAL_CONFIRM}, original 255)")
    ap.add_argument("--pedal-cuentas", type=int, metavar="N",
                    help="variante de prueba: umbral del pedal en cuentas "
                         f"(por defecto {PEDAL_COUNTS}, original 16)")
    ap.add_argument("--pedal-lpf", action="store_true",
                    help="variante de prueba: pasa-bajos con zona "
                         "muerta en lugar del umbral y el contador")
    ap.add_argument("--pedal-zona", type=int, metavar="D",
                    help="zona muerta del pasa-bajos en cuentas (por "
                         f"defecto {lpf.DEADBAND})")
    ap.add_argument("--pedal-filtro", choices=sorted(lpf.FILTERS),
                    help="filtro del pasa-bajos (por defecto "
                         f"{lpf.FILTER})")
    ap.add_argument("--sin-wave-shaper", action="store_true",
                    help="no instalar el Wave Shaper")
    ap.add_argument("--carga", action="store_true",
                    help="instalar el módulo de carga en Sound Clone 4 de FX1")
    ap.add_argument("--fuzz", action="store_true",
                    help=f"instalar el Fuzz Factory (en lugar de {FF_REPLACES})")
    ap.add_argument("--bazz", action="store_true",
                    help=f"instalar el Bazz Fuss (en lugar de {BZ_REPLACES})")
    ap.add_argument("--tone-bender", action="store_true",
                    help=f"instalar el Tone Bender (en lugar de {TB_REPLACES})")
    a = ap.parse_args()
    with open(a.firmware, "rb") as f:
        fw = f.read()
    try:
        new = build(fw, pedal=not a.sin_pedal, gate=not a.sin_gate,
                    wave_shaper=not a.sin_wave_shaper,
                    confirm=a.pedal_contador, counts=a.pedal_cuentas,
                    lowpass=a.pedal_lpf, deadband=a.pedal_zona,
                    lpf_filter=a.pedal_filtro, cpu_load=a.carga,
                    fuzz=a.fuzz, bazz=a.bazz, tone_bender=a.tone_bender)
    except AsmError as e:
        sys.exit(f"error: {e}")
    with open(a.output, "wb") as f:
        f.write(new)
    mods = [m for m, on in (("pedal", not a.sin_pedal),
                            (f"contador {a.pedal_contador}",
                             a.pedal_contador is not None),
                            (f"umbral {a.pedal_cuentas}",
                             a.pedal_cuentas is not None),
                            ("pasa-bajos", a.pedal_lpf),
                            (f"zona {a.pedal_zona}",
                             a.pedal_zona is not None),
                            (f"filtro {a.pedal_filtro}",
                             a.pedal_filtro is not None),
                            ("gate", not a.sin_gate),
                            ("wave shaper", not a.sin_wave_shaper),
                            ("carga", a.carga),
                            ("fuzz", a.fuzz),
                            ("bazz fuss", a.bazz),
                            ("tone bender", a.tone_bender)) if on]
    print(f"{a.output}: {', '.join(mods) or 'sin cambios'}, "
          f"checksum 0x{new[patch.CHECKSUM_OFFSET]:02X}")


if __name__ == "__main__":
    main()
