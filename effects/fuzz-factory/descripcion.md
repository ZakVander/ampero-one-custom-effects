# Fuzz Factory (modelo híbrido) en el SHARC

> **Ranura actual:** en lugar de Basshammer 1 (FX1 83, FX2 83); ver `docs/ranuras.md`. Lo que este documento dice de Screamood o de Sound Clone es de la versión anterior.

Emulación del ZVex Fuzz Factory para la Ampero One, plan B (modelo híbrido;
ver `spice/README.md`, fases B0 y B1). Va en la ranura **Sound Clone 4**
(algoritmo 89) de FX1 y FX2, así que no reemplaza ningún efecto de fábrica
ni al wave shaper (Sound Clone 5).

## Perillas

En la pantalla el efecto se llama "Fuzz Factory" y sus perillas tienen los
nombres del pedal (`arm_params.name_clone`; para el DSP siguen siendo las 5
de Sound Clone, en este orden):

| Pantalla | Sound Clone | Efecto | Por defecto |
|---|---|---|---|
| Drive | Gain | posición del cursor de Drive | 50 |
| Volume | VOL | volumen de salida (curva medida en ngspice) | 50 |
| Gate | Bass | a la derecha, 0 Ω: quita los chillidos | 50 |
| Comp | Middle | a la derecha, 0 Ω: comprime (Drive deja de actuar) | 50 |
| Stab | Treble | a la derecha, 0 Ω: estable; a la izquierda, oscila | 100 |

Los nombres de FX2 salen de los de FX1 por la rutina de `arm_names` (rango
89-90 del índice de FX1). Verificado emulando el ARM en Ghidra
(`EmuNames.java`): de todos los bloques, algoritmos y parámetros solo
cambian FX1 89 y FX2 89.

Como en el pedal (ver el manual), con las perillas a la mitad el circuito
oscila sin señal (ngspice: 764 Hz, al nivel del fuzz) y la nota apaga la
oscilación; para un fuzz normal, Stab a la derecha (el valor por defecto).

Las perillas se suavizan con τ = 20 ms (como el modelo) y los parámetros se
recalculan cada 32 muestras.

## Cadena (por muestra, a 4x)

```
x → ↑2 (Kaiser, 111) → ↑2 (Blackman, 47) → entrada (2 HP + 2 LP de 1.er orden)
  → envolvente → núcleo (sujeción, recorte tanh asimétrico con ADAA)
  → LP y HP de salida → HPF de DC → + oscilador de Stab (polyBLEP)
  → ↓2 → ↓2 → × Volume
```

Cada 32 muestras: interpolación de las tablas en (Gate, Comp, Drive, Stab)
y en el nivel de la nota, enganche, coeficientes de los filtros, parámetros
del núcleo y del oscilador (que la nota apaga).

## Enganche (el "sustain" de Stab)

Con Stab, cuando la nota decae la oscilación se engancha a su tono y la
sostiene al nivel del fuzz; recién con la nota muy débil se suelta y oscila
con su propio tono (ngspice, etapas `osc_lock` y `lock_grid` de
`tools/fuzz_char.py`; informe con `tools/fuzz_lock_report.py`).

Modelo (`fuzz_hybrid_model.lock_gain`): entre el umbral de suelta `l_rel` y
`LOCK_HOLD` (30 mV) el núcleo ve la nota como si tuviera `LOCK_HOLD`; bajo
`l_rel` la ganancia cae (potencia 4) y la oscilación se suelta. `l_rel` sale
de una tabla sobre Stab (0.02, 0.05, 0.3, 0.5, 1.0) × Gate × Comp × Drive,
a 4 bits en log (630 valores), que en el módulo va en el **relleno** de los
registros de las tablas (bits 16-31 de la palabra 11; 4 valores por
registro): no ocupa memoria propia. En el DSP la ganancia se calcula sin
ramas en log2: `max(0, min(H − l, (H − R) + 4·(l − R)))`.

Contra ngspice, en los tramos de enganche (tono y nivel a ±3 dB), con
perillas al azar que no se usaron para la tabla: 80 % con una nota que
decae con τ = 0.67 s (antes 23 %) y 71 % con τ = 0.2 s (antes 22 %).

### Resultado en la pedalera: objetivo no alcanzado (2026-12-17)

Con la versión fina y el enganche no se consiguió el comportamiento de los
demos (oscilación y nota sostenida juntas, la oscilación siguiendo el tono
de la nota). En la pedalera:

- la oscilación se dispara recién cuando la guitarra **casi no se oye**;
- su frecuencia es **fija**: no sigue el tono de la nota.

Lo que se sabe:

- En ngspice, con la guitarra como fuente ideal, el enganche aparece con la
  entrada entre ~-50 dB y ~-60 dB (≈3 mV a 1 mV), y la mezcla de nota y
  oscilación ocupa solo el 2-5 % de los tramos. El modelo reproduce eso,
  pero a esos niveles el tramo enganchado es casi inaudible o lo corta un
  noise gate.
- El oscilador del modelo tiene frecuencia propia: el enganche solo
  sostiene el nivel de la nota, no corre la frecuencia de la oscilación.
- Hipótesis no verificadas: en los demos la guitarra va directo al pedal
  (pastilla y perilla de volumen de la guitarra interactúan con la entrada;
  en la Ampero la señal llega tras el buffer y el conversor), y la escala
  de entrada supuesta (1.0 = 1 V) puede estar corrida.

Posibles caminos, si se retoma: calibrar el fondo de escala de la entrada
de la Ampero, simular la pastilla en la entrada (ngspice y modelo), y
modelar el arrastre de la frecuencia del oscilador por la nota.

## Archivos

| Archivo | Contenido |
|---|---|
| `ff_fx1.asm`, `ff_fx2.asm` | zonas de memoria de cada casilla |
| `ff_core.inc` | `init`, `process`, estado y memoria |
| `ff_sample.inc` | semibandas, núcleo, ADAA y oscilador (por muestra) |
| `ff_block.inc` | recálculo por bloque (tablas, coeficientes) |
| `ff_math.inc` | log2, exp2, 1/x, 1/√x, tan, tanh y tabla del recorte |
| `ff_data.inc` | tablas y constantes, **generado**: `tools/fuzz_sharc_model.py --data` |
| `ff_fx1_fina.asm`, `ff_fx2_fina.asm`, `ff_data_fina.inc` | variante de prueba con las tablas finas (`--fina`) |

Modelo de referencia: `tools/fuzz_sharc_model.py` (float32, B2). El módulo
coincide con él **bit a bit** en el simulador (`tools/sharc_sim.py`;
pruebas en `tools/tests/test_fuzz_sharc.py`).

## Memoria

- Código: ~1100 instrucciones de 48 bits.
- Tablas en SDRAM (`0x840000` en FX1, `0x860000` en FX2): un registro de
  12 palabras por punto de la grilla compacta 6 × 6 × 3 × 2 (Gate, Comp,
  Drive, Stab), con 45 campos de 8 bits (9 que dependen solo de las
  perillas y 6 por cada uno de los 6 niveles), más 625 palabras del
  oscilador (grilla 5 × 5 × 5 × 5).
- Constantes y estado en la memoria interna (`0xC0000` / `0xC1000`).
- Imagen del módulo: 26 340 de los 27 472 bytes de la ranura (con el
  enganche).
- Los inversos de los pasos de las grillas se calculan (`recipf` en
  `bracket`): no hay tablas de inversos.

### Variante con tablas finas (prueba)

Con la grilla completa del ajuste (9 × 9 × 5 × 2) el registro de tablas
ocupa 39 KB: la imagen mide 54 884 bytes (con el enganche; quedan 60 de
los 54 944 de las dos ranuras) y no cabe en una ranura.
`sharc_patch.merge_slots` le da también el lugar de Sound Clone 3: los
cinco módulos de Sound Clone son idénticos byte a byte, así que Sound
Clone 3 pasa a usar los bytes de Sound Clone 2 y sigue funcionando igual;
la biblioteca no cambia de tamaño. Mismo código y mismo costo; bit a bit
igual a su modelo en el simulador.

Error de nivel contra ngspice (90 % de los casos): perillas al azar 3.8 →
2.9 dB, puntos de la grilla fina (incluye los extremos) 20 → 4 dB, Stab
intermedio 15 → 9 dB.

Riesgo: nunca se probó un módulo más grande que los originales (0x6B50
bytes). Si el cargador lo rechaza, el efecto suena limpio o en silencio.

## Costo (H10)

~1800 instrucciones por muestra (con el recálculo por bloque repartido) y
~40 saltos sin `(DB)`: unos 1970 ciclos estimados con el enganche (1925
sin él; prueba H10 con tope 2000), de los ~5900
libres con una cadena normal.

## Firmware

```
python3 -B tools/fuzz_sharc_model.py --data effects/fuzz-factory/ff_data.inc
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
    -o ampero_cfw.bin --fuzz
# variante de prueba con las tablas finas:
python3 -B tools/fuzz_sharc_model.py --fina --data effects/fuzz-factory/ff_data_fina.inc
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
    -o ampero_cfw_fina.bin --fuzz-fina
```

## Prueba en la pedalera (B4)

1. Flashear el firmware y elegir **Fuzz Factory** en FX1 con la guitarra
   conectada. Si suena limpio o en silencio con el efecto encendido, el
   cargador descartó el módulo (por ejemplo, por las tablas en SDRAM).
2. Drive y Volume a la mitad, Gate y Comp a la mitad,
   Stab al máximo: fuzz estable (con Stab a la mitad oscila al
   dejar de tocar, como el original).
3. Bajar Stab: con las cuerdas quietas tiene que aparecer la
   oscilación, y tocar una nota la tiene que apagar.
4. Gate a la izquierda: la nota se corta antes al decaer.
5. Mover las perillas rápido mientras suena: sin clics.
6. Con FX1 y FX2 en Fuzz Factory a la vez: sin cortes (carga del SHARC).
