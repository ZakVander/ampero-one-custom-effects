# Módulo de carga (Fase 0 del Fuzz Factory)

Mide cuántos ciclos por muestra le quedan libres al SHARC, para saber si la
simulación del circuito del Fuzz Factory cabe (ver
`effects/fuzz-factory/spice/README.md` y el plan del paso 3). Es temporal.

- **Casilla:** FX1, **Sound Clone 4** (alg. 89). En la pantalla sigue
  llamándose "Sound Clone 4" (o el nombre del clon guardado en la posición
  4) con las perillas Gain, VOL, Bass, Middle, Treble. El sonido es siempre
  el del módulo, aunque haya un clon en esa posición.
- **Audio:** pasa sin cambios.
- **Carga:** por cada muestra gasta K vueltas de un lazo de 4 `NOP`, con
  `K = 10·Gain + VOL` (valores de 0-255 que llegan al DSP; el ARM trunca
  `v·255/100`).
- **Seguro:** solo quema ciclos con **Treble = 100**. Con otro valor, o con
  el efecto apagado, no hace nada. Bass y Middle no se usan.

Generar el firmware (el de siempre más el módulo):

```
python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" --carga \
    -o work/patched/ampero_cfw_carga.bin
```

## Ciclos por muestra

`ciclos ≈ 4·(10·g + v) + 5`, con `g = trunc(Gain·2.55)` y
`v = trunc(VOL·2.55)`. El simulador cuenta exactamente `4·K + 3`
instrucciones por muestra (más 26 fijas por bloque); el `+5` suma 2 ciclos
estimados por el salto del lazo de muestras en el hardware.

| Gain (VOL 0) | g | ciclos/muestra |
|---|---|---|
| 10 | 25 | 1005 |
| 20 | 51 | 2045 |
| 30 | 76 | 3045 |
| 40 | 102 | 4085 |
| 50 | 127 | 5085 |
| 60 | 153 | 6125 |
| 70 | 178 | 7125 |
| 80 | 204 | 8165 |
| 90 | 229 | 9165 |
| 100 | 255 | 10205 |

Cada unidad de VOL suma ~10 ciclos (VOL 10 = 100 ciclos, VOL 100 = 1020).

Supuesto: cada par `(x0, x1)` del buffer es una muestra a 44.1 kHz (lo que
indicó la sonda del par). Si no lo fuera, la cuenta cambiaría por un factor
de 2.

## Prueba en la pedalera

1. Respaldar los presets. Flashear `work/patched/ampero_cfw_carga.bin`
   desde Windows.
2. **Cadena típica (0.1):** cargar un preset de uso normal (amplificador,
   gabinete, delay, reverb...). Poner **Sound Clone 4 en FX1** y encenderlo.
   Perillas: Gain 0, VOL 0, Bass y Middle da igual, **Treble 100 al
   final** (arma la carga).
3. Tocar notas sostenidas (o usar el looper) y **subir Gain de 10 en 10**
   hasta que el audio falle (chasquidos, cortes o silencio). Volver al
   último valor limpio y subir **VOL** de a poco para encontrar el límite
   fino.
4. Anotar Gain y VOL del **último valor sin fallas** y cómo falló (chasquido,
   silencio, se trabó la pantalla...).
5. **Cadena vacía (0.2):** lo mismo en un preset con solo FX1 = Sound Clone
   4 (todo lo demás apagado).
6. Al terminar: bajar Treble o apagar el efecto. **No guardar el preset con
   Treble en 100.**

Si la pedalera se traba al pasar el límite (el DSP podría no responder):
bajar Treble o apagar el efecto; si no responde, apagar y encender (el
preset no quedó guardado, así que arranca bien). Como último recurso queda
el modo de recuperación (`docs/recovery.md`).

## Resultado

El firmware oficial tiene su propio detector: al pasarse aparece el aviso
"Sistema Sobrecargado!" ("System overload!" en inglés), se oye un chasquido
y el audio queda raro. Un poco antes del aviso ya se oye un click, así que
el límite útil es el último valor sin click. El audio se recupera al
apagar el efecto (o al reiniciar); no queda nada dañado.

| Cadena | Último valor limpio | Falla | Ciclos libres por muestra |
|---|---|---|---|
| Uso normal (amplificador, compresor, reverb) | Gain 50, VOL 80 (~5901) | click en VOL 90 (~6001); aviso en VOL 94 (~6041) y en Gain 60 | **~5900** |
| Vacía (solo FX1) | Gain 76, VOL 10 (~7825) | glitch y aviso en Gain 76 + VOL 20 (~7929); click en Gain 80 (~8165), aviso en Gain 84 (~8565) | **~7800** |

Con VOL 0, Gain 76 da g = 193 y Gain 76 + VOL 10, K = 1955 (se supone
limpio: se subió de a 10).

Conclusiones:

- Techo para un efecto propio con la cadena vacía: **~7800 ciclos por
  muestra** (±100).
- El amplificador, el compresor y la reverb de la cadena de uso normal
  consumen **~1900 ciclos por muestra** (7800 − 5900).
- Pasarse del límite no daña nada: el audio vuelve al apagar el efecto.
