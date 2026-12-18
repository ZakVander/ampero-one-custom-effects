; Bazz Fuss: código común a FX1 y FX2 (Sound Clone 2, algoritmo 87). No se
; ensambla solo: lo incluyen bz_fx1.asm y bz_fx2.asm, que definen las
; direcciones de su casilla (CODE_BASE, PTRS_BASE, DATA_BASE, TABLE_BASE) e
; incluyen antes bz_data.inc (generado).
; Diseño: modelo.md. Modelo de referencia: tools/bazz_sharc_model.py
; (SharcBazz); este código sigue su MISMO ORDEN DE OPERACIONES para
; coincidir bit a bit en el simulador (tools/tests/test_bazz_asm.py).
;
; Controles (perillas 0-255): 0 Gain -> A de la tabla gains, 1 VOL -> salida
; lineal, 2 R1 (10k / 100k) y 3 transistor: interruptores (0 o 1; encendido
; con cualquier valor distinto de 0).
; Cada posición de los interruptores tiene sus datos en la SDRAM (kconst y
; los nodos de la tabla); al elegirla se copia kconst a la zona de trabajo
; interna y las filas se calculan desde los nodos (expand_row), 2^ROWS_SHIFT
; filas por par de cada bloque, con la salida en silencio; al terminar, el
; estado vuelve a cero. La zona de trabajo arranca vacía con cur_pos = −1
; (el primer bloque ya copia); init no toca cur_pos ni la copia. Por muestra de 44.1 kHz: subir 16x (4 medias bandas), 16 pasos
; del circuito por tabla, bajar 16x.
;
; Contrato de process (el del gate, gate_core.inc): R4 = buffer en pares
; (se lee x0 y se escribe en las dos posiciones), R8 = n muestras
; (ceil(n/2) pares), R12 = params, DM(2,I6) = puntero a la bandera de
; encendido. Guarda en memoria los registros no temporales que usa.

        .code CODE_BASE

; init(params): estado en cero y "apagado antes".
init:
        CALL reset_state
        R0 = 0
        DM(was_on) = R0
        I12 = DM(M7,I6)            ; vuelve como el programa base
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; reset_state: pone en cero el estado de la señal (st_first..st_last).
reset_state:
        I4 = st_first
        R0 = 0
        LCNTR = st_last - st_first, DO reset_end UNTIL LCE
reset_end:
        DM(I4,M6) = R0
        RTS

; process(buffer, n, params, ?, activo*, ...)
process:
        DM(sv_r3) = R3
        DM(sv_r5) = R5
        DM(sv_r6) = R6
        DM(sv_r7) = R7
        DM(sv_r9) = R9
        DM(sv_r10) = R10
        DM(sv_r11) = R11
        DM(sv_r13) = R13
        DM(sv_r14) = R14
        DM(sv_r15) = R15
        R0 = I0
        DM(sv_i0) = R0
        R0 = I1
        DM(sv_i1) = R0
        R0 = I2
        DM(sv_i2) = R0
        R0 = I3
        DM(sv_i3) = R0
        R0 = I5
        DM(sv_i5) = R0
        R0 = M0
        DM(sv_m0) = R0
        R2 = DM(2,I6)              ; puntero a la bandera de encendido
        I4 = R2
        R0 = 0
        NOP
        R2 = DM(I4,M5)
        R2 = PASS R2
        IF NE JUMP enabled
        DM(was_on) = R0            ; apagado: no tocar el buffer
        JUMP done

enabled:                           ; de apagado a encendido: estado en cero
        R2 = DM(was_on)
        R2 = PASS R2
        IF NE JUMP select
        CALL reset_state
        R2 = 1
        DM(was_on) = R2

select:                            ; posición = R1 + 2·transistor
        I4 = R12
        R2 = 1
        NOP
        R0 = DM(2,I4)              ; interruptor 2: R1
        R1 = DM(3,I4)              ; interruptor 3: transistor
        R0 = PASS R0
        IF NE R0 = PASS R2
        R1 = PASS R1
        IF NE R1 = PASS R2
        R1 = R1 + R1
        R0 = R0 + R1
        R1 = DM(cur_pos)
        R1 = R0 - R1
        IF EQ JUMP copying
        DM(cur_pos) = R0           ; cambió: kconst ya y las filas por trozos
        R1 = var_ptr
        R0 = R0 + R1
        I4 = R0
        I0 = kconst
        R2 = KWORDS
        R1 = DM(I4,M5)
        I1 = R1
        NOP
        NOP
        CALL copy_words
        R0 = I1
        DM(copy_src) = R0
        R0 = rows_pos
        DM(copy_dst) = R0
        R0 = ROWS_TOTAL
        DM(copy_left) = R0
        R0 = 0
        DM(copy_idx) = R0

copying:                           ; copia en curso: unas filas y silencio
        R1 = DM(copy_left)
        R1 = PASS R1
        IF EQ JUMP knobs
        R0 = R8 + 1
        R0 = LSHIFT R0 BY -1       ; pares = ceil(n/2)
        R0 = PASS R0
        IF EQ JUMP done            ; bloque vacío
        DM(t_pairs) = R0
        DM(t_buf) = R4
        R0 = LSHIFT R0 BY ROWS_SHIFT
        R2 = R1 - R0
        IF LE R0 = PASS R1         ; filas = min(las que faltan, máximo)
        R1 = R1 - R0
        DM(copy_left) = R1
        DM(t_rows) = R0
        I0 = DM(copy_src)
        I4 = DM(copy_dst)
exp_loop:
        CALL expand_row
        R0 = DM(copy_idx)
        R0 = R0 + 1
        DM(copy_idx) = R0
        R1 = NROWS
        R1 = R0 - R1
        IF NE JUMP exp_next
        MODIFY(I0,REC_WORDS)       ; nodo final repetido: al otro lado
exp_next:
        R2 = DM(t_rows)
        R2 = R2 - 1
        DM(t_rows) = R2
        IF NE JUMP exp_loop
        R0 = I0
        DM(copy_src) = R0
        R0 = I4
        DM(copy_dst) = R0
        R4 = DM(t_buf)
        I4 = R4
        R0 = 0
        R2 = DM(t_pairs)
        LCNTR = R2, DO mute_end UNTIL LCE
        DM(I4,M6) = R0
mute_end:
        DM(I4,M6) = R0
        R1 = DM(copy_left)
        R1 = PASS R1
        IF NE JUMP done
        CALL reset_state           ; copia terminada
        JUMP done

knobs:                             ; a = gains[Gain], salida = VOL·k_vol
        I4 = R12
        R0 = gains
        NOP
        R1 = DM(I4,M6)
        R0 = R0 + R1
        I5 = R0
        R1 = DM(I4,M5)
        F1 = FLOAT R1
        R0 = DM(I5,M5)
        DM(c_gain) = R0
        R2 = DM(kconst + 12)           ; k_vol
        F1 = F1 * F2
        DM(c_out) = R1

pairs:
        DM(t_buf) = R4
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1       ; pares = ceil(n/2)
        R8 = PASS R8
        IF EQ JUMP done            ; bloque vacío
        DM(t_pairs) = R8
next_pair:
        CALL sample
        R8 = DM(t_pairs)
        R8 = R8 - 1
        DM(t_pairs) = R8
        IF NE JUMP next_pair

done:
        R3 = DM(sv_r3)
        R5 = DM(sv_r5)
        R6 = DM(sv_r6)
        R7 = DM(sv_r7)
        R9 = DM(sv_r9)
        R10 = DM(sv_r10)
        R11 = DM(sv_r11)
        R13 = DM(sv_r13)
        R14 = DM(sv_r14)
        R15 = DM(sv_r15)
        I0 = DM(sv_i0)
        I1 = DM(sv_i1)
        I2 = DM(sv_i2)
        I3 = DM(sv_i3)
        I5 = DM(sv_i5)
        M0 = DM(sv_m0)
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; sample: una muestra de 44.1 kHz del par en t_buf (avanza t_buf).
; Subir 16x: etapa 0 circular (hb_up), etapa 1 con bucle, etapas 2 y 3 con
; la plantilla hb4_up. Cada etapa lee una historia lineal (las M − 1
; muestras viejas y las nuevas, que escribe directamente la etapa anterior)
; y al final corre las viejas al principio (copy_words).
sample:
        I3 = DM(t_buf)
        I5 = d_up0
        NOP
        R0 = DM(I3,M5)             ; x0
        CALL hb_up
        DM(lin_u1 + 11) = R0
        DM(lin_u1 + 12) = R1
; Etapa 1 (6 pares): lin_u1 -> lin_u2 + 7, 2 entradas.
        I0 = lin_u1
        I1 = lin_u1 + 11
        I2 = up1_c
        I4 = lin_u2 + 7
        LCNTR = 2, DO u1_out UNTIL LCE
        R8 = R8 - R8, R0 = DM(I0,M6)
        R1 = DM(I1,M7)
        LCNTR = 6, DO u1_pair UNTIL LCE
        F2 = F0 + F1, R4 = DM(I2,M6)
        F2 = F2 * F4, R0 = DM(I0,M6)
u1_pair:
        F8 = F8 + F2, R1 = DM(I1,M7)
        R4 = DM(0,I2)              ; central
        R1 = DM(-1,I0)             ; x[i − 5]
        F1 = F4 * F1, DM(I4,M6) = R8
        DM(I4,M6) = R1
        MODIFY(I2,-6)
        MODIFY(I0,-6)
u1_out:
        MODIFY(I1,8)
        I0 = lin_u1
        I1 = lin_u1 + 2
        R2 = 11
        CALL copy_words
; Etapa 2: lin_u2 -> lin_u3 + 7, 4 entradas.
        I2 = up2_c
        I0 = lin_u2
        I4 = lin_u3 + 7
        CALL hb4_coefs
        R2 = 4
        CALL hb4_up
        I0 = lin_u2
        I1 = lin_u2 + 4
        R2 = 7
        CALL copy_words
; Etapa 3: lin_u3 -> blk_b, 8 entradas.
        I2 = up3_c
        I0 = lin_u3
        I4 = blk_b
        CALL hb4_coefs
        R2 = 8
        CALL hb4_up
        I0 = lin_u3
        I1 = lin_u3 + 8
        R2 = 7
        CALL copy_words
; Circuito: 16 pasos sobre blk_b, en el lugar.
        .include "bz_step.inc"
; Bajar: etapas 3 y 2 con hb4_dn, etapa 1 con bucle, etapa 0 circular. Las
; historias guardan los pares (a, b) intercalados.
        I2 = dn3_c
        I0 = dlin3 + 1
        I4 = dlin2 + 14
        CALL hb4_coefs
        R2 = 8
        CALL hb4_dn
        I0 = dlin3
        I1 = dlin3 + 16
        R2 = 14
        CALL copy_words
        I2 = dn2_c
        I0 = dlin2 + 1
        I4 = dlin1 + 22
        CALL hb4_coefs
        R2 = 4
        CALL hb4_dn
        I0 = dlin2
        I1 = dlin2 + 8
        R2 = 14
        CALL copy_words
; Etapa 1 (6 pares): dlin1 -> out2, 2 salidas.
        I0 = dlin1 + 1
        I1 = dlin1 + 23
        I2 = dn1_c
        I4 = out2
        M0 = -2
        M4 = 2
        LCNTR = 2, DO d1_out UNTIL LCE
        R8 = R8 - R8, R0 = DM(I0,M4)
        R1 = DM(I1,M0)
        LCNTR = 6, DO d1_pair UNTIL LCE
        F2 = F0 + F1, R4 = DM(I2,M6)
        F2 = F2 * F4, R0 = DM(I0,M4)
d1_pair:
        F8 = F8 + F2, R1 = DM(I1,M0)
        R4 = DM(0,I2)              ; central
        R1 = DM(-3,I0)             ; a[i − 5]
        F1 = F4 * F1
        F8 = F8 + F1
        DM(I4,M6) = R8
        MODIFY(I2,-6)
        MODIFY(I0,-12)
d1_out:
        MODIFY(I1,16)
        I0 = dlin1
        I1 = dlin1 + 4
        R2 = 22
        CALL copy_words
        I5 = d_dn0
        R0 = DM(out2)
        R1 = DM(out2 + 1)
        CALL hb_down
        R1 = DM(c_out)             ; y = salida · bajada
        F0 = F1 * F0
        I3 = DM(t_buf)
        NOP
        NOP
        DM(I3,M6) = R0             ; escribe en las dos posiciones del par
        DM(I3,M6) = R0
        R0 = I3
        RTS (DB)
        DM(t_buf) = R0
        NOP

; copy_words: I0 = destino, I1 = origen, R2 = palabras (> 2).
copy_words:
        LCNTR = R2, DO cw_end UNTIL LCE
        R0 = DM(I1,M6)
cw_end:
        DM(I0,M6) = R0
        RTS

; expand_row: una fila (16 palabras en I4) desde los nodos I0 (k) e I0 +
; REC_WORDS (k + 1): para cada curva, (c3, c2, c1, c0) del Hermite con
; m0 = du·d0 y m1 = du·d1, en el orden de cubic32 (bazz_sharc_model.py).
; Avanza I0 un nodo. Pisa R0-R8 e I2.
expand_row:
        R4 = DM(8,I0)              ; du
        I2 = I0
        NOP
        LCNTR = 4, DO er_end UNTIL LCE
        R0 = DM(0,I2)              ; y0
        R1 = DM(4,I2)              ; d0
        R2 = DM(9,I2)              ; y1
        R3 = DM(13,I2)             ; d1
        F1 = F1 * F4               ; m0
        F3 = F3 * F4               ; m1
        F5 = F0 - F2
        F5 = F5 + F5
        F5 = F5 + F1
        F5 = F5 + F3               ; c3
        F6 = F2 - F0
        F7 = F6 + F6
        F7 = F7 + F6
        F8 = F1 + F1
        F7 = F7 - F8
        F7 = F7 - F3               ; c2
        DM(I4,M6) = R5
        DM(I4,M6) = R7
        DM(I4,M6) = R1
        MODIFY(I2,1)
er_end:
        DM(I4,M6) = R0
        MODIFY(I0,REC_WORDS)
        RTS

; hb4_coefs: coeficientes de una media banda de 4 pares desde I2: c0-c3 en
; F4-F7, central en F3 y F11 = 0, para hb4_up y hb4_dn.
hb4_coefs:
        R4 = DM(0,I2)
        R5 = DM(1,I2)
        R6 = DM(2,I2)
        R7 = DM(3,I2)
        RTS (DB)
        R3 = DM(4,I2)
        R11 = R11 - R11

; hb4_up: subir por 2 con 4 pares (HalfbandUp), R2 entradas. I0 = historia
; lineal (7 viejas y las nuevas), I4 = salida (a, b por entrada). Pisa R0,
; R1, R8-R10, R12-R15.
hb4_up:
        M4 = 2
        LCNTR = R2, DO hb4u_end UNTIL LCE
        R8 = DM(I0,M6)             ; viejo 0 (I0 avanza 1)
        R12 = DM(6,I0)             ; nuevo 0
        F0 = F8 + F12, R9 = DM(0,I0)
        F14 = F0 * F4, R13 = DM(5,I0)
        F1 = F9 + F13, R8 = DM(1,I0)
        F15 = F1 * F5, F10 = F11 + F14, R12 = DM(4,I0)
        F0 = F8 + F12, R9 = DM(2,I0)
        F14 = F0 * F6, F10 = F10 + F15, R13 = DM(3,I0)  ; nuevo 3 = x[i − 3]
        F1 = F9 + F13
        F15 = F1 * F7, F10 = F10 + F14
        F12 = F3 * F13             ; b = central·x[i − 3]
        F10 = F10 + F15, DM(1,I4) = R12
hb4u_end:
        DM(I4,M4) = R10            ; a
        RTS

; hb4_dn: bajar por 2 con 4 pares (HalfbandDown), R2 salidas. I0 = historia
; lineal intercalada (a, b) + 1, I4 = salida. Pisa R0-R2, R8-R10, R12-R15.
hb4_dn:
        M4 = 2
        LCNTR = R2, DO hb4d_end UNTIL LCE
        R8 = DM(I0,M4)             ; viejo 0 (I0 avanza 2)
        R12 = DM(12,I0)            ; nuevo 0
        F0 = F8 + F12, R9 = DM(0,I0)
        F14 = F0 * F4, R13 = DM(10,I0)
        F1 = F9 + F13, R8 = DM(2,I0)
        F15 = F1 * F5, F10 = F11 + F14, R12 = DM(8,I0)
        F0 = F8 + F12, R9 = DM(4,I0)
        F14 = F0 * F6, F10 = F10 + F15, R13 = DM(6,I0)
        F1 = F9 + F13, R2 = DM(5,I0)       ; a[i − 3]
        F15 = F1 * F7, F10 = F10 + F14
        F12 = F3 * F2
        F10 = F10 + F15
        F10 = F10 + F12
hb4d_end:
        DM(I4,M6) = R10
        RTS

        .include "../common/halfband.inc"

; --- Datos ---------------------------------------------------------------------

        .data PTRS_BASE
        .word init, process
        .zero 14

        .data DATA_BASE
; Estado de la señal: reset_state lo pone en cero (st_first..st_last).
st_first:
buf_u0: .zero HB0_BUF              ; etapa 0: historias circulares dobles
buf_d0: .zero HB0_BUF
bufa_d0: .zero HB0_ABUF
lin_u1: .zero 13                   ; historias lineales: viejas + nuevas
lin_u2: .zero 11
lin_u3: .zero 15
dlin3:  .zero 14                   ; bajada: (a, b) intercalados
blk_b:  .zero 16                   ; los 16 pasos del circuito
dlin2:  .zero 22
dlin1:  .zero 26
st_e:   .zero 1                    ; estado de C1 (e) y de C2 (s2)
st_s2:  .zero 1
st_last:
c_gain: .zero 1                    ; A·0.5 del bloque (en st_e + 2)
; Descriptores de la etapa 0: pos, M, buf, coef, pares, retardo y, al
; bajar, pos_a, La, buf_a.
d_up0:  .word 0, HB0_M, buf_u0, up0_c, HB0_N, HB0_LAG
d_dn0:  .word 0, HB0_M, buf_d0, dn0_c, HB0_N, HB0_LAG
        .word 0, HB0_LA, bufa_d0
; Control y temporales.
was_on: .zero 1
cur_pos: .word -1                  ; posición en la zona de trabajo
copy_left: .zero 1                 ; filas que faltan calcular
copy_src: .zero 1                  ; próximo nodo (SDRAM)
copy_dst: .zero 1                  ; próxima fila
copy_idx: .zero 1                  ; filas ya calculadas
t_rows: .zero 1
c_out:  .zero 1                    ; VOL·k_vol del bloque
t_buf:  .zero 1
t_pairs: .zero 1
out2:   .zero 2
sv_r3:  .zero 1
sv_r5:  .zero 1
sv_r6:  .zero 1
sv_r7:  .zero 1
sv_r9:  .zero 1
sv_r10: .zero 1
sv_r11: .zero 1
sv_r13: .zero 1
sv_r14: .zero 1
sv_r15: .zero 1
sv_i0:  .zero 1
sv_i1:  .zero 1
sv_i2:  .zero 1
sv_i3:  .zero 1
sv_i5:  .zero 1
sv_m0:  .zero 1
