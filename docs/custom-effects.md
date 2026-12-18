# Investigación: efectos propios en la Ampero One

Objetivo: averiguar cómo cargar un algoritmo propio (por ejemplo, el gate
asimétrico de `effects/gate-asimetrico/`) en la pedalera. Análisis estático del
firmware V3.1; nada se ha probado en el equipo.

## Caminos posibles

- **A. Reemplazar un efecto existente:** cambiar su módulo del SHARC y, en el
  ARM, sus nombres y rangos de parámetros. El número de parámetros queda fijo.
- **B. Efecto nuevo:** además, darlo de alta en las tablas del ARM. Las
  casillas 86–90 que parecían vacías son en realidad Sound Clone (ver abajo).
  No están libres.

## Fase 2: hardware

Según el fabricante y las tiendas (no hay desmontaje público):

- DSP principal: **Analog Devices SHARC de 4.ª generación** (familia
  ADSP-2146x/2147x/2148x). Modelo exacto sin confirmar.
- Coprocesador: NXP i.MX RT (Cortex-M7), el ARM que ya analizamos.
- Audio: **24 bits a 44.1 kHz** (no 48 kHz).
- Para confirmar el modelo del SHARC: fotografiar la placa o buscar el
  identificador del chip en el código del bloque 1 (registros de sistema).

## Fase 1: formato de la sección SHARC

Sección 2 del archivo: `file[0x4EE090 : 0x4EE090 + 0x494000]` ("sec2+X" es el
offset dentro de ella).

| sec2+ | Tamaño | Contenido |
|---|---|---|
| `0x00` | `0x10` | Cabecera: `0x10`, `0x11B9C`, `0x11BAC`, `0x3E8CEC` (tamaño cabecera, tamaño bloque 1, inicio y tamaño bloque 2) |
| `0x10` | `0x11B9C` (72 KB) | **Bloque 1:** probablemente el núcleo (arranque, E/S de audio, despacho de la cadena) |
| `0x11BAC` | `0x3E8CEC` (3.9 MB) | **Bloque 2:** biblioteca de módulos de efectos |
| `0x3FA898` | `0x99768` | Tabla de 13 offsets y datos, por identificar |

Las instrucciones parecen de 48 bits (palabras de 6 bytes). Todos los módulos
empiezan con 30 bytes en cero (5 palabras) y luego código.

### Bloque 2: biblioteca de módulos

```
u32 suma = 0x0E5DEAD7     (V3.1; no es una firma, ver abajo)
9 veces:  u32 cnt;  cnt × { u32 offset, u32 tamaño }   (offsets desde la suma)
datos de los módulos (contiguos, terminan justo en el final del bloque)
```

Los 9 grupos corresponden uno a uno con los bloques de la cadena del ARM
(`AudioAlgorCun` y la lista `0x200055A4` de la DTCM):

| Tipo | Bloque | Efectos (ARM) | Módulos (SHARC) |
|---|---|---|---|
| 0 | FX1 | 91 | 91 |
| 1 | FX2 | 91 | 91 |
| 2 | AMP | 84 | 84 |
| 3 | NR | 3 | 3 |
| 4 | CAB | 90 | **1** (¿motor de IR? los IR estarían en la sección 3) |
| 5 | EQ | 7 | 7 |
| 6 | FX3 | 37 | 37 |
| 7 | DLY | 22 | 22 |
| 8 | RVB | 10 | 10 |

Observaciones:

- **Un módulo por efecto y por bloque:** los 91 módulos de FX1 y los de FX2
  son todos distintos aunque sean los mismos efectos. Lo más probable es que
  cada uno esté enlazado para las direcciones de memoria de su bloque (código
  no reubicable). Un módulo propio tendría que enlazarse igual.
- **Casillas sin nombre:** FX1 y FX2 (86–90) y AMP (79–83) tienen 5 módulos
  idénticos entre sí (`0x6B50` bytes cada uno, distintos entre bloques). En el
  ARM esos efectos no tienen nombre y declaran 5 parámetros. Son las 5 ranuras
  de **Sound Clone** (ver "Las casillas vacías son el motor de Sound Clone").

**La primera palabra es una suma de verificación**, no una firma (el
"DEAD" es casualidad): vale la suma de 32 bits de todos los bytes de la
biblioteca que vienen después de ella. Se cumple en V3.1 (`0x0E5DEAD7`) y en
V2.1 (`0x22B1AFDA`). Al arrancar, el programa base (`0x124C45`–`0x124E1A`)
lee la biblioteca de su flash en trozos de 256 bytes, la copia a `0x640000`,
suma los bytes en `DM(0x98652)` y la compara con la esperada en
`DM(0x98651)`. **Si no coincide, vuelve a empezar sin límite**: el DSP nunca
arranca. Cualquier cambio en un módulo obliga a recalcular esta palabra.

### Cada módulo es una imagen de arranque `.ldr`

Cada módulo es una imagen de arranque completa de Analog Devices para
ADSP-214xx (verificado en los 346 módulos):

1. **Núcleo de arranque:** 256 instrucciones de 48 bits (`0x600` bytes) que se
   cargan en `0x8C000`. Lee las cabeceras de bloque por DMA (registros
   `DM(0x1080)`–`DM(0x1084)`) y despacha según la etiqueta.
2. **Bloques:** cabecera de 3 palabras de 32 bits (etiqueta, cantidad,
   dirección) seguida de los datos:

   | Etiqueta | Nombre | Datos |
   |---|---|---|
   | 0 | `FINAL_INIT` | 256 instrucciones para `0x8C000` (fin) |
   | 1 | `ZERO_LDATA` | ninguno (rellena con ceros) |
   | 2 | `ZERO_L48` | ninguno |
   | 3 | `INIT_L16` | 2 bytes por palabra |
   | 4 | `INIT_L32` | 4 bytes por palabra |
   | 5 | `INIT_L48` | 6 bytes por palabra (código), rellenado a pares |
   | 6 | `INIT_L64` | 8 bytes por palabra |

   Los datos de cada bloque se rellenan a múltiplos de 4 bytes.
3. El primer bloque `INIT_L48` (7 palabras) no es código: contiene la cadena
   `"eh_ges"` y parece una cabecera propia de Hotone.

Las instrucciones son palabras de 48 bits en little-endian (ISA normal, no
VISA). Herramienta: `tools/sharc_disasm.py` (ver abajo).

### Zonas de memoria por bloque de la cadena

Cada bloque de la cadena tiene su propia ventana de código en la memoria
interna (direcciones de palabra normal de 48 bits) y sus propias zonas de
datos (internas `0xB2000`–`0xC7000`, cortas `0x164000`–`0x178000` y SDRAM
externa `0x840000`–`0x940000`):

| Bloque | Código (mín.–máx. usado) |
|---|---|
| FX1 | `0xAC00B`–`0xACF39` |
| FX2 | `0xAD560`–`0xAE48E` |
| AMP | `0xAEAB6`–`0xAF9E4` |
| CAB | `0xAFAB6`–`0xAFCF5` |
| NR | `0xB000B`–`0xB0309` |
| EQ | `0xB0AB6`–`0xB1110` |
| FX3 | `0xB1560`–`0xB1B7D` |
| DLY | `0xB200B`–`0xB24E8` |
| RVB | `0xB2AB6`–`0xB30B8` |

Esto confirma que los módulos están enlazados para la ventana de su bloque:
un efecto propio para FX1 tiene que cargarse en `0xAC00B` y no pasar de
`0xAD560` (unas 5400 instrucciones).

### Programa base (bloque 1)

El bloque 1 tiene el mismo formato `.ldr` que los módulos, pero con **los bits
de cada byte invertidos** (arranque por SPI enviando primero el bit menos
significativo). Al invertirlos se recorre exactamente hasta el final: ~1800
instrucciones de 48 bits en `0x8E2D1`–`0x8E9FE` y ~25 000 unidades de código
VISA en `0x124615`–`0x12A800`. `sharc_disasm.py --core` lo desensambla.

El programa base **carga los módulos con su propio cargador** (no usa el
núcleo ni el `FINAL_INIT` de cada módulo) y comprueba que cada bloque caiga en
las zonas permitidas de su casilla. Tabla en `0x985F8` (palabras de 32 bits,
una columna por casilla):

| Dirección | Contenido | FX1 | FX2 | AMP | NR | (4) | EQ | FX3 | DLY | RVB |
|---|---|---|---|---|---|---|---|---|---|---|
| `0x985F8` | Datos internos | `B2000` | `B4000` | `B6000` | `B8000` | `B6000` | `B9000` | `BA000` | `BB000` | `BC000` |
| `0x98602` | VISA, inicio | `164020` | `168020` | `16C020` | `170020` | `16C020` | `172020` | `174020` | `176020` | `178020` |
| `0x9860C` | VISA, tamaño | `3FE0` | `3FE0` | `3FE0` | `1FE0` | `FE0` | `1FE0` | `1FE0` | `1FE0` | `1FE0` |
| `0x98616` | 48 bits, inicio | `AC00B` | `AD560` | `AEAB6` | `B000B` | `AEAB6` | `B0AB6` | `B1560` | `B200B` | `B2AB6` |
| `0x98620` | 48 bits, tamaño | `154B` | `154B` | `154A` | `AA0` | `54A` | `AA0` | `AA0` | `AA0` | `AA0` |
| `0x9862A` | Datos 2, inicio | `C0000` | `C1000` | `C2000` | `C3000` | `C3000` | `C4000` | `C5000` | `C6000` | `C7000` |
| `0x98634` | Datos 2, tamaño | `1000` | `1000` | `1000` | `1000` | `1000` | `1000` | `1000` | `1000` | `1000` |
| `0x9863E` | SDRAM, inicio | `840000` | `860000` | `880000` | `883000` | `884000` | `885000` | `886000` | `8C0000` | `940000` |
| `0x98648` | SDRAM, tamaño | `20000` | `20000` | `3000` | `1000` | `1000` | `1000` | `3A000` | `80000` | `C0000` |

Un efecto propio para FX1 tiene que caber en esas zonas: ~5400 instrucciones
de 48 bits, ~16 000 unidades VISA, `0x1000` palabras en `0xC0000` y `0x20000`
palabras de SDRAM.

### Contrato de un módulo (Smart Gate, NR 0)

Las dos primeras palabras de la zona de datos interna del módulo (`0xB8000`
para NR, `0xB2000` para FX1, …) son **punteros a dos funciones** en código
VISA. Se cumple en todos los módulos revisados. Convención de llamada de C del
SHARC (argumentos en `R4`, `R8`, `R12` y luego en la pila; retorno con
`JUMP (M14,I12)` + `RFRAME`).

- **`[0]` `init(params)`** (Smart Gate: `0x1700CA`). Lee `params[0]` como
  entero sin signo, lo convierte a float y lo multiplica por `1/255`
  (constante en `0xC3152`). Pone en cero el estado y calcula constantes
  (ataque/liberación, por ejemplo `0x3B449BA6` ≈ 0.003 y `0x3F7FDF3B` ≈
  0.9995).
- **`[1]` `process(buffer, n, params, …)`** (Smart Gate: `0x17010C`). Vuelve a
  leer el parámetro y recalcula si cambió. Recorre `buffer` de a 2 muestras
  (`MODIFY(I5,2)`): detecta el nivel con `ABS`, lo compara con el umbral,
  suaviza la ganancia y escribe la muestra procesada en las dos posiciones.
  Sin valor de retorno.

El programa base llama a `process` en `0x1246EC` (y en copias en `0x12478C`,
`0x1247DB`, …): toma el puntero de una estructura por casilla, pasa
`R4` = buffer, `R8` = cantidad, `R12` = parámetros y 4 punteros más en la pila
que el Smart Gate no usa.

Datos del Smart Gate: tabla `2^(−k/16)` en `0xC3128` (conversión de dB a
ganancia) y variables de estado en `0xC3154`–`0xC3160`.

#### Confirmado con el Custom Gate (FX1 11: Threshold, Attack, Release)

- `params` es un arreglo de enteros, **uno por parámetro, en el orden del
  ARM**. Los tres se convierten a float y se escalan por `1/255` (constante
  en `0xC0171`): el SHARC recibe valores de 0 a 255 aunque el ARM declare
  máximos de 100 (el ARM los convierte al enviarlos, por confirmar). Otro
  módulo (alg. 33) usa `params[0]` como índice de una tabla de 256 entradas
  (`(p/255)^2.5`), lo que confirma el rango 0–255.
- Cada parámetro tiene su función de recálculo (`0x164041`, `0x164076`,
  `0x1640A1`), que `process` llama solo si el valor cambió desde la llamada
  anterior.
- **Buffer en pares `(x0, x1)`:** el detector usa `|x1|` (compuerta abierta si
  `|x1| ≥ umbral`), la ganancia se suaviza con ataque/liberación
  (`g = g·a + objetivo·(1−a)`) y la salida `g·x0` se escribe **en las dos
  posiciones del par**. Hipótesis: el par es la señal de la cadena más una
  señal de detección (o estéreo), sin confirmar.
- **Bandera de activación:** el primer argumento en la pila
  (`DM(2,I6)`) apunta a un entero; si vale 0, `process` no toca el buffer.

### Las "casillas vacías" son el motor de Sound Clone

Las casillas FX1/FX2 86–90 y AMP 79–83 (módulo de `0x6B50` bytes, idéntico
en las 5 de cada bloque) **no son plantillas vacías**: son el motor de **Sound
Clone**, agregado en la V3.1 (notas de versión: *"Added Sound Clone feature,
allowing you to import up to 10 clone files into the FX 1/FX 2/AMP modules.
(Note: A maximum of one clone file can be used)"*; el Ampero Editor 1.6.0
agrega *"support for NAM A2 files"*).

- **`init(params, ctx)`** recibe un segundo argumento. El programa base
  (`0x124F72`–`0x124FCD`, `R13` = casilla) pasa `ctx = 0x200400` cuando el
  algoritmo de FX1 (`DM(0x990A5)`) o FX2 (`DM(0x990E2)`) es ≥ 86, o el de AMP
  (`DM(0x9911F)`) es ≥ 79; `DM(0x9904D)` para CAB (¿IR?); y `0x200000` en el
  resto. `0x200400` sería el archivo de clon cargado.
- `init` guarda en `0xC08EE` si `ctx[25]` y `ctx[27]` son distintos de cero y,
  en ese caso, prepara el estado en SDRAM (`0x840000`, ~11 000 palabras).
- **Parámetros** (Gain, VOL, Bass, Middle, Treble): `params[0..1]` se llevan a
  0–100 y se usan como índice de una tabla de 101 entradas (`0xC08F0`);
  `params[2..4]` se convierten a ±6 dB (`p·12/255 − 6`) para tres filtros.
- **`process`**: si `0xC08EE` es 0 (no hay clon cargado), **escribe silencio**.
  Si no: toma `x0` de cada par, aplica la ganancia de entrada, llama al
  procesamiento principal `0x16457C(estado = 0x840000, buffer, …, 44100)`,
  aplica los tres filtros (`0x164D64`) y el volumen, y escribe el resultado en
  las dos posiciones del par.
- La constante `0xAC44` = **44100** confirma la frecuencia de muestreo.
- Hay coeficientes de filtros paso-todo polifásicos de media banda
  (`0xC0540`…), típicos de sobremuestreo.

Consecuencia: usar una de estas casillas para un efecto propio quitaría una
ranura de Sound Clone. Las otras opciones son reemplazar un efecto existente o,
sin tocar el firmware, aproximar el efecto con un archivo de clon (NAM).

## Efecto elegido para reemplazar: Screamood (FX1 33)

Controles: Gain, Tone, Volume (perillas) y Fat, Air (interruptores). Coincide
con el gate asimétrico: 3 perillas y 2 interruptores.

| Screamood | Índice | Gate asimétrico | Cómo lo lee el módulo actual |
|---|---|---|---|
| Gain | 0 | Upper threshold | Índice de tabla de 256 entradas (0–255) |
| Tone | 1 | Lower threshold | `p/255` |
| Volume | 2 | Pre-Lowpass | `p/255` |
| Fat | 3 | Mode (Gate / Octave Up) | `float(p)`, **sin escalar** (0 o 1) |
| Air | 4 | Aggressive (On / Off) | `float(p)`, **sin escalar** (0 o 1) |

Los interruptores llegan como 0/1 y las perillas como 0–255 (ver `init` en
`0x16438A`–`0x1643C1`).

Recursos que ocupa hoy (todos dentro de los límites de FX1):

| Recurso | Screamood | Límite FX1 |
|---|---|---|
| Código de 48 bits | `0xAC00B`–`0xAC413` (~1 000 palabras) | `0x154B` palabras |
| Código VISA | 1 775 parcelas | `0x3FE0` |
| Datos | `0xC0000`–`0xC031A` | `0x1000` |
| SDRAM | no usa | `0x20000` |

El gate (un biquad, comparaciones y un paso-alto de DC) cabe con holgura.
Para mostrar los nombres nuevos hay que cambiar, en el ARM, las 5 entradas del
alg. 33 en la tabla de nombres de parámetros (`0x80365C6C`) y el nombre del
efecto en la lista de pantalla.

## Fase 3: desensamblador (`tools/sharc_disasm.py`)

Escrito a partir del *SHARC Processor Programming Reference* (rev. 2.4,
capítulos 10 y 12). Decodifica la ISA de 48 bits: tipos 1–22 y 25, el campo
de cómputo (ALU fija y flotante, multiplicador, desplazador, multifunción y
movimientos de MR) y los registros universales. También decodifica VISA
(instrucciones de 16, 32 y 48 bits en los bloques `INIT_L16`), donde está la
mayor parte del código compilado en C.

```bash
# Módulo completo (núcleo + bloques), por tipo y número:
python3 tools/sharc_disasm.py firmware.bin --module NR 0
# Programa base (bloque 1):
python3 tools/sharc_disasm.py firmware.bin --core --no-kernel
# Solo el código de los bloques:
python3 tools/sharc_disasm.py firmware.bin --module FX1 33 --no-kernel
# Palabras sueltas desde un offset:
python3 tools/sharc_disasm.py archivo.bin --offset 0x1E --count 50 --base 0x8C000
```

Resultado sobre los 346 módulos: 258 460 instrucciones, 692 sin decodificar
(2 por módulo, todas en la cabecera `"eh_ges"`, que son datos).

## Tabla de efectos del ARM

Base de tablas en `0x803657D8` (sección ARM, bloque 2):

| Offset | Contenido |
|---|---|
| `+0x00` | `algorithmParaAlgorCun[12]` (u16): efectos por tipo |
| `+0x3C` | 9 punteros `GetPareNum` por tipo |
| `+0xA8` | 9 punteros `GetParaMaxVal` por tipo |

- `GetPareNum` (FX1: `0x18A4C`) lee un byte por efecto de la tabla
  `0x80366374` (FX1). NR: `0x8036647E`.
- `GetParaMaxVal` es un `switch` sobre `(efecto << 8) | parámetro` con un
  máximo por defecto de 100. Para cambiar un rango hay que parchear ese
  `switch` (o el caso que corresponda), no una tabla.
- Nombres de efectos de FX1/FX2 en `0x20006AF0` (DTCM, descomprimida), en
  orden de pantalla (ver la corrección abajo).

### Orden de los algoritmos (corrección)

La lista de nombres de `0x20006AF0` está en **orden de pantalla**, no en el
orden interno. El orden interno (el número de algoritmo que usan
`GetPareNum`, `GetParaMaxVal` y el índice del módulo en el SHARC) es el de la
**tabla plana de nombres de parámetros en `0x80365C6C`**: 359 entradas, igual
a la suma de parámetros de FX1, agrupadas por algoritmo según `0x80366374`.

Verificado: el módulo FX1 9 es idéntico en estructura al Smart Gate de NR
(NR 0) y el FX1 11 al Custom Gate de NR (NR 2).

| Alg. | Parámetros | Efecto (por parámetros) |
|---|---|---|
| 9 | Threshold | Smart Gate |
| 10 | Threshold, Mode | Fast Gate |
| 11 | Threshold, Attack, Release | Custom Gate |
| 27 | Mix, Krush, Bit, Hi Cut, Lo Cut | Bit Krusher (probable) |
| 85 | Range, Position, Mix, Level | Classic PS |
| 86–90 | Gain, VOL, Bass, Middle, Treble | Sound Clone (5 copias) |

### Candidatos (FX1, 5 parámetros)

| Alg. | Parámetros |
|---|---|
| 14 | Sens, Range, Q, Mix, Mode |
| 23 | Hi Pitch, Low Pitch, Dry, Hi Volume, Low Volume |
| 27 | Mix, Krush, Bit, Hi Cut, Lo Cut |
| 33 | Gain, Tone, Volume, Fat, Air |
| 45 | Gain, Volume, Bass, Middle, Treble |
| 49 | Gain, Blend, Volume, Bass, Treble |
| 50 | Gain, Tone, Volume, Mode, Blend |
| 57–59 | Depth, Rate, Pre Delay, Feedback, Sync |
| 70 | Depth, Rate, Volume, Mode, Sync |
| 73 | Gain, Tone, Volume, Attack, Gate |
| 80 | Gain, Volume, Bass, Treble, Mode |
| 81 | Gain, Tone, Volume, Mode, HF Trim |
| 86–90 | Gain, VOL, Bass, Middle, Treble (Sound Clone) |

El gate asimétrico necesita 5 (Mode, Aggressive, Upper, Lower, Pre-Lowpass).
Las casillas 86–90 son Sound Clone (ver abajo), así que no están libres. Falta
la tabla que relaciona el orden de pantalla con el número de algoritmo.

## Fase 4: ensamblador (`tools/sharc_encode.py`, `tools/sharc_asm.py`)

Capas: (1) codificador de instrucciones, (2) ensamblador con etiquetas y
directivas, (3) constructor de la imagen `.ldr`, (4) parcheador del firmware.

### Capa 1: codificador (`sharc_encode.py`)

`encode(texto, pc)` devuelve la palabra de 48 bits (ISA, sin VISA) de una
instrucción escrita con la sintaxis del desensamblador. Las tablas de
mnemónicos se toman de `sharc_disasm.py` (una sola fuente). Acepta mayúsculas
o minúsculas, espacios libres y `F` como alias de `R` en los movimientos.

Cuando un texto admite varias codificaciones:

- `JUMP/CALL 0xADDR` sin cómputo usa la forma absoluta de 24 bits; con
  cómputo, la relativa de 6 bits (error si el destino queda lejos).
- `DM(n,Ii)` con `n` decimal usa el modificador inmediato de 6 bits; con `n`
  en hexadecimal o fuera de rango, el desplazamiento de 32 bits.

Prueba de ida y vuelta con todo el código ISA del firmware (programa base y
los 9 bloques de módulos):

```
python3 -B tools/sharc_asm.py --roundtrip firmware.bin   # capa 1
python3 -B -m unittest discover -s tools/tests -v
```

Resultado: 134 259 palabras, 31 sin decodificar, 125 827 idénticas bit a bit
y 8 401 equivalentes, 0 fallos. Las equivalentes son saltos relativos que el
codificador escribe como absolutos (mismo destino) y 10 palabras con el bit 30
del tipo 5 encendido, que en realidad son la cabecera `eh_ges` (texto ASCII,
no código) al inicio de cada ventana de código.

Correcciones al desensamblador que salieron de esta prueba:

- En `BIT SET/CLR/TGL/TST/XOR` el registro de sistema ocupa 5 bits (36–32),
  no 4. Ejemplo: `BIT TST STKYX 0x4000000` (antes salía `MODE2`); el bit 26
  de STKYX es LSEM (pila de bucles vacía), y le sigue un `POP LOOP`.
- Los shift con inmediato negativo llevan la extensión de signo en DATAEX.
- `Id = MODIFY(Is, …)` (solo 214xx) tiene un campo de destino que no está
  claro en el manual; esas palabras (pocas) se muestran como desconocidas y
  el codificador no las genera.

### Capa 2: archivos fuente (`sharc_asm.py`)

```
; comentario   // comentario
        .equ N_PARAMS, 5
        .code 0xAC100          ; instrucciones de 48 bits
init:   RTS (DB)
        NOP
        NOP
process:
        R1 = 0.5               ; se convierte en 0x3F000000
        LCNTR = R8, DO fin UNTIL LCE
        F2 = F2 * F1
fin:    NOP
        .data 0xB2000          ; datos de 32 bits
        .word init, process    ; punteros de entrada del módulo
        .data 0xC0000
gain:   .float 1.0
state:  .zero N_PARAMS         ; variables en cero
```

- Dos pasadas: la primera asigna direcciones y símbolos; la segunda codifica
  cada instrucción con su propia dirección (los saltos relativos y los `DO`
  se calculan solos).
- Operandos con símbolos, sumas y restas (`DM(-OFF-1,I6)`, `DM(BASE+2)`) y
  números con punto o exponente (`R1 = 0.5`, `1e-3`) convertidos a float.
- Los símbolos no distinguen mayúsculas y no pueden coincidir con palabras
  reservadas (registros, mnemónicos, condiciones: por ejemplo `LOOP` o `LCE`).
- `.include "archivo"` ensambla otro archivo en ese punto (ruta relativa al
  que lo incluye; comparte símbolos y sección; los errores nombran el archivo
  incluido; las inclusiones circulares dan error). Se usa para la tabla de
  coeficientes del gate.
- Resultado: bloques `code`, `data` y `zero` (estos últimos irán como
  `ZERO_LDATA` en la capa 3). Error si dos bloques del mismo espacio se
  solapan. `--list` muestra cada palabra con su desensamblado.
- Prueba de integración: el código de 48 bits de Screamood (FX1 33)
  desensamblado como fuente se vuelve a ensamblar con resultado equivalente.

### Capa 3: imagen `.ldr` (`sharc_ldr.py`)

```
python3 -B tools/sharc_ldr.py firmware.bin FX1 33 fuente.asm -o modulo.ldr
```

- Del módulo que se reemplaza toma el núcleo de arranque (idéntico en los 346
  módulos), la cabecera `eh_ges` de 7 palabras al inicio de la ventana de
  código (`"eh_ges" 0xFFFFFFFF "pa"`, igual en casi todos) y el `FINAL_INIT`
  (distinto en cada módulo, pero el cargador del programa base no lo usa).
- Bloques: código → `INIT_L48` (relleno a cantidad par), `.word`/`.float` →
  `INIT_L32`, `.zero` → `ZERO_LDATA`.
- Las zonas se leen de la tabla del programa base (`0x985F8`), no están
  escritas a mano.

**Cómo valida el cargador** (`0x125050`–`0x125120`): mira solo la dirección
**inicial** de cada bloque; si no cae en ninguna zona de la casilla **lo
descarta sin avisar**. La zona de datos interna mide 16 palabras (constante
`0x10` en el código, no en la tabla): FX1 tiene `0xB2000`–`0xB200F`, justo
los 2 punteros y 14 palabras en cero de todos los módulos.

Por eso `sharc_ldr.py` es más estricto y da error si:

- algún bloque no cabe **completo** en una zona de su casilla;
- el código pisa la cabecera (`0xAC00B`–`0xAC011` en FX1);
- faltan los punteros en `0xB2000`/`0xB2001` o no apuntan al código.

Pruebas: los 346 módulos del firmware se reconstruyen byte a byte desde sus
bloques; zonas de FX1 leídas del firmware; imagen de un módulo mínimo
(estructura, cabecera, relleno) y 7 casos rechazados.

### Capa 4: parche del firmware (`sharc_patch.py`)

```
python3 -B tools/sharc_patch.py firmware.bin FX1 33 fuente.asm -o salida.bin
python3 -B tools/sharc_patch.py --check salida.bin
```

Hace las capas 2 a 4 de una vez. Los 346 módulos de la biblioteca están
contiguos (sin huecos, alineados a 4 bytes) y la biblioteca termina justo en
el último, así que el reemplazo es **en el lugar**, sin mover nada:

- la imagen nueva se escribe en el espacio del módulo original (error si no
  cabe; Screamood ocupa 10 604 bytes);
- se actualiza el tamaño en su entrada de la tabla de módulos (como en todos
  los módulos, termina justo al final del `FINAL_INIT`);
- el sobrante se rellena con ceros;
- se recalcula la suma de la biblioteca (su primera palabra);
- se recalcula el checksum del archivo (byte `0x0E`), en ese orden.

`--check` verifica las dos sumas.

Antes de parchear verifica la cabecera del firmware de entrada (magic,
modelo, tamaño y las dos sumas). Pruebas: reemplazar Screamood por sí mismo
da el firmware idéntico; con otro programa solo cambian los bytes del módulo,
su entrada de la tabla, la suma de la biblioteca y el checksum, y los otros
345 módulos quedan iguales.

**Convención de llamada** (importante para el primer módulo real): el
programa base no llama con `CALL`, sino guardando el marco y la dirección de
retorno en la pila de datos (`R2 = I6; I6 = I7; JUMP (M13,I12) (DB);
DM(I7,M7) = R2; DM(I7,M7) = PC`). Por eso un módulo vuelve como los
originales:

```
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        RFRAME
        NOP
```

Riesgo pendiente: no se sabe cómo el ARM lee la biblioteca para enviar un
módulo al DSP. Si usara el offset del módulo siguiente en lugar del tamaño
de la tabla, el sobrante en cero viajaría detrás del `FINAL_INIT`.

### Mini simulador (`sharc_sim.py`)

Ejecuta el código de 48 bits de un programa ensamblado para probar un módulo
antes de flashearlo. Interpreta el texto de `sharc_disasm.decode`, así que
simula los bits reales que van al firmware. Cubre solo el subconjunto que
usan nuestros módulos (cargas y guardados con todos los modos de
direccionamiento, aritmética float y entera, `COMP`, condiciones, saltos con
`(DB)`, bucles `DO`, `RFRAME`); cualquier otra instrucción da error.

- Una instrucción con varias partes lee todo antes de escribir; dos
  escrituras al mismo registro en una instrucción son un error.
- Float32 con redondeo al más cercano y subnormales a cero. El modelo del
  gate (`gate_model.py`) usa la misma función (`sharc_float`).
- Solo la ALU fija `AZ`/`AN`; el multiplicador no; el desplazador fija `SZ`.
- `Machine.call()` reproduce la llamada del programa base (argumentos en
  `R4`, `R8`, `R12` y en la pila, marco y retorno) y al volver verifica el
  ABI: `I6`/`I7` restaurados, registros no temporales intactos y pila de
  bucles vacía.

Validación cruzada: `gain.asm` y `pair_probe.asm` dan en el simulador lo
mismo que se observó en la pedalera. Pruebas en `tools/tests/test_sharc_sim.py`.

## Nombres de los parámetros en el ARM (`arm_names.py`)

`GetParaName(tipo, algoritmo, parámetro)` (`FUN_0001758c`) salta a un caso
por tipo de bloque, y cada caso usa su propia tabla de punteros a cadenas:

| Tipo | Índice por algoritmo | Tabla | En el archivo |
|---|---|---|---|
| 0, FX1 | `0x80366208` | `0x80365C6C`, orden de FX1 | sin comprimir |
| 1, FX2 | `0x20006984` | `0x200063E8` (DTCM), **otro orden** | comprimida (LZ de armlink) |

- Las cadenas están compartidas entre efectos ("Gain" la usan 36
  parámetros): se cambian los punteros, no el texto.
- **FX2 numera distinto:** Screamood es el algoritmo **4** de FX2 (en FX1 es
  el 33). El módulo FX2 4 del SHARC es Screamood (mismo tamaño, 10 604 bytes,
  y misma estructura que FX1 33, desplazada a la ventana de FX2).
- Espacio para cadenas nuevas: los mensajes de aserción de `GetParaName`
  (`0x1763C`–`0x1768F`, 84 bytes en la ITCM). El manejador de aserciones
  (`FUN_00042884`) solo los muestra en una pantalla de error fatal y se
  cuelga. El tramo de ceros al final de la zona sin comprimir
  (`0x80499589`–`0x8049A210`) **no** está libre: son variables que escribe
  `FUN_0000304c`.
- En FX2 los punteros están en la DTCM comprimida, casi todos como copias
  hacia atrás del LZ, y el flujo tiene 1 byte de holgura: no se pueden
  cambiar en el lugar. Se desvía el código en su lugar (ver abajo).
- **Nombre del efecto:** hay dos tablas de nombres de efectos en la DTCM
  (`0x20006300` y `0x20006B00`, una por casilla) y las dos apuntan a la
  misma cadena "Screamood" (`0x8049876C`, sin comprimir; no hay más
  referencias). Se edita el texto en su lugar: caben 11 caracteres.

`arm_names.py` (verifica antes que todos los bytes a cambiar sean los del
V3.1):

| Dirección | Cambio |
|---|---|
| `0x1763C`, 44 bytes | Las 5 cadenas nuevas |
| `0x80365E44`, 5 punteros | Entradas de FX1 33 → cadenas nuevas |
| `0x17668`, 32 bytes | Rutina del caso FX2 y su arreglo de 5 punteros |
| `0x176FA`, 2 bytes | `beq 0x17700` → `beq 0x17668` |
| `0x8049876C` | "Screamood" → "Asym Gate" (con `--effect`) |

El caso FX2 de `GetParaName` era `cmp r0,#1; beq 0x17700; movs r0,#0;
bx lr`, y en `0x17700` lee la tabla de la DTCM. La rutina nueva:

```
0x17668  cmp   r1, #4                  ; ¿Screamood de FX2?
0x1766A  bne   0x17700                 ; no: camino original
0x1766C  adr   r0, 0x17674             ; sí: arreglo propio
0x1766E  ldr.w r0, [r0, r2, lsl #2]    ; r2 = parámetro (ya validado)
0x17672  bx    lr
0x17674  .word cadenas nuevas (5)
```

**Verificación:** `tools/ghidra/EmuNames.java` aplica el parche en memoria
y emula `GetParaName` para todos los tipos (0–8), algoritmos y parámetros:
de los 2202 nombres solo cambian los 5 de FX1 33 y los 5 de FX2 4. (El
emulador de Ghidra falla con `bx`/`bl` al cambiar de modo; el script los
ejecuta a mano, ya que todo es Thumb.) `test_arm_names.py` comprueba,
descomprimiendo la DTCM, que la entrada 4 del índice de FX2 son los
parámetros de Screamood.

## Riesgos al probar un módulo propio

La ruta de recuperación está confirmada y probada (ver `docs/recovery.md` en
la rama `feature/whammy-glide`): mantener footswitch **2** + **CTRL** +
perilla **MENU/VALUE**, conectar la alimentación y después el USB, y
reflashear el firmware oficial con el editor desde una **PC con Windows
real** (Wine y las VM fallan). El modo se decide al encender, en el
bootloader, que no forma parte del `.bin`.

Un módulo propio solo cambia la sección SHARC (ni el ARM ni el bootloader),
así que esa ruta sigue disponible. Además, el módulo solo corre cuando el
efecto está en la cadena:

1. Antes de flashear, dejar seleccionado un preset **sin** Screamood (por si
   la pedalera arranca en el último preset usado; sin confirmar).
2. Probar primero el módulo de **paso directo** (debe sonar igual que con el
   efecto apagado) y recién después el gate.
3. Agregar el efecto en un preset vacío. Si el DSP se cuelga (silencio, ruido
   o pantalla congelada): cambiar de preset o apagar y encender; si no
   alcanza, modo de actualización y firmware oficial.
4. Respaldar los presets de usuario: actualizar los borra.

## Primera prueba: módulo de paso directo

`effects/passthrough/passthrough.asm` reemplaza a Screamood (FX1 33) por un
módulo cuyo `init` y `process` vuelven sin tocar nada (8 instrucciones). Su
salida es bit a bit la de las funciones de 48 bits del programa base
(`0x8E454`). Firmware: `work/patched/passthrough.bin` (no se versiona).

```
python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
    effects/passthrough/passthrough.asm -o work/patched/passthrough.bin
```

Procedimiento (ver "Riesgos al probar un módulo propio"):

1. Respaldar los presets y dejar seleccionado uno sin Screamood.
2. Flashear desde Windows real.
3. En un preset vacío, poner Screamood en FX1 y tocar con el efecto
   apagado y encendido.

| Resultado | Interpretación |
|---|---|
| Suena igual encendido y apagado | La cadena completa funciona: listo para el gate |
| Silencio o ruido con el efecto encendido | El módulo carga pero el buffer no es lo que creemos |
| Se cuelga al elegir el efecto | Falla la carga o la llamada (cambiar de preset / recuperar) |
| Suena como el Screamood original | El ARM no usa la biblioteca parcheada (o hay otra copia) |
| No carga el firmware | La pedalera verifica algo más que el checksum |

### Intento 1 (2026-12-05): el DSP no arrancó

El primer `passthrough.bin` (checksum `0x61`) cargó, pero la pantalla de
inicio tardó ~1 minuto, cada cambio de preset ~2 s, ningún preset sonaba y el
medidor de entrada quedaba en el mínimo, aunque el preset de arranque no tenía
Screamood. Causa: el parcheador no recalculaba la suma de la biblioteca
(esperada `0x0E5DEAD7`, real `0x0E567F55`), así que el programa base
reintentaba la carga para siempre y el ARM esperaba respuestas del DSP que no
llegaban. El módulo nunca llegó a ejecutarse: el paso directo sigue sin
probar. Corregido en `sharc_patch.py`; el firmware nuevo tiene checksum
`0x6D` y suma `0x0E567F55`.

### Intento 2 (2026-12-05): arranca y suena

Con el `passthrough.bin` corregido la pedalera arranca normal. Screamood
encendido suena igual que apagado y sus controles no hacen nada: el módulo
original ya no corre. Falta distinguir si corre el nuestro o si el cargador
lo descartó (en ambos casos suena limpio): para eso, el módulo de ganancia.

## Segunda prueba: módulo de ganancia

`effects/gain/gain.asm` (30 instrucciones): con el efecto encendido,
`process` escribe `g·x0` en las dos posiciones de cada par, con
`g = Gain/255` (`params[0]`). Copia el contrato del Custom Gate
(`0x164121`): `R4` = buffer de floats, `R8` = `n` muestras (`ceil(n/2)`
pares), `R12` = parámetros, `DM(2,I6)` = puntero a la bandera de activación
(si vale 0 no toca el buffer). Solo usa registros temporales del ABI, así que
no guarda nada; las pruebas lo verifican. Firmware: `work/patched/gain.bin`
(checksum `0x3B`).

```
python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
    effects/gain/gain.asm -o work/patched/gain.bin
```

| Resultado | Interpretación |
|---|---|
| Gain al mínimo = silencio, al máximo = igual que apagado, suave en medio | Corre nuestro código; parámetros de 0 a 255; buffer como creemos |
| Al máximo suena más bajo que apagado (~−8 dB) | El parámetro llega de 0 a 100, no de 0 a 255 |
| Encendido no cambia nada | El cargador descarta el módulo (o la bandera no es la que creemos) |
| Silencio, ruido o se cuelga | El contrato de `process` no es el que creemos |
| Cambia el estéreo o la imagen | `x1` no es una copia de `x0`: pista sobre el par |

**Resultado (2026-12-05):** Gain cambia solo el volumen. **Corre nuestro
código**: el cargador acepta el módulo, `process` recibe el buffer y los
parámetros, y la bandera de activación funciona. Gain en 0 da silencio y en
100 suena igual que apagado: el ARM convierte 0–100 en 0–255 antes de
enviarlo, así que `params[0]/255` llega a 1.

## Tercera prueba: sonda del par `(x0, x1)`

`effects/pair-probe/pair_probe.asm`: un solo firmware con 4 variantes que se
eligen en vivo con los interruptores de Screamood (cualquier valor distinto
de 0 cuenta como encendido). Gain es `g`. Firmware:
`work/patched/pair_probe.bin` (checksum `0xC0`).

| Fat | Air | Posición 0 | Posición 1 | Pregunta |
|---|---|---|---|---|
| off | off | `g·x0` | `g·x0` | Referencia (igual que `gain.asm`) |
| on | off | `g·x1` | `g·x1` | ¿Qué señal es `x1`? |
| off | on | `g·x0` | `x1` intacto | ¿La salida sale de la posición 0? |
| on | on | `x0` intacto | `g·x1` | ¿La salida sale de la posición 1? |

Escuchar en estéreo (audífonos), mover Gain en cada variante y anotar si
cambia el volumen, en qué lado y si el sonido cambia de carácter. Para que
`x1` se distinga de `x0`, conviene tener antes de FX1 algo audible (por
ejemplo, un delay o una distorsión) si la cadena lo permite.

| Observación | Interpretación |
|---|---|
| Fat on/Air off suena igual que la referencia | `x1` es la misma señal que `x0` (o una copia) |
| Fat on/Air off suena distinto (seco, otro nivel, otro efecto) | `x1` es otra señal: posiblemente la entrada seca o la de detección |
| Fat on/Air off da silencio | `x1` no tiene audio (¿relleno o canal sin usar?) |
| Gain solo actúa con Air on (Fat off) | La salida sale de la posición 0 |
| Gain solo actúa con Fat on y Air on | La salida sale de la posición 1 |
| En esas dos variantes Gain actúa en un solo lado | El par es estéreo: `x0` = un canal, `x1` = el otro |
| Gain actúa en las dos variantes, en ambos lados | La salida mezcla las dos posiciones |

**Resultado (2026-12-05):** variantes 1 y 2 suenan igual; la 3 suena igual
que la 1 (Gain funciona); en la 4 Gain no hace nada (suena como con Gain al
máximo). Siempre igual en los dos oídos. Conclusiones:

- **La salida sale de la posición 0** (`x0`); lo que se escribe en la
  posición 1 no se oye, al menos sin otros bloques después de FX1.
- **`x1` lleva la misma señal que `x0`** (prueba sin un efecto audible antes
  de FX1). Coincide con los gates originales, que detectan con `x1`.
- La salida es mono (o el mismo canal duplicado).
- Regla para los módulos propios: escribir el resultado en las **dos**
  posiciones, como los originales, por si un bloque posterior lee `x1`.

## Herramientas

- No hay módulo de SHARC para Ghidra conocido; por eso el desensamblador
  propio en Python. Un módulo SLEIGH queda como opción si hace falta navegar
  referencias cruzadas o decompilar.
- Analog Devices indica que de un archivo `.ldr` no se recupera información
  de símbolos: todo el análisis será sin nombres.

## Pendientes

1. Confirmar el modelo exacto del SHARC (sin abrir la pedalera: por el mapa de
   memoria que usan los módulos y el bloque 1).
2. Qué es cada mitad del par `(x0, x1)` del buffer y qué son los punteros
   extra de `process`.
3. Cómo convierte el ARM los parámetros de 0–100 a 0–255 al enviarlos.
3b. La tabla que relaciona el orden de pantalla con el número de algoritmo.
4. ~~Qué hace el módulo vacío~~: es Sound Clone. Falta el formato de
   `ctx` (`0x200400`) y del archivo de clon.
5. Tabla de 13 entradas en `sec2+0x3FA898`.
5b. Si el ARM detecta un DSP colgado (¿watchdog?) y en qué preset arranca.
6. Comparar con V2.1 (la sección SHARC era mucho mayor).
7. Nombres de parámetros por efecto (tabla plana en `sec1+0x3B0F00`).
