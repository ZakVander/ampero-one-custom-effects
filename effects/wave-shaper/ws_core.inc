; Wave shaper: código común a FX1 y FX2 (en Sound Clone 5, algoritmo 90).
; No se ensambla solo: lo incluyen ws_fx1.asm y ws_fx2.asm, que definen las
; direcciones de su casilla (CODE_BASE, PTRS_BASE, DATA_BASE).
; Diseño: descripcion.md. Modelo de referencia: tools/wave_shaper_model.py;
; este código sigue su MISMO ORDEN DE OPERACIONES para coincidir bit a bit
; en el simulador (pruebas en tools/tests/test_effects.py).
;
; Controles (perillas 0-255):
;   0-4 Taps -> t = (v - 127) / 128 (v = 0 -> -1): salida en x = -1, -0.5,
;               0, 0.5 y 1
;   5   Gain -> g = 1 + v * 4/255 (lineal, de 1 a 5) y, a la salida,
;               1/raiz(g) (tabla comp_table.inc)
;   6   Pre-LP -> fila de la tabla del Pre-Lowpass del gate (1-20 kHz)
;
; x -> Pre-LP -> x g -> p(u) por Horner -> recorte a [-1, 1] -> x 1/raiz(g)
;   -> HPF de DC
;
; Contrato de process: el del gate (gate_core.inc). Solo usa registros
; temporales del ABI (R0-R2, R4, R8, R12, I4, I12); R4 y R8 se guardan en
; memoria mientras se calculan las constantes del bloque.

        .code CODE_BASE

; init(params): estado en cero y efecto "apagado en el bloque anterior".
init:
        R0 = 0
        DM(lp_x1) = R0
        DM(lp_x2) = R0
        DM(lp_y1) = R0
        DM(lp_y2) = R0
        DM(dc_x) = R0
        DM(dc_y) = R0
        DM(was_on) = R0
init_done:
        I12 = DM(M7,I6)        ; vuelve como el programa base
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; process(buffer, n, params, ?, activo*, ...)
process:
        R2 = DM(2,I6)          ; puntero a la bandera de encendido
        I4 = R2
        R0 = 0
        NOP
        R2 = DM(I4,M5)         ; *activo
        R2 = PASS R2
        IF NE JUMP enabled
        DM(was_on) = R0        ; apagado: no tocar el buffer
        JUMP done

enabled:                       ; al pasar de apagado a encendido, limpiar
        R2 = DM(was_on)
        R2 = PASS R2
        IF NE JUMP params
        DM(lp_x1) = R0
        DM(lp_x2) = R0
        DM(lp_y1) = R0
        DM(lp_y2) = R0
        DM(dc_x) = R0
        DM(dc_y) = R0
        R2 = 1
        DM(was_on) = R2

params:                        ; constantes del bloque
        DM(save_buf) = R4
        DM(save_n) = R8
        I4 = R12               ; params
        R1 = 127
        R2 = 0.0078125         ; 1/128
; Taps: t = (v - 127) * (1/128), con v = 0 tomado como -1.
        R0 = DM(I4,M5)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap0) = R0
        R0 = DM(1,I4)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap1) = R0
        R0 = DM(2,I4)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap2) = R0
        R0 = DM(3,I4)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap3) = R0
        R0 = DM(4,I4)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap4) = R0
; Coeficientes (ver el modelo): F2 = d40, F4 = d31, F8 = s04, F12 = s13.
        R0 = DM(tap4)
        R1 = DM(tap0)
        F2 = F0 - F1
        F8 = F1 + F0
        R0 = DM(tap3)
        R1 = DM(tap1)
        F4 = F0 - F1
        F12 = F1 + F0
        R1 = 8.0
        F4 = F4 * F1           ; 8*d31
        R1 = 16.0
        F12 = F12 * F1         ; 16*s13
        R1 = 0.1666666716337204     ; 1/6 (igual que el modelo)
        F0 = F4 - F2           ; c1 = (8*d31 - d40) / 6
        F0 = F0 * F1
        DM(c1) = R0
        R0 = 4.0
        F2 = F2 * F0           ; c3 = (4*d40 - 8*d31) / 6
        F2 = F2 - F4
        F2 = F2 * F1
        DM(c3) = R2
        R0 = DM(tap2)          ; c0 = t2
        DM(c0) = R0
        R2 = 30.0
        F2 = F0 * F2
        F4 = F12 - F8          ; c2 = (16*s13 - s04 - 30*t2) / 6
        F4 = F4 - F2
        F4 = F4 * F1
        DM(c2) = R4
        R2 = 24.0
        F2 = F0 * F2
        R4 = 4.0
        F8 = F8 * F4           ; c4 = (4*s04 - 16*s13 + 24*t2) / 6
        F8 = F8 - F12
        F8 = F8 + F2
        F8 = F8 * F1
        DM(c4) = R8
; Gain: g = v * (4/255) + 1.
        R0 = DM(5,I4)
        F0 = FLOAT R0
        R1 = 0.01568627543747425    ; 4/255 (igual que el modelo)
        F0 = F0 * F1
        R1 = 1.0
        F0 = F0 + F1
        DM(gain) = R0
; Compensación de salida comp_table[v] (I4 deja de apuntar a params).
        R12 = DM(6,I4)         ; Pre-LP, para después
        R1 = DM(5,I4)
        R0 = comp_table
        R0 = R0 + R1
        I4 = R0
        NOP
        NOP
        R0 = DM(I4,M5)
        DM(out_gain) = R0
        R0 = PASS R12          ; Pre-LP: fila lp_table + 5*valor
        .include "../common/lp_row.inc"
        R4 = DM(save_buf)
        R8 = DM(save_n)
        I4 = R4                ; buffer
        R0 = PASS R8
        IF EQ JUMP done        ; bloque vacío
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pares = ceil(n/2)

next_pair:
        R12 = DM(I4,M5)        ; x = x0
        .include "../common/lp_step.inc"
; Gain y polinomio por Horner: entra lp en F0, sale p(u) en F0.
shape:
        R2 = DM(gain)
        F12 = F0 * F2          ; u = lp * g
        R0 = DM(c4)
        F0 = F0 * F12
        R2 = DM(c3)
        F0 = F0 + F2
        F0 = F0 * F12
        R2 = DM(c2)
        F0 = F0 + F2
        F0 = F0 * F12
        R2 = DM(c1)
        F0 = F0 + F2
        F0 = F0 * F12
        R2 = DM(c0)
        F0 = F0 + F2
        R2 = -1.0              ; recorte a [-1, 1]
        F0 = MAX(F0, F2)
        R2 = 1.0
        F0 = MIN(F0, F2)
        R2 = DM(out_gain)          ; compensación de salida
        F1 = F0 * F2
; HPF de DC (entra v en F1, sale y en R2)
dc_block:
        .include "../common/dc_step.inc"
        DM(I4,M5) = R2         ; escribe en las dos posiciones del par
        DM(1,I4) = R2
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP next_pair

done:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; Zona de datos interna de la casilla: punteros de entrada y 14 palabras en
; cero, como en todos los módulos originales.
        .data PTRS_BASE
        .word init, process
        .zero 14

; Datos del módulo (zona de 0x1000 palabras de la casilla).
        .data DATA_BASE
lp_x1:  .zero 1                ; estado del Pre-Lowpass
lp_x2:  .zero 1
lp_y1:  .zero 1
lp_y2:  .zero 1
dc_x:   .zero 1                ; estado del HPF de DC
dc_y:   .zero 1
was_on: .zero 1                ; bandera de encendido del bloque anterior
save_buf: .zero 1              ; R4 y R8 durante el cálculo de constantes
save_n: .zero 1
tap0:   .zero 1                ; taps del bloque
tap1:   .zero 1
tap2:   .zero 1
tap3:   .zero 1
tap4:   .zero 1
c0:     .zero 1                ; coeficientes del polinomio
c1:     .zero 1
c2:     .zero 1
c3:     .zero 1
c4:     .zero 1
gain:   .zero 1
out_gain: .zero 1            ; compensación de salida 1/raiz(g)
c_b0:   .zero 1                ; fila de coeficientes del Pre-Lowpass
c_b1:   .zero 1
c_b2:   .zero 1
c_a1:   .zero 1
c_a2:   .zero 1

        .data DATA_BASE + 0x20
        .include "../gate-asimetrico/lp_table.inc"
        .include "comp_table.inc"
