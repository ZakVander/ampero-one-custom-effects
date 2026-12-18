# Contador de confirmación del pedal interno

Estado: **adoptado**: umbral de 4 cuentas y contador 63 (`build_firmware.py`).
El contador 15 se adoptó primero, pero hacía oscilar Position (ver abajo).

## Resultado (2026-12-05)

Con `cnt15` (`cmp r3,#0x0f`, 16 interrupciones) el pedal funciona
**estable** y "muy bien"; según el usuario, se siente con **menos latencia**
al accionarlo. Pasa a ser el valor por defecto del firmware del proyecto
(checksum `0xE7`).

## Oscilación de Position con `exp2` + `cnt15` (2026-12-05)

Con el pedal quieto en una posición media, Position **oscila**: con el
contador en 15, el ruido del ADC que supera el umbral de 2 cuentas durante
16 interrupciones ya basta para cambiar el valor. Pruebas en la pedalera (todas con el gate):

| Umbral | Contador | Checksum | Pedal quieto en posición media |
|---|---|---|---|
| 2 | 15 | `0xE7` | Oscila |
| 4 | 15 | `0x27` | Oscila menos |
| 16 (original) | 15 | `0xA8` | Sigue oscilando |
| 4 | 63 | `0x57` | **No oscila** (adoptado) |

Con el umbral original la oscilación seguía, así que la causa es el
contador corto, no el umbral. Hipótesis: una perturbación lenta y grande,
probablemente zumbido de la red (50/60 Hz) captado por el potenciómetro, que
capta más en la posición media (impedancia máxima). Medio ciclo del zumbido
dura más que 16 interrupciones pero no que 64. Un umbral mayor reduce la
amplitud que pasa (por eso 4 ayudó). No se midió la frecuencia de la
interrupción del ADC. Solución de fondo, si hiciera falta: un filtro
pasa-bajos en lugar de la zona muerta y el contador (ver "Alternativa más
ambiciosa").

## Variantes de prueba

 Variantes generadas con
`tools/build_firmware.py --pedal-contador N` (firmware completo: gate, exp2
y el contador; `arm_pedal.set_confirm_count`):

| Archivo | Contador | Checksum |
|---|---|---|
| `ampero_cfw_cnt63.bin` | > 63 (64 interrupciones) | `0x17` |
| `ampero_cfw_cnt15.bin` | > 15 (16 interrupciones) | `0xE7` |

Idea original: mejora posible del glissando de Classic PS después del
parche `exp2` (umbral de 2 cuentas). Contexto: `arm-analysis.md`, sección
"Causa de los saltos".

## Qué hace el código hoy

En la interrupción del ADC (`FUN_00002754`) cada canal pasa por un filtro
con **zona muerta** y **contador de confirmación**. Desensamblado (Ghidra,
firmware V3.1, ya con `exp2`), canal 1 = pedal interno:

```
000045aa  62 46        mov    r2,r12             ; r2  = nuevo (promedio de 32, 12 bits)
000045ac  ba f8 02 c0  ldrh.w r12,[r10,#0x2]     ; r12 = valor retenido
000045b0  bc eb 02 01  subs.w r1,r12,r2          ; Δ = retenido − nuevo
000045b4  00 d5        bpl    0x45b8
000045b6  49 42        rsbs   r1,r1              ; |Δ|
000045b8  49 10        asrs   r1,r1,#0x1         ; exp2 (original: 09 11, #4)
000045ba  05 d0        beq    0x45c8             ; |Δ| < umbral → contador = 0, retiene
000045bc  5b 1c        adds   r3,r3,#0x1         ; contador++
000045be  ff 2b        cmp    r3,#0xff
000045c0  28 dd        ble    0x4614             ; contador ≤ 255 → retiene
000045c2  91 b2        uxth   r1,r2              ; acepta el valor nuevo
000045c4  00 23        movs   r3,#0x0            ; contador = 0
...
000045c8  00 23        movs   r3,#0x0            ; reinicio del contador
000045ca  23 e0        b      0x4614
...
00004614  61 46        mov    r1,r12             ; salida = retenido
00004616  03 29        cmp    r1,#0x3            ; valores < 3 → 0
0000461c  2a f8 10 10  strh.w r1,[r10,r0,lsl #1] ; guarda el valor del canal
```

Lógica en pseudocódigo:

```c
if (abs(retenido - nuevo) >= umbral) {
    if (++contador > 255) { retenido = nuevo; contador = 0; }
} else {
    contador = 0;                // un solo dato dentro del umbral reinicia
}
```

El valor nuevo solo se acepta si el pedal se mantiene **fuera del umbral
durante 256 interrupciones seguidas**. Mientras tanto la salida se queda
congelada y luego salta de golpe al valor actual. Ese salto es el escalón
que se oye. Bajar el umbral (`exp4`, `exp2`) hace que el contador empiece a
contar antes, pero el congelamiento de 256 interrupciones sigue ahí.

Los otros canales usan el mismo esquema:

| Canal | Uso | Resolución | Umbral | Contador | Dirección del `cmp` |
|---|---|---|---|---|---|
| 1 | Pedal interno | 12 bits | 16 → 2 (`exp2`) | > 255 (`0xff`) | `0x45be` |
| 2 | (sin identificar) | 8 bits | > 1 | > 49 (`0x31`) | `0x45e2` |
| 3 | EXP externo | 8 bits | > 1 | > 255 (`0xff`) | `0x4606` |

El canal 2 ya usa un contador de 50, lo que sugiere que un valor más bajo es
viable en este hardware.

## Parche propuesto

Cambiar el inmediato de `cmp r3,#0xff` (Thumb T1: `imm8 2b`). Solo cambia el
primer byte.

- Dirección `0x45be` → offset en el archivo `0x6C + 0x45be = 0x462A`.
- Bytes actuales: `ff 2b`. Candidatos:

| Variante | Bytes | Contador | Comentario |
|---|---|---|---|
| `cnt64` | `3f 2b` | > 63 | 4 veces más rápido; primera prueba sugerida |
| `cnt16` | `0f 2b` | > 15 | 16 veces más rápido |
| `cnt0` | `00 2b` | > 0 | Casi sin confirmación; máximo riesgo de ruido |

Checksum: `0x0E = sum(file[0x30:0x30+size]) & 0xFF`. Bajar el byte de `0xff`
a `X` resta `0xff − X` a la suma; usar `fwtool.py checksum --fix`.
Partir de `Ampero One_firmware_V3.1_exp2.bin` (checksum `0x22`).

## Riesgos y qué observar

- **Ruido / temblor del pitch** con el pedal quieto: el contador es lo que
  descarta picos aislados del ADC. Con `exp2` hoy está estable; un contador
  menor puede romper eso. Si aparece, subir el contador o volver a umbral 4.
- **Topes:** comprobar que llega a 0 y 100 después de recalibrar el pedal
  (con `exp2` hizo falta recalibrar).
- **Otros consumidores del canal 1:** el valor guardado en `0x461c` lo usa
  todo lo que lea el pedal interno (no solo Classic PS). Probar también
  volumen/wah con el pedal.
- No se conoce la frecuencia de la interrupción del ADC, así que no se sabe
  cuánto tiempo son 256 interrupciones. Medirlo (o buscar la configuración
  del temporizador/ADC) ayudaría a elegir el valor con criterio.

## Plan de prueba sugerido

1. Flashear `cnt64` desde la PC con Windows y recalibrar el pedal.
2. Pedal quieto: ¿el pitch se mantiene estable?
3. Barrido lento en curva lineal: anotar los valores de Position (comparar con
   `exp4`: 0, 7, 13, 19, 25, 33, 40…).
4. Escuchar el glissando; si mejora y sigue estable, probar `cnt16`.
5. Registrar resultados en la tabla de `arm-analysis.md`.

## Alternativa más ambiciosa

Sustituir zona muerta + contador por un filtro paso bajo (por ejemplo
`y += (x − y) >> k`), que da un movimiento continuo sin escalones y filtra el
ruido. Requiere más instrucciones de las que caben en el lugar, así que
habría que encontrar una "code cave" (espacio libre en la imagen) y saltar a
ella, además de un ensamblador ARM (`arm-none-eabi`, aún no instalado).

Aunque el ADC llegue limpio, Position sigue teniendo 101 pasos: ~0.24
semitonos por paso con Range +2 Oct y ~0.48 con ±2 Oct. Ese es el límite
siguiente.
