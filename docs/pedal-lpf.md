# Pasa-bajos y zona muerta del pedal interno (en curso)

Objetivo: quitar la histéresis del canal 1 (zona muerta de 16 cuentas +
contador de confirmación, ver `idea-contador-pedal.md`), que congela el
valor y luego salta, para que el Classic PS siga al pedal de forma continua
(glissando).

Versión actual: **dos secciones de segundo orden en cascada (cuarto orden,
-3 dB en ~3.5 Hz) + zona muerta de 3 cuentas sin contador**.

## Frecuencia de la rutina: 10 kHz

Análisis estático (`FUN_0001acd8`, firmware V3.1):

- PIT (`0x40084000`) canal 0: `LDVAL0 = reloj·100 / 1 000 000`, es decir, un
  periodo de 100 µs, independiente del reloj.
- El disparo del PIT pasa por XBAR (`0x403BC000`) a ADC_ETC (`0x403B0000`),
  que convierte los 4 canales del ADC1 (`0x400C4000`). El DMA
  (`0x400E8000`, DMAMUX `0x400EC000`) copia los resultados a `0x20004C74`.
- La interrupción del DMA (`FUN_0000a96c`) llama a `FUN_00002754` (no es una
  interrupción del ADC, como se creía).

Por lo tanto `FUN_00002754` corre a **10 kHz**. Con eso:

| Contador | Congelamiento |
|---|---|
| original (> 255) | 25.6 ms |
| `cnt63` (adoptado) | 6.4 ms |
| `cnt15` | 1.6 ms |

## Historia y diagnóstico

| Versión | Firmware | Resultado con el pedal quieto |
|---|---|---|
| Pasa-bajos 10 Hz | `ampero_cfw_lpf.bin`, `0x65` | Oscila muy poco |
| Pasa-bajos 2 Hz | `ampero_cfw_lpf2.bin`, `0xF5` | Sigue oscilando: 1-2 unidades de Position, en todas las posiciones, con curva lineal y exponencial |
| 2.º orden 4 Hz + D = 4 | `ampero_cfw_lpf4_z4.bin`, `0x0A` | **No oscila** |
| 2.º orden 2 Hz + D = 2 | `ampero_cfw_lpf2_z2.bin`, `0x84` | Oscila |

A 2 Hz el zumbido de 50/60 Hz baja 48-51 dB: ±40 cuentas quedarían en
±0.15. Que siga oscilando en todas las posiciones indica un **ruido lento**
(por debajo de unos pocos Hz) a la salida del filtro, de pocas cuentas. Una
causa probable es el aliasing: el ADC muestrea a 10 kHz, y una interferencia
cerca de un múltiplo de 10 kHz se pliega a frecuencias muy bajas, que ningún
filtro digital puede separar del movimiento del pedal. Los experimentos con
la histéresis original lo acotan: con umbral 4 + contador 63 no oscilaba;
con umbral 2 o contador 15, sí. Ruido lento de unas ±2-4 cuentas.

Conclusión: más filtrado solo agrega retardo. Hace falta una zona muerta
**sin contador**, después de un pasa-bajos que quite el ruido rápido.

## Diseño

Modelo: `tools/pedal_lpf_model.py` (`lowpass`, `deadband`, `step`;
`FILTERS` con las variantes).

1. Pasa-bajos: cuatro polos reales en cascada, agrupados en dos secciones
   de segundo orden (cada una con un polo doble, Q = 0.5, sin sobrepaso):

   ```
   entrada = x·4096 + 2048
   acc1 += (entrada - acc1) >> 7     \  sección 1: a = 1/128 (~8 Hz)
   acc2 -= (acc2 - acc1) >> 7        /
   acc3 += (acc2 - acc3) >> 8        \  sección 2: a = 1/256 (~4 Hz)
   acc4 -= (acc4 - acc3) >> 8        /
   y = acc4 >> 12
   ```

2. Zona muerta: si |y − retenido| < D (D = 3), la salida sigue siendo el
   retenido; si no, salta a y.

Pasa-bajos:

- `x`: promedio de 32 lecturas (12 bits) que ya calcula la rutina.
- Cada etapa es un desplazamiento (sin multiplicación). Con a = 1/128 o
  1/256 el cuarto orden más cercano a 4 Hz es este (3.5 Hz); 4 Hz exactos
  requieren a = 1/173 y una multiplicación.
- Respuesta: -0.3 dB en 1 Hz, -3 dB en 3.5 Hz, -61 dB en 50 Hz, -67 dB en
  60 Hz. Retardo de grupo: 76 ms en DC, 75 ms en 1 Hz, 62 ms en el corte.
  Llega al 90 % de un escalón en unos **130 ms**. No sobrepasa la entrada y
  alcanza 0 y 4095 exactos.
- `>>` redondea hacia -inf: las etapas `+=` se detienen hasta 2^k − 1
  unidades por debajo cuando suben y las `-=` hasta 2^k − 1 por arriba
  cuando bajan. Alternadas, el error final queda entre −(127 + 255) y
  +(127 + 255) unidades (el modelo y las pruebas usan la cota más holgada,
  la suma de las cuatro: 764), y el sesgo de media cuenta (2048 de 4096)
  deja y en x en ambos sentidos.
- Estado: `acc1` en `0x20004C40` (contador del canal 1, `r3`) y `acc2` en
  `0x20004C4C` (último valor crudo del canal 1, `r2`): palabras de 32 bits
  que solo usa `FUN_00002754` (las carga antes del bucle, `0x4586`/`0x458e`,
  y las guarda después, `0x462c`/`0x4630`). `acc3` y `acc4` en la ITCM, en
  `0x4B10`/`0x4B14`, justo después del código. La MPU (`FUN_000057d0`,
  región 4: `0x0`, 512 KB, AP = acceso completo) permite escribir ahí. Todo
  arranca en 0, así que el pedal sube desde 0 durante ~0.15 s al encender.

Zona muerta:

- El retenido es la salida que ya guarda el firmware para el canal 1
  (`[r10,#2]` = `0x20004C7E`), después del recorte "< 3 → 0" de `0x4616`, que
  se mantiene.
- No hay contador: en cuanto y se aleja D cuentas, la salida lo sigue. Al
  barrer avanza de a D cuentas, nunca a más de D−1 de y.
- **Lo que importa es el ruido pico a pico**, no la amplitud: al quedar
  quieto, el retenido puede estar hasta D−1 cuentas corrido. Si el ruido
  pico a pico a la salida del filtro es menor que D, la salida cambia como
  mucho una vez y después no se mueve. Si es mayor o igual, puede seguir
  oscilando: subir D.
- Topes: la salida queda a menos de D cuentas del extremo.

Bloque del canal 1 (`0x45AA`–`0x45CB`, 34 bytes; usa 22 y el resto son
`nop` inalcanzables). `r12` es temporal en ese punto:

```
045aa  lsl.w  r1,r12,#4
045ae  adds   r1,#8
045b0  lsls   r1,r1,#8           ; entrada
045b2  subs   r1,r1,r3
045b4  add.w  r3,r3,r1,asr #7    ; acc1
045b8  subs   r1,r2,r3
045ba  sub.w  r2,r2,r1,asr #7    ; acc2
045be  b      0x4ad4
```

`0x4AD4`–`0x4B17` (68 bytes): el nombre de archivo
("..\..\Drivers\audio\AlgorEncodeNumber.c") y un mensaje ("Paratype <
MAX_ALGOR_NUM") de las aserciones de `FUN_00004a8c`. Solo se usan como
argumentos del manejador de aserciones (`0x4a92`, `0x4a98`, `0x4aaa`,
`0x4ac4`), que muestra la pantalla de error fatal. El literal de `0x4B18`
no se toca. Mismo criterio que el espacio de los nombres (`0x1763C`).

Solo quedan libres `r1` y `r12`; `r0` es el índice del canal y en este
camino vale 1, así que se usa como temporal y se restaura.

```
04ad4  adr.w  r12,0x4b10
04ad8  ldr.w  r0,[r12]           ; acc3
04adc  subs   r1,r2,r0
04ade  add.w  r0,r0,r1,asr #8
04ae2  str.w  r0,[r12]
04ae6  ldr.w  r1,[r12,#4]        ; acc4
04aea  subs   r0,r1,r0
04aec  sub.w  r1,r1,r0,asr #8
04af0  str.w  r1,[r12,#4]
04af4  asrs   r1,r1,#12          ; y
04af6  movs   r0,#1              ; índice del canal 1
04af8  ldrh.w r12,[r10,#2]       ; retenido
04afc  sub.w  r12,r1,r12         ; y - retenido
04b00  add.w  r12,r12,#D-1
04b04  cmp.w  r12,#2D-2          ; sin signo: |y - retenido| < D ?
04b08  bhi    0x4b0e             ; no: sale con y
04b0a  ldrh.w r1,[r10,#2]        ; sí: sale con el retenido
04b0e  b      0x4616
04b10  .word  0                  ; acc3
04b14  .word  0                  ; acc4
```

Con un filtro de segundo orden (`--pedal-filtro 2o-4hz`, etc.), `0x4AD4`
empieza con `asrs r1,r2,#12`, sigue la zona muerta y el resto es `nop`.

Solo `0x459e` salta a `0x45AA`. Los saltos internos (`0x45b8`, `0x45c8`)
desaparecen con el bloque. Este parche reemplaza a `exp4` y `cnt63`, que
están dentro del mismo bloque. Las versiones anteriores de la zona muerta
usaban el mensaje de `0x4B1C`; esta lo deja original.

## Implementación y verificación

- `tools/arm_pedal.py`: `lowpass_code`, `stages_code`, `deadband_code` y
  `cave_code` codifican el Thumb; `set_lowpass(fw, d, ks)` escribe los dos
  tramos (comprueba antes los bytes originales de ambos; rechaza un
  firmware con `exp4`/`cnt63` o ya parcheado).
- `tools/build_firmware.py --pedal-lpf [--pedal-zona D] [--pedal-filtro N]`:
  firmware completo con el pasa-bajos y la zona muerta en lugar del umbral y
  el contador. No es el valor por defecto hasta probarlo en la pedalera.
- Emulación en Ghidra (`tools/ghidra/EmuPedal.java`): escribe los dos
  tramos, los desensambla y ejecuta desde `0x45AA` hasta `0x4616` con
  `acc3`/`acc4` y el retenido en memoria; comprueba que `r0` vuelva en 1.
  Vectores: escalones, saltos al azar, rampa, ruido alrededor de un punto
  fijo, estados extremos y los bordes de la zona muerta. **0 diferencias**
  con `pedal_lpf_model.step`: 4.º orden con D = 3 (3357 vectores) y D = 8
  (3387), y 2.º orden a 4 Hz con D = 4 (3235).

```bash
S=work/emu; D=3; N=4o-3.5hz; E=4; mkdir -p $S   # E: etapas (2 o 4)
python3 -B tools/pedal_lpf_model.py --vectores $S/vec.txt --zona $D --filtro $N
python3 -B -c "import sys; sys.path.insert(0,'tools'); import arm_pedal as p, \
  pedal_lpf_model as m; ks = m.FILTERS['$N']; \
  print(f'{p.LPF_START:x} {p.lowpass_code(ks).hex()}'); \
  print(f'{p.CAVE:x} {p.cave_code(ks, $D)[:p.STATE - p.CAVE].hex()}')" \
  > $S/patch.txt
/opt/ghidra/support/analyzeHeadless work/arm-ghidra ampero_arm -process \
  -noanalysis -readOnly -scriptPath tools/ghidra -postScript EmuPedal.java \
  "$PWD/$S/vec.txt" "$PWD/$S/emu.txt" "$PWD/$S/patch.txt" $E
python3 -B tools/pedal_lpf_model.py --comparar $S/vec.txt $S/emu.txt \
  --zona $D --filtro $N
```

## Prueba en la pedalera

| Firmware | Filtro | Zona muerta | Checksum |
|---|---|---|---|
| `work/patched/ampero_cfw_lpf4o_z3.bin` | 2 × 2.º orden, 3.5 Hz | 3 cuentas | `0xB8` |
| `work/patched/ampero_cfw_lpf4o3_z3.bin` | 4.º orden (K 7,8,8,8), 3.0 Hz | 3 cuentas | `0x08` |
| `work/patched/ampero_cfw_lpf4o3_z4.bin` | 4.º orden (K 7,8,8,8), 3.0 Hz | 4 cuentas | `0x0B` |
| `work/patched/ampero_cfw_lpf4o_z4.bin` | 2 × 2.º orden, 3.5 Hz | 4 cuentas | `0xBB` |

Con gate y wave shaper. Recalibrar el pedal después de flashear.

1. Pedal quieto en varias posiciones durante unos segundos: Position no
   debe oscilar (puede cambiar una vez al soltarlo).
2. Topes: llegar a 0 y a 100.
3. Barrido lento con Classic PS (Mix 100, nota sostenida): glissando
   continuo, sin escalones audibles.
4. Barrido rápido: que la latencia no moleste (~130 ms al 90 %).
5. Volumen o wah asignados al pedal: siguen funcionando.

Si oscila, volver a D = 4 (`--pedal-zona 4`); la referencia probada es
`--pedal-filtro 2o-4hz --pedal-zona 4`.

## Resultado

- 10 Hz sin zona muerta (`0x65`): oscila muy poco.
- 2 Hz sin zona muerta (`0xF5`): sigue oscilando 1-2 unidades en todas las
  posiciones.
- 4 Hz + zona muerta 4 (`0x0A`): **ya no oscila** (2026-12-06).
- 2 Hz + zona muerta 2 (`0x84`): oscila.
- 2 × 2.º orden a 3.5 Hz + zona muerta 3 (`0xB8`): en curva lineal no
  oscila; en la exponencial, un poco (más unidades de Position por cuenta
  en la parte empinada de la curva).
- 4.º orden a 3.0 Hz (K 7,8,8,8: -0.36 dB en 1 Hz, -67 dB en 50 Hz, 89 ms
  de retardo de grupo, 151 ms al 90 %) + zona muerta 3 (`0x08`): en la
  curva exponencial sigue alternando entre dos valores vecinos. Bajar el
  corte de 3.5 a 3 Hz no cambió nada: el ruido está por debajo del corte y
  llega a veces a 3 cuentas pico a pico. Emulación: 0 diferencias en 3357
  vectores.
- 4.º orden a 3.0 Hz + zona muerta 4 (`0x0B`) y 3.5 Hz + zona muerta 4
  (`0xBB`): pendiente.
