# Estudio: un efecto propio en una ranura de Sound Clone

Objetivo: agregar un efecto sin quitar ninguno de los efectos de fábrica,
usando una de las ranuras de Sound Clone (FX1/FX2 86–90, AMP 79–83).
Análisis estático del firmware V3.1 y del Ampero Editor V1.6.0 (2026-12-05);
nada probado en el equipo.

## Conclusión

**Es factible y el riesgo es moderado.** Para el firmware, una ranura de
Sound Clone es casi un efecto normal: tiene 5 parámetros en las tablas de
siempre y un módulo propio en el SHARC. Lo especial se reduce a tres cosas:

1. el **nombre** sale del archivo de clon guardado en la flash;
2. al elegirla, el ARM **envía al DSP los datos del clon** (8 KB);
3. el **editor** tiene una pantalla propia para importar clones.

Ninguna de las tres impide poner otro módulo. Usar **Sound Clone 5** de FX
(FX1 90 y FX2 90) cuesta **una de las 5 posiciones de clon de FX**. Las 5 de
AMP (6–10) no se tocan.

## Las 10 posiciones de clon

- En la flash, en `0x660000 + n · 0x2020` (`n` = 0–9): 32 bytes de nombre y
  8 KB de datos (`FUN_000254e0` lee el nombre; `FlashDataProcess.c`).
- **FX1 y FX2 comparten las posiciones 1–5:** la ranura `86 + k` de
  cualquiera de los dos bloques usa la posición `k`. **AMP usa la 6–10:**
  la ranura `79 + k` usa la posición `5 + k` (el código resta `0x4A`).
- El editor borra una posición por SysEx (`FUN_0000b314`, llamada desde el
  despachador `FUN_0002c18c`).

## ARM

### Nombre del efecto (`FUN_00015a68`)

Despacha por tipo de bloque (tabla en `0x803657D8 + 0xCC`). Casos: FX1
`0x15C28`, FX2 `0x15CE8`, AMP `0x15B24`.

```
si algoritmo < 86 (AMP: < 79):  nombre = tabla de nombres [algoritmo]
si no:
    lee los 32 bytes de nombre de la posición de clon
    si el primer byte es 0xFF (posición vacía):
        nombre = "Sound Clone k"         (cadenas en la ITCM, junto al código)
    si no:
        nombre = el del archivo de clon  (bytes 0xFF → 0)
```

Cadenas "Sound Clone 1…5" (16 bytes cada una): FX1 en `0x15C98`, FX2 en
`0x15D5C`; AMP ("Sound Clone 6…10") en `0x15B98`.

### Elegir el efecto o cargar un preset

`FUN_00004b54` (elegir algoritmo), `FUN_00029234` (también llamada por el
despachador SysEx) y `FUN_00023fb4` (cargar preset) hacen lo de siempre:
guardar el algoritmo, preparar los parámetros y enviarlos al DSP. Además, si
el algoritmo es ≥ 86 (FX) o ≥ 79 (AMP), llaman a `FUN_00029cf4`:

- copia los 8 KB de datos de la posición de clon a un búfer, o ceros si la
  posición está vacía;
- si el efecto está encendido, los envía al DSP (`FUN_0000304c`, con
  reintentos).

`FUN_00029234` repite el envío aunque el algoritmo no haya cambiado.

### Parámetros

Sin casos especiales: 5 parámetros (Gain, VOL, Bass, Middle, Treble) en la
tabla plana de nombres, cantidad en `0x80366374` y máximo por defecto (100).
Los nombres se cambian igual que los de Screamood (`arm_names.py`: punteros
de FX1 y la rutina del caso FX2, que habría que extender a otro algoritmo).

## DSP (SHARC)

- Cada ranura tiene su propio módulo (`0x6B50` bytes, idéntico en las 5 de
  cada bloque), con las mismas zonas de memoria que el resto de su bloque.
  El gate ocupa 9172 bytes: cabe de sobra.
- El programa base le pasa a `init` un segundo argumento `ctx = 0x200400`
  (los datos del clon) en lugar de `0x200000`. Un módulo propio puede
  ignorarlo.
- Los 8 KB que envía el ARM no van a la zona del módulo.

## Ampero Editor

- `algorithm.xml`: "Sound Clone 1…5" son FX1/FX2 `Index` 86–90 con las 5
  perillas. Se pueden renombrar como hicimos con Screamood.
- El ejecutable tiene **lógica propia** para los clones, que no sale del
  XML: el botón "Import Sound Clone File" (`.clo`, `.nam`, `.tone`), el
  diálogo "Select a position to import your sound clone file", que arma la
  lista de posiciones por bloque (FX1, FX2, AMP) con el prefijo
  `"Sound Clone "`, y la imagen fija `/Sound Clone.png`.
- Sin probar: si al renombrar la entrada 90 el editor la sigue tratando como
  clon (imagen, botón de importar), y si el diálogo de importación sigue
  ofreciendo la posición 5.

## Variante de prueba: copia del gate en Sound Clone 5

Implementada para validar la ranura con un módulo que ya funciona. Ya no
está en las herramientas: la ranura la ocupa el wave shaper
(`effects/wave-shaper/descripcion.md`). Se genera desde el commit
`61eea8c`:

```
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
    --sound-clone5 -o work/patched/ampero_cfw_clone5.bin
python3 -B tools/editor_xml.py work/editor/nsis/Resource/Ampero \
    --sound-clone5 -o work/editor-asym-gate-clone5
```

- **DSP:** los mismos `gate_fx1.asm`/`gate_fx2.asm` en FX1 90 y FX2 90 (las
  zonas de memoria son las de la casilla, no las del algoritmo). La imagen
  conserva la cabecera `eh_ges` y el `FINAL_INIT` de Sound Clone: la
  cabecera difiere de la de Screamood en una palabra (`0x10` en lugar de
  `0x20`), de significado desconocido.
- **ARM:**
  - nombre "Asym Gate 2" en las cadenas "Sound Clone 5" de FX1 y FX2;
  - entradas de FX1 90 → las mismas cadenas que FX1 33;
  - la rutina de FX2 acepta los algoritmos 4 y 90 (36 de los 40 bytes
    libres):

    ```
    cmp r1,#4 ; beq tabla ; cmp r1,#90 ; bne 0x17700 ; tabla: adr ; ldr.w ; bx lr
    ```

  Verificado en el emulador de Ghidra (`EmuNames.java`, que ahora también
  ejecuta a mano `pop {…, pc}`): de 2202 nombres solo cambian los de FX1 33
  y 90 y FX2 4 y 90.
- **Rango de los parámetros** (emulando `GetParaMaxVal`): en Sound Clone 5
  los 5 van de 0 a 100. En Screamood, Fat y Air tienen máximo 1
  (interruptores). Por eso Octave up y Aggressive se ven como **perillas**
  en la ranura 90: el módulo las toma como apagadas en 0 y encendidas con
  cualquier otro valor.
- **Editor:** "Asym Gate 2" con 5 perillas, ayuda propia e imagen.

### Qué probar

1. Arranque normal; Asym Gate (Screamood) sigue funcionando en FX1 y FX2.
2. En la lista de FX1 y FX2, "Sound Clone 5" se llama "Asym Gate 2" (con la
   posición de clon 5 vacía) y sus parámetros tienen los nombres nuevos.
3. Asym Gate 2 suena igual que Asym Gate; Octave up y Aggressive se
   encienden con cualquier valor mayor que 0.
4. Sound Clone 1–4 siguen funcionando, y también los clones de AMP.
5. Editor: cómo se ve Asym Gate 2, si mantiene la imagen o el botón de
   clon, y qué ofrece el diálogo de importación para la posición 5.

### Resultado (2026-12-05)

`ampero_cfw_clone5.bin` (checksum `0xD8`) en la pedalera y
`editor-asym-gate-clone5` en el editor:

1. Arranque normal; Asym Gate sigue funcionando en FX1 y FX2. **Bien.**
2. "Asym Gate 2" aparece en FX1 y FX2 con los nombres nuevos. **Bien.**
3. Suena igual que Asym Gate. **Bien.**
4. Sound Clone 1–4 y los clones de AMP siguen funcionando. **Bien.**
5. Editor:
   - muestra la imagen (la copia de la de Screamood) y **sigue mostrando
     el botón "Import Sound Clone File"**: esa lógica va por número de
     ranura, en el ejecutable;
   - el diálogo de importación **sigue ofreciendo la posición 5**;
   - mover una perilla desde el editor la cambia en la pedalera.

Conclusión: **la ranura funciona** para un efecto propio. Lo único que queda
abierto es que el editor permite importar un clon en la posición 5. Si se
hace, la pantalla mostraría el nombre del clon (el sonido seguiría siendo el
del módulo propio).

## Plan propuesto (Sound Clone 5 de FX)

| Parte | Qué hacer | Herramienta |
|---|---|---|
| DSP | Módulo propio en FX1 90 y FX2 90 | `sharc_patch.py` (como el gate) |
| ARM: parámetros | Nombres de FX1 90 y FX2 90 | `arm_names.py`, generalizado |
| ARM: nombre del efecto | Cambiar la cadena "Sound Clone 5" de FX1 y FX2 (máx. 15 caracteres) | Edición en el lugar |
| Editor | Renombrar la entrada `Index` 90 de FX1 y FX2 | `editor_xml.py`, generalizado |

Lo que queda por decidir o probar:

- **Si se importa un clon en la posición 5**, la pantalla mostraría su
  nombre en lugar del nuestro, aunque el sonido seguiría siendo el del
  módulo propio. Se puede evitar con un desvío de código (como el de FX2)
  que ignore el clon en la ranura 90, o simplemente no usar esa posición.
- Los presets que tengan Sound Clone 5 pasarían a sonar con el efecto
  nuevo.
- Hay que probar en el editor cómo se ve la ranura renombrada y qué ofrece
  el diálogo de importación.
