; Tone Bender MK III at 4x: one step of the reduced circuit and its
; subroutines. Included by tb4_core.inc. Each routine follows the one of
; the same name in tools/tb4_sharc_model.py (SharcToneBender4) with the
; SAME ORDER OF OPERATIONS, to match bit for bit in the simulator.
;
; Invariants: I0 = exp2_c, I1 = kconst + KBIAS (constants, DM(K_x,I1)),
; I3 = tw (13 Tone words, rf3, gs, irn and ia at DM(13..16,I3)),
; I5 = vb0 (st_* state and s_* temporaries, DM(x-vb0,I5)).

; step: F0 = x (Ampero units) -> F0 = w [V]. Clobbers R0-R15 and I2.
step:                                     ; R4 = K_kv (the caller's slot)
        F0 = F0 * F4, R4 = DM(K_kvin,I1)          ; vin
        F4 = F0 * F4, R5 = DM(st_dh1-vb0,I5)
        R6 = DM(st_dh4-vb0,I5)
        F5 = F5 + F6, R6 = DM(K_kh,I1)
        F5 = F5 * F6, DM(s_vin-vb0,I5) = R0
        F4 = F4 + F5, R5 = DM(K_ab,I1)            ; dbeta
        R6 = DM(st_dc12-vb0,I5)
        F5 = F5 * F6, DM(s_dbeta-vb0,I5) = R4
        F5 = F5 + F4, R7 = DM(st_de2-vb0,I5)      ; db1p
        F7 = F7 - F6, R8 = DM(K_iVAF,I1)
        F7 = F7 * F8, R8 = DM(K_mo,I1)
        F7 = F7 + F8, R8 = DM(K_IS2,I1)           ; m
        F14 = F7 * F8, R8 = DM(st_dh7-vb0,I5)     ; ism
        R9 = DM(K_r7p,I1)
        F8 = F8 * F9, DM(s_m-vb0,I5) = R7
        F8 = F8 - F5, R9 = DM(K_vxo,I1)
        F13 = F8 + F9, DM(s_db1p-vb0,I5) = R5     ; vx
        CALL loop1 (DB)
        DM(s_ism-vb0,I5) = R14
        R15 = DM(K_kr7p,I1)
        F0 = F13 - F12, R4 = DM(K_g7p,I1)         ; v1
        F4 = F12 * F4, R5 = DM(K_ieo,I1)          ; ie
        F5 = F4 - F5, R6 = DM(K_inf,I1)           ; die
; q = 1/a = dd/(A0·dd + nn), dd = s·m·VAF, nn = xg·ab·m·VAF + ie·s.
        F6 = F4 * F6, R7 = DM(K_r7p,I1)           ; xg
        F7 = F6 * F7, R8 = DM(K_one,I1)
        F7 = F7 + F8, R8 = DM(s_m-vb0,I5)         ; s
        R9 = DM(K_VAF,I1)
        F8 = F8 * F9, R10 = DM(K_ab,I1)           ; mv
        F9 = F7 * F8, DM(st_v1-vb0,I5) = R0       ; dd
        F10 = F6 * F10, DM(s_die-vb0,I5) = R5
        F10 = F10 * F8
        F11 = F4 * F7
        F10 = F10 + F11, R11 = DM(K_A0,I1)        ; nn
        F11 = F11 * F9
        CALL recip (DB)
        F0 = F11 + F10
        R6 = DM(st_dh7-vb0,I5)
        F0 = F9 * F0, R7 = DM(K_r7p,I1)           ; q
        F6 = F6 - F5, R8 = DM(K_iR3,I1)
        F6 = F6 * F7, R7 = DM(s_db1p-vb0,I5)      ; de2
        F7 = F7 * F8, R8 = DM(K_mir3o,I1)
        F7 = -F7, DM(s_q-vb0,I5) = R0
        F7 = MAX(F8, F7), R8 = DM(K_G4,I1)        ; dir3
        F7 = F5 + F7, R9 = DM(s_dbeta-vb0,I5)
        F8 = F8 * F9, DM(s_de2-vb0,I5) = R6
        F7 = F7 + F8, R8 = DM(K_A0,I1)
        R9 = DM(st_dc12-vb0,I5)
        F8 = F8 * F9, R10 = DM(st_dh4-vb0,I5)
        F8 = F10 + F8, R10 = DM(st_die-vb0,I5)    ; die of the previous step
        F7 = F7 - F8, R8 = DM(st_dh7-vb0,I5)      ; acc
        F7 = F0 * F7, R11 = DM(K_r7p,I1)
        F7 = F7 + F9                              ; dp
        F8 = F8 - F10, R10 = DM(K_ksat,I1)
        F8 = F8 * F11, R11 = DM(K_iG2,I1)
        F8 = F8 + F10, R12 = DM(st_dh2-vb0,I5)    ; lim_p
        F10 = F12 * F11, DM(s_dp-vb0,I5) = R7     ; h2
        F11 = F7 - F10, DM(s_h2-vb0,I5) = R10     ; dp − h2
        R10 = DM(K_b3o,I1)
        F14 = F11 + F10, R12 = DM(13,I3)          ; vth ; rf3
        F15 = F0 + F12, R11 = DM(K_q_nom,I1)      ; rth
        F12 = F0 - F11, DM(s_lim-vb0,I5) = R8     ; dq
; Not saturated: Q3 with the Thevenin of stage 1 (q in series with rf3).
        CALL solve_q3n (DB)
        DM(s_vth-vb0,I5) = R14
        DM(s_dq-vb0,I5) = R12
        R6 = DM(s_dp-vb0,I5)
        R8 = DM(s_lim-vb0,I5)
        F4 = F14 - F10, R5 = DM(s_q-vb0,I5)       ; dvb = vth − b3
        F9 = F6 - F8                              ; dp − lim_p
        F9 = F9 * F15                             ; (dp − lim_p)·rth
        F5 = F5 * F4                              ; q·dvb
        COMP(F9, F5)                              ; dc12 > lim_p?
        IF GT JUMP st_sat
        CALL recip (DB)
        F0 = PASS F15
        R5 = DM(s_q-vb0,I5)
        F4 = F4 * F0, R7 = DM(s_de2-vb0,I5)       ; ibr
        F5 = F5 * F4, R8 = DM(K_ksat,I1)
        F6 = F6 - F5, R9 = DM(s_die-vb0,I5)       ; dc12
        F7 = F7 + F8, DM(s_ibr-vb0,I5) = R4
        DM(st_die-vb0,I5) = R9
        F6 = MIN(F6, F7), R7 = DM(K_ab,I1)        ; dc12
        F7 = F7 * F6, R8 = DM(s_dbeta-vb0,I5)
        JUMP st_tone (DB)
        F7 = F7 + F8, DM(s_dc12-vb0,I5) = R6      ; db1
        DM(s_db1-vb0,I5) = R7
; Stage 1 saturated: c12 at the limit, Q3 with rf3 and the emitter loop
; with the base.
st_sat:
        R10 = DM(s_h2-vb0,I5)
        R11 = DM(K_b3o,I1)
        F10 = F8 - F10, DM(s_dc12-vb0,I5) = R8
        CALL solve_q3s (DB)
        F14 = F10 + F11                           ; vth (dc12 = lim_p)
        DM(s_vth-vb0,I5) = R14
        F4 = F14 - F0, R5 = DM(14,I3)             ; vth − b3 ; gs
        F4 = F4 * F5, R5 = DM(K_ab,I1)            ; ibr
        R6 = DM(s_dc12-vb0,I5)
        F5 = F5 * F6, R7 = DM(s_dbeta-vb0,I5)
        F5 = F5 + F7, R7 = DM(K_iR3,I1)           ; db10
        F7 = F5 * F7, R8 = DM(K_mir3o,I1)
        F7 = -F7, DM(s_ibr-vb0,I5) = R4
        F7 = MAX(F8, F7), R8 = DM(K_iR5G4,I1)     ; dir3
        F8 = F6 * F8, R9 = DM(K_G4,I1)
        F9 = F9 * F5, DM(s_db10-vb0,I5) = R5
        F8 = F8 - F9, R9 = DM(st_dh4-vb0,I5)
        F9 = F9 + F4, DM(s_dir3-vb0,I5) = R7
        F8 = F8 + F9, R9 = DM(st_dh7-vb0,I5)      ; dct
        R10 = DM(K_r7p,I1)
        F9 = F9 * F10, R10 = DM(K_vxo,I1)
        F9 = F9 - F5, DM(s_dct-vb0,I5) = R8
        F9 = F9 + F10, R11 = DM(K_ieo,I1)
        F10 = F7 - F8
        F10 = F10 - F11, R11 = DM(K_kh,I1)
        F10 = F10 * F11
        CALL loop1 (DB)
        F13 = F9 - F10, R14 = DM(s_ism-vb0,I5)    ; vx
        R15 = DM(K_krss,I1)
        F0 = F13 - F12, R4 = DM(K_grss,I1)        ; v1
        F4 = F12 * F4, R5 = DM(K_ieo,I1)          ; ie
        F5 = F4 - F5, R6 = DM(st_dh7-vb0,I5)      ; die
        F6 = F6 - F5, R7 = DM(K_r7p,I1)
        F6 = F6 * F7, R7 = DM(s_dir3-vb0,I5)      ; de2
        F7 = F5 + F7, R8 = DM(s_dct-vb0,I5)
        F7 = F7 - F8, R8 = DM(K_kh,I1)
        F7 = F7 * F8, R8 = DM(s_db10-vb0,I5)
        F7 = F7 + F8, DM(st_v1-vb0,I5) = R0       ; db1
        DM(st_die-vb0,I5) = R5
        DM(s_de2-vb0,I5) = R6
        DM(s_db1-vb0,I5) = R7
; c3 (the Q3 collector) and the collector network (Tone) with u = c3: du,
; δh3 and δh5 in F0-F2 and the coefficients in F4-F6 (multifunction), and
; then the histories.
st_tone:
        CALL collector (DB)                       ; c3 given b3
        R10 = DM(st_vb-vb0,I5)
        R4 = DM(K_k_f,I1)
        DM(st_u-vb0,I5) = R11
        R0 = PASS R11
        R4 = DM(K_uo,I1)
        F0 = F0 - F4, R1 = DM(st_dh3-vb0,I5)      ; du
        R2 = DM(st_dh5-vb0,I5)
        R4 = DM(4,I3)
        F8 = F0 * F4, R5 = DM(5,I3)
        F12 = F1 * F5, R6 = DM(6,I3)
        F13 = F2 * F6, F9 = F8 + F12, R4 = DM(7,I3)
        F8 = F0 * F4, F9 = F9 + F13, R5 = DM(8,I3)    ; δh3'
        F12 = F1 * F5, R6 = DM(9,I3)
        F13 = F2 * F6, F10 = F8 + F12, R4 = DM(10,I3)
        F8 = F0 * F4, F10 = F10 + F13, R5 = DM(11,I3) ; δh5'
        F12 = F1 * F5, R6 = DM(12,I3)
        F13 = F2 * F6, F11 = F8 + F12, DM(st_dh3-vb0,I5) = R9
        F11 = F11 + F13, DM(st_dh5-vb0,I5) = R10      ; w
        R4 = DM(s_db1-vb0,I5)
        R5 = DM(s_vin-vb0,I5)
        F5 = F4 - F5, R6 = DM(K_G1x2,I1)
        F5 = F5 * F6, R6 = DM(st_dh1-vb0,I5)
        F5 = F5 - F6, R7 = DM(s_dc12-vb0,I5)
        F6 = F4 - F7, R8 = DM(K_G4x2,I1)
        F6 = F6 * F8, R8 = DM(st_dh4-vb0,I5)
        F6 = F6 - F8, DM(st_dh1-vb0,I5) = R5
        R8 = DM(s_de2-vb0,I5)
        R9 = DM(K_G7x2,I1)
        F9 = F8 * F9, DM(st_dh4-vb0,I5) = R6
        R10 = DM(st_dh7-vb0,I5)
        F9 = F9 - F10, DM(st_dc12-vb0,I5) = R7
        R10 = DM(s_ibr-vb0,I5)
        F12 = F10 + F10, DM(st_dh7-vb0,I5) = R9
        R13 = DM(st_dh2-vb0,I5)
        F12 = F12 + F13, DM(st_de2-vb0,I5) = R8
        DM(st_dh2-vb0,I5) = R12
        RTS (DB)
        DM(st_ibr-vb0,I5) = R10
        F0 = PASS F11

; loop1: emitter loop in closed form, z = rs·ism·e^(κ(vx − z)):
; κz = W0(y) with y = ism·κrs·2^(k_be1·vx) (series or w0_t table).
; F13 = vx, F14 = ism, F15 = κ·rs -> F12 = z. Clobbers R0-R9, R12 and I2.
loop1:
        R4 = DM(K_k_be1,I1)
        CALL exp2 (DB)
        F0 = F13 * F4
        F5 = F14 * F15
        F0 = F5 * F0, R4 = DM(K_w0_series,I1)     ; y
        COMP(F0, F4)
        IF GE JUMP w0look (DB)                    ; table: w0look returns
        R5 = DM(K_c_w4,I1)
        R6 = DM(K_c_w3,I1)
        F5 = F0 * F5
        F5 = F6 - F5, R7 = DM(K_one,I1)           ; p
        F5 = F0 * F5
        F5 = F7 - F5
        F5 = F0 * F5
        F5 = F7 - F5, R4 = DM(K_ikap,I1)
        RTS (DB), F0 = F0 * F5                    ; W0(y)
        F12 = F0 * F4
        NOP

; solve_q3n: c0 in q_c0 and b3 from tab_n with the q correction, in st_vb
; (the collector is solved once, after deciding the saturation).
; F14 = vth; s_dq = q − q_nom. Clobbers R0-R10, R12 and I2.
solve_q3n:
        R4 = DM(st_dh3-vb0,I5)                    ; c0 = (δh3·t1 + t3)
        R5 = DM(1,I3)                             ;      + δh5·t2
        F4 = F4 * F5, R5 = DM(3,I3)
        F4 = F4 + F5, R5 = DM(st_dh5-vb0,I5)
        R6 = DM(2,I3)
        F5 = F5 * F6, R6 = DM(K_ihb,I1)
        F4 = F4 + F5, R7 = DM(K_kb_b,I1)
        F12 = F14 * F6, DM(q_c0-vb0,I5) = R4
        F12 = F12 - F7, R4 = DM(K_zero,I1)        ; t
        F12 = MAX(F12, F4), R4 = DM(K_tm_b,I1)
        F12 = MIN(F12, F4)
        R2 = TRUNC F12
        F1 = FLOAT R2
        F8 = F12 - F1                             ; s
        R2 = R2 + R2
        R1 = tab_n
        R2 = R2 + R1
        I2 = R2
        R3 = DM(K_three,I1)
        R4 = DM(0,I2)                             ; v0
        R5 = DM(1,I2)                             ; e0
        R6 = DM(2,I2)                             ; v1
        F6 = F6 - F4, R7 = DM(3,I2)               ; a ; e1
        F2 = F6 * F3
        F9 = F5 + F5
        F2 = F2 - F9
        F2 = F2 - F7                              ; c2
        F9 = F5 + F7
        F6 = F6 + F6
        F9 = F9 - F6                              ; c3
        F0 = F8 * F9
        F0 = F2 + F0
        F0 = F8 * F0
        F0 = F5 + F0
        F0 = F8 * F0
        F0 = F4 + F0                              ; v0 from the table
        F9 = F9 * F3
        F9 = F8 * F9
        F2 = F2 + F2
        F2 = F2 + F9
        F1 = F8 * F2
        F1 = F5 + F1, R2 = DM(K_ihb,I1)
        F1 = F1 * F2                              ; db3/dvth
        F4 = F14 - F0, R5 = DM(15,I3)             ; vth − v0 ; irn
        F4 = F4 * F5, R5 = DM(s_dq-vb0,I5)
        F4 = F5 * F4
        RTS (DB), F4 = F4 * F1
        F10 = F0 - F4                             ; b3
        DM(st_vb-vb0,I5) = R10

; solve_q3s: b3 from tab_s (stage 1 saturated) in st_vb. F14 = vth.
; Clobbers R0-R9, R12 and I2.
solve_q3s:
        R6 = DM(K_ihb,I1)
        R7 = DM(K_kb_b,I1)
        F12 = F14 * F6, R4 = DM(K_zero,I1)
        F12 = F12 - F7                            ; t
        F12 = MAX(F12, F4), R4 = DM(K_tm_b,I1)
        F12 = MIN(F12, F4)
        R2 = TRUNC F12
        F1 = FLOAT R2
        F8 = F12 - F1                             ; s
        R2 = R2 + R2
        R1 = tab_s
        R2 = R2 + R1
        I2 = R2
        R3 = DM(K_three,I1)
        R4 = DM(0,I2)                             ; v0
        R5 = DM(1,I2)                             ; e0
        R6 = DM(2,I2)                             ; v1
        F6 = F6 - F4, R7 = DM(3,I2)               ; a ; e1
        F2 = F6 * F3
        F9 = F5 + F5
        F2 = F2 - F9
        F2 = F2 - F7                              ; c2
        F9 = F5 + F7
        F6 = F6 + F6
        F9 = F9 - F6                              ; c3
        F0 = F8 * F9
        F0 = F2 + F0
        F0 = F8 * F0
        F0 = F5 + F0
        F0 = F8 * F0
        RTS (DB)
        F0 = F4 + F0                              ; b3
        DM(st_vb-vb0,I5) = R0

; collector: F10 = b3 -> F11 = c3. Active: closed-form w; saturated: one
; Newton step on the B-C excess x with w = W(x) (w_t) and a linear final w
; (w + dw·dx). Clobbers R0-R9, R11-R15 and I2 (F10 is kept).
collector:                                ; R4 = K_k_f (the caller's slot)
        CALL exp2 (DB)
        F0 = F10 * F4
        R4 = DM(K_IS,I1)
        F0 = F4 * F0, R1 = DM(q_c0-vb0,I5)        ; f
        F1 = F1 - F10, R2 = DM(0,I3)              ; c0 − v ; a
        R4 = DM(K_leak,I1)
        F4 = F2 * F4
        F1 = F1 + F4                              ; s
        F2 = F2 * F0                              ; af
        DM(c_f-vb0,I5) = R0
        DM(c_s-vb0,I5) = R1
        R4 = DM(K_iVAF,I1)
        F5 = F1 + F2
        F0 = F2 * F4, R4 = DM(K_one,I1)
        CALL recip (DB)
        F0 = F0 + F4
        R4 = DM(K_wthr,I1)
        F0 = F5 * F0                              ; wa
        COMP(F0, F4)
        IF LT RTS (DB)
        F11 = F10 + F0                            ; active: c3 = b3 + wa
        R4 = DM(K_wsat,I1)
col_sat:                                  ; saturated
        F0 = MIN(F0, F4)                          ; wc
        R5 = DM(c_f-vb0,I5)
        R4 = DM(K_iVAF,I1)
        F6 = F5 * F4                              ; fv
        F7 = F6 * F0
        F7 = F5 - F7
        R1 = DM(c_s-vb0,I5)
        F8 = F0 - F1, R2 = DM(16,I3)              ; ia
        F8 = F8 * F2
        F7 = F7 - F8, R4 = DM(K_x_min,I1)         ; x
        F7 = MAX(F7, F4)
        DM(c_x-vb0,I5) = R7
        DM(c_fv-vb0,I5) = R6
        F6 = F6 + F2                              ; kd
        CALL wlook (DB)
        DM(c_kd-vb0,I5) = R6
        R0 = PASS R7
        F11 = PASS F0, R7 = DM(c_x-vb0,I5)        ; w
        F13 = PASS F1, R5 = DM(c_f-vb0,I5)        ; dw
        F8 = F7 - F5, R6 = DM(c_fv-vb0,I5)        ; x − f
        F9 = F6 * F0, R2 = DM(c_s-vb0,I5)
        F8 = F8 + F9
        F9 = F0 - F2, R2 = DM(16,I3)
        F9 = F9 * F2, R6 = DM(c_kd-vb0,I5)
        F8 = F8 + F9, R4 = DM(K_one,I1)           ; res
        F1 = F1 * F6
        CALL recip (DB)
        F0 = F1 + F4                              ; den
        R4 = DM(K_x_min,I1)
        F0 = F8 * F0
        F12 = F7 - F0
        F12 = MAX(F12, F4)                        ; new x
        F15 = F12 - F7                            ; dx
        RTS (DB), F13 = F13 * F15                 ; w final = w + dw·dx
        F11 = F11 + F13
        F11 = F10 + F11

; wlook: W(x) from w_t (per u' interval: c0..c3 of the value and d0..d2 of
; the derivative times 2^e). F0 = x > 0 -> F0 = W(x), F1 = dW/dx. Clobbers
; R0-R9, R12 and I2.
wlook:
        F12 = FLOAT R0, R4 = DM(K_bka,I1)
        F12 = F12 * F4, R4 = DM(K_kb_w,I1)
        F12 = F12 - F4, R4 = DM(K_zero,I1)        ; t
        F12 = MAX(F12, F4), R4 = DM(K_tm_w,I1)
        F12 = MIN(F12, F4)
        R2 = TRUNC F12
        F1 = FLOAT R2
        F8 = F12 - F1                             ; s
        R1 = LSHIFT R2 BY 3
        R1 = R1 - R2                              ; W_STRIDE·k
        R3 = w_t
        R1 = R1 + R3
        I2 = R1
        R9 = LSHIFT R0 BY -23                     ; biased exponent
        R3 = 254
        R9 = R3 - R9, R4 = DM(3,I2)               ; c3
        R9 = LSHIFT R9 BY 23                      ; 2^−e
        F5 = F8 * F4, R4 = DM(2,I2)               ; c2
        F5 = F4 + F5, R4 = DM(1,I2)               ; c1
        F5 = F8 * F5, R6 = DM(6,I2)               ; d2
        F5 = F4 + F5, R4 = DM(0,I2)               ; c0
        F5 = F8 * F5, R7 = DM(5,I2)               ; d1
        F0 = F4 + F5, R4 = DM(4,I2)               ; W ; d0
        F6 = F8 * F6
        F6 = F7 + F6
        F6 = F8 * F6
        RTS (DB)
        F6 = F4 + F6
        F1 = F6 * F9

; w0look: end of loop1 through the table (reached with a jump): W0(y) from
; w0_t (c0..c3 per u' interval) and z = W0(y)/κ. F0 = y > 0 -> F12 = z.
; Clobbers R0-R8, R12 and I2.
w0look:
        F12 = FLOAT R0, R4 = DM(K_bka,I1)
        F12 = F12 * F4, R4 = DM(K_kb_w0,I1)
        F12 = F12 - F4, R4 = DM(K_zero,I1)        ; t
        F12 = MAX(F12, F4), R4 = DM(K_tm_w0,I1)
        F12 = MIN(F12, F4)
        R2 = TRUNC F12
        R1 = LSHIFT R2 BY 2                       ; W0_STRIDE·k
        R3 = w0_t
        R1 = R1 + R3
        I2 = R1
        F1 = FLOAT R2
        F8 = F12 - F1                             ; s
        R4 = DM(3,I2)                             ; c3
        F5 = F8 * F4, R4 = DM(2,I2)               ; c2
        F5 = F4 + F5, R4 = DM(1,I2)               ; c1
        F5 = F8 * F5
        F5 = F4 + F5, R4 = DM(0,I2)               ; c0
        F5 = F8 * F5, R6 = DM(K_ikap,I1)
        RTS (DB), F0 = F4 + F5                    ; W0(y)
        F12 = F0 * F6
        NOP

; build_point: one Newton step of the point being built in the base
; tables (tab_n up to NB, then tab_s). Each point starts from the previous
; one and takes BUILD_ITERS steps (BUILD_FIRST from v_start in the first of
; each table); b_it counts the ones left (0: the point has not started yet).
; Clobbers R0-R15 and I2.
build_point:
        R0 = DM(b_k)
        R1 = NB2
        R1 = R0 - R1
        IF GE RTS
        R15 = DM(13,I3)                           ; rf3
        R1 = NB
        R2 = R0 - R1                              ; k − NB
        IF GE JUMP bp_go (DB)
        R1 = tab_s
        NOP
        R4 = DM(K_q_nom,I1)
        F15 = F4 + F15                            ; rth = q_nom + rf3
        R1 = tab_n
        R2 = PASS R0
bp_go:
        R3 = R2 + R2
        R1 = R1 + R3
        DM(b_ptr-vb0,I5) = R1
        F3 = FLOAT R2, R4 = DM(K_hb,I1)
        F3 = F3 * F4
        R4 = DM(K_vth_lo,I1)
        F11 = F4 + F3                             ; x
        R10 = DM(b_v)
        R0 = DM(b_it-vb0,I5)
        R0 = PASS R0
        IF NE JUMP bp_it
        R0 = BUILD_ITERS
        R2 = PASS R2
        IF NE JUMP bp_it
        R10 = DM(K_v_start,I1)
        R0 = BUILD_FIRST
bp_it:
        R0 = R0 - 1
        CALL base_current (DB)                    ; F6 = i, F7 = di
        DM(b_it-vb0,I5) = R0
        NOP
        F0 = F15 * F7, R4 = DM(K_one,I1)
        F0 = F0 + F4                              ; g
        F1 = F10 - F11
        F6 = F15 * F6
        CALL recip (DB)
        F12 = F1 + F6                             ; f
        NOP
        F1 = F12 * F0, R4 = DM(K_dv_max,I1)       ; dv
        F1 = MIN(F1, F4)
        F4 = -F4
        F1 = MAX(F1, F4)
        F10 = F10 - F1
        DM(b_v) = R10
        R1 = DM(b_it-vb0,I5)
        R1 = PASS R1
        IF NE RTS
        R1 = DM(b_ptr-vb0,I5)
        I2 = R1
        NOP
        R1 = DM(K_hb,I1)
        F0 = F0 * F1                              ; e = hb/g
        DM(0,I2) = R10                            ; v
        DM(1,I2) = R0
        R1 = DM(b_k)
        R1 = R1 + 1
        RTS (DB)
        DM(b_k) = R1
        NOP

; base_current: F10 = b3 -> F6 = current leaving b3 (Q3 active),
; F7 = its derivative. Clobbers R0-R9 and R12-R14.
base_current:
        R4 = DM(K_k_d,I1)
        R5 = DM(K_k_f,I1)
        F0 = F10 * F4
        CALL exp2x2 (DB)
        F1 = F10 * F5
        NOP
        F6 = PASS F0                              ; ed
        F7 = PASS F1, R4 = DM(K_k_e,I1)           ; ef
        CALL exp2 (DB)
        F0 = F10 * F4
        NOP
        R4 = DM(K_isd,I1)                         ; F0 = ee
        F8 = F4 * F6, R4 = DM(K_a_f,I1)
        F9 = F4 * F7, R4 = DM(K_a_e,I1)
        F8 = F8 - F9
        F9 = F4 * F0, R4 = DM(K_c_i,I1)
        F8 = F8 - F9
        F8 = F8 + F4, R4 = DM(K_d_d,I1)           ; i
        F6 = F4 * F6, R4 = DM(K_d_f,I1)
        F7 = F4 * F7, R4 = DM(K_d_e,I1)
        F6 = F6 + F7
        F0 = F4 * F0
        RTS (DB)
        F7 = F6 + F0                              ; di
        F6 = PASS F8

; --- Functions (the ones of the 8x variant: exp2, exp2x2, recip) ---------

; exp2: F0 = y -> F0 = 2^y, y clipped to [exp_min, exp_max]; 2^n is added
; to the exponent and 2^f comes from a degree-4 polynomial. Clobbers R1-R3.
exp2:
        R1 = DM(K_exp_min,I1)
        F0 = MAX(F0, F1), R1 = DM(K_exp_max,I1)
        F0 = MIN(F0, F1)
        R1 = FIX F0
        F2 = FLOAT R1, R3 = DM(3,I0)
        F0 = F0 - F2, R2 = DM(4,I0)               ; f ; c4
        F2 = F2 * F0
        F2 = F2 + F3, R3 = DM(2,I0)
        F2 = F2 * F0
        F2 = F2 + F3, R3 = DM(1,I0)
        F2 = F2 * F0
        F2 = F2 + F3, R3 = DM(0,I0)
        F2 = F2 * F0
        RTS (DB), F2 = F2 + F3
        R1 = LSHIFT R1 BY 23
        R0 = R2 + R1

; exp2x2: two exp2 at once (Horner interleaved in multifunction). F0 = yA,
; F1 = yB -> F0 = 2^yA, F1 = 2^yB. Clobbers R2-R5, R8, R9 and R12-R14.
exp2x2:
        R2 = DM(K_exp_min,I1)
        F0 = MAX(F0, F2), R3 = DM(K_exp_max,I1)
        F1 = MAX(F1, F2)
        F0 = MIN(F0, F3)
        F1 = MIN(F1, F3)
        R13 = FIX F0                              ; nA
        R14 = FIX F1                              ; nB
        F2 = FLOAT R13
        F4 = F0 - F2, R0 = DM(4,I0)               ; fA ; pA = c4
        F3 = FLOAT R14, R12 = DM(3,I0)
        F5 = F1 - F3, R1 = DM(4,I0)               ; fB ; pB = c4
        F8 = F0 * F4
        F9 = F1 * F5, F0 = F8 + F12
        F8 = F0 * F4, F1 = F9 + F12, R12 = DM(2,I0)
        F9 = F1 * F5, F0 = F8 + F12
        F8 = F0 * F4, F1 = F9 + F12, R12 = DM(1,I0)
        F9 = F1 * F5, F0 = F8 + F12
        F8 = F0 * F4, F1 = F9 + F12, R12 = DM(0,I0)
        F9 = F1 * F5, F0 = F8 + F12
        F1 = F9 + F12
        R13 = LSHIFT R13 BY 23
        R14 = LSHIFT R14 BY 23
        RTS (DB), R0 = R0 + R13
        R1 = R1 + R14
        NOP

; recip: 1/x for x > 0 (magic seed and 3 Newton steps). Clobbers R1-R3.
recip:
        R1 = 0x7EF311C3
        R1 = R1 - R0, R3 = DM(K_two,I1)
        F2 = F0 * F1
        F2 = F3 - F2
        F1 = F1 * F2
        F2 = F0 * F1
        F2 = F3 - F2
        F1 = F1 * F2
        RTS (DB), F2 = F0 * F1
        F2 = F3 - F2
        F0 = F1 * F2
