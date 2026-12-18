# Ampero One DSP SDK

Herramientas y efectos de ejemplo para crear firmware custom para la Hotone
Ampero One: ensamblador y cargador para el DSP SHARC, parches del ARM,
generador del firmware, adaptación del Ampero Editor, modelos de referencia
(Python y SPICE) y pruebas. Sirve como base para escribir efectos propios.

> **Aviso.** Proyecto independiente, sin relación con Hotone ni respaldado
> por Hotone; "Hotone" y "Ampero" son marcas de sus dueños. Este repositorio
> no incluye ningún archivo de Hotone: las herramientas parchean el firmware
> oficial V3.1, que cada quien debe obtener de Hotone. Flashear firmware
> modificado puede dejar la pedalera inutilizable y anular la garantía:
> hazlo bajo tu propio riesgo. El software se entrega sin garantía (ver
> `LICENSE`).

## Firmware completo

Las modificaciones probadas en la pedalera, aplicadas sobre el firmware
oficial V3.1:

| Modificación | Qué hace | Documentación |
|---|---|---|
| Pedal (whammy) | El pedal de expresión interno informa cambios de 4 cuentas en vez de 16 y los confirma 4 veces más rápido: el Classic PS se mueve de forma más continua y con menos latencia, sin oscilar con el pedal quieto | `docs/arm-analysis.md`, `docs/idea-contador-pedal.md` |
| Asym Gate | Gate asimétrico con Octave up, en lugar de Custom Gate (FX1 y FX2) | `effects/gate-asimetrico/descripcion.md` |
| Wave Shaper | Distorsión con una curva de 5 puntos ajustables, Gain y Pre-LP, en lugar de Behemoth M | `effects/wave-shaper/descripcion.md` |
| Bazz Fuss (`--bazz`) | Fuzz de un transistor, en lugar de Smart Gate | `effects/bazz-fuss/modelo.md` |
| Fuzz Factory (`--fuzz`) | Fuzz de germanio de 5 perillas, en lugar de Basshammer 1 | `effects/fuzz-factory/descripcion.md` |
| Tone Bender (`--tone-bender`) | Tone Bender MK III, en lugar de Basshammer 2 | `effects/tone-bender-4x/modelo.md` |

Screamood y los Sound Clone quedan como en fábrica. Ranuras y cómo se
instalan: `docs/ranuras.md`.

```bash
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
    -o work/patched/ampero_cfw.bin --bazz --fuzz --tone-bender
python3 -B tools/editor_xml.py <Resource/Ampero del editor> \
    -o work/editor --bazz --fuzz --tone-bender   # para el Ampero Editor
```

La última versión probada y su huella (SHA-256, checksum) están en
`firmware/ULTIMA_VERSION.md`; una prueba verifica que siga al día.

Cómo flashear y cómo recuperar la pedalera: `docs/recovery.md`.

## Ramas
- `main`: versiones estables.
- `develop`: integración.
- `feature/*`: trabajo en curso; salen de `develop` y se integran a ella.

Los binarios oficiales de Hotone se guardan en `firmware/original/` y no se
versionan.
