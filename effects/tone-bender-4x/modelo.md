# Tone Bender MK III a 4x: variante liviana

> **Ranura actual:** en lugar de Basshammer 2 (FX1 84, FX2 84); ver `docs/ranuras.md`. Lo que este documento dice de Screamood o de Sound Clone es de la versión anterior.

El mismo circuito, perillas y nombre que `effects/tone-bender/` (8x), con
un costo de **~1850 ciclos por muestra (peor bloque < 2000) contra
~4470**. En la pedalera suena prácticamente igual que el 8x (comparados lado
a lado). Es **el Tone Bender del firmware** (`build_firmware.py ...
--tone-bender`, nombre "Tone Bender"); el de 8x
(`effects/tone-bender/`) queda como referencia y ya no se instala.

Modelo de referencia: `tools/tb4_sharc_model.py` (`SharcToneBender4`,
float32 con el mismo orden de operaciones que el ensamblador).

## Por qué el 8x es caro y qué cambia

A 4x, Newton desde el paso anterior no alcanza: con 1-2 iteraciones de Q3
aparece ruido inarmónico y hacen falta más de 15 en los flancos (estudio
en `effects/tone-bender/modelo.md`). En lugar de iterar, Q3 se resuelve
con tablas:

1. **Base de Q3 desacoplada.** La ecuación de la base deja afuera la
   corriente exponencial de la unión B-C (no la fuga constante IS/BR +
   ISC3). El nivel cambia menos de 0.3 dB, y b3 pasa a depender solo del
   Thevenin (vth, rth): `b3 + rth·i(b3) = vth`.
2. **Tablas de la base por perilla de Fuzz.** 512 puntos uniformes en vth
   ∈ [−12, 12] V con (b3, hb·db3/dvth) e interpolación de Hermite (error
   < 2.3e-5 V). Hay dos tablas: `tab_n` (rth = q_nom + rf3, con una
   corrección de primer orden por la q real) y `tab_s` (rth = rf3, etapa 1
   saturada). Se arman en la pedalera por continuación (tres pasos de
   Newton por punto desde el anterior): al encender, de a 4 pasos por
   muestra con la salida en silencio (~35 ms); al mover Fuzz, de a un paso
   cada 4 muestras sin callar (~280 ms: el sonido pasa de a poco al Fuzz
   nuevo).
3. **Colector dado b3.** En activa tiene forma cerrada. Saturado, un paso
   de Newton en el exceso de corriente B-C X, con w = c3 − b3 = W(X)
   tabulada y el w final lineal (w + dw·ΔX, sin otra búsqueda): con las
   entradas reales, error < 1.5e-5 V en el 99 % de los pasos. El colector
   se resuelve una vez, después de decidir la saturación.
4. **Lazo del emisor de la etapa 1 en forma cerrada** (Lambert W0: serie
   para argumentos chicos y tabla, error relativo 1e-4).
5. **Saturación de la etapa 1 decidida después** de resolver la base sin
   saturar: `(dp − lim)·rth > q·(vth − b3)` (sin dividir) rehace el paso
   saturado. A 4x, decidir con la corriente del paso anterior desestabiliza.

Las tablas W(X) y W0 están en la coordenada exponente + mantisa de los
bits del float (cada media octava) y guardan los coeficientes de la cúbica
por intervalo (en W, también los de la derivada).

Otras diferencias con el 8x que abaratan sin cambiar el sonido: la primera
media banda tiene 79 coeficientes en lugar de 115 (plana hasta 19 kHz y
−78 dB de rechazo para todo lo que viene de entradas de hasta 19 kHz), y
2^x usa un polinomio de grado 4 (error relativo 7e-6).

## Fidelidad

El 4x sigue al **circuito resuelto** (tb_model a 8x con Newton hasta
converger, que es el que coincide con ngspice): queda dentro de ±1 dB en
todo el banco de senos, notas y ataques.

El 8x del firmware hace una sola iteración de Q3 por paso. Con señal suave
coincide con el 4x (±0.5 dB). Con ataques fuertes y brillantes (púa fuerte
y Fuzz alto, senos de 2.5 kHz a escala completa) queda hasta **~3.5 dB
más fuerte** que el circuito resuelto, y el 4x no reproduce esa diferencia.
En las notas de guitarra del banco la diferencia de nivel es de ±0.5 dB, y
en la pedalera no se distinguen.

## Módulo (`effects/tone-bender-4x/`)

`tb4_fx1.asm`/`tb4_fx2.asm` incluyen `tb4_data.inc` (generado con
`tb4_sharc_model.py --data`), `tb4_core.inc` (contrato, perillas, armado de
las tablas y medias bandas, adaptado del 8x) y `tb4_step.inc` (el paso,
las tablas y las funciones). Coincide bit a bit con
`SharcToneBender4.process` en el simulador, también durante el armado y el
rearmado. En la zona interna de datos de la casilla están el estado, las
tablas W/W0 y las de la base (2048 palabras); las de las perillas, en la
SDRAM. Las historias de la etapa 1 son ventanas que avanzan dentro de
buffers largos (sin copias por muestra).

Costo estimado (instrucciones más 2 por salto sin `(DB)`), en bloques de 16
muestras:

| Situación | Promedio | Peor bloque |
|---|---|---|
| Reposo | ~1550 | |
| Fuzz fuerte (senos y notas) | ~1830-1870 | ~1955 |
| Cuadrada o ruido a escala completa | ~1860 | ~1975 |
| Fuzz fuerte mientras se rearman las tablas | ~1900 | ~1985 |

Pruebas: `tools/tests/test_tb4_sharc_model.py` (tablas contra las
funciones exactas, arranque en silencio, rearmado, escala completa, nivel
contra el circuito resuelto y contra el 8x) y `tools/tests/test_tb4_asm.py`
(datos al día, ubicación de los temporales, bit a bit con bloques
irregulares y cambios de perillas, FX2, apagar/encender, ramas, costo
< 2000).

## Pendiente

Probar en la pedalera la carga con la cadena completa, el gabinete y un
efecto en FX2.
