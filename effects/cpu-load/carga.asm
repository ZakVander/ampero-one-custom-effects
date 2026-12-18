; Módulo de carga: mide cuántos ciclos libres por muestra quedan en el SHARC
; (Fase 0 del Fuzz Factory, effects/cpu-load/descripcion.md).
; Va en la casilla FX1, Sound Clone 4 (alg. 89):
;   python3 -B tools/build_firmware.py firmware.bin --carga -o salida.bin
;
; El audio pasa sin cambios (el buffer no se toca). Por cada muestra (cada
; par x0, x1) gasta K vueltas de un lazo de 4 NOP:
;   K = 10·Gain + VOL      (Gain y VOL tal como llegan: 0-255)
;   ciclos por muestra ≈ 4·K + 5 (el 5 es el lazo de muestras; ver la
;   descripción)
; SEGURO: solo quema ciclos si Treble está en 100 (255); con cualquier
; otro valor, o con el efecto apagado, no hace nada.
;
; Contrato de process (el de gain.asm): R4 = buffer en pares, R8 = n
; (ceil(n/2) pares), R12 = params, DM(2,I6) = puntero a la bandera de
; activación. Solo registros temporales (R0-R2, R8, I4, I12) más el lazo
; de hardware (LCNTR; el DO apila el contador anterior). Entre cada
; escritura de I4 y su primer uso quedan al menos dos instrucciones.

        .code 0xAC262          ; casilla FX1 (misma dirección en Sound Clone)

; init(params): no hay estado.
init:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; process(buffer, n, params, activo*, ...)
process:
        R2 = DM(2,I6)          ; puntero a la bandera de activación
        I4 = R2
        R1 = 255               ; valor de Treble que arma la carga
        R0 = PASS R8           ; n
        IF EQ JUMP done        ; bloque vacío
        R2 = DM(I4,M5)         ; *activo
        I4 = R12               ; params
        R2 = PASS R2
        IF EQ JUMP done        ; apagado
        NOP
        R0 = DM(4,I4)          ; params[4] = Treble
        R0 = R0 - R1
        IF NE JUMP done        ; no armado
        R0 = DM(I4,M5)         ; params[0] = Gain
        R1 = DM(1,I4)          ; params[1] = VOL
        R2 = LSHIFT R0 BY 3
        R0 = LSHIFT R0 BY 1
        R0 = R0 + R2           ; 10·Gain
        R0 = R0 + R1           ; K
        IF EQ JUMP done        ; K = 0 (LCNTR = 0 daría 2^32 vueltas)
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pares = ceil(n/2) = muestras del bloque
pair:
        LCNTR = R0, DO burn UNTIL LCE
        NOP
        NOP
        NOP
burn:   NOP
        R8 = R8 - 1
        IF NE JUMP pair
done:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; Zona de datos interna de FX1: punteros de entrada y 14 palabras en cero.
        .data 0xB2000
        .word init, process
        .zero 14
