# Fuzz Factory: referencia en ngspice

Basado en la traza **"ZVex Fuzz Factory Rev 1.1"** (M. Chittum, 2/04/2008),
tal cual, incluida la etapa de entrada 2N3904. La imagen de la traza no se
incluye en el repositorio (su autor no permite republicarla); el netlist es
trabajo propio a partir de ella y se revisó conexión por conexión.

El manual oficial (ZVEX, 2020) habla de "two new old-stock sixties germanium
transistors" y no menciona el 2N3904; se mantiene porque está en la traza.

| Archivo | Contenido |
|---|---|
| `modelos.lib` | 2N3904 (modelo estándar) y AC128 de J. Hagerman (2020) con BR = 2 |
| `modelos_em.lib` | Las mismas tarjetas reducidas a lo que usa el modelo de Python (nivel A) |
| `fuzz_factory.cir` | El circuito, con las perillas como parámetros 0..1 y una pastilla R+L+cable a la entrada; no incluye modelos (cada banco elige la biblioteca) |
| `ref/referencia.json` | Referencias para las pruebas del modelo de Python (las genera `tools/fuzz_ref.py`) |
| `op.sp` | Punto de operación en DC con las perillas a la mitad |
| `opg.sp` | Polarización de Q2/Q3 según Gate y Stab |
| `osc.sp` | Barrido sin señal (216 combinaciones de Stab, Gate, Comp, Drive): ¿hay autooscilación? |
| `oscf.sp` | Frecuencia de la oscilación según Drive y Gate |
| `fuzz.sp` | Nota de 196 Hz a 10 mV, 100 mV y 500 mV |

Correr (en el contenedor `dsp_ubuntu`, desde esta carpeta):

```
ngspice -b osc.sp | grep '^RES'
```

## Modelo del AC128

Tarjeta de Hagerman ("AC128 Ge PNP Transistor SPICE Model", 16/01/2020),
ajustada a la hoja de datos, con **un solo cambio: BR = 2 (original 100m)**.
Hagerman dice que BR no se puede calcular de la hoja de datos y lo ajustó a
mano. Con BR ≤ 0.3 el circuito no oscila en ninguna combinación (Q2 queda
saturado), lo que contradice el manual ("many 'incorrect' settings on this
pedal squeal"). Combinaciones que oscilan en `osc.sp` según BR:

| BR | 0.1 | 0.3 | 1 | 2 | 5 | 10 |
|---|---|---|---|---|---|---|
| Oscilan (de 216) | 0 | 0 | 29 | 48 | 52 | 51 |

BR = 2 es el menor valor que reproduce el manual; por encima casi no cambia.
CJC e ISE no influyen en la oscilación.

## Sentido de las perillas (deducido del manual)

Parámetros 0..1 = fracción de la resistencia del reóstato (o posición del
cursor). Coincidencias con el manual:

- **Stab** "use all the way right": a la derecha = 0 Ω (`stab_r = 0`). Con
  `stab_r = 0` nunca oscila; meter resistencia la habilita ("lower ... soft
  and squishy ... feedback pitch").
- **Gate** "turn to right to eliminate squeals": a la derecha = poca
  resistencia. Con `gate_r ≤ 0.05` casi no oscila.
- **Comp** "Drive becomes meaningless when Compress is all the way right":
  a la derecha = 0 Ω (el emisor de Q3 queda en V+). Con `comp_r = 0` nunca
  oscila.
- Consumo: el manual dice "less than 3 mA"; la simulación da 2.44 mA.

## Resultados (AC128 Hagerman con BR = 2)

- DC con perillas a la mitad: Q1 0.71 mA, Q2 1.52 mA, Q3 0.22 mA.
- Oscilación sin señal (`osc.sp`), por Stab y Gate (de 12 combinaciones de
  Comp × Drive cada una):

  | `stab_r` \ `gate_r` | 0 | 0.05 | 0.15 | 0.3 | 0.6 | 1 |
  |---|---|---|---|---|---|---|
  | 0   | 0 | 0 | 0 | 0 | 0 | 0 |
  | 0.5 | 0 | 0 | 2 | 6 | 8 | 8 |
  | 0.9 | 0 | 1 | 3 | 6 | 8 | 6 |

- Frecuencia (`oscf.sp`, Stab 0.8, Comp 0.5), ~0.4 a 1 Vpp en el cursor de
  Volume:

  | `drive_x` \ `gate_r` | 0.1 | 0.5 | 1 |
  |---|---|---|---|
  | 0   | no oscila | 1059 Hz | no oscila |
  | 0.5 | no oscila | 644 Hz | 101 Hz |
  | 0.9 | 769 Hz | 108 Hz | < 60 Hz (lenta) |

  Drive y Gate controlan el tono, como dice el manual.
- Nota de 196 Hz sin oscilación (Stab 0, perillas a la mitad): satura ya con
  10 mV (~1.7 Vpp, recorte asimétrico, THD 25 %); a 100 y 500 mV THD ~42 %.

## Modelo de Python (`tools/fuzz_factory_model.py`)

Método DK (nodal modificado + regla trapezoidal + Newton en las 6 uniones).
Lee `fuzz_factory.cir` y `modelos.lib`: el circuito tiene una sola fuente de
verdad. Transistores: Ebers-Moll de transporte + recombinación de
Gummel-Poon (IS, BF, BR, ISE/NE, ISC/NC) y CJC/CJE como capacitores
lineales; ignora VAF, RE, TF, TR y el resto de la tarjeta.

Validación (`tools/tests/test_fuzz_factory_model.py`, ~40 s):

| | Nivel A (vs. `modelos_em.lib`) | Nivel B (vs. `modelos.lib`) |
|---|---|---|
| DC (tensiones de unión) | ≤ 0.2 mV | hasta 255 mV (Gate en 0) |
| Nota 196 Hz, error RMS / Vpp | ≤ 0.06 % | 1.4 a 3.6 % |
| Frecuencia de oscilación | ≤ 0.3 % | 2.4 a 3.4 % (casos de prueba) |
| ¿Oscila o no? | igual en todos | igual en todos |

Hallazgos:

- **ISE fija la frecuencia de la oscilación.** Sin la recombinación
  base-emisor del AC128 la oscilación cae a 144 Hz en vez de 1059 Hz. Con
  ISE incluido, agregar de a uno VAF, RE, TF o TR mueve la frecuencia menos
  de 5 % (Stab 0.8, Drive 0 y 0.5; el mayor efecto es TR, −4.7 %). En las
  oscilaciones lentas (≤ 150 Hz) el nivel B difiere más (141 vs. 101 Hz).
- **Con paso fijo y poco sobremuestreo el salto de la oscilación no
  converge.** En el salto de una oscilación de relajación la curva de
  soluciones tiene forma de S: la solución está en otra rama y Newton (aun
  amortiguado) se estanca. Con Gate 1, Drive 0.5 (oscilación de ~140 Hz):
  a 4x, 61 fallos en 35 280 muestras; a 8x, ninguno. El modelo tiene un rescate (arranques con semilla fija) que
  cuenta los eventos; las pruebas exigen cero rescates a 8x. Importante para
  el SHARC.
- Newton: ~3.3 iteraciones de media y hasta 12-14 en los flancos
  (tolerancia 1e-10 V, float64).

Regenerar las referencias (necesita ngspice): `python3 tools/fuzz_ref.py`.

## Caracterización para el modelo híbrido (plan B, fase B0)

`tools/fuzz_char.py` corre el circuito con la tarjeta completa y guarda en
`ref/caracterizacion.json`. Grilla base 0, 0.25, 0.5, 0.75, 1; en `ac`,
`gate` y `notes`, Gate y Comp usan una grilla densa cerca de 0 (0, 0.02,
0.05, 0.1, 0.18, 0.3, 0.5, 0.75, 1), donde el circuito cambia bruscamente:

| Etapa | Casos | Contenido |
|---|---|---|
| `ac` | 405 (Gate × Comp × Drive) | Respuesta de pequeña señal 20 Hz-20 kHz |
| `volume` | 5 | Nivel de una nota de 100 mV por Volume |
| `gate` | 81 (Gate × Comp) | Nota de 0.5 V que decae (τ = 0.2 s): envolvente cada 10 ms y momento de corte (−20 dB) |
| `notes` | 2430 (Gate × Comp × Drive × 6 niveles, 10-500 mV) | Nota de 200 Hz: RMS, armónicos 1-8 (magnitud y fase relativa a la fundamental), pares/impares |
| `offgrid` | 120 (20 combinaciones al azar × 6 niveles) | Como `notes`, entre los puntos de la grilla |
| `osc` | 5184 (Stab × Gate × Comp × Drive, grilla densa) | Sin señal: vpp, frecuencia, ciclo de trabajo, RMS |
| `osc_offgrid` | 40 (las cuatro perillas al azar) | Como `osc`, entre los puntos de la grilla |

Primeros resultados:

- Pequeña señal: pasabanda con máximo cerca de 1 kHz; ~50 dB con las
  perillas a la mitad, ~25-32 dB con Gate en 0 y hasta 70-90 dB con Drive
  en 1 (emisor de Q3 desacoplado).
- Volume: −72, −10.5, −4.5, −1.0 y +1.5 dB (RMS de una nota de 100 mV).
- Gating: con Gate en 0 (todo a la derecha) la nota se corta antes (0.2 a
  0.94 s) y Comp en 0 la corta todavía antes; con Gate ≥ 0.25 se corta a
  ~1.25-1.34 s (salvo Comp 0).
- Notas: saturan desde 10 mV (H1 de +3 a +5 dB re 1 V), pares/impares de
  −8 a −12 dB; con Gate en 0 y 10 mV la salida queda casi lineal y baja
  (−14 dB): es el gating.
- Oscilación: 241 de 625 combinaciones; nunca con Stab en 0; de 14 Hz a
  2.3 kHz, ciclo de trabajo de 0.02 a 0.78 (de pulsos finos a casi
  cuadrada), 0.9 a 3.2 Vpp.

## Modelo híbrido (plan B, fase B1)

`tools/fuzz_hybrid_model.py` imita el circuito sin resolverlo (por muestra,
a fs·os):

```
s = pre(x)                     2 pasa-altos + 2 pasa-bajos de 1.er orden
env ← |s|                      detector de nivel (τa = τr/10)
u = b0 − G·s − c               G = A0 / clip'(b0); núcleo sobre −s
c += kc·(u − θ) si u > θ;  c −= kd·c      sujeción RC (acople de Q2)
θ = b0 + r·G·max(a, a_min)
w = clip(u) − clip(b0)         Vp·tanh(u/Vp) | Vn·tanh(u/Vn) (ADAA opcional)
y = −vol · dc(lp1(w, fp) + ke·hp1(w, fe))
```

Los filtros y A0 dependen de Gate × Comp × Drive × Stab (Stab en 0 y 1,
interpolado: medido con stab_notes, el nivel baja casi en línea recta con
Stab, −3, −5 y −9 dB en 0.25, 0.5 y 1); el núcleo (b0, Vp, Vn, fp, r, τc,
τd, ke, fe) depende además del nivel de la nota (de la
envolvente; interpolación logarítmica entre los 6 niveles). La sujeción
carga con los picos negativos de s: ese lado da la polaridad de ngspice.
Las tablas están en `ref/hibrido.json`; las ajusta
`tools/fuzz_hybrid_fit.py` (~5 minutos, dentro del contenedor porque usa
numpy): AC con Nelder-Mead y el núcleo de todos los puntos y niveles a la
vez con `tools/fuzz_hybrid_batch.py` (régimen permanente vectorizado,
estrategia evolutiva y refinamiento atado a los vecinos para que las tablas
se puedan interpolar).

Resultado contra ngspice (H1-H3 en régimen permanente; H4 y H7 con el
modelo por muestra):

| Prueba | En la grilla | Fuera de la grilla | Meta |
|---|---|---|---|
| H1 nivel ±1 dB | 3944/4860 | 85/120 | todas |
| H2 armónicos ±3 dB | 3442/4860 | 20/120 | todas |
| H3 pares/impares ±3 dB | 4370/4860 | 78/120 | todas |
| H4 corte del gating ±20 % | 119/162 | | todas |
| H7 pequeña señal ±1.5 dB | 648/810 | | todas |

(Grilla con Stab 0 y 1; el ajuste tarda ~15 minutos.)

Cota de la sujeción: al empezar una nota el nivel medido va atrasado y G
(la del nivel bajo) es mucho mayor, así que la sujeción se cargaba de más
y la salida quedaba en silencio 0.1 a 0.3 s hasta descargarse. En cada
bloque c se acota a b0 + 1.05·G·amp − θ (amp de la envolvente rápida), lo
que sostiene la señal con los parámetros actuales; en régimen permanente
no actúa.

Fuera de la grilla, interpolar directamente las mediciones de ngspice daría
54/34/56 de 60 (con 3 niveles): ese es el techo de cualquier tabla con esta
grilla. H2 queda lejos porque exige todos los armónicos sobre −40 dB a
±3 dB, y sus mínimos se corren con las perillas. Pendiente: entre 10 y
40 mV el modelo exagera la subida de nivel en algunos ajustes (Gate a la
mitad, Comp a la izquierda).

Aliasing (H8, componente no armónica más fuerte, nota de 0.5 V; ventana de
Blackman-Harris): con ADAA en el recorte, el peor caso es −59 dB con
sobremuestreo 4x y −72 dB con 8x (meta −60 dB). Dos cosas lo limitaban
además del recorte:

- La etapa de semibanda junto a 44.1 kHz (Blackman, 47 coeficientes)
  dejaba pasar los armónicos de ~25 kHz, que se plegaban a 19.1 kHz; ahora
  es Kaiser de 111 coeficientes (plana hasta 20 kHz, −79 dB desde
  24.1 kHz). Las etapas internas siguen cortas.
- El umbral de la sujeción lee el nivel una vez por bloque de 32 muestras:
  la ondulación de la envolvente (2·f0) se plegaba con ese muestreo y
  modulaba la nota (con Comp a la derecha, ráfagas a 378 y 512 Hz que
  ngspice no tiene). El nivel pasa ahora por dos polos de 5 ms por
  muestra antes de leerse; cuesta algo de H4 (57/81 en vez de 60).

## Oscilador de Stab

Sin señal, el circuito oscila según Stab, Gate, Comp y Drive (nunca con
Stab, Gate o Comp en 0). La forma es casi un pulso (su RMS queda 0.5 dB bajo
el de un pulso ideal con el mismo Vpp y ciclo de trabajo). El modelo lo
genera aparte: un pulso de banda limitada (polyBLEP) a la tasa interna, con
frecuencia, Vpp y ciclo de trabajo de tablas con las mediciones de ngspice
(`osc`), interpoladas en log f y dB entre las esquinas de la celda que
oscilan. Cerca del borde de oscilación la amplitud entra gradualmente
(sin clics). La nota apaga la oscilación (`osc_note`: desde ~3 mV casi no
sobrevive): la amplitud se multiplica por 1/√(1 + (nivel/L0)^(2p)), con
L0 = 1.2 mV y p = 4 ajustados a la energía no armónica que sobrevive.

La frecuencia cambia rápido con Stab y Comp cerca de 0 y con Drive cerca
de 1: la grilla de `osc` es densa ahí (Stab 0.02, 0.05, 0.1, 0.18, 0.3, 0.5,
0.75, 1; Gate y Comp como en `notes`; Drive 0, 0.25, 0.5, 0.6, 0.7, 0.8,
0.9, 1). Con la grilla de 0.25, interpolar daba la frecuencia a ±5 % en
5 de 30 casos fuera de grilla.

| Prueba | En la grilla | Fuera de la grilla | Meta |
|---|---|---|---|
| H5 mapa de oscilación | 741/741 | 39/40 | ≥ 90 % |
| H6 frecuencia ±5 % | 229/229 | 16/30 | todas |
| H6 amplitud ±2 dB | 229/229 | 28/30 | todas |

(En la grilla, uno de cada 7 casos. Interpolar directamente las mediciones
de ngspice da 37/40, 17/30 y 29/30 fuera de la grilla; a ±10 %, 23/30 en
frecuencia.)

Las fallas de frecuencia fuera de grilla están con Gate bajo (0.1 a 0.35)
y frecuencias altas, donde la frecuencia cambia más rápido que la grilla,
y en oscilaciones de menos de 60 Hz, que la ventana de 0.2 s de ngspice
mide con pocos periodos. Aliasing del oscilador (Stab 0.05, ~3.5 kHz, 8x):
bajo −60 dB.

## Módulo del SHARC (fases B2 y B3)

`tools/fuzz_sharc_model.py` es el modelo en float32 con el orden de
operaciones del módulo (`effects/fuzz-factory/`, ver su `descripcion.md`).
Para caber en la ranura (27 KB con el código), las tablas son compactas:
grilla 6 × 6 × 3 × 2 (Gate, Comp, Drive, Stab) y 8 bits por valor (medido:
8 bits no cambia H1-H3). Contra ngspice, con el modelo por muestra:

| Notas | H1 | H2 | H3 | Error de nivel (mediana, 90 %) |
|---|---|---|---|---|
| Fuera de la grilla (120) | 87 | 16 | 72 | 0.48 dB, 3.8 dB |
| Al azar de la grilla densa (120) | 58 | 34 | 79 | 1.1 dB, 20 dB |
| Con Stab 0.25/0.5/1 (120) | 54 | 18 | 74 | 1.6 dB, 15 dB |

Los errores grandes están en puntos de la grilla densa que la compacta no
tiene, donde el circuito cambia de régimen bruscamente (Gate o Comp en 0
con Stab a la izquierda, Drive entre 0 y 0.5): ahí interpolar entre
regímenes distintos falla. Con la tabla completa (B1) esos puntos dan bien.
