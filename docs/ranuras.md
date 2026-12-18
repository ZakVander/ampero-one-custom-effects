# Ranuras de los efectos propios

Los cinco efectos propios reemplazan efectos de fábrica de FX1 y FX2.
Screamood y los cinco Sound Clone quedan como en fábrica (antes el Asym
Gate ocupaba Screamood y los demás, Sound Clone 2 a 5).

| Efecto | Opción de build_firmware | En lugar de | FX1 | FX2 | Parámetros |
|---|---|---|---|---|---|
| Asym Gate | por defecto (`--sin-gate`) | Custom Gate | 11 | 33 | Upper, Lower, Pre-LP, Octave up*, Aggressive* |
| Wave Shaper | por defecto (`--sin-wave-shaper`) | Behemoth M | 82 | 82 | Tap −1 … Tap +1, Gain, Pre-LP |
| Bazz Fuss | `--bazz` | Smart Gate | 9 | 31 | Gain, Volume, R1*, Transistor* |
| Fuzz Factory | `--fuzz` | Basshammer 1 | 83 | 83 | Drive, Volume, Gate, Comp, Stab |
| Tone Bender | `--tone-bender` | Basshammer 2 | 84 | 84 | Tone, Volume, Fuzz |

\* Interruptores: máximo 1 y texto "Off"/"On" en la pantalla.

Por qué esas cinco: de las ranuras que propuso el usuario (Smart Gate,
Fast Gate, Custom Gate, Behemoth M, Basshammer 1 y 2), el Fast Gate tiene
un parámetro con texto propio ("Mode": I/II) que el ARM resuelve por
algoritmo y parámetro; en las otras cinco todos los parámetros que usan
los efectos son perillas comunes (el "Attack" de Behemoth M es el 8.º y el
Wave Shaper usa 7). Ninguna tiene parámetros vinculados (SyncTab).

## SHARC: dónde van los módulos

Los módulos propios (9-26 KB) no caben en el lugar de los originales de
esas ranuras (7-17 KB) y el reemplazo en el lugar no puede crecer. Los
cinco Sound Clone de cada casilla son copias idénticas de 27 472 bytes y
seguidas: `sharc_patch.share_clones` hace que Sound Clone 2-5 usen los
bytes de Sound Clone 1 (siguen funcionando igual) y deja libres ~110 KB por
casilla, donde `sharc_patch.relocate` ubica los módulos propios y cambia
el offset y el tamaño de su entrada en la tabla. Los módulos originales de
las ranuras quedan en su lugar, sin uso. El tamaño de la biblioteca no
cambia (sus dos sumas se recalculan).

El programa base pasa un contexto distinto a las ranuras de Sound Clone
(alg ≥ 86), pero los `init` de los efectos no lo usan: los módulos no
dependen de la ranura, solo de la casilla (FX1 o FX2).

## ARM (`tools/arm_slots.py`)

- Cantidad de parámetros, nombres (FX1: arreglo nuevo por `FX1_INDEX`) y
  valores por defecto (arreglos nuevos, FX1 y FX2).
- Nombres de FX2: la tabla está en la DTCM comprimida; el caso FX2 de
  GetParaName (`beq` en `0x176FA`) salta a una rutina que, para los
  algoritmos de FX2 de los efectos, devuelve el nombre del algoritmo de
  FX1 (31→9, 33→11, 82-84 igual). El `beq` alcanza ±256 bytes: la rutina
  va en los mensajes de GetParaName (`0x175E8`-`0x17690`).
- Interruptores: rutinas en las entradas de GetParaMaxVal (FX1 `0x16DBA`,
  FX2 `0x17036`; máximo 1) y del texto del valor (FX1 `0x17D80`, FX2
  `0x180C8`), que siguen el camino de Fat y Air de Screamood (lista de
  textos 0, "Off"/"On"; `FUN_0004a12c`).
- Nombre del efecto: las tablas de nombres de efectos (DTCM, `0x2000627C`
  FX1 y `0x20006AF0` FX2) solo las lee `FUN_00015a68`, y "Smart Gate" y
  "Custom Gate" son las mismas cadenas que las del bloque NR, así que no se
  editan: el caso FX1 (`0x15C38`) y FX2 (`0x15CFA`) salta a una rutina que
  devuelve el nombre propio para los algoritmos de los efectos.
- Espacio: los mensajes de aserción de las funciones de
  algorithmParaNameConstData.c (ruta del archivo y textos de las
  condiciones, ~1000 bytes en tramos de 28 a 84), que solo se pasan al
  manejador de aserciones (pantalla de error fatal).

Verificación: `tools/ghidra/EmuSlots.java` emula el ARM con el parche en
memoria; de todos los algoritmos de FX1 y FX2 (nombre del efecto, nombres,
valores por defecto, máximos, textos y vínculos), solo cambian las cinco
ranuras, con los valores esperados.

## Editor

`editor_xml.py` reemplaza en `algorithm.xml` el nombre y los controles de
las mismas ranuras (FX1 y FX2), la ayuda en `description_en.xml` y la
imagen (miniaturas de `effects/miniaturas/`). Los efectos pesados (Bazz
Fuss, Fuzz Factory y Tone Bender, ~1800-2000 ciclos por muestra cada uno)
avisan en la ayuda que, con otros efectos exigentes, la pedalera puede
sobrecargarse.
