# Análisis de la sección ARM (V3.1)

Análisis estático de la sección 1 del firmware V3.1 (`file[0x50:0x50+0x4EE040]`).
Proyecto de Ghidra en `work/arm-ghidra/` (procesador `ARM:LE:32:Cortex`).
Direcciones en hexadecimal; "sec1+X" es el offset dentro de la sección.

## Mapa de memoria

La subcabecera de la sección (`sec1+0x00`, palabras `w1..w4`) describe dos
bloques contiguos:

| Bloque | En la sección | Tamaño | Dirección de carga | Contenido |
|---|---|---|---|---|
| 1 | `sec1+0x1C` | `w2 = 0x4B204` | `0x00000000` (ITCM) | Vectores, arranque y la mayor parte del código de control |
| 2 | `sec1+0x1C+w2` | `w4 = 0x4A2E20` | `0x80000000` (SDRAM) | Código, constantes, cadenas y datos comprimidos |

- La tabla de vectores está al inicio del bloque 1: SP `0x20004C00`, reset
  `0x5A9`.
- La base del bloque 2 se confirmó por punteros a cadenas (pico claro en
  `0x80000000`) y luego por la tabla de regiones del arranque.

## Arranque y datos inicializados (`armlink`)

`Reset_Handler` (`0x5A8`) salta a `__main` (`0x400`), que ejecuta
`__scatterload` con la tabla de regiones en `0x4B174`–`0x4B204` (entradas de
16 bytes: origen, destino, tamaño, rutina):

| Origen | Destino | Tamaño | Rutina | Acción |
|---|---|---|---|---|
| `0x80000000` | `0x80000000` | `0x49A210` | `0x416` | Nada (origen = destino) |
| `0x8049A210` | `0x81C10000` | `0x65F4` | `0x498` | Copia |
| `0x804A0804` | `0x20200000` (OCRAM) | `0x32F8` | `0x43C` | **Descompresión** |
| `0x804A0A14` | `0x20004C00` (DTCM) | `0x4520` | `0x43C` | **Descompresión** |
| varios | `0x8049A210`, `0x202032F8`, `0x81D00000`, `0x20009120` | — | `0x4B4` | Puesta a cero (BSS) |

El descompresor (`0x43C`) es el LZ de `armlink`. Por cada token `b`:

- `lit = b & 7` (si es 0, se lee el siguiente byte); se copian `lit − 1`
  literales.
- `run = b >> 4` (si es 0, se lee el siguiente byte).
- Si `b & 8`: se lee `off` y se copian `run + 2` bytes desde `salida − off`.
  Si no: se escriben `run` ceros.

Las dos regiones comprimidas terminan exactamente donde empieza la siguiente
(`0x804A0A14` y `0x804A2E20`, final de la sección), lo que valida la
descompresión. Por eso los nombres de efectos no tenían referencias en el
archivo: los punteros solo existen en RAM, ya descomprimidos.

## Efectos y parámetros

- Archivos fuente según las aserciones: `Drivers\audio\audio.c`,
  `algorithmParaNameConstData.c`, `AlgorEncodeNumber.c`, `SyncTab.c`.
- Hay 12 tipos de algoritmo (`MAX_ALGOR_NUM`). `AudioAlgorCun` (`0x803655C0`)
  da el número de efectos por tipo:
  `[91, 91, 84, 3, 90, 7, 37, 22, 10, 1, 1, 1]`.
- Listas de nombres por tipo en DTCM, usadas por `FUN_00015a68`
  (nombre del efecto):
  - `0x2000627C`: 91 entradas (86 usadas + 5 vacías). **Classic PS = 85.**
  - `0x20006AF0`: 91 entradas. **Classic PS = 85.**
  - `0x20007C10`: 37 entradas, empieza con chorus (¿modulación?).
    **Classic PS = 36.**
- Tabla plana de nombres de parámetros en `sec1+0x3B0F00`. `Hi Pitch` y
  `Low Pitch` parecen ser del efecto **Pitch Shift**.

Funciones identificadas:

| Función | Papel probable |
|---|---|
| `FUN_0000f774(type, effect, paraNum, value, preset)` | Asigna un parámetro, valida rangos y lo envía al DSP (`FUN_00026184`) |
| `FUN_00018954(type, effect)` | `GetPareNum` (número de parámetros) |
| `FUN_000168cc(type, effect, para)` | `GetParaMaxVal` |
| `FUN_00016120` / `FUN_0002a0e4` | Lee / escribe `Min`, `Max` y `Curve` del EXP (2 pedales, 2 modos de control, 4 asignaciones) |
| `FUN_0002a274(exp, Paratype[4], Effect[4], ParaNum[4])` | Guarda las asignaciones del EXP y las **envía al DSP** |

## Control del EXP

- `EXP_NUM = 2`. `EXPControlType`: 0 = ¿volumen?, 1 = parámetro de
  algoritmo (`EXP_CONTROL_TYPE_ALGOR_PARA`), con 4 asignaciones.
- `Min` y `Max` van de 0 a 100 (%). `Curve` va de 0 a 2 (la última es
  `EXP_CURVE_LOG`).
- `FUN_0002a274` envía cada asignación con `FUN_0002c0fc` a la dirección
  `0x100 + exp·0x200 + i·3`, en 4 bytes: `type + 1`, parámetro codificado
  (2 bytes, `FUN_00004a8c`) y curva.

(Esa configuración se envía al DSP, pero el cálculo en tiempo real lo hace el
ARM; ver abajo.)

### Lectura del pedal

- ADC: `ADC1 = 0x400C4000`, inicializado en `FUN_000026a0` (4 canales) y
  `FUN_0001acd8`.
- `FUN_00002754` (interrupción del ADC): media móvil de 32 muestras por canal
  e histéresis distinta por canal. Deja los valores en `0x20004C7C + 2·canal`.
- `FUN_000159d0(canal)` devuelve el valor. **El canal 1 es el EXP 1** (es el
  que usan las funciones del pedal).

### Del pedal al parámetro (lo hace el ARM)

`FUN_0000be14(adc, exp)` es el manejador en tiempo real (`FUN_0002386c` hace lo
mismo al cargar un preset y aplica el valor con `FUN_0000f774`):

1. Recorta `adc` a la calibración (`FUN_00016244`) y lo convierte a una
   posición `pos` de 0 a 255 (`FUN_00049c7c`, en coma flotante).
2. Para cada una de las 4 asignaciones `(type, effect, para)` que coincidan con
   el efecto cargado:
   - `c = curva(pos)` (`FUN_0000a8f4`: lineal o tabla para Exp/Log, de 0 a 255);
   - `max = GetParaMaxVal(type, effect, para)` (`FUN_000168cc`);
   - `v = max·Min/100 + (max·Max/100 − max·Min/100)·c/255`, recortado a `max`;
   - si `v` cambió, `FUN_0002aeec(type, effect, para, v)` lo guarda y lo envía
     al DSP (`FUN_00026184` / `FUN_00003cb4`).

`FUN_00049c7c` aplica además un limitador de velocidad: si la posición nueva
se aleja más de 10 (de 255) de la actual, avanza solo 10 por llamada.
Constantes en `0x49D10`–`0x49D24`: `pos = (f − 0.174)·255/1.176`, con límite
±10.

**Punto de intervención:** el cálculo de `v` en `FUN_0000be14` (y en
`FUN_0002386c`) y el envío en `FUN_0002aeec`, cuando la asignación es Position
de Classic PS.

## Classic PS

Aparece como tipo 0 / efecto 85, tipo 1 / efecto 85 y tipo 6 / efecto 36
(`0x24`). Datos del tipo 6:

| Nº | Parámetro | Máximo | Notas |
|---|---|---|---|
| 0 | Range | 5 | `−2 Oct`, `−1 Oct`, `+1 Oct`, `+2 Oct`, `±1 Oct`, `±2 Oct` (lista de textos 0xF, `FUN_0004a12c`) |
| 1 | **Position** | 100 | Barrido del pitch: el parámetro que mueve el pedal |
| 2 | Mix | 100 | |
| 3 | Level | 100 | |

Funciones del tipo 6 (casos de las tablas de salto en `0x803657D8`):
`GetParaName` = `FUN_0001758c` (tabla `0x20007B7C[effect][para]`),
`GetPareNum` = tabla de bytes `0x803664E2`, `GetParaMaxVal` = `0x172B8`
(`switch` sobre `effect << 8 | para`), texto del valor = `0x18410`.

## Objetivo y causas posibles de los saltos

**Objetivo:** hoy, al mover el pedal, el pitch de Classic PS sube **a saltos
grandes, casi de semitono**. Se quiere un barrido **continuo (glissando)**,
como en un Whammy real.

Causas candidatas, todavía sin confirmar:

1. **Resolución de Position:** es un entero de 0 a 100. Con `±2 Oct`, cada
   unidad puede valer cerca de medio semitono.
2. **Frecuencia de actualización:** el envío (`FUN_0002aeec`) hace
   reintentos con esperas de 5 ms (`FUN_0001ac50(5)`) y además reenvía los
   parámetros vinculados. Si se envían pocas actualizaciones por segundo, el
   pitch avanza a saltos.
3. **El DSP no suaviza:** si aplica cada valor nuevo de golpe, sin
   interpolar, cada cambio se oye como un salto.
4. Histéresis o limitadores del ADC y de `FUN_00049c7c` (menos probable: son
   pasos pequeños).

**Medición propuesta (sin modificar nada):** grabar un barrido lento del pedal
con Mix 100 y una nota sostenida, y analizar la altura en el tiempo. Si el
tamaño de los saltos es constante, la causa es la resolución (1). Si los
saltos son irregulares en el tiempo, la causa es la frecuencia de envío (2).
Si cada salto es un escalón limpio, el DSP no interpola (3).

## Causa de los saltos: histéresis del pedal interno (04/12/2026)

Observación en el equipo (pedal interno, curva lineal, movimiento lento):
Position avanza 10, 23, 36, 49, 67… (~13 por paso). El valor ya llega
escalonado del ARM, así que la causa principal no es el DSP.

En la interrupción del ADC (`FUN_00002754`), el **canal 1 (pedal interno)**
usa el promedio de 32 muestras a 12 bits y aplica:

```
000045b0  subs.w r1,r12,r2      ; Δ = retenido − nuevo
000045b6  rsbs   r1,r1          ; |Δ|
000045b8  asrs   r1,r1,#0x4     ; |Δ| < 16  → no cambia
000045bc  adds   r3,r3,#0x1     ; |Δ| ≥ 16 → contador
000045be  cmp    r3,#0xff       ; actualiza solo tras 256 interrupciones seguidas
```

Así, los movimientos pequeños se ignoran y el valor salta de golpe cuando el
acumulado supera 16 cuentas. Además el pedal interno pasa por un `atan`
(`FUN_00049c7c` → `FUN_0004291c` = `atanf`), así que el tamaño del escalón
cambia a lo largo del recorrido. El EXP externo (canal 3) baja a 8 bits y usa
un umbral de 2 (unas 8 veces más fino).

### Parche experimental `exp4`

- `0x45b8`: `asrs r1,r1,#4` (`09 11`) → `asrs r1,r1,#2` (`89 10`): umbral
  de 16 a 4 cuentas. Offset en el archivo: `0x6C + 0x45b8 = 0x4624`.
- El resultado de `asrs` solo se usa para el `beq` siguiente: `r1` se
  sobrescribe en los dos caminos (`uxth r1,r2` / `mov r1,r12`).
- Checksum `0x0E`: `0xE3` → `0x62` (`fwtool.py checksum --fix`). El archivo
  difiere del original en 3 bytes.

### Verificaciones antes de flashear

- **Sin autoverificación del código:** no hay CRC ni suma sobre la imagen
  ARM. La tabla CRC32 de `blob2` no tiene referencias.
- `FUN_0000aedc` (al arrancar) es un **chequeo anticopia**: lee 0x88 bytes de
  la flash en `0x7FF000`, los mezcla con una tabla de `0x8000013F` y compara
  8 bytes con `FUN_0000fec8` (probablemente el ID del chip). Si no coinciden,
  reinicia (`SRC_SCR |= 0x2000`). No usa el código parcheado.
- El comando SysEx `0x100` del despachador (`FUN_0002c18c`) reinicia el
  equipo de la misma forma (entrada al modo de actualización desde el
  editor).
- El bootloader no está en el `.bin`; lo que verifica al recibir el archivo
  sigue siendo desconocido. Recuperación: ver `recovery.md`.

### Resultados en el equipo

| Parche | Umbral | Checksum `0x0E` | Position (pedal interno, lineal) | Escucha |
|---|---|---|---|---|
| Original | 16 cuentas (`asrs #4`, `09 11`) | `0xE3` | 10, 23, 36, 49, 67… (~13) | Saltos grandes |
| `exp4` | 4 cuentas (`asrs #2`, `89 10`) | `0x62` | 0, 7, 13, 19, 25, 33, 40… (~6–7) | Mejor, sobre todo en curva exponencial; aún no es glissando |
| `exp2` | 2 cuentas (`asrs #1`, `49 10`) | `0x22` | sin medir | Bastante más cercano a glissando |
| `exp2` + `cnt15` | 2 cuentas y contador > 15 (`cmp r3,#0x0f`, `0f 2b` en `0x45BE`) | `0xE7` (con el gate) | sin medir | Muy bien y con menos latencia, pero Position oscila con el pedal quieto en posiciones medias |
| `exp4` + `cnt63` | 4 cuentas y contador > 63 (`cmp r3,#0x3f`) | `0x57` (con el gate) | sin medir | Sin oscilación y con menos latencia que el original; **adoptado** (ver `idea-contador-pedal.md`) |

Bajar el umbral 4 veces solo redujo el paso a la mitad: el contador de 256
interrupciones seguidas (`0x45be`, `cmp r3,#0xff`) también agrupa el
movimiento y es el siguiente candidato. No usar `asrs #0`: en Thumb un
desplazamiento inmediato de 0 en `ASR` significa 32.

Flasheado desde una PC con Windows real (ver `recovery.md`).

Con `exp2`: el pitch es estable con el pedal quieto (no aparece ruido del
ADC) y, tras recalibrar el pedal, alcanza bien los dos topes.
