; Módulo de paso directo para la casilla FX1 (reemplaza a Screamood, alg. 33).
;
; Primera prueba en la pedalera: init y process vuelven sin tocar nada. Es lo
; mismo que hacen los módulos originales cuando el efecto está apagado
; (process no escribe el buffer), así que con el efecto encendido tiene que
; sonar igual que con el efecto apagado.
;
; Generar el firmware (desde la raíz del repo):
;   python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
;       effects/passthrough/passthrough.asm -o work/patched/passthrough.bin
;
; Convención de llamada del programa base: antes de saltar guarda el marco
; anterior y la dirección de retorno en la pila de datos
;   R2 = I6; I6 = I7; JUMP (M13,I12) (DB); DM(I7,M7) = R2; DM(I7,M7) = PC
; así que al entrar DM(0,I6) es el marco anterior y DM(-1,I6) el retorno
; (M7 = -1 y M14 = 1 los fija el entorno de C del programa base). La salida
; es la misma que usan sus funciones de 48 bits (p. ej. 0x8E454).

        .code 0xAC262          ; donde empieza el código propio de Screamood

; init(params): no hay nada que preparar.
init:
        I12 = DM(M7,I6)        ; dirección de retorno
        JUMP (M14,I12) (DB)    ; vuelve; las 2 siguientes se ejecutan antes
        I7 = I6                ; libera el marco (equivale a RFRAME)
        I6 = DM(0x0,I6)

; process(buffer, n, params, activo*, ...): deja el buffer como está.
process:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; Zona de datos interna de FX1: punteros de entrada y 14 palabras en cero,
; como en todos los módulos originales.
        .data 0xB2000
        .word init, process
        .zero 14
