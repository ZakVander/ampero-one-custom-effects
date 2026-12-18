# Última versión del firmware

El binario no se versiona: es casi todo código de Hotone (ver `.gitignore`).
Lo que se versiona es cómo generarlo y su huella. `tools/tests/test_firmware_version.py`
genera el firmware y comprueba esta huella: si se cambia una modificación y no
se actualiza este archivo, las pruebas fallan.

## Contenido

| Modificación | Detalle | Documentación |
|---|---|---|
| Pedal (whammy) | Pedal de expresión interno: umbral de 16 a 4 cuentas y contador de confirmación de 256 a 64 interrupciones | `docs/arm-analysis.md`, `docs/idea-contador-pedal.md` |
| Asym Gate | Gate asimétrico en lugar de Custom Gate (FX1 11, FX2 33); Octave up y Aggressive como interruptores (Off/On) | `effects/gate-asimetrico/descripcion.md` |
| Wave Shaper | Distorsión por polinomio de grado 4 (5 taps, Gain y Pre-LP) en lugar de Behemoth M (FX1 y FX2 82) | `effects/wave-shaper/descripcion.md` |
| Bazz Fuss | Fuzz de un transistor (Gain, Volume, interruptores R1 y Transistor) en lugar de Smart Gate (FX1 9, FX2 31) | `effects/bazz-fuss/modelo.md` |
| Fuzz Factory | Fuzz de germanio de 5 perillas en lugar de Basshammer 1 (FX1 y FX2 83) | `effects/fuzz-factory/descripcion.md` |
| Tone Bender | Tone Bender MK III (variante a 4x) en lugar de Basshammer 2 (FX1 y FX2 84) | `effects/tone-bender-4x/modelo.md` |

Screamood y los Sound Clone quedan como en fábrica (`docs/ranuras.md`).

Probado en la pedalera: 2026-12-17 (los cinco efectos en FX1 y FX2,
desde la pedalera y el editor; Screamood y los Sound Clone como en
fábrica: un clon importado antes sigue en su posición). El pedal se probó
el 2026-12-05.

## Generarlo

```bash
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
    -o work/patched/ampero_cfw.bin --bazz --fuzz --tone-bender
sha256sum work/patched/ampero_cfw.bin
```

## Huella

| | Valor |
|---|---|
| Base | Ampero One V3.1 oficial |
| SHA-256 de la base | `75b8d19728dcd89e506bef6080edd6f617028e9d5478ad98099e5c08de26aea3` |
| SHA-256 del firmware | `97ca611953ad358677721774d4a55a0ba00cb2eb367e554d1d4a58819e5e0c86` |
| Checksum (byte `0x0E`) | `0x82` |
| Tamaño | 10750288 bytes |

Al actualizar: cambiar el contenido, la fecha y la huella (la prueba muestra
los valores nuevos cuando no coinciden).
