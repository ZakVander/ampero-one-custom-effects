# Wave shaper

> **Ranura actual:** en lugar de Behemoth M (FX1 82, FX2 82); ver `docs/ranuras.md`. Lo que este documento dice de Screamood o de Sound Clone es de la versión anterior.

Distorsión por función de transferencia: cada muestra se mapea con un
polinomio de grado 4 que pasa por 5 puntos ajustables. Va en la ranura
**Sound Clone 5** de FX1 y FX2 (algoritmo 90), así que no reemplaza ningún
efecto de fábrica (ver `docs/sound-clone.md`).

Idea y prototipo: `wave_shaper.m` (Octave), con esta descripción:

> El efecto básicamente toma cada muestra de entrada y la mapea a nuevos
> valores utilizando un polinomio de cuarto orden. Se utilizan 5 pares
> ordenados para calcular el polinomio con la forma (x, tap_i). Quiero que
> el efecto en la pedalera tenga 5 perillas para mover el valor de los 5
> taps normalizados a la amplitud máxima alcanzable: quiero que varíen
> entre -1 y 1.

## Cadena

```
x[n] → Pre-LP → × Gain → p(u) → recorte a [−1, 1] → × 1/√Gain → HPF de DC → y[n]
```

- **Pre-LP** y **HPF de DC**: los mismos del gate asimétrico (Butterworth
  de 2.º orden de 1 a 20 kHz con escala logarítmica, y bloqueador de DC a
  10 Hz; ver `effects/gate-asimetrico/descripcion.md`). El código es el
  mismo (`effects/common/`) y la tabla de coeficientes también.
- **Gain**: ganancia de entrada antes del polinomio. Una guitarra tiene
  picos de 0.1 a 0.3: sin ganancia solo se usaría el tramo central de la
  curva.
- **Recorte**: la salida del polinomio se limita a [−1, 1] (los límites de
  la pedalera), como en el prototipo.
- **Compensación de salida 1/√Gain**: compensa a medias el aumento de
  volumen (−7 dB con Gain = 5). Con señales pequeñas la curva es casi
  recta y la salida crece con Gain; saturando, el recorte ya la limita y
  lo que sube es el volumen percibido: 1/Gain compensaría de más y la
  distorsión fuerte sonaría mucho más baja que el sonido limpio. El SHARC
  no tiene raíz cuadrada: va en una tabla de 256 valores
  (`comp_table.inc`, generada por el modelo).
- **HPF de DC**: las potencias pares (u², u⁴) y el tap central generan un
  nivel de continua; sin el filtro se oiría un golpe al encender el efecto
  y se desplazaría la entrada de los efectos siguientes.

## Controles

7 perillas de 0 a 100 en la pedalera; el DSP recibe 0-255 (el ARM trunca
`v·255/100`: 0, 25, 50, 75 y 100 dan 0, 63, 127, 191 y 255).

| # | Nombre | Rango | Mapeo en el DSP (v = 0-255) | Por defecto |
|---|---|---|---|---|
| 1-5 | Tap -1, Tap -0.5, Tap 0, Tap +0.5, Tap +1 | −1 a 1 | `t = (v − 127) / 128`, y `v = 0` da −1 | 0, 25, 50, 75, 100 |
| 6 | Gain | 1 a 5 (lineal) | `g = 1 + v · 4/255`; a la salida, `1/√g` | 0 (×1) |
| 7 | Pre-LP | 1 a 20 kHz | fila `v` de la tabla del gate | 100 (20 kHz) |

- Con el mapeo de los taps, las perillas en 0, 25, 50, 75 y 100 dan
  **exactamente** −1, −0.5, 0, 0.5 y 1 (en el resto de las posiciones la
  diferencia con `−1 + v/50` es de 0.008 como mucho).
- Los valores por defecto dan la **identidad**: `p(u) = u` exacta y
  ganancia 1; solo actúan el Pre-LP a 20 kHz y el HPF de DC.

## El polinomio

Los puntos están fijos en `x = −1, −0.5, 0, 0.5, 1`, así que no hace falta
resolver `polyfit` en la pedalera: los coeficientes son una combinación
lineal fija de los taps (interpolación de Lagrange, resuelta una vez):

```
d40 = t4 − t0,  d31 = t3 − t1,  s04 = t0 + t4,  s13 = t1 + t3

c0 = t2
c1 = (8·d31 − d40) / 6
c2 = (16·s13 − s04 − 30·t2) / 6
c3 = (4·d40 − 8·d31) / 6
c4 = (4·s04 − 16·s13 + 24·t2) / 6

p(u) = (((c4·u + c3)·u + c2)·u + c1)·u + c0      (Horner)
```

- Los coeficientes se calculan **una vez por bloque**; por muestra quedan
  4 multiplicaciones y 4 sumas, más el recorte (`MAX`/`MIN`).
- Los taps son múltiplos de 1/128 y los numeradores son exactos en float32:
  solo se redondea la multiplicación por 1/6. Con los taps por defecto da
  `c1 = 1` y el resto 0, exactos.
- Con 5 puntos, `polyfit` de Octave da el mismo polinomio (es el único de
  grado 4 que pasa por ellos). La prueba lo compara con la solución exacta
  en fracciones, incluido el ejemplo de `wave_shaper.m`.

## Aliasing

Un polinomio de grado 4 genera armónicos hasta 4 veces la frecuencia de
entrada: lo que pase de unos 5.5 kHz se refleja (a 44.1 kHz) como
frecuencias no armónicas. El Pre-LP permite recortarlo; la solución
completa sería sobremuestrear, mucho más cara.

## Implementación

| Archivo | Contenido |
|---|---|
| `ws_core.inc` | Código común (init, process, datos) |
| `ws_fx1.asm`, `ws_fx2.asm` | Direcciones de cada casilla (las mismas del gate) |
| `comp_table.inc` | Tabla de 1/√Gain (`tools/wave_shaper_model.py --table`) |
| `../common/*.inc` | Pre-LP, elección de su fila y HPF de DC (compartidos con el gate) |
| `wave_shaper.m` | Prototipo original en Octave |
| `tools/wave_shaper_model.py` | Modelo de referencia (float32, mismo orden de operaciones) |

- El módulo ocupa 10640 de los 27472 bytes de la ranura.
- Contrato y registros: los del gate. Solo usa registros temporales del
  ABI; R4 y R8 se guardan en memoria mientras se calculan las constantes.

## Integración en el ARM

Sound Clone 5 tiene 5 parámetros; el wave shaper necesita 7
(`tools/arm_params.py`). Verificado emulando el ARM en Ghidra:

- Al elegir un efecto, el ARM recorre los parámetros según una tabla de
  cantidad (un byte por algoritmo), tiene lugar para 15 por bloque y
  siempre envía 15 al DSP. Con la cantidad en 7, los parámetros 6 y 7 se
  cargan, se envían y se convierten a 0-255 como los demás, con rango
  0-100 (`GetParaMaxVal`).
- Las tablas de nombres y de valores por defecto de Sound Clone 1-5 eran 5
  copias idénticas y contiguas. Sound Clone 1-4 pasan a compartir la de
  Sound Clone 1, y en el lugar de las otras van los 7 nombres y los 7
  valores de la ranura 90 (FX1 y FX2).
- La rutina de nombres de FX2 (`arm_names.py`) toma los nombres de la
  ranura 90 de la tabla de FX1, igual que los del gate.
- **Parámetros vinculados** (`SyncTab.c`, `FUN_0001B3F8`): al mover un
  parámetro, el ARM busca otros vinculados a él (como Rate y Sync en
  Crier) en un arreglo de un byte por parámetro: 0 = sin vínculo, `n` =
  vinculado al parámetro `n − 1`. Los punteros a esos arreglos están en la
  DTCM, comprimida (no se pueden cambiar), pero los arreglos están en la
  zona editable. El de Sound Clone 5 tiene 5 bytes: el 6.º y el 7.º se
  leían de lo que sigue, y el 7.º (`0x64`) vinculaba el Pre-LP con el
  parámetro 99. Se ponen en 0 (ver "Primera prueba").
- El nombre del efecto reemplaza las cadenas "Sound Clone 5" de FX1 y FX2.

Emulación (`tools/ghidra/EmuNames.java`: nombre, valor por defecto y
máximo de todos los parámetros de todos los bloques, y los vínculos de
cada efecto): solo cambian FX1 90 y FX2 90 (y, del gate, sus nombres y el
Pre-LP por defecto en 100). La emulación reproduce el error de la primera
prueba (vínculo `6->99` en FX1 90 y FX2 90) y confirma la corrección.

## Ampero Editor

`tools/editor_xml.py` cambia la entrada `Index` 90 de FX1 y FX2: nombre,
7 perillas (disposición de Squeezer, otro efecto de 7 perillas), ayuda en
inglés e imagen (por ahora la de Screamood). El editor solo muestra
enteros (probado: con −1.0 a 1.0 solo se veía −1, 0 y 1), así que la escala
mostrada (`DisplayMin`/`DisplayMax`) es: taps de −100 a 100 (% de la escala
completa), Gain de 10 a 50 (décimas: ×1.0 a ×5.0) y el Pre-LP de 0 a 100.
El valor real va de 0 a 100 (`Min`/`Max`, como la perilla "Fine" de los
efectos de fábrica): sin `Min`/`Max` el editor tomaba la escala mostrada
como valor real y solo permitía −1, 0 y 1.

## Limitaciones

- La pantalla de la pedalera muestra los 7 parámetros de 0 a 100: los
  efectos de FX1 y FX2 no tienen un formato de frecuencia o de rango
  propio, y agregarlo requiere código nuevo en el ARM.
- Si se importa un clon en la posición 5, la pantalla muestra su nombre (el
  sonido sigue siendo el del wave shaper). Los presets que usaban Sound
  Clone 5 pasan a usar el wave shaper.

## Pruebas

- `tools/tests/test_wave_shaper_model.py`: mapeo de las perillas (contra
  la conversión del ARM), coeficientes contra la interpolación exacta,
  identidad, recorte, DC.
- `tools/tests/test_effects.py`: el módulo en el simulador, bit a bit
  contra el modelo (constantes del bloque, combinaciones de perillas,
  cambios entre bloques, encendido, bloques irregulares, recorte), en FX1
  y FX2.
- `tools/tests/test_arm_params.py`, `test_arm_names.py`,
  `test_build_firmware.py` y `test_editor_xml.py`: solo cambian los bytes
  esperados del firmware y del editor.

## Primera prueba (2026-12-05)

Firmware con checksum `0x6B`: el efecto funcionaba en la pedalera, pero al
mover el Pre-LP apareció "Record the error and restart": aserción
`ParaNum <= GetPareNum(algorType, algor)`, línea 80 de
`algorithmParaNameConstData.c` (`FUN_000201EC`, la conversión a 0-255,
llamada para el parámetro vinculado 99). Causa: la tabla de vínculos
(arriba). En el editor, los taps y Gain solo tomaban −1, 0 y 1 (faltaban
`Min`/`Max`). Se agregó además la compensación 1/√Gain.

## Resultado (2026-12-05)

Firmware `0x2F` y editor con la escala en enteros: las 7 perillas
funcionan en FX1 y FX2, desde la pedalera y desde el editor; los 7 valores
se guardan en un preset y se conservan al cambiar de preset y tras
desconectar la alimentación.

