; Sonda del par (x0, x1) para la casilla FX1 (reemplaza a Screamood, alg. 33).
;
; Tercera prueba en la pedalera: averiguar qué son las dos mitades de cada
; par del buffer y cuál llega a la salida. Un solo firmware con 4 variantes
; que se eligen en vivo con los interruptores de Screamood (cualquier valor
; distinto de 0 cuenta como encendido); Gain es g = params[0]/255:
;
;   Fat  Air   posición 0   posición 1   pregunta
;   off  off   g*x0         g*x0         referencia (igual que gain.asm)
;   on   off   g*x1         g*x1         ¿qué señal es x1?
;   off  on    g*x0         x1 intacto   ¿la salida sale de la posición 0?
;   on   on    x0 intacto   g*x1         ¿la salida sale de la posición 1?
;
; Generar el firmware (desde la raíz del repo):
;   python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
;       effects/pair-probe/pair_probe.asm -o work/patched/pair_probe.bin
;
; Mismo contrato que gain.asm (ver ese archivo): R4 = buffer de floats en
; pares, R8 = n muestras, R12 = params (Gain, Tone, Volume, Fat, Air),
; DM(2,I6) = puntero a la bandera de activación. Solo registros temporales
; del ABI (R0-R2, R4, R8, R12, I4, I12); entre cada escritura de I4 y su
; primer uso quedan al menos dos instrucciones.

        .code 0xAC262          ; donde empieza el código propio de Screamood

; init(params): no hay estado que preparar.
init:
        I12 = DM(M7,I6)        ; dirección de retorno
        JUMP (M14,I12) (DB)    ; vuelve; las 2 siguientes se ejecutan antes
        I7 = I6                ; libera el marco (equivale a RFRAME)
        I6 = DM(0x0,I6)

; process(buffer, n, params, activo*, ...)
process:
        R2 = DM(2,I6)          ; puntero a la bandera de activación
        I4 = R2
        R1 = 0.003921568627    ; 1/255
        R0 = PASS R8           ; n
        IF EQ JUMP done        ; bloque vacío
        R2 = DM(I4,M5)         ; *activo
        I4 = R12               ; params
        R2 = PASS R2
        IF EQ JUMP done        ; apagado: no tocar el buffer
        R0 = DM(I4,M5)         ; params[0] = Gain, 0-255
        R12 = DM(3,I4)         ; params[3] = Fat
        R2 = DM(4,I4)          ; params[4] = Air
        I4 = R4                ; buffer
        F0 = FLOAT R0
        F0 = F0 * F1           ; g = Gain/255
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pares = ceil(n/2), como el Custom Gate
        R2 = PASS R2
        IF NE JUMP air_on
        R12 = PASS R12
        IF NE JUMP both_x1

both_x0:                       ; Fat off, Air off: g*x0 en las dos
        R1 = DM(I4,M5)
        F1 = F1 * F0
        DM(I4,M5) = R1
        DM(1,I4) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP both_x0
        JUMP done

both_x1:                       ; Fat on, Air off: g*x1 en las dos
        R1 = DM(1,I4)
        F1 = F1 * F0
        DM(I4,M5) = R1
        DM(1,I4) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP both_x1
        JUMP done

air_on:
        R12 = PASS R12
        IF NE JUMP only_pos1

only_pos0:                     ; Fat off, Air on: g*x0 solo en la posición 0
        R1 = DM(I4,M5)
        F1 = F1 * F0
        DM(I4,M5) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP only_pos0
        JUMP done

only_pos1:                     ; Fat on, Air on: g*x1 solo en la posición 1
        R1 = DM(1,I4)
        F1 = F1 * F0
        DM(1,I4) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP only_pos1

done:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; Zona de datos interna de FX1: punteros de entrada y 14 palabras en cero,
; como en todos los módulos originales.
        .data 0xB2000
        .word init, process
        .zero 14
