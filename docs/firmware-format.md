# Formato del firmware oficial de la Ampero One

Análisis de `Ampero One_firmware_V3.1.bin` (10 750 288 bytes, `0xA40950`),
publicado el 31/01/2026 y compatible con el Ampero Editor V1.5.0. Es un
análisis estático: no se ha probado nada en el equipo.

Notación: enteros en little-endian. "Offset" es la posición absoluta dentro
del archivo.

## Cabecera (`0x00`–`0x4F`)

| Offset | Valor (V3.1) | Interpretación |
|---|---|---|
| `0x00` | `"FRMW"` | Magic |
| `0x04` | `0x00A40920` | Tamaño desde `0x30` hasta el final (= archivo − 0x30) |
| `0x08` | bytes `03 00 01 03` | Versión: `0x0B` = mayor, `0x0A` = menor (V2.1 trae `03 00 01 02`). `0x08` = 3 sin interpretar |
| `0x0C` | `0x00E30000` | **Checksum** en el byte `0x0E` (ver Integridad); `0x0C`, `0x0D` y `0x0F` valen 0 |
| `0x10` | `"Ampero One"` | Modelo, relleno con ceros |
| `0x20` | `0x00000001` | Desconocido |
| `0x30` | 4 × (offset, tamaño) | Tabla de secciones. Los offsets son relativos a `0x30` |

Comparación de secciones con V2.1 (`0xD84110` bytes): ARM `0x4EC800`,
SHARC `0x7D9000` (mucho mayor que en V3.1), modelos `0x468C0` (igual) y
presets `0x78000` (igual).

Tabla de secciones (contigua: cada offset más su tamaño da el offset de la
siguiente, y la última termina exactamente al final del archivo):

| # | Offset rel. | Offset abs. | Tamaño | Contenido probable |
|---|---|---|---|---|
| 1 | `0x20` | `0x50` | `0x4EE040` (4.9 MB) | Aplicación ARM (i.MX RT, Cortex-M7) |
| 2 | `0x4EE060` | `0x4EE090` | `0x494000` (4.6 MB) | Código y datos del DSP SHARC |
| 3 | `0x982060` | `0x982090` | `0x0468C0` (282 KB) | Datos de modelos de amplificadores y gabinetes |
| 4 | `0x9C8920` | `0x9C8950` | `0x078000` (480 KB) | Presets de fábrica y ajustes (relleno `0xFF`) |

## Sección 1: ARM

- `0x50`: subcabecera de 4 palabras: `0x0008001C`, `0x0004B204`,
  `0x000CB220`, `0x004A2E20`. Relaciones que se cumplen en V2.1 y V3.1:
  `w3 = w1 + w2` y `w2 + 0x1C + w4` = tamaño de la sección
  (`0x4B220 + 0x4A2E20 = 0x4EE040`), es decir, `w4` es el tamaño de un
  bloque que empieza en `w2 + 0x1C` y llega al final. Significado aún por
  confirmar.
- `0x60`: marca `55555555 AAAAAAAA A5A5A5A5`.
- `0x6C`: tabla de vectores Cortex-M: SP inicial `0x20004C00` (DTCM), reset
  `0x000005A9` (Thumb). Indica una imagen enlazada en `0x0` (ITCM).
- Mapa de entropía:
  - `0x00000–0x50000`: código (~7.0).
  - `0x50000–0xD0000`: datos de baja entropía.
  - `0xE0000–0x140000`: entropía 8.0, probablemente comprimido (¿imágenes o
    fuentes?).
  - `0x140000–0x350000`: recursos dispersos.
  - `0x300000–0x350000`: ceros.
  - `0x3A0000–0x4EE000`: entropía ~6, por determinar.
- Cadenas de interés: nombres de efectos y parámetros (~`0x4E3000`) y las
  fuentes de control `MIDI`, `EXP 1`, `USB`, … También aparecen
  `encodeKey Testing...` y `HOTONE MP80 PRODUCT`.

## Sección 2: SHARC

- `0x4EE090`: subcabecera `0x10`, `0x00011B9C`, `0x00011BAC`, `0x003E8CEC`.
- Después vienen datos con entropía ~6, típicos de instrucciones SHARC de
  48 bits. Falta identificar el formato (¿loader stream de Analog Devices?).

## Integridad

**Resuelto (03/12/2026, análisis diferencial V2.1 vs V3.1):** el byte `0x0E`
es la **suma de todos los bytes desde `0x30` hasta el final del archivo,
módulo 256** (la misma región que mide el campo de tamaño en `0x04`).

| Versión | Tamaño | Suma 8 bits de `file[0x30:]` | Byte `0x0E` |
|---|---|---|---|
| V2.1 | `0xD84110` | `0x09` | `0x09` |
| V3.1 | `0xA40950` | `0xE3` | `0xE3` |

Ninguna otra variante probada (CRC32, CRC16, XOR, sumas de 16 bits, otras
regiones) coincide en ambos archivos. Para recalcularlo tras modificar el
firmware: `file[0x0E] = sum(file[0x30:]) & 0xFF`.

**Confirmado en el editor:** la validación completa es `FUN_00447b80`
(única llamada desde `FUN_0055cfd0`). Recibe una copia de la cabecera y el
puntero al archivo, y devuelve:

| Código | Comprobación |
|---|---|
| `−1` | Magic `FRMW` en `0x00` |
| `−2`/`−3`/`−5`/`−10` | Modelo en `0x10` (16 bytes) según el equipo conectado; `−3` = `"Ampero One"` |
| `−4` | Suma de 8 bits: `size = file[0x04]`, suma `file[0x30 .. 0x30+size)` con `PADDB` (SSE, módulo 256) y compara con `file[0x0E]` (`0x447c2a`–`0x447cb9`) |
| `0` | Correcto |

No se valida la versión ni hay otra comprobación del archivo. Después de
validarlo, el llamador usa los tamaños de las secciones de la cabecera para
partirlo y enviarlo. **Falta saber** si la pedalera (bootloader o aplicación)
hace su propia verificación al recibirlo; eso no está en el editor.

### Historial (antes del diferencial)

Probé CRC32 (zlib y MPEG-2), CRC16-CCITT y sumas de 8, 16 y 32 bits sobre la
carga completa y sobre cada sección. Ningún resultado aparece en las cabeceras
ni al final del archivo. **Por ahora no hay checksum identificado** por fuerza
bruta, pero el editor **sí valida un CRC** (ver abajo). *(La suma de 8 bits no
se detectó porque se comparó contra palabras de 32 bits completas, no contra
el byte `0x0E`.)*

### Qué se descartó (03/12/2026)

- **No es un flujo comprimido estándar.** Barrido de firmas gzip (`1f 8b 08`),
  zlib (`78 01/9c/da`), LZ4 y xz: 0 flujos válidos (488 candidatos `78 xx`,
  ninguno descomprime). Las zonas de entropía 8.0 son código DSP crudo o datos
  cifrados, no compresión. Por tanto el "CRC error" **no** es el CRC de un
  gzip interno.
- **No cuadra una zlib-CRC32 simple.** Barrido exhaustivo: CRC32 sobre
  `file[0x30:]`, `file[0x50:]`, cada sección (con y sin su subcabecera de 16
  bytes, y sin los últimos 4 bytes), y sobre el archivo con cada palabra de la
  cabecera puesta a cero, comparado contra todas las palabras de 32 bits de la
  cabecera y de las 4 subcabeceras. **0 coincidencias.**

### Dónde vive la validación (editor, por desensamblado)

- El editor incluye una **zlib** completa; su `crc32()` es
  `FUN_006187c0` (slice-by-8, tablas en `0x01a52100`/`500`/`900`/`d00`, poly
  reflejado `0xEDB88320`, `init=0xFFFFFFFF`, XOR final). Todos sus ~40
  llamadores están dentro de la propia zlib/libpng/NAM (deflate, inflate,
  gzip), así que esa `crc32()` es de la librería, no necesariamente la del
  chequeo del firmware.
- Las cadenas de error del firmware (`Firmware file CRC error`,
  `This firmware is not compatible with Ampero One`) **no tienen xrefs
  resueltas** por Ghidra (se arman en runtime como CString/recurso). La única
  que sí, `Firmware file type error`, la usa el **formateador de mensajes**
  `FUN_005aed10(obj, code)` con `code` ∈ {−1,−2,−3,−4}.
- El único llamador de ese formateador es el **despachador gigante**
  `FUN_005ab540` (máquina de estados de la comunicación con el equipo; el
  flasheo es un caso del `switch`). Ahí dentro está la validación, pero
  requiere lectura manual en la GUI de Ghidra (función de ~745 líneas
  descompiladas, con muchos `case`).

**Desenlace:** la sospecha de CRC32 era falsa; el análisis diferencial
(V2.1 vs V3.1) encontró la suma de 8 bits y la validación real resultó estar
en `FUN_00447b80`, fuera del despachador (ver el inicio de esta sección). Se
llegó a ella porque `=FRMWt` no es una cadena sino la instrucción
`cmp eax, 0x574D5246` + `je`. El proyecto de Ghidra ya analizado está en
`work/editor-ghidra/` (reutilizable con `-process -noanalysis`).

## Análisis del Ampero Editor (V1.6.0 para Windows)

Instalador NSIS. El ejecutable `Ampero Editor.exe` es un PE32 de 32 bits
(x86), construido con MFC/MSVC140 y Qt-less (usa MFC + Direct2D). Análisis
estático; no se ejecutó.

### Transporte: USB-MIDI (no HID, no WinUSB)

Las únicas DLL de dispositivo que importa son `WINMM.dll`. Usa la API MIDI
clásica de Windows: `midiInOpen`, `midiOutOpen`, `midiOutLongMsg`,
`midiInAddBuffer`, `midiInPrepareHeader`, etc.

**Conclusión:** el editor se comunica con la pedalera **enteramente por
USB-MIDI mediante SysEx** (`midiOutLongMsg` = envío de mensajes SysEx largos).
La actualización de firmware también viaja por ese canal. Aunque la One no
tenga conector MIDI físico, se presenta como dispositivo USB-MIDI de clase.

Implicaciones:
- El protocolo de actualización se puede **capturar** (monitor MIDI o captura
  USB) sin desensamblar: observando el SysEx que el editor envía al actualizar.
- La ingeniería inversa del protocolo SysEx de la Ampero II
  (`github.com/dtnprt/ampero2-com-re`) es una referencia directa (framing
  SysEx, LZO, catálogo de comandos).

### Validación del firmware (cadenas del editor)

- `=FRMWt` — no es una cadena: son los bytes de `cmp eax, 0x574D5246`
  (magic `FRMW`) dentro de `FUN_00447b80`.
- `Firmware file CRC error - file may be damaged` — el mensaje dice "CRC",
  pero la comprobación real es la suma de 8 bits del byte `0x0E` (ver
  Integridad).
- `Firmware file type error`.
- `This firmware is not compatible with Ampero One` / `... Ampero` — valida
  el modelo (código interno **MP80** = Ampero One; cf. `update_firmware_mp80`,
  `GeneralSettingContent_MP80`).
- Clases C++ presentes: `FirmwareUpdate`, `UpdateFirmware`,
  `UpdateFirmwareContent`.
- Avisos: `CAUTION: ALL USER PRESETS WILL BE ERASED AFTER FIRMWARE UPDATING`
  → la actualización borra los presets de usuario.

El algoritmo, la región y los códigos de retorno están en la sección
Integridad.

### Recuperación

Ver `docs/recovery.md`: existe un bootloader con la pantalla "Firmware
Update / Restore", pero falta confirmar la combinación de botones de la One
antes de instalar nada modificado.

## Efecto tipo Whammy

- Nombre en el firmware: **Classic PS** (agregado en V2.1, "based on
  Whammy").
- Posibles parámetros relacionados: `Hi Pitch`, `Low Pitch`.
- Estrategia candidata: cuantizar a semitonos el valor de EXP 1 en el código
  ARM antes de enviarlo al parámetro del DSP.
