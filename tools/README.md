# Herramientas

## `editor_xml.py`

Adapta los XML del Ampero Editor al Asym Gate y al wave shaper (nombres,
perillas, ayuda e imagen), y con opciones al Fuzz Factory, al Bazz Fuss y
al Tone Bender; ver `effects/gate-asimetrico/descripcion.md`,
"Ampero Editor", y `effects/wave-shaper/descripcion.md`.

## `build_firmware.py`

Genera el firmware completo del proyecto (pedal + Asym Gate + wave shaper,
y con opciones el Bazz Fuss, el Fuzz Factory y el Tone Bender) a partir
del oficial; ver el README principal y `docs/ranuras.md`. Usa
`arm_pedal.py` (umbral del pedal), `sharc_patch.relocate` (módulos del DSP
en el lugar que liberan los Sound Clone) y `arm_slots.py` (cantidad,
nombres, valores por defecto, interruptores y nombre del efecto de cada
ranura). Cada paso comprueba que los bytes que cambia sean los del V3.1.
`arm_names.py` y `arm_params.py` (las versiones en Screamood y en Sound
Clone) quedan como biblioteca: `arm_slots.py` usa sus funciones de bajo
nivel.

## Modelos de referencia

`gate_model.py` y `wave_shaper_model.py`: los efectos en Python, en float32
y con el mismo orden de operaciones que los módulos del SHARC, que tienen
que coincidir bit a bit en el simulador (`sharc_sim.py`).

`fuzz_factory_model.py`: simulación del circuito del Fuzz Factory por el
método DK (float64), validada contra ngspice; `fuzz_ref.py` genera las
referencias. `fuzz_rt_model.py`: variante en float32 con tope de
iteraciones (Fase 1, exploratoria; descartada por costo y convergencia).
`fuzz_char.py` caracteriza el circuito con ngspice para el plan B;
`fuzz_hybrid_model.py` es el modelo híbrido (filtros + recorte asimétrico
con sujeción RC y parámetros por perilla y por nivel) y `fuzz_hybrid_fit.py`
lo ajusta (`nelder_mead.py` para la respuesta AC y `fuzz_hybrid_batch.py`,
con numpy, para el núcleo). Ver `effects/fuzz-factory/spice/README.md`.
`fuzz_sharc_model.py` es el modelo híbrido en float32 con el mismo orden de
operaciones que el módulo `effects/fuzz-factory/` (tablas compactas de 8
bits, aproximaciones de log2/exp2/1/x/tanh); con `--data` genera
`ff_data.inc`. Ver `effects/fuzz-factory/descripcion.md`.

`tb_model.py`: el Tone Bender MK III (float64, trapecio a 8x), validado
contra ngspice con `tb_compare.py` (`TB_ITERS`/`TB_ITERS1` para iteraciones
fijas); `tb_rt_study.py` estudia el sobremuestreo y las iteraciones.
`tb_sharc_model.py` es la versión float32 con el mismo orden de operaciones
que el módulo `effects/tone-bender/`; con `--data` genera `tb_data.inc`.
Ver `effects/tone-bender/modelo.md`.

## `fwtool.py`

```bash
python3 tools/fwtool.py info     <firmware.bin>          # cabecera y secciones
python3 tools/fwtool.py checksum <firmware.bin> [--fix]  # verifica/corrige 0x0E
python3 tools/fwtool.py extract  <firmware.bin> <dir>    # sección ARM + RAM inicial
```

`extract` separa los dos bloques de la sección ARM (`blob1_0x0.bin`,
`blob2_0x80000000.bin`) y reproduce el `__scatterload` del arranque: copia y
descomprime (LZ de `armlink`) las regiones de datos inicializados
(`ram_0x<destino>.bin`). Las direcciones de las rutinas de copia y
descompresión son las de la V3.1; en otra versión hay que comprobarlas.

## Scripts de Ghidra (`ghidra/`)

Escritos en Java (no hay PyGhidra). Se ejecutan con
`/opt/ghidra/support/analyzeHeadless` y `-scriptPath tools/ghidra`.

Crear el proyecto ARM desde cero:

```bash
python3 tools/fwtool.py extract "<V3.1.bin>" work/arm-v3.1
G=/opt/ghidra/support/analyzeHeadless
$G work/arm-ghidra ampero_arm \
   -import work/arm-v3.1/blob2_0x80000000.bin -loader BinaryLoader \
   -loader-baseAddr 0x80000000 -processor ARM:LE:32:Cortex \
   -scriptPath tools/ghidra -preScript AddBlob1.java "$PWD/work/arm-v3.1/blob1_0x0.bin"
$G work/arm-ghidra ampero_arm -process -scriptPath tools/ghidra \
   -preScript AddRam.java "$PWD/work/arm-v3.1"
```

Consultas (añadir `-process -noanalysis -readOnly -scriptPath tools/ghidra`):

| Script | Argumentos | Qué hace |
|---|---|---|
| `AddBlob1.java` | `<blob1.bin>` | Añade el bloque 1 en `0x0` y crea `Reset_Handler` |
| `AddRam.java` | `<dir>` | Añade las regiones de RAM inicializadas y las BSS |
| `Multi.java` | `<salida.c> <dir>...` | Descompila varias funciones (con sus llamadores) |
| `Tree2.java` | `<dir> <prof> <salida.c>` | Descompila una función y sus llamadas hasta `prof` niveles (la crea si no existe) |
| `Refs.java` | `<dir>...` | Referencias y apariciones literales de cada dirección |
| `Dis2.java` | `<inicio> <fin>` | Desensambla un rango |
| `EmuNames.java` | `<salida> <parche|->` | Emula `GetParaName`, el valor por defecto (`FUN_00016790`) y el máximo (`GetParaMaxVal`) para todos los tipos, algoritmos y parámetros, opcionalmente con un parche aplicado en memoria (verificación de `arm_names.py` y `arm_params.py`) |
| `EmuPedal.java` | `<vectores> <salida> <parche> <etapas>` | Escribe el pasa-bajos y la zona muerta del pedal (`0x45AA`, `0x4AD4`; líneas "dir hex", en memoria), los desensambla y los emula con los vectores de `pedal_lpf_model.py --vectores` (comparar con `--comparar`); etapas: 2 o 4 |
| `DumpTree.java`, `DumpAt.java`, `Disasm.java` | — | Usados con el editor de Windows (`work/editor-ghidra`) |
