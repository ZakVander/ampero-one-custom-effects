# Tone Bender MK III: modelo y módulo

Rama `feature/tone-bender`. Ranura: **Sound Clone 3** (alg 88) de FX1 y
FX2, con `build_firmware.py --tone-bender` (se combina con `--fuzz` y
`--bazz`; no con `--fuzz-fina`, que ocupa Sound Clone 3).

## Circuito

PNP de germanio, riel −9 V (tierra positiva). Ver `spice/README.md`.

1. Entrada: C1 0.1u, polarización R2 220k / R1 47k.
2. Etapa 1: Q1+Q2 en Darlington, colectores unidos a R5 10k; R3 10k en el
   emisor de Q1; R4 3.3k ‖ C7 10u en el de Q2; C4 220p de base a colector.
3. C2 0.22u y el pot Fuzz (100k en serie, 0 Ω = máximo fuzz) a la base de
   Q3; D1 (1N270) de la base a tierra, en inversa.
4. Q3 con emisor a tierra, R7 18k al nudo R6/R8 (10k/10k).
5. Tone: agudos por C3 2.2n/R9 10k desde el colector de Q3, graves por C5
   0.1u desde el nudo R6/R8; pot de 100k que mezcla.
6. R10 220k y Volume 100k.

## Modelo (`tools/tb_model.py`, float64, Python puro)

Trapecio a 8x. Estructura pensada para el tiempo real:

- **Etapa 1:** Q1 lleva casi solo la corriente de R3, así que su V_EB es
  constante (V1 = 0.1148 V). La corriente de Q2 es exponencial en
  V = e2 − b1 − V1, con efecto Early (VAF = 8.17 V: r_o ≈ 21k, pesa
  contra R5). El lazo del emisor (C7 ‖ R4) es una variable (Newton); la
  dependencia del colector (C4 y Early) se linealiza en el paso anterior.
  **Saturación:** c12 no pasa de e2 − VSAT1 (0.1 V) y la corriente de
  emisor que no llega al colector sale por la base y carga C1 (secante).
  Corriente de base de Q1 constante (IB1 = 0.99 µA sobre R1 ‖ R2) e IS de
  Q2 efectiva (1.371µ) para el punto de operación.
- **Q3:** base y colector juntos (Newton 2×2), Gummel-Poon sin carga de
  base (con las fugas y la unión B-C, que en saturación conduce ~25 µA y
  fija la base en −0.14 V), con el Thevenin del lado de C2/Fuzz y la red
  lineal del colector.
- **Tono y volumen:** lineales (red de 5 nudos resuelta por perilla).

### Contra ngspice (`tools/tb_compare.py`, contenedor)

- Punto de operación: todos los nudos a ≤ 20 mV.
- Nivel: ±0.7 dB en los 32 senos (3 mV a 1 V, 196 Hz y 1 kHz, Fuzz y Tone
  en varios puntos).
- Notas que decaen (2.5 s, tres posiciones de Fuzz): ±0.2 dB en todo el
  recorrido.
- Ráfaga: la recuperación de Q3 tras el corte sigue a ngspice (7.5/9.8 mV
  a los 30 ms, 1.87/1.82 mV a los 70 ms).
- Forma de onda muestra a muestra: −4 a −17 dB (los flancos de una onda
  casi cuadrada se corren algunos µs); armónicos 1-5: la fundamental a
  ±0.7 dB; los pares, que están 30-45 dB debajo, difieren más.

## Tiempo real (`tools/tb_sharc_model.py`)

- **Sobremuestreo:** 8x (352.8 kHz) con las tres primeras medias bandas
  del Bazz Fuss (29, 6 y 4 pares). `tb_rt_study.py semibanda` mide la
  energía inarmónica de cada salida (no depende del retardo de los
  filtros): queda como Kaiser a 8x, notas a ±0.5 dB; senos de 2.5 kHz a
  bajo nivel, 2-3 dB peor. Pasar a 16x o 32x no se justifica en costo.
- **Iteraciones fijas:** etapa 1 con 2 iteraciones de Newton (pnjlim de
  SPICE activo), Q3 con 1. Contra ngspice (`TB_ITERS=1 TB_ITERS1=2
  tb_compare.py`): el peor nivel pasa de ±0.72 a +0.81 dB; 1 kHz a 0.3 V
  queda en +0.66/+0.59 dB (con 2 iteraciones, +0.01/−0.10).
- **float32:** el modelo se reformula en desviaciones del reposo y el lazo
  del emisor en z = rs·ie; con `exact=True` (float64) coincide con
  `tb_model` a ~1e-11, salvo cerca de umbrales (abajo).
- **Sensibilidad:** con mucho fuzz la salida muestra a muestra puede
  separarse de la de float64 (hasta 70 % de error RMS) sin que cambie el
  nivel (0.03-0.6 dB). La historia de C7/R4 (constante de ~11 700 pasos)
  acumula ~4e-8 por paso de redondeo; en un cruce de umbral eso corre un
  flanco. Inyectar 1e-4 en esa historia en float64 da la misma
  divergencia (1e-5 no); con Newton completo, +1e-4 da 0.003 y +1e-3 da
  0.13: el circuito es sensible y las iteraciones fijas lo amplifican.
  Por eso esos casos se comparan por nivel y no muestra a muestra.
- **Perillas por bloque** desde tablas (`tb_data.inc`): Fuzz (rf3 y 1/rf3,
  256 entradas), Volume (256; 0 = silencio exacto) y Tone (65 filas de 13
  coeficientes, interpoladas: < 0.01 dB de 50 Hz a 12.8 kHz). Orden de
  los parámetros: Tone, Volume, Fuzz (`P_*`), el de las perillas del pedal;
  ese arreglo de nombres y los valores por defecto (50, 50, 50) ya están
  en el firmware, así que no ocupan el espacio libre que usan el fuzz y el
  bazz.
- **Salida:** `OUTPUT_TRIM = 1`: la escala física; con Volume al máximo el
  pico ronda 1.

### Estudio: 4x en lugar de 8x (para bajar el costo)

En la pedalera, el MK III con Fuzz Face, amplificador, reverb y delay deja
el DSP al límite: al agregar el gabinete aparece "Sistema Sobrecargado".
Como referencia, contados en el código desensamblado de fábrica: Bend Fuzz
~110 ciclos por muestra, Face Fuzz ~120 (filtros + CLIP a 2x), Screamood
~600-650 (filtros + saturación a 4x).

`TB_OS=4 tb_compare.py` (contra ngspice) y `tb_rt_study.py semibanda4`:

| Configuración | Peor nivel contra ngspice | Costo estimado |
|---|---|---|
| 8x, etapa 1 con 2 iteraciones, Q3 con 1 (actual) | ±0.81 dB | ~4540 |
| 4x, Newton completo | ±0.73 dB | (no aplica) |
| 4x, 2 y 1 iteraciones | +3.10 dB (1 kHz, 0.3 V) | ~2550 |
| 4x, 1 iteración en Q3 + predictor limitado a ±20 mV | ±1.79 dB | ~2550 |
| **4x, 2 y 2 iteraciones** | **±0.73 dB** | **~3300** |

- El paso más grande no es el problema (4x con Newton completo sigue a
  ngspice). Lo que falla es una sola iteración de Q3: cada paso cambia más
  y Newton no llega. Más iteraciones en la etapa 1 no cambian nada.
- Predictor (extrapolar b3 y c3 de los dos pasos anteriores): sin límite
  diverge, incluso a 8x; limitado mejora, pero no alcanza. Descartado.
- Aliasing a 4x con Q3 en 2 iteraciones: las notas de guitarra quedan como
  a 8x (±0.15 dB de nivel), salvo el Mi grave con el Fuzz al máximo y Tone
  al medio (8 dB más de energía inarmónica, +1.15 dB de nivel). Los senos
  agudos y fuertes empeoran: 2.5 kHz a 0.3 V con el Fuzz al máximo pasa de
  −14.7 a +5.6 dB de energía inarmónica (−1.7/−2.1 dB de nivel).
- Conclusión: 4x con 2 iteraciones en Q3 ahorra ~25 % (~3300 ciclos), sin
  llegar a la meta de ~2000 de los otros fuzz. La parte que domina es Q3
  (~200 ciclos por paso y por iteración): para bajar más hace falta
  abaratarla (tabla o un modelo de Q3 más simple), a 4x o a 8x.

Hecho en `effects/tone-bender-4x/` (Q3 con tablas, ~1850 ciclos), que es
el que instala el firmware (este 8x queda como referencia): ver su
`modelo.md`.

## Módulo (`effects/tone-bender/`)

`tb_fx1.asm`/`tb_fx2.asm` incluyen `tb_data.inc` (generado con
`tb_sharc_model.py --data`), `tb_core.inc` (contrato, perillas y filtros,
adaptado del Bazz Fuss) y `tb_step.inc` (el paso del circuito). Coincide
bit a bit con `SharcToneBender.process` en el simulador, con todas las
ramas (etapa 1 saturada y pnjlim sin limitar, con log2, con arg ≤ 0 y con
vo ≤ 0). Imagen de 15 KB (caben 27 KB).

Costo estimado: **~4540 ciclos por muestra** (instrucciones más 2 por salto
sin `(DB)`): con una cadena típica quedan ~5900 libres. Un Tone Bender en
FX1 y otro en FX2 a la vez no entran. Lo que más pesa: Q3 (una iteración
2×2 con 5 exponenciales), el paso de la etapa 1, exp2 (de a pares,
intercalado) y los recíprocos.

Pruebas: `tools/tests/test_tb_sharc_model.py` (tablas, reformulación,
arranque, escala completa, nivel contra la referencia) y
`tools/tests/test_tb_asm.py` (datos al día, bit a bit con bloques
irregulares y vacíos, desactivar/reactivar, FX2, ramas, costo).

## Pendiente

1. Probar en la pedalera: `work/patched/ampero_cfw_mk3.bin` (solo el MK III)
   y `work/patched/ampero_cfw_bazz_fuzz_mk3.bin` (con el Bazz y el Fuzz
   Factory). Revisar nivel, ruido, carga del DSP y las tres perillas en
   FX1 y FX2, desde la pedalera y el editor.

Editor de escritorio: `editor_xml.py ... --tone-bender` (con `--fuzz
--bazz` para ese firmware): nombre, 3 perillas en las posiciones de los
efectos de fábrica de 3 perillas, ayuda e imagen de Bend Fuzz. Paquete:
`work/release-2026-12-17-mk3/` (firmware y `editor/`).
