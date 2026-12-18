; Los 16 pasos del circuito (SharcBazz.step y Table.lookup) sobre blk_b, en
; el lugar. Lo incluye bz_core.inc dentro de sample. Invariantes del bucle:
; I1 = kconst (orden de KCONST en bazz_sharc_model.py), I5 = st_e (st_e,
; st_s2, c_gain), R6 = rows_pos, R7 = rows_neg, I3 = blk_b. Pisa R0-R5,
; R8-R15 e I0.
;
; Instrucciones multifunción: el producto toma F0-F3 por F4-F7 y la suma (o
; MIN, MAX) F8-F11 con F12-F15.
        I3 = blk_b
        I1 = kconst
        I5 = st_e
        R6 = rows_pos
        R7 = rows_neg
        LCNTR = 16, DO steps_end UNTIL LCE
; d = (a·s + cd − e) + kb·s2; el signo de d elige el lado de la tabla.
        R0 = DM(I3,M5)                     ; s
        R4 = DM(2,I5)                      ; a
        F0 = F0 * F4, R12 = DM(0,I1)       ; vin ; cd
        F9 = F0 + F12, R13 = DM(0,I5)      ; e
        F9 = F9 - F13, R1 = DM(1,I5)       ; s2
        R8 = PASS R6, R5 = DM(1,I1)        ; kb
        F12 = F1 * F5, R4 = DM(2,I1)       ; kb·s2 ; kw
        F11 = F1 * F4, F9 = F9 + F12, R14 = DM(5,I1)    ; kw·s2 ; d ; bias
        IF LT R8 = PASS R7
; Celda: z = min(|d| + bias, zmax); r = bits(z) − bits(bias); fila =
; lado + 16·(r >> CELL_SHIFT); x = (r AND máscara)·2^-CELL_SHIFT.
        F10 = ABS F9, R15 = DM(6,I1)       ; zmax
        F10 = F10 + F14, R12 = DM(7,I1)    ; bits(bias)
        F10 = MIN(F10, F15), R13 = DM(3,I1)     ; z ; 1.0
        R10 = R10 - R12, R12 = DM(8,I1)    ; r ; máscara
        R9 = LSHIFT R10 BY -CELL_SHIFT
        R9 = LSHIFT R9 BY 4
        R8 = R8 + R9, R15 = DM(9,I1)       ; fila ; −CELL_SHIFT
        R10 = R10 AND R12, I0 = R8
        F4 = FLOAT R10 BY R15, R14 = DM(4,I1)   ; x ; 0.0
; w = max(min(1 − kw·s2, 1), 0) en F5, mezclado con el arranque de Horner.
        F11 = F13 - F11
        F11 = MIN(F11, F13), R0 = DM(0,I0)
        F8 = F0 * F4, F5 = MAX(F11, F14), R1 = DM(4,I0)
; Horner de las cuatro cúbicas: p(t0) en F0/F8, p(t_op) en F1/F9, q(t0)
; en F2/F10, q(t_op) en F3/F11; coeficientes en F12-F15.
        F9 = F1 * F4, R2 = DM(8,I0)
        F10 = F2 * F4, R3 = DM(12,I0)
        F11 = F3 * F4, R12 = DM(1,I0)
        F0 = F8 + F12, R13 = DM(5,I0)
        F8 = F0 * F4, F1 = F9 + F13, R14 = DM(9,I0)
        F9 = F1 * F4, F2 = F10 + F14, R15 = DM(13,I0)
        F10 = F2 * F4, F3 = F11 + F15, R12 = DM(2,I0)
        F11 = F3 * F4, F0 = F8 + F12, R13 = DM(6,I0)
        F8 = F0 * F4, F1 = F9 + F13, R14 = DM(10,I0)
        F9 = F1 * F4, F2 = F10 + F14, R15 = DM(14,I0)
        F10 = F2 * F4, F3 = F11 + F15, R12 = DM(3,I0)
        F11 = F3 * F4, F8 = F8 + F12, R13 = DM(7,I0)    ; p(t0)
        F9 = F9 + F13, R14 = DM(11,I0)                  ; p(t_op)
; Lineal en t: p = p0 + w·(p1 − p0) en F8, q = q0 + w·(q1 − q0) en F10.
        F0 = F9 - F8, R15 = DM(15,I0)
        F12 = F0 * F5, F10 = F10 + F14, R2 = DM(10,I1)  ; q(t0) ; cA
        F11 = F11 + F15, R3 = DM(11,I1)                 ; q(t_op) ; cB
        F1 = F11 - F10, R14 = DM(1,I5)                  ; s2
        F13 = F1 * F5, F8 = F8 + F12, R15 = DM(0,I5)    ; p ; e
        F10 = F10 + F13                                 ; q
; r = q + s2, V_A = cA·r, s2 ← cB·r − q, e ← e + p.
        F4 = F10 + F14
        F13 = F2 * F4, F15 = F8 + F15
        F12 = F3 * F4, DM(I3,M6) = R13     ; V_A
        F12 = F12 - F10, DM(0,I5) = R15
steps_end:
        DM(1,I5) = R12
