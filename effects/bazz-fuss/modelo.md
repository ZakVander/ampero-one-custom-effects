# Bazz Fuss: modelo y plan de pruebas

> **Ranura actual:** en lugar de Smart Gate (FX1 9, FX2 31); ver `docs/ranuras.md`. Lo que este documento dice de Screamood o de Sound Clone es de la versión anterior.

Ranura original: Sound Clone 2 (alg 87).

## Circuito

Darlington MPSA13 en emisor común, diodo 1N914 de colector a base
(realimentación), C1 = 2.2 uF de entrada, R1 = 10 kOhm a Vcc = 9 V,
C2 = 0.1 uF a la salida y potenciómetro de volumen Rp = 100 kOhm.

Fuente de entrada ideal (A·Vi, sin resistencia en serie). Es realista porque en
la Ampero la guitarra ya pasó por el buffer y el ADC.

## Cambios respecto de las ecuaciones originales

1. **Saturación (Ebers-Moll).** Con `I_C = β·I_B` sin límite, V_C puede llegar
   a −91 V. Se agrega la unión base-colector de Q1 al modelo equivalente.
2. **Salida.** `I_C2 = −V_A/R_p` y `V_o = α·V_A`. La forma `α·I_C2 = −V_o/R_p`
   se anula con α = 0.
3. **Coeficiente de emisión del diodo** (n_D ≈ 1.75).
4. **Perillas:** ganancia `A = 0.01·1000^(φ/100)` (0.01 a 10; 0.316 en el centro; antes 0.1–10, ampliado porque el circuito recorta desde ~4 mV);
   volumen `α = φ/100`.

## Modelo de los dispositivos

Darlington como un solo transistor equivalente (Ebers-Moll):

```
I_F = I_SF·(exp(V_B/(n_F·vT)) − 1)          unión B-E compuesta
I_R = I_SR·(exp((V_B − V_C)/(n_R·vT)) − 1)  unión B-C de Q1 (saturación)
I_C = I_F − I_R·(1 + 1/β_R)
I_B = I_F/β_F + I_R/β_R
```

Diodo: `I_D = I_DS·(exp((V_C − V_B)/(n_D·vT)) − 1)`.

| Parámetro | Valor inicial | Origen |
|---|---|---|
| n_F | 2 | dos uniones en serie; hoja de datos ~2.2 (5–10 mA); macromodelo 2.0 a 1 mA |
| I_SF | anclada al punto de operación | `tools/bazz_fit.py` (1.82e-12 A) |
| β_F | 10 000 | hoja de datos (mín. 5000 a 10 mA) |
| n_R, I_SR, β_R | 1, ~1e-14 A, ~1 | ajustar para V_CE(sat) ≈ 0.6–0.9 V |
| n_D, I_DS | 1.752, 2.52e-9 A | modelo SPICE común del 1N4148/1N914 |

Todos se calibran contra la referencia de ngspice (prueba M2).

## Discretización (trapezoidal, paso T)

Capacitor: `i[n] = G·v[n] − h[n]`, con `G = 2C/T` y `h[n] = G·v[n−1] + i[n−1]`.

```
s   = G1·A·Vi − h1
t   = Vcc/R1 − h2/(1 + G2·Rp)
G_c = 1/R1 + G2/(1 + G2·Rp)

Base:      I_B(V_B,V_C) − I_D(V_C − V_B) + G1·V_B = s
Colector:  I_D(V_C − V_B) + I_C(V_B,V_C) + G_c·V_C = t

I_C2 = −(G2·V_C + h2)/(1 + G2·Rp),   V_A = −Rp·I_C2,   V_o = α·V_A
```

La parte no lineal depende solo de (s, t): `(V_B, V_C) = g(s, t)`, la misma
para cualquier posición de las perillas.

## Implementación propuesta

- Referencia: Newton 2×2 en float64 (paso limitado en las exponenciales).
- Tiempo real: tabla 2D g(s, t) calculada offline con interpolación bilineal
  (~50–80 ciclos), o Newton 2×2 con semilla de la muestra anterior si la tabla
  no alcanza la precisión. Sobremuestreo según el aliasing medido.
- Arranque en el punto de operación de DC (capacitores abiertos).

## Plan de pruebas

Dos referencias:

- **Las ecuaciones** (Newton float64 con sobremuestreo alto) son la fuente de
  verdad para la implementación: tabla, float32 y ensamblador se comparan contra
  ellas con tolerancias estrictas (M7–M12).
- **ngspice** con el Darlington de dos NPN es informativo: no se espera que
  coincida, porque las ecuaciones suponen un solo transistor equivalente. Sirve
  para calibrar los parámetros (M2) y reportar las diferencias (M1, M3–M6), sin
  aprobar ni reprobar.

| Id | Prueba | Criterio propuesto |
|---|---|---|
| M1 | Punto de operación de DC (V_B, V_C, I_C) | ±5 mV, ±2 % |
| M2 | Curvas del dispositivo: Ic(V_BE) de 1 uA a 10 mA, V_CE(sat) | ±20 mV en V_BE; ±50 mV en V_CE(sat) |
| M3 | Respuesta en frecuencia a 10 mV (20 Hz–20 kHz) | ±0.5 dB |
| M4 | Senos de 100 y 500 mV a 100 Hz y 1 kHz, A ∈ {0.1, 1, 10} | error RMS < 5 %; armónicos 2–10 ±1 dB |
| M5 | Nivel de recorte: mínimo y máximo de V_C | ±50 mV |
| M6 | Corrimiento de polarización tras una ráfaga (carga de C1) | constante de tiempo ±10 % |
| M7 | Perillas: α = 0 da silencio exacto; mapeo de A en 0, 50 y 100 | exacto |
| M8 | Robustez: escala completa con A = 10 sin NaN ni divergencia | sin fallos |
| M9 | Tabla o float32 contra Newton float64 | error RMS < 1 % |
| M10 | Aliasing (seno de 2.5 kHz a nivel alto) | < −60 dB |
| M11 | Arranque sin golpe (primeros 100 ms) | sin transitorio > −60 dB |
| M12 | Costo en el simulador del SHARC | ≤ 2000 ciclos/muestra |

## Fases

1. Referencia de ngspice (.cir) y caracterización.
2. Modelo Python float64 + pruebas M1–M8.
3. Tabla o float32, sobremuestreo y costo (M9–M12).
4. Ensamblador del SHARC, bit a bit contra el modelo en el simulador.
5. Firmware (Sound Clone 3) y prueba en la pedalera.

## Decisiones pendientes

Decididas (2026-12-14): escala 1.0 = 0.5 V; Vcc = 9 V; Sound Clone 2 (alg 87);
recomendaciones aceptadas; modelo del MPSA13 para ngspice.

- Modelo SPICE del MPSA13: no se encontró uno oficial accesible (onsemi lo da
  por obsoleto; las copias en foros no se pudieron descargar).
- Verificar que la variante fina del Fuzz Factory (`merge_slots`, ranuras 88 y
  89) no use bytes de la ranura 87.

## Resultados de la fase 1 (ngspice, informativo)

`tools/bazz_ref.py` (≈6 s, casos en paralelo) → `spice/ref/caracterizacion.json`
y `spice/ref/ondas.npz`.

- **Punto de operación:** V_B = 1.028 V, V_C = 1.182 V, I_C ≈ 0.78 mA. El
  diodo cae 0.154 V porque lleva solo I_B.
- **Dispositivo (rango del circuito, 1 uA–0.9 mA):** n ≈ 1.46–1.52,
  Is ≈ 1.5e-15–3.8e-15 A (error en V_BE ≤ 7 mV). β varía de 263 (2 uA) a
  13 000 (1 mA). V_CE(sat) ≈ 0.45–0.70 V con V_B ≈ 1.03 V.
- **Pequeña señal:** 42 dB (×126), plana hasta 20 kHz; −10 dB en 10 Hz.
- **Recorte:** con cualquier A del rango, V_C queda entre ~0.42 V y ~1.53 V
  (el diodo la sujeta a V_B + V_D): la salida es de ~1.1 Vpp aun con 10 mV
  de entrada. El circuito recorta desde ~4 mV de entrada en la base.
- **Corrimiento de polarización:** fuerte con señales grandes (V_B media
  hasta −0.15 V con A = 10); en 1 kHz, 500 mV y A = 1, H2 supera a la
  fundamental (+9.5 dBc). Tras una ráfaga, V_C vuelve al punto de operación
  en ~20–50 ms.
- **Caso extremo (A = 10):** V_C baja hasta −1.31 V y pasan ~66 mA por el
  diodo interno C-E del macromodelo y por el 1N914 (la fuente ideal empuja a
  través de C1). Las ecuaciones no tienen ese diodo; no está claro que el
  MPSA13 real lo tenga (es parte de la plantilla de MODPEX).
- Tolerancias: `reltol=1e-6` con abstol/vntol por defecto; `abstol=1e-15`
  atasca la ráfaga después del corte.

## Resultados de la fase 2 (modelo float64)

- `tools/bazz_fuss_model.py` (Python puro): Newton 2×2 con determinante
  desarrollado (sin cancelación g_d²), predictor de la base (sigue a la
  entrada por C1), paso máximo 0.2 V y extensión lineal de la exponencial
  sobre arg = 40. Arranca en el punto de operación.
- `tools/bazz_fit.py` → `parametros.json`: n_f = 1.446, is_f = 1.18e-15,
  β_f = 11 259, n_r = 1.274, is_r = 1.23e-11, β_r = 6.28; diodo
  n_d = 1.752, is_d = 2.52e-9. Saturación: residuo ≤ 11 mV.
- `tools/tests/test_bazz_fuss_model.py`: 13 pruebas (M2, M7, M8, M11,
  residuo, ganancia lineal ±0.05 dB, convergencia 4x/16x).
- `tools/bazz_report.py` (informativo, ~3 s en paralelo), contra ngspice:
  - Punto de operación: −10 mV en V_B y V_C.
  - Pequeña señal: +3.3 dB (45.5 contra 42.1). ngspice equivale a n ≈ 2.1
    en el punto de operación (alta inyección, IKF = 1 mA); con n_f ajustada
    solo en 0.1–0.9 mA baja a +2.1 dB.
  - Senos con A ≤ 1: RMS ±5 %, rango de V_C ±30 mV, V_B media ±15 mV, H3
    ±2–5 dB. H2 difiere mucho en niveles bajos (−22 contra −44 dBc).
  - A = 10 con 500 mV y la ráfaga: el modelo deja V_C hasta −8 V; ngspice
    la sujeta en −1.3 V con el diodo C-E interno del macromodelo.
  - Iteraciones de Newton a 8x: media 3–7, máximo 15 (cuadrada de 10 V: 76).

## Decisiones tras revisar la hoja de datos (2026-12-14)

Hoja de datos onsemi MPSA13/D: internamente solo dos NPN en Darlington, sin
resistencias B-E ni diodo C-E. Las gráficas empiezan en 5 mA (el circuito
trabaja en 0–0.9 mA, donde el macromodelo es extrapolación de su ajuste).

- **Sin diodo C-E** en las ecuaciones (es parte de la plantilla de MODPEX).
  Con A·Vi de varios voltios el transistor real llegaría a la ruptura
  inversa B-E de Q2, que ningún modelo incluye; fuera del uso del pedal.
- **n_F = 2** con is_f anclada al punto de operación de ngspice. Sin codo de
  alta inyección: el IKF = 1 mA del macromodelo no tiene respaldo en la hoja
  de datos (la hFE sube hasta ~100 mA).
- Resultado: punto de operación exacto (V_B ±0.01 mV, V_C −1.4 mV), ganancia
  de pequeña señal 42.6 dB (ngspice 42.1), saturación ±2 mV; V_BE ±2.8 mV
  entre 0.3 y 0.9 mA pero hasta 88 mV a 1 µA. RMS de los senos −1 a −8 %.
- H2 en niveles bajos sigue difiriendo (−20 a −10 dBc contra −44 a −40):
  diferencia conocida, probablemente por la β variable del macromodelo.

## Fase 3: estudio de tiempo real (`tools/bazz_rt_study.py`)

Sobremuestreo con FIR de Kaiser polifásico (16 coeficientes por fase, β = 8).

**Rangos (notas sintéticas y senos, 8x):** u = s/g1 entre −11 y +2.6 V; t
entre 0.867 y 0.912 mA (la carga de salida es liviana). Newton float64: media
3–7 iteraciones, máximo 33 con A = 10.

**Aliasing** (senos de 500 mV; componentes inarmónicas de la diferencia con
32x, dB respecto de la fundamental). Nivel y polarización son idénticos de 2x
a 64x; lo que cambia es el aliasing:

| f0 | A | 4x | 8x | 16x | inarmónico propio del circuito |
|---|---|---|---|---|---|
| 1 kHz | 0.1 | −60 | −68 | −77 | −58 |
| 1 kHz | 1 | −25 | −40 | −51 | −34 |
| 1 kHz | 10 | −48 | −57 | −67 | −62 |
| 2.5 kHz | 0.1 | −50 | −65 | −77 | −57 |
| 2.5 kHz | 1 | −7 | −18 | −34 | −32 |
| 2.5 kHz | 10 | −44 | −51 | −58 | −56 |

Con A ≈ 1 la salida tiene flancos casi verticales; −60 dB (M10) no se
alcanza ni a 16x en ese caso. Con notas que decaen la medida no es válida
(el error de los flancos se ensancha fuera de los armónicos).

**Tabla g(u, t):**
- Bilineal con paso uniforme no sirve: V_C cruza todo el recorte en ~9 mV de
  u (ganancia ×126) y las esquinas (saturación, diodo) caen en una celda.
- Tabular i1 = I_B − I_D en vez de V_B da exactamente lo mismo (i1 =
  g1·(u − V_B), lineal); la historia sí se simplifica: h1 ← h1 + 2·i1.
- Hermite en u (derivadas exactas por la función implícita) con paso de
  1 mV en u ∈ [0.98, 1.08] y más grueso afuera, lineal en t:

| puntos en t | tamaño (float32) | error RMS peor caso | A = 1 | A = 10 |
|---|---|---|---|---|
| 2 | 9.8 KB | 4.3 % | 0.47 % | 0.11 % |
| 3 | 14.6 KB | 2.1 % | 0.22 % | 0.05 % |
| 5 | 24.4 KB | 0.77 % | 0.09 % | 0.02 % |
| 9 | 43.9 KB | 0.12 % | 0.02 % | 0.003 % |

El peor caso siempre es A = 0.1 (ganancia alta en la zona lineal). La tabla
depende de la frecuencia interna (g1, gc): una tabla por sobremuestreo.

**Costo estimado** (ciclos por muestra de 44.1 kHz): tabla ~70 por muestra
interna; filtros ~260–520 (16 coeficientes por fase, subir y bajar).
8x ≈ 800–1100; 16x ≈ 1400–1650. Newton float32 (~150 por iteración ×
3–7) no cabe ni a 4x.

## Fase 3: modelo de tiempo real (`tools/bazz_sharc_model.py`)

Es la especificación del módulo: float32 con el orden de operaciones del
ensamblador. Decisiones del usuario: 16x y criterio M10 nuevo ("a 16x, el
aliasing no supera el contenido inarmónico propio del circuito + 3 dB").
Se habían aprobado dos ranuras, pero alcanza **una** (Sound Clone 2,
alg 87).

**Nivel de salida (decidido):** A máxima = 2 (`A = 0.01·200^(φ/100)`; con
la entrada a escala completa y A > 2, V_C baja de 0 V, fuera del modelo
físico) y ajuste fijo de salida 2/3 (−3.5 dB): pico típico ~1.0 con el
volumen al máximo.

- **Sobremuestreo:** cuatro medias bandas de Kaiser en cascada
  (`tools/sharc_halfband.py`, compartido): 115/23/15/15 coeficientes
  (β 8.2, 7.86, 7.2, 7.86), 29/6/4/4 pares; ≥ 80 dB de rechazo por etapa
  (la etapa 2 da −83 dB con β 7.2) y ondulación < 0.01 dB hasta 20 kHz.
  Con 4 pares las etapas 2 y 3 llevan los coeficientes en registros.
- **Estado reducido a dos variables, como desviación del reposo:**
  e = d1 + i1p/g1 (C1) y s2 = g2·d2 + i2p (C2). En float32, h1 ≈ 3 no
  puede acumular incrementos de 1e-7 (la carga de C1); una desviación
  cercana a cero sí. Por paso:
  `d = (A·Vi + cd − e) + k2·β·s2`, `w = 1 − (k2/Δt)·s2` recortado a
  [0, 1], `(p, q) = tabla(d, w)`, `r = q + s2`, `V_A = Rp·k2·r`,
  `s2 ← k2·(g2·Rp − 1)·r − q`, `e ← e + p`.
- **Tabla del circuito, 10.6 KB:** en cada nodo se resuelve el circuito y
  se guardan p = 2·i1/g1 y q = g2·(V_C − V_C,op) (lo que usa el paso tal
  cual) con sus derivadas exactas.
  - **Corte:** u′ = u − β·(t − t_op), β = 66 V/A. t desplaza la franja
    empinada de la transición (~1 mV cada 15 uA); sin el corte,
    interpolar en t mezcla lados distintos de la curva (era el 1.5 % de
    error con A = 0.01). Con el corte alcanzan dos puntos en t (t0 y t_op,
    60 uA), lineal entre ellos.
  - **Celdas logarítmicas alrededor del reposo:** z = |d| + 2⁻⁹ V; la
    celda sale de los bits de z en float32 (exponente y 3 bits de
    mantisa: 8 celdas por octava), sin buscar tramos. Miden 0.24 mV junto
    al reposo y ~9 % de |d| lejos. |d| se recorta a 3 V. Dos lados
    (d < 0, d ≥ 0) de 84 celdas más una de relleno.
  - **Por celda,** el Hermite cúbico como coeficientes (c3, c2, c1, c0)
    de p(t0), p(t_op), q(t0) y q(t_op), evaluados por Horner: 16
    palabras.
  - **Reposo:** d = 0 es borde de celda, y cd sale de una bisección en
    float32 (p = 0), así que el efecto arranca en silencio.
- **Perillas:** tabla de 256 ganancias (sin exp2 en el módulo); volumen
  lineal.
- **M9:** error RMS contra float64 con Newton y los mismos filtros
  ≤ 0.027 % (15 casos: senos y notas, perilla de ganancia 0–255).
- **M10:** cumple en los 6 casos (aliasing vs. circuito, A = 0.058, 0.342,
  2: 1 kHz −80.2/−75.0, −52.1/−46.6, −47.9/−43.5; 2.5 kHz −58.1/−42.4,
  −54.9/−54.5, −46.7/−32.9 dB).
- **M11:** reposo silencioso (≤ −80 dB).
- Pruebas: `tools/tests/test_bazz_sharc_model.py` (10, ~5 s).

## Fase 4: módulo en ensamblador (`effects/bazz-fuss/`)

- `bz_fx1.asm` / `bz_fx2.asm`: direcciones de cada casilla (código en la
  casilla del efecto, datos en 0xC0000/0xC1000, tabla desde +0x300).
- `bz_core.inc`: contrato de `process` (el del gate), perillas,
  sobremuestreo y bajada. Historias lineales: cada etapa lee las M − 1
  muestras viejas y las nuevas, que escribe directamente la etapa
  anterior, y al final corre las viejas al principio. Etapa 0 con las
  rutinas circulares del Fuzz Factory (`effects/common/halfband.inc`),
  etapa 1 con bucle, etapas 2 y 3 con plantillas de 13 y 14 instrucciones
  por salida.
- `bz_step.inc`: los 16 pasos del circuito, 45 instrucciones cada uno
  (instrucciones multifunción: producto, suma y lectura en paralelo).
- `bz_data.inc`: generado (`bazz_sharc_model.py --data`).
- Tamaño: 377 instrucciones de código; estado en 0x1BF palabras y tabla y
  constantes en 0xC0B palabras (de 0x1000).
- **Bit a bit** contra `SharcBazz` en el simulador (`sharc_sim.py`, que
  ahora entiende `FLOAT R BY R`), con bloques de distinto largo, nota
  larga, apagado y reencendido.
- **M12:** 1818 ciclos por muestra estimados (instrucciones más 2 por salto
  sin (DB)); objetivo ≤ 2000.
- Pruebas: `tools/tests/test_bazz_asm.py` (7, ~4 s).

## Fase 5: firmware (`tools/build_firmware.py --bazz`)

- Módulo en Sound Clone 2 de FX1 y FX2 (algoritmo 87), sobre el firmware
  completo (pedal, gate y wave shaper).
- Perillas: Sound Clone ya tiene Gain y VOL como parámetros 0 y 1 (los que
  lee el módulo); la cantidad del 87 baja de 5 a 2 para que no se vean
  Bass, Middle y Treble. Variante `--bazz-5-perillas` con las 5 por si la
  cantidad reducida diera problemas en la pantalla.
- Nombre del efecto: "Bazz Fuss" en lugar de "Sound Clone 2".
- Firmwares: `work/patched/ampero_cfw_bazz.bin` (checksum 0x61) y
  `work/patched/ampero_cfw_bazz5.bin` (0x67). Prueba en la pedalera
  pendiente.

## Versión 2: C1 = 22 µF y C2 = 1 µF

- Pedido del usuario para más graves. Pequeña señal: el corte baja de 23 Hz
  a 2.3 Hz (en 41 Hz se pasa de −1.0 dB a 0 dB). La recuperación de C1
  después de un ataque fuerte es 10 veces más lenta.
- Tabla regenerada; mismos rangos (T_STEP, D_MAX, corte) y mismo costo
  (1818 ciclos). M9: peor 0.028 %; nota de 1 s más 1 s de silencio: peor
  0.048 %, sin deriva (la cola coincide con la referencia). M10 cumple.
- Firmware: `work/patched/ampero_cfw_bazz_v2.bin`.

## Versión 3: A de 0.05 a 5 e interruptor de R1

- **A de 0.05 a 5** (pedido del usuario). Desde A ≈ 2, con la entrada a
  escala completa, V_C baja de 0 V y la entrada de la tabla llega a ~4 V:
  D_MAX sube de 3 a 10 V y, para que entren varias tablas, las celdas pasan
  a 4 por octava. M9: peor 0.04 % en todo el rango (incluida escala
  completa con A = 5); señales de ~10 mV: 0.3 % (antes 0.01 %).
- **Pendientes de A = 5:** M10 en 2.5 kHz no cumple por 0.9 dB (aliasing
  −56.2 dB contra −60.1 + 3 dB del circuito); la salida llega a picos de
  4.5 a 8 veces la escala completa (el volumen tiene que bajarse).
- **Interruptores** (perillas 2 y 3 de Sound Clone; 1 desde p = 127, es
  decir la perilla en 50 o más): posición = R1 + 2·transistor. Cada
  posición tiene su circuito y su tabla (T_STEP a escala de la corriente de
  reposo: 60 µA con 10 kΩ, 6 µA con 100 kΩ; M9 con 100 kΩ: peor 0.10 %).
- **Memoria:** la zona interna de datos de la casilla es solo 0xC0000
  (0x1000 palabras; en 0xB2000 el cargador admite 16 palabras). Las tablas
  van en la SDRAM de la casilla (0x840000 / 0x860000) y la elegida se copia
  a la zona de trabajo interna (kconst y filas, donde estaban): el paso del
  circuito no cambia. Al mover un interruptor: silencio mientras se copia
  (32 palabras por par de cada bloque) y estado en cero al terminar.
- **Tamaño de la imagen:** los datos de la SDRAM viajan en la imagen, que
  tiene que entrar en el lugar del módulo original (27 472 bytes). Con 2
  tablas distintas ocupa 26 684. Para el 2N3904 (4 tablas) habrá que
  compactarlas (guardar nodos y expandir a cúbicas al copiar).
- **Firmware:** `work/patched/ampero_cfw_bazz_v3.bin`; perillas Gain, VOL y
  "Bass" (R1), con valores por defecto propios del 87 (50, 50, 0) en el
  espacio libre tras los del wave shaper.

## Versión 4: interruptor de transistor (MPSA13 / 2N3904)

- **2N3904:** el mismo Ebers-Moll de un transistor equivalente, con
  n_f = 1. Ajustado como el MPSA13 contra ngspice con el modelo Q2N3904 de
  Fairchild (`bazz_ref.py --device 2N3904`, `bazz_fit.py --device
  2N3904`): is_f = 6.67 fA, β efectiva 135 en el punto de operación,
  residuo de saturación 7 mV. Reposo con 10 kΩ: V_B = 0.66 V, V_C = 1.01 V
  (ngspice: 1.013 V).
- **Tabla:** BIAS de 2⁻¹⁰ V (~1 mV) en todas las posiciones, por la
  rodilla más abrupta del 2N3904 (con 2⁻⁹, un seno de 10 mV daba 1.1 %); D_MAX
  sigue en 10 V (con el 2N3904 |d| llega a 7.7 V): 53 celdas por lado.
- **Compactación:** en la SDRAM cada posición guarda kconst y los nodos
  (valor y derivada de las 4 curvas y du: 9 palabras, más el nodo final
  repetido para la celda de relleno); al conmutar, el DSP calcula las
  cúbicas en float32 (`expand_row`, igual que `cubic32`) a razón de 2 filas
  por par. La zona de trabajo arranca vacía (posición −1): el primer bloque
  ya calcula. Imagen: 23 704 de 27 472 bytes.
- **Perillas:** Gain, VOL, "Bass" (R1: 0-49 10 kΩ, 50-100 100 kΩ) y
  "Middle" (transistor: 0-49 MPSA13, 50-100 2N3904); por defecto 50, 50,
  0, 0.
- **Verificación:** M9 en las 4 posiciones (senos, plucas, escala completa,
  10 mV; perillas 0 a 255): peor 0.22 %. M12: 1769 ciclos por muestra.
  M10 medido solo con MPSA13 y 10 kΩ (igual que la versión 3; caso de
  A = 5 aceptado por el usuario).
- **Firmware:** `work/patched/ampero_cfw_bazz_v4.bin` (checksum 0x55).

## Versión 5: interruptores de verdad

- R1 y Transistor pasan de perillas a interruptores (máximo 1, como Fat y
  Air de Screamood; el DSP recibe 0 o 1 y los toma como encendidos con
  cualquier valor distinto de 0).
- **ARM:** `GetParaMaxVal` (FUN_000168CC) despacha por tipo de bloque a un
  switch sobre (efecto << 8 | parámetro) compilado como árbol de
  comparaciones (100 por defecto). Se desvía la entrada de los casos FX1
  (0x16DBA) y FX2 (0x17036) con un b.w a una rutina de 24 bytes (sobre los
  mensajes de aserción de 0x1697C y 0x169A8, que solo usa el manejador de
  aserciones): si el efecto es 87 y el parámetro 2 o 3 devuelve 1; si no,
  repite las 2 instrucciones pisadas y vuelve (`arm_params.set_clone2_switches`).
  Verificado con `tools/ghidra/EmuNames.java`: de ~2440 parámetros solo
  cambian esos 4 (FX1 y FX2).
- **Editor:** `<Switch>` como en Screamood (perillas arriba, interruptores
  abajo).
- **Firmware:** `work/patched/ampero_cfw_bazz_v5.bin` (checksum 0x08);
  editor en `work/editor-bazz`.

## Versión 6: nombres de los parámetros en la pedalera

- La pedalera mostraba los nombres de Sound Clone (Gain, VOL, Bass,
  Middle). Ahora muestra Gain, Volume, R1 y Transistor, como el editor.
- **FX1:** arreglo nuevo de 4 punteros al final del espacio de la rutina
  de FX2 de `GetParaMaxVal` (0x169C0) y `FX1_INDEX[87]` apuntando a él.
  "Gain" y "Volume" reutilizan las cadenas que ya existen; "R1" y
  "Transistor" van al final del espacio de la rutina de FX1 (0x16994)
  (`arm_params.set_clone2_names`).
- **FX2:** su tabla de nombres está comprimida en la DTCM. La rutina del
  caso FX2 de `GetParaName` (la del gate) ya desviaba el 4 y el 90; con el
  87 la forma anterior (un literal por algoritmo) ocupa 44 bytes y caben 40.
  Con el Bazz se usa una forma más corta (`arm_names.fx2_stub`): para 90 y
  87 lee `FX1_INDEX[r1][r2]` en tiempo de ejecución. Sin el Bazz se sigue
  generando la rutina anterior, así que el firmware normal (0x2F) no cambia.
- Requiere el gate (`build_firmware.py` lo exige). Con `--bazz-5-perillas`
  quedan los nombres de Sound Clone.
- Verificado con `tools/ghidra/EmuNames.java` y el parche ARM completo:
  solo cambian los nombres de FX1 33, FX2 4, FX1/FX2 90 y FX1/FX2 87.
  FX1 y FX2 87 muestran Gain, Volume, R1 y Transistor, con valores por
  defecto 50, 50, 0, 0 y máximos 100, 100, 1, 1. Los vínculos no cambian.
- **Firmware:** `work/patched/ampero_cfw_bazz_v6.bin` (checksum 0x32).

## Con el Fuzz Factory (`--bazz --fuzz`)

- Los dos usaban el mismo espacio libre que dejó `install_slot` (26 bytes
  por bloque): el Bazz pone ahí sus valores por defecto (10 bytes por
  bloque) y el fuzz sus punteros de nombres (20), las cadenas "Drive",
  "Comp" y "Stab" y sus valores por defecto (10).
- **Arreglo:** el Bazz se instala primero y queda donde estaba. El fuzz
  (`arm_params.name_clone`) reparte lo suyo en lo que queda. Si no
  alcanza, también usa el mensaje de aserción "algorType < MAX_ALGOR_NUM"
  de `GetParaMaxVal` (0x1695C, 28 bytes; `arm_params.SPARE_CAVE`), que solo
  se pasa al manejador de aserciones (verificado con `Refs.java`).
  Combinados, los punteros del fuzz van ahí.
- **Nombres de FX2:** para 87, 89 y 90 la lista de comparaciones no cabe
  (44 bytes en 40). Se usa el rango 87-90 leyendo `FX1_INDEX`. El 88
  (Sound Clone 3) queda dentro del rango, pero sus nombres en FX1 y en FX2
  son los mismos (`arm_names.choose_fx2_stub`).
- **Firmwares existentes:** salen idénticos byte a byte.

  | Variante | Checksum |
  |---|---|
  | normal | 0x2F |
  | `--fuzz` | 0x6D |
  | `--fuzz-fina` | 0x96 |
  | `--carga` | 0xB3 |
  | `--bazz` | 0x32 |

- **`--fuzz-fina`:** también se combina. Ese variante ocupa además el
  lugar de Sound Clone 3, que pasa a usar los bytes de otro módulo de
  Sound Clone idéntico. Antes tomaba siempre el de Sound Clone 2, que con
  el Bazz ya no es de fábrica. Ahora `sharc_patch.merge_slots` toma el
  anterior si sigue idéntico y, si no, el primero idéntico de la tabla:
  Sound Clone 1. El ARM de `--bazz --fuzz-fina` es igual al de
  `--bazz --fuzz`, así que la emulación vale para los dos. Firmware:
  `work/patched/ampero_cfw_bazz_fuzzfina.bin` (checksum 0xFF).
- **Verificación:** `tools/ghidra/EmuNames.java` con el firmware
  combinado (0xC4). Solo cambian los nombres de FX1 33, FX2 4 y FX1/FX2
  87, 89 y 90, con los valores por defecto y máximos de cada efecto. El 88
  y los vínculos no cambian.
- **Pendiente:** en la pedalera, cambiar entre Bazz y Fuzz en el mismo
  bloque. Los dos usan la misma SDRAM de la ranura (0x840000/0x860000) y
  0xC0000; se supone que el cargador la llena al elegir el efecto.
