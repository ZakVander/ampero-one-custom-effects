# Gate asimétrico

> **Ranura actual:** en lugar de Custom Gate (FX1 11, FX2 33); ver `docs/ranuras.md`. Lo que este documento dice de Screamood o de Sound Clone es de la versión anterior.

Efecto tipo noise gate con dos umbrales que se ajustan por separado. Separa la
parte de la entrada que está por encima del umbral superior (`th_1`, positivo)
y la parte que está por debajo del umbral inferior (`th_2`, negativo). Lo que
queda entre ambos umbrales se descarta.

Prototipo en Octave: `gate_asimetrico.m` (todavía no incluye el Pre-Lowpass y
usa 48 kHz). Implementación en la pedalera: módulo del SHARC que reemplaza a
Screamood en FX1 (alg. 33) y en FX2 (alg. 4), con el nombre **Asym Gate**;
ver "Implementación en la Ampero One".

## Cadena de procesamiento

```
x[n] → Pre-Lowpass → separación por umbrales → combinación (según Octave up) → HPF de DC → y[n]
```

1. **Pre-Lowpass:** limita el contenido agudo que llega al efecto.
2. **Separación por umbrales**, muestra por muestra (comparación estricta,
   como en el prototipo):
   - `y1` = parte por encima de `th_1`
   - `y2` = parte por debajo de `th_2`
   - entre `th_2` y `th_1` (incluidos): ambas valen 0
3. **Combinación** según el interruptor Octave up:
   - **Off (gate):** `y = y1 + y2` (gate común)
   - **On (octava):** `y = y1 − y2`. Invierte la parte negativa y la suma a la
     positiva, lo que se parece a duplicar la frecuencia de lo que se escucha
     (subir una octava).
4. **HPF de DC:** quita el nivel de continua que deja la combinación (ver
   abajo). Es fijo, no tiene control.

Casos de referencia (con el Pre-Lowpass al máximo y antes del HPF de DC):
con umbrales en 0, **Octave up en Off es la identidad** (`y = x`) y **en On
es la rectificación de onda completa** (`y = |x|`), con Aggressive en On o en
Off.

## Controles

| Control | Tipo | Rango | Descripción |
|---|---|---|---|
| Octave up | Interruptor | On / Off | Off: gate común; On: octava arriba |
| Aggressive | Interruptor | On / Off | Si se restan o no los umbrales (ver abajo) |
| Upper threshold | Perilla | 0 a 1 | Magnitud de `th_1` |
| Lower threshold | Perilla | 0 a 1 | Magnitud de `th_2` (se aplica como `−valor`) |
| Pre-Lowpass | Perilla | 1 kHz a 20 kHz | Frecuencia de corte del filtro previo |

### Umbrales

- Normalizados a la escala completa: 1 equivale a 0 dBFS. En la pedalera las
  muestras son float en ±1.0 (el Custom Gate original compara `|x|` con
  `10^(dB/20)` y su umbral máximo es 1.0), así que el umbral se usa
  directamente.
- **Curva cúbica:** `th = p³`, con `p ∈ [0, 1]` la posición de la
  perilla. Una guitarra tiene picos de ~0.1–0.3, y con una curva lineal solo
  se usaría el primer tramo de la perilla. La cúbica da todavía más
  resolución en los umbrales bajos que la cuadrática (la primera versión):

  | Perilla | 10 % | 30 % | 50 % | 70 % | 100 % |
  |---|---|---|---|---|---|
  | Umbral | 0.001 | 0.027 | 0.125 | 0.343 | 1.0 |
  | dBFS | −60 | −31 | −18 | −9 | 0 |

  En 0 vale exactamente 0, lo que permite la prueba de identidad.

### Aggressive

- **Off:** se restan los umbrales: `y1 = x − th_1` y `y2 = x − th_2`. La salida
  es continua (vale 0 justo en el umbral) y reduce el aliasing, aunque no lo
  elimina: queda un quiebre de pendiente en el umbral.
- **On:** la muestra pasa tal cual (`y1 = x`, `y2 = x`). La salida salta de 0
  al valor del umbral, lo que da un sonido más áspero y más aliasing.

### Pre-Lowpass

- Butterworth paso bajo de 2.º orden (IIR, un biquad), ganancia DC = 1.
- No es de fase lineal a propósito: un FIR de fase lineal con corte bajo
  necesita cientos de coeficientes (varios ms de latencia) y recalcularlos
  todos al mover la perilla.
- Escala logarítmica: `fc = 1000 · 20^p` Hz, con `p ∈ [0, 1]` la posición
  de la perilla.
- Diseño por transformación bilineal con **predeformación** de `fc`, para que
  el corte sea correcto cerca de Nyquist (20 kHz frente a 22.05 kHz):

  ```
  K = tan(π · fc / fs),  D = 1 + √2·K + K²
  b0 = b2 = K² / D,  b1 = 2·b0
  a1 = 2·(K² − 1) / D,  a2 = (1 − √2·K + K²) / D
  y[n] = b0·x[n] + b1·x[n−1] + b2·x[n−2] − a1·y[n−1] − a2·y[n−2]
  ```

  (Convención de signos: `a1` y `a2` se **restan**.)
- Valor por defecto: 20 kHz (prácticamente sin efecto audible).
- Función: control de tono y de seguimiento. Al resaltar la fundamental, la
  octava sale más clara y con menos intermodulación en acordes. Ayuda poco
  contra el aliasing, porque este lo genera la no linealidad misma.

### HPF de DC

- **Por qué hace falta:**
  - Con **Octave up en On**, `y1 − y2` nunca es negativa (es como un rectificador
    de onda completa fuera de la zona muerta), así que tiene un valor medio
    positivo.
  - Con **Octave up en Off**, si los umbrales son distintos (`th_1 ≠ |th_2|`), los
    semiciclos que pasan no son simétricos y también queda un valor medio.
  - Ese nivel sigue a la envolvente de la señal: sube al tocar y baja al
    apagarse la nota. Sin filtrarlo, los efectos siguientes de la cadena
    reciben un desplazamiento que cambia en el tiempo (golpes graves al
    atacar, menos margen antes de saturar).
- **Diseño:** bloqueador de DC de 1.er orden, a la salida y en ambos modos:
  `y[n] = x[n] − x[n−1] + R · y[n−1]`, con `R = 1 − 2π · fc / fs`.
- **Corte fijo:** `fc = 10 Hz` (`R ≈ 0.998575` a 44.1 kHz). Está muy por
  debajo de la nota más grave de la guitarra (82 Hz), así que no cambia el
  tono: en 82 Hz atenúa `82/√(82² + 10²) ≈ 0.993` (−0.06 dB). Con 20 Hz
  serían −0.25 dB; se eligió 10 Hz para que la atenuación sea despreciable.
- Lo que varía más lento que ~10 Hz (la parte estable de la envolvente) se
  elimina. Contrapartida de bajar el corte: el DC tarda más en irse
  (constante de tiempo `1/(2π·fc)` ≈ 16 ms, unas 700 muestras), así que los
  transitorios de ataque dejan una cola algo más larga, todavía corta.

## Implementación en la Ampero One

Módulo del SHARC en ensamblador (140 instrucciones, más la tabla
`lp_table.inc`) que reemplaza a Screamood en las dos casillas:

| Archivo | Contenido |
|---|---|
| `gate_core.inc` | Código y datos comunes |
| `gate_fx1.asm` | Direcciones de FX1 (código `0xAC262`, punteros `0xB2000`, datos `0xC0000`) e `.include "gate_core.inc"`; reemplaza a FX1 33 |
| `gate_fx2.asm` | Ídem para FX2 (`0xAD7B7`, `0xB4000`, `0xC1000`); reemplaza a FX2 4 (FX2 numera los algoritmos en otro orden) |

Cada casilla tiene su propio módulo en el DSP, con su propio estado: se
puede usar el gate en FX1 y en FX2 a la vez. Ya no queda Screamood en la
pedalera. El contrato del módulo, los resultados de las pruebas previas y
las herramientas están en `docs/custom-effects.md`.

Firmware completo (las dos casillas y los nombres en la pantalla):

```
G=effects/gate-asimetrico
python3 -B tools/sharc_patch.py firmware.bin FX1 33 $G/gate_fx1.asm \
    -o work/patched/gate_fx1.bin
python3 -B tools/sharc_patch.py work/patched/gate_fx1.bin FX2 4 \
    $G/gate_fx2.asm -o work/patched/gate_fx1_fx2.bin
python3 -B tools/arm_names.py work/patched/gate_fx1_fx2.bin \
    Upper Lower Pre-LP "Octave up" Aggressive --effect "Asym Gate" \
    -o work/patched/asym_gate.bin
```

Detalles de la implementación:

- Solo usa registros temporales del ABI; el estado y las constantes del
  bloque viven en memoria (`0xC0000`) y se cargan en cada muestra (unas 45
  instrucciones por muestra).
- Constantes del bloque: `th_1`, `−th_2`, lo que se resta en cada rama
  (`th` o 0 según Aggressive), el signo de la rama inferior (±1 según
  Octave up) y la fila de coeficientes elegida.
- La separación no tiene saltos: se calculan los candidatos superior
  (`lp − sub1`) e inferior (`signo · (lp + sub2)`) y se elige con `COMP` y
  asignaciones condicionales. Es equivalente al modelo: restar o sumar 0 y
  multiplicar por −1 son exactos.
- La tabla (`lp_table.inc`) es un archivo generado que está en el repo; una
  prueba verifica que coincide con `gate_model.py --table`.

### Datos de la plataforma

- **fs = 44 100 Hz** (no 48 kHz).
- Buffer de floats en pares `(x0, x1)`; se oye la posición 0. El efecto lee
  `x0` y escribe el resultado en **las dos** posiciones, como los módulos
  originales (por si un bloque posterior lee `x1`).
- Los parámetros llegan como enteros: las perillas de 0 a 255 (el ARM
  convierte el 0–100 de la pantalla) y los interruptores como 0 / distinto
  de 0. Se usa `p = valor / 255`.
- Con el efecto apagado, `process` no toca el buffer.

### Controles de Screamood

En la pantalla, el efecto se llama **Asym Gate** y sus parámetros tienen
los nombres nuevos, en FX1 y en FX2 (`tools/arm_names.py`). Para que el
Ampero Editor también los muestre, ver "Ampero Editor" más abajo:

| Screamood | Índice | Gate asimétrico |
|---|---|---|
| Gain → **Upper** | 0 | Upper threshold: `th_1 = p³` |
| Tone → **Lower** | 1 | Lower threshold: `th_2 = −p³` |
| Volume → **Pre-LP** | 2 | Pre-Lowpass: `fc = 1000 · 20^p` |
| Fat → **Octave up** | 3 | Off = gate común, On = octava |
| Air → **Aggressive** | 4 | Off / On |

Los valores por defecto son los que tenga Screamood en el preset, no los de
esta descripción.

### Ampero Editor

El editor (V1.6.0) lee los efectos de XML en su carpeta de instalación, no
del ejecutable. `tools/editor_xml.py` genera los archivos cambiados a partir
de los del instalador (no se versionan: son de Hotone):

```
python3 -B tools/editor_xml.py work/editor/nsis/Resource/Ampero \
    -o work/editor-asym-gate
```

| Archivo | Cambio |
|---|---|
| `File/algorithm.xml` | FX1 33 y FX2 4: nombre "Asym Gate" y nombres de las perillas e interruptores (solo los atributos `Name`) |
| `File/description_en.xml` | Texto de ayuda nuevo, en inglés como el resto (por `ID`, el mismo número) |
| `Image/FX1/Asym Gate.png`, `Image/FX2/Asym Gate.png` | La imagen se busca por nombre: copia de la de Screamood |

Instalación en Windows: copiar el contenido de `work/editor-asym-gate`
sobre la carpeta `Resource\Ampero` de la instalación del editor (guardar
antes una copia de `File\algorithm.xml` y `File\description_en.xml`).
Reinstalar el editor deshace el cambio. Los valores por defecto del XML no
se tocan. Probado (2026-12-05): el editor muestra el Asym Gate en FX1 y FX2.

### Coeficientes del Pre-Lowpass: tabla precalculada

El módulo no tiene `tan()` ni otras funciones matemáticas. Como la perilla
solo puede valer 0–255, `tools/gate_model.py --table` calcula los **256 juegos**
`(b0, b1, b2, a1, a2)` con la fórmula de arriba (en doble precisión,
redondeados a float32) y los mete en el módulo como datos. Son 1280
palabras; la zona de datos de cada casilla tiene 4096.

### Estado y cambios de parámetros

- Estado en la zona de datos: `x[n−1]`, `x[n−2]`, `y[n−1]`, `y[n−2]` del
  biquad, la entrada y la salida anteriores del HPF de DC y la bandera de
  encendido del bloque anterior.
- `init` pone el estado en cero. Además se limpia al pasar de apagado a
  encendido, para que no salga un golpe con valores viejos.
- Los parámetros se leen una vez por bloque y se aplican desde el bloque
  siguiente; los coeficientes cambian sin suavizado (la forma directa I
  tolera bien el cambio).
- Biquad en forma directa I y en float (el SHARC trata los subnormales como
  cero, así que no hay pérdida de rendimiento con señales muy bajas).

## Plan de pruebas

### Antes de flashear

1. **Modelo de referencia en Python** (`tools/gate_model.py`, pruebas en
   `tools/tests/test_gate_model.py`), en `float32` como el DSP. Fija el
   **orden de las operaciones** que tiene que seguir el ensamblador para
   coincidir bit a bit:
   - con umbrales en 0, Octave up en Off es la identidad y en On es `|x|` (antes del
     HPF de DC), con Aggressive en On y en Off;
   - casos de borde del prototipo: muestra justo en el umbral (se descarta),
     por encima y por debajo, con Aggressive en On y en Off;
   - umbrales asimétricos (`th_1 ≠ |th_2|`);
   - el HPF de DC elimina un escalón constante y atenúa 82 Hz como manda la
     teoría (−0.06 dB);
   - el estado se limpia al pasar de apagado a encendido.
2. **Tabla de coeficientes:** 256 entradas; ganancia DC = 1; −3 dB en `fc`
   para varias posiciones; polos dentro del círculo unitario; `fc` creciente
   con la perilla (1 kHz en 0, 20 kHz en 255).
3. **Mini simulador** (`tools/sharc_sim.py`, ver `docs/custom-effects.md`)
   del subconjunto de instrucciones del SHARC que use el módulo, con pruebas
   propias por instrucción. Ejecuta el módulo ensamblado con señales de
   prueba y lo compara **bit a bit** con el modelo: las 4 combinaciones de interruptores, cambios de
   parámetros entre bloques, encendido y apagado, bloques irregulares y
   vacíos, y el tramo de separación aislado para los valores justo en el
   umbral (por la cadena completa nunca se llega a ellos exactamente).
   Validado con 8 mutaciones del ensamblador, todas detectadas.
4. **Pruebas comunes de los módulos** (`tools/tests/test_effects.py`): salida
   igual a la del programa base, solo registros temporales (o guardados y
   restaurados) y firmware válido con las dos sumas.

### En la pedalera

1. Octave up en Off, umbrales en 0, Pre-Lowpass al máximo: suena igual que apagado.
2. Octave up en Off, subir los umbrales por separado: se corta lo que queda entre ellos.
3. Bajar el Pre-Lowpass: se oscurece el sonido.
4. Octave up en On con umbrales en 0: se oye la octava arriba.
5. Aggressive On frente a Off: más áspero en On.
6. Apagar y encender el efecto mientras suena: sin golpes.

### Resultado (2026-12-05)

Primer efecto propio completo funcionando en la pedalera (`gate.bin`,
checksum `0x43`). Según el usuario, "suena espectacular". Octave up
destaca: con la pastilla del mástil y en los trastes superiores la octava se
escucha claramente (allí la señal tiene menos armónicos y la rectificación
produce una octava más limpia). Falta anotar el resultado de cada una de las
6 pruebas en la pedalera.

### Resultado de la versión final (2026-12-05)

`asym_gate.bin` (checksum `0x98`): umbrales cúbicos, gate en FX1 y FX2,
nombre "Asym Gate" y nombres de los parámetros en las dos casillas. Según
el usuario, todo funciona en la pedalera.

## Mejoras futuras

- **Ganancia de compensación:** con Aggressive en Off la salida pierde nivel
  (con `A = 0.75` y `th = 0.5` el pico queda en 0.25). Un control de nivel o
  una ganancia automática que dependa de los umbrales igualaría el volumen
  entre modos.
- **Nombres en FX2 y nombre del efecto:** ver `docs/custom-effects.md`
  ("Nombres de los parámetros en el ARM").
