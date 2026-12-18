; Módulo de ganancia para la casilla FX1 (reemplaza a Screamood, alg. 33).
;
; Segunda prueba en la pedalera: con el efecto encendido, la perilla Gain
; (params[0], 0-255) escala la señal de 0 (silencio) a 1 (igual que apagado).
; Si el volumen sigue a la perilla, se confirma que corre nuestro código, que
; los parámetros llegan como 0-255 y que el buffer es como creemos.
;
; Generar el firmware (desde la raíz del repo):
;   python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
;       effects/gain/gain.asm -o work/patched/gain.bin
;
; Contrato de process, copiado del Custom Gate (FX1 11, 0x164121):
;   R4 = buffer de floats en pares (x0, x1); R8 = n muestras (ceil(n/2)
;   pares); R12 = params (enteros); DM(2,I6) = puntero a la bandera de
;   activación (si vale 0, el buffer no se toca). Salida: g*x0 en las dos
;   posiciones del par, como los gates originales.
; Solo se usan registros temporales del ABI de C (R0-R2, R4, R8, R12, I4,
; I12), así que no hay nada que guardar. M5 = 0 y M7 = -1 los fija el
; entorno de C del programa base. Entre cada escritura de I4 y su primer uso
; quedan al menos dos instrucciones.

        .code 0xAC262          ; donde empieza el código propio de Screamood

; init(params): no hay estado que preparar (g se calcula en cada bloque).
init:
        I12 = DM(M7,I6)        ; dirección de retorno
        JUMP (M14,I12) (DB)    ; vuelve; las 2 siguientes se ejecutan antes
        I7 = I6                ; libera el marco (equivale a RFRAME)
        I6 = DM(0x0,I6)

; process(buffer, n, params, activo*, ...)
process:
        R2 = DM(2,I6)          ; puntero a la bandera de activación
        I4 = R2
        R1 = 0.003921568627    ; 1/255 (la misma escala que el Custom Gate)
        R0 = PASS R8           ; n
        IF EQ JUMP done        ; bloque vacío
        R2 = DM(I4,M5)         ; *activo
        I4 = R12               ; params
        R2 = PASS R2
        IF EQ JUMP done        ; apagado: no tocar el buffer
        R0 = DM(I4,M5)         ; params[0] = Gain, 0-255
        I4 = R4                ; buffer
        F0 = FLOAT R0
        F0 = F0 * F1           ; g = Gain/255
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pares = ceil(n/2), como el Custom Gate
next_pair:
        R1 = DM(I4,M5)         ; x0
        F1 = F1 * F0           ; g*x0
        DM(I4,M5) = R1         ; escribe en las dos posiciones del par
        DM(1,I4) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP next_pair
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
