; Gate asimétrico: código común a FX1 y FX2 (reemplaza a Screamood).
; No se ensambla solo: lo incluyen gate_fx1.asm y gate_fx2.asm, que definen
; las direcciones de su casilla (CODE_BASE, PTRS_BASE, DATA_BASE).
; Diseño: descripcion.md. Modelo de referencia: tools/gate_model.py; este
; código sigue su MISMO ORDEN DE OPERACIONES para coincidir bit a bit en el
; simulador (tools/sharc_sim.py, pruebas en tools/tests/test_effects.py).
;
; Controles (los de Screamood; perillas 0-255, interruptores 0 / no 0):
;   Gain   -> th_1 = p^3         Fat -> Octave up: Off = gate, On = octava
;   Tone   -> th_2 = -p^3        Air -> Aggressive
;   Volume -> fila de la tabla del Pre-Lowpass (lp_table.inc)
;
; Contrato de process (ver effects/gain/gain.asm): R4 = buffer de floats en
; pares (se lee x0 y se escribe en las dos posiciones), R8 = n muestras,
; R12 = params, DM(2,I6) = puntero a la bandera de encendido. Solo usa
; registros temporales del ABI (R0-R2, R4, R8, R12, I4, I12); el estado y
; las constantes del bloque viven en memoria. Entre cada escritura de I4 y
; su primer uso quedan al menos dos instrucciones.

        .code CODE_BASE        ; donde empieza el código propio de Screamood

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
        I4 = R12               ; params
        R1 = 0.003921568859368563   ; 1/255 (igual que el modelo)
        NOP
        R0 = DM(I4,M5)         ; Gain -> th_1 = (p*p)*p
        F0 = FLOAT R0
        F0 = F0 * F1
        F2 = F0 * F0
        F0 = F2 * F0
        DM(th1) = R0
        DM(sub1) = R0
        R0 = DM(1,I4)          ; Tone -> th_2 = (p*p)*p
        F0 = FLOAT R0
        F0 = F0 * F1
        F2 = F0 * F0
        F0 = F2 * F0
        DM(sub2) = R0
        F0 = -F0
        DM(nth2) = R0          ; se compara con -th_2
        R2 = DM(4,I4)          ; Air: Aggressive On -> no se restan
        R2 = PASS R2
        IF EQ JUMP octave
        R0 = 0
        DM(sub1) = R0
        DM(sub2) = R0
octave:
        R2 = 1.0               ; Fat: Octave up On -> la rama inferior
        R0 = DM(3,I4)          ; se invierte
        R0 = PASS R0
        IF NE F2 = -F2
        DM(sign) = R2
        R0 = DM(2,I4)          ; Volume -> fila lp_table + 5*valor
        .include "../common/lp_row.inc"
        I4 = R4                ; buffer
        R0 = PASS R8
        IF EQ JUMP done        ; bloque vacío
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pares = ceil(n/2)

next_pair:
        R12 = DM(I4,M5)        ; x = x0
        .include "../common/lp_step.inc"
; Separación por umbrales: superior si lp > th_1, inferior si lp < -th_2,
; si no 0. Los dos candidatos se calculan siempre. Entra lp en F0 y sale el
; resultado en F1 (las etiquetas split y dc_block delimitan el tramo para
; probarlo aislado en el simulador).
split:
        R1 = DM(sub1)
        F1 = F0 - F1           ; superior: lp - sub1
        R2 = DM(sub2)
        F2 = F0 + F2           ; inferior: (lp + sub2) * signo
        R4 = DM(sign)
        F2 = F2 * F4
        R12 = 0
        R4 = DM(nth2)
        COMP(F0, F4)
        IF GE F2 = PASS F12    ; no está por debajo de -th_2: 0
        R4 = DM(th1)
        COMP(F0, F4)
        IF LE F1 = PASS F2     ; no está por encima de th_1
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
th1:    .zero 1                ; constantes del bloque
nth2:   .zero 1
sub1:   .zero 1
sub2:   .zero 1
sign:   .zero 1
c_b0:   .zero 1                ; fila de coeficientes elegida
c_b1:   .zero 1
c_b2:   .zero 1
c_a1:   .zero 1
c_a2:   .zero 1

        .data DATA_BASE + 0x20
        .include "lp_table.inc"
