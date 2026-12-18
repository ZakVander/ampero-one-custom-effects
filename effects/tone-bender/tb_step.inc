; Tone Bender MK III: one step of the circuit at 8x and its subroutines.
; Included by tb_core.inc. Each routine follows the one of the same name in
; tools/tb_sharc_model.py (SharcToneBender) with the SAME ORDER OF
; OPERATIONS, to match bit for bit in the simulator.
;
; Invariants: I0 = exp2_c, I1 = kconst + KBIAS (constants, DM(K_x,I1)),
; I3 = tw (13 Tone words, rf3 at DM(13,I3) and gs at DM(14,I3)),
; I5 = vb0 (st_* state and s_* and q_* temporaries, DM(x-vb0,I5)). Memory
; loads go in the same instruction as a compute when possible.

; step: F0 = x (Ampero units) -> F0 = w [V]. Clobbers R0-R15 and I2.
step:
        R4 = DM(K_kv,I1)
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
        F13 = F8 + F9, R12 = DM(st_v1-vb0,I5)     ; vx
        DM(s_db1p-vb0,I5) = R5
        CALL loop1 (DB)
        F12 = F13 - F12, DM(s_ism-vb0,I5) = R14   ; initial z
        R15 = DM(K_r7p,I1)
        F0 = F13 - F12, R4 = DM(K_g7p,I1)         ; v1
        F4 = F12 * F4, R5 = DM(K_ieo,I1)          ; ie
        F5 = F4 - F5, R6 = DM(K_inf,I1)           ; die
; q = 1/a = dd/(A0·dd + nn), dd = s·m·VAF, nn = xg·ab·m·VAF + ie·s.
        F6 = F4 * F6, R7 = DM(K_r7p,I1)           ; xg
        F7 = F6 * F7, R8 = DM(K_one,I1)
        F7 = F7 + F8, R8 = DM(s_m-vb0,I5)         ; s
        R9 = DM(K_VAF,I1)
        F8 = F8 * F9, R10 = DM(K_ab,I1)           ; mv
        F9 = F7 * F8, DM(s_v1-vb0,I5) = R0        ; dd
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
        F8 = F8 * F11, R11 = DM(st_ibr-vb0,I5)
        F8 = F8 + F10, DM(s_dp-vb0,I5) = R7       ; lim_p
        F10 = F0 * F11, R11 = DM(K_iG2,I1)
        F10 = F7 - F10, R12 = DM(st_dh2-vb0,I5)
        COMP(F10, F8)
        IF GT JUMP st_sat (DB)
        F10 = F12 * F11, R11 = DM(K_b3o,I1)       ; dh2·iG2
        R12 = DM(13,I3)                           ; rf3
; Not saturated: Q3 with the Thevenin of stage 1 (q in series with rf3).
        F10 = F7 - F10
        F14 = F10 + F11                           ; vth
        F15 = F0 + F12, DM(s_vth-vb0,I5) = R14    ; rth
        CALL solve_q3 (DB)
        DM(s_rth-vb0,I5) = R15
        NOP
        CALL recip (DB)
        R0 = DM(s_rth-vb0,I5)
        R4 = DM(s_vth-vb0,I5)
        R5 = DM(st_vb-vb0,I5)
        F4 = F4 - F5, R5 = DM(s_q-vb0,I5)
        F4 = F4 * F0, R6 = DM(s_dp-vb0,I5)        ; ibr
        F5 = F5 * F4, R7 = DM(s_de2-vb0,I5)
        F6 = F6 - F5, R8 = DM(K_ksat,I1)
        F7 = F7 + F8, DM(s_ibr-vb0,I5) = R4
        F6 = MIN(F6, F7), R7 = DM(K_ab,I1)        ; dc12
        F7 = F7 * F6, R8 = DM(s_dbeta-vb0,I5)
        JUMP st_tone (DB)
        F7 = F7 + F8, DM(s_dc12-vb0,I5) = R6      ; db1
        DM(s_db1-vb0,I5) = R7
; Stage 1 saturated: c12 at the limit and the emitter loop with the base.
st_sat:
        F10 = F8 - F10, R15 = DM(13,I3)           ; rf3
        F14 = F10 + F11, DM(s_dc12-vb0,I5) = R8   ; vth (dc12 = lim_p)
        CALL solve_q3 (DB)
        DM(s_vth-vb0,I5) = R14
        DM(s_rth-vb0,I5) = R15
        R4 = DM(s_vth-vb0,I5)
        R5 = DM(st_vb-vb0,I5)
        F4 = F4 - F5, R5 = DM(14,I3)              ; gs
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
        F10 = F10 * F11, R12 = DM(st_v1-vb0,I5)
        F13 = F9 - F10, R14 = DM(s_ism-vb0,I5)    ; vx
        CALL loop1 (DB)
        F12 = F13 - F12, R15 = DM(K_rss,I1)
        NOP
        F0 = F13 - F12, R4 = DM(K_grss,I1)        ; v1
        F4 = F12 * F4, R5 = DM(K_ieo,I1)          ; ie
        F5 = F4 - F5, R6 = DM(st_dh7-vb0,I5)      ; die
        F6 = F6 - F5, R7 = DM(K_r7p,I1)
        F6 = F6 * F7, R7 = DM(s_dir3-vb0,I5)      ; de2
        F7 = F5 + F7, R8 = DM(s_dct-vb0,I5)
        F7 = F7 - F8, R8 = DM(K_kh,I1)
        F7 = F7 * F8, R8 = DM(s_db10-vb0,I5)
        F7 = F7 + F8, DM(s_v1-vb0,I5) = R0        ; db1
        DM(s_die-vb0,I5) = R5
        DM(s_de2-vb0,I5) = R6
        DM(s_db1-vb0,I5) = R7
; Collector network (Tone) with u = c3: du, δh3 and δh5 in F0-F2 and the
; coefficients in F4-F6 (multifunction), and then the histories.
st_tone:
        R0 = DM(st_u-vb0,I5)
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
        DM(st_ibr-vb0,I5) = R10
        R6 = DM(s_die-vb0,I5)
        R7 = DM(s_v1-vb0,I5)
        DM(st_die-vb0,I5) = R6
        RTS (DB)
        DM(st_v1-vb0,I5) = R7
        F0 = PASS F11

; loop1: emitter loop of stage 1, z = rs·f(vx − z), two Newton iterations
; with pnjlim on v = vx − z. F12 = initial z, F13 = vx, F14 = ism,
; F15 = rs -> F12 = z. Clobbers R0-R11 and I2.
loop1:
        R11 = 2
        I2 = pj_be
l1_it:
        F9 = F13 - F12, R4 = DM(K_k_be1,I1)       ; v
        CALL exp2 (DB)
        F0 = F9 * F4, R4 = DM(K_inf,I1)
        R7 = DM(K_one,I1)
        F0 = F14 * F0
        F5 = F0 * F15                             ; rf
        F6 = F12 - F5
        F4 = F5 * F4                              ; rf·inf
        CALL recip (DB)
        F0 = F4 + F7                              ; dg
        NOP
        F10 = F6 * F0, R3 = DM(0,I2)              ; dz ; vcrit
        F6 = F12 - F10                            ; zn
        F0 = F9 + F10                             ; vn
        COMP(F0, F3)
        IF GT CALL pnj (DB)
        F7 = PASS F0
        F1 = PASS F9
        F2 = F13 - F0                             ; vx − vl
        COMP(F0, F7)
        IF EQ F2 = PASS F6                        ; unlimited: zn
        R11 = R11 - 1
        IF NE JUMP l1_it (DB)
        F12 = PASS F2
        NOP
        RTS

; solve_q3: base (v, in F10) and collector (u, in F11) of Q3, one 2×2
; Newton iteration (Q3_ITERS). Reads vth and rth from s_vth and s_rth and
; leaves st_vb and st_u. Clobbers R0-R15 and I2.
solve_q3:
        R4 = DM(st_dh3-vb0,I5)
        R5 = DM(1,I3)
        F4 = F4 * F5, R5 = DM(3,I3)
        F4 = F4 + F5, R5 = DM(st_dh5-vb0,I5)
        R6 = DM(2,I3)
        F5 = F5 * F6, R10 = DM(st_vb-vb0,I5)      ; v
        F4 = F4 + F5, R11 = DM(st_u-vb0,I5)       ; c0
        F6 = F11 - F10, DM(q_c0-vb0,I5) = R4      ; vu
        R4 = DM(K_k_d,I1)
        R5 = DM(K_k_f,I1)
        F0 = F10 * F4, DM(q_vu-vb0,I5) = R6
        CALL exp2x2 (DB)
        F1 = F10 * F5
        R7 = DM(K_k_e,I1)
        R5 = DM(K_k_r,I1)                         ; ed, ef
        F0 = F10 * F7, DM(q_ed-vb0,I5) = R0
        CALL exp2x2 (DB)
        F1 = F6 * F5, DM(q_ef-vb0,I5) = R1
        R7 = DM(K_k_c,I1)
        DM(q_ee-vb0,I5) = R0                      ; ee, er
        CALL exp2 (DB)
        F0 = F6 * F7, DM(q_er-vb0,I5) = R1
        NOP
; Currents and derivatives: R0 = erc, R1 = er, R2 = ef, R3 = ee, R9 = ed.
        R4 = DM(K_a_c,I1)
        F4 = F0 * F4, R1 = DM(q_er-vb0,I5)        ; a_c·erc
        R5 = DM(K_a_r,I1)
        F5 = F5 * F1, R2 = DM(q_ef-vb0,I5)        ; a_r·er
        F15 = F5 + F4, R5 = DM(K_a_f,I1)          ; rc
        F5 = F5 * F2, R3 = DM(q_ee-vb0,I5)        ; a_f·ef
        R4 = DM(K_a_e,I1)
        F4 = F4 * F3, R9 = DM(q_ed-vb0,I5)        ; a_e·ee
        F5 = F5 + F4, R4 = DM(K_a_sum,I1)
        F5 = F5 + F15, R8 = DM(K_isd,I1)
        F5 = F5 - F4, R4 = DM(K_d_r,I1)           ; ib
        F13 = F8 * F9, R14 = DM(K_d_c,I1)
        F13 = F13 - F8
        F13 = F13 - F5, R5 = DM(K_d_d,I1)         ; i
        F4 = F4 * F1, R8 = DM(K_d_f,I1)           ; d_r·er
        F14 = F14 * F0
        F12 = F4 + F14, R4 = DM(K_d_e,I1)         ; dr
        F5 = F5 * F9, R14 = DM(K_iVAF,I1)         ; d_d·ed
        F8 = F8 * F2
        F5 = F5 + F8, R8 = DM(K_one,I1)
        F4 = F4 * F3
        F4 = F4 + F12
        F5 = F5 + F4                              ; div
        F14 = F6 * F14, DM(q_div-vb0,I5) = R5
        F7 = F8 - F14, R4 = DM(K_IS,I1)           ; early
        F3 = F2 - F1, R5 = DM(K_a_rc,I1)          ; fr
        F4 = F4 * F3
        F4 = F4 * F7
        F15 = F15 - F5, R14 = DM(K_is_nr,I1)
        F4 = F4 - F15, R5 = DM(K_is_nf,I1)        ; ic
        F14 = F14 * F1, R8 = DM(K_is_vaf,I1)      ; is_nr·er
        F5 = F5 * F2
        F5 = F14 - F5                             ; sl
        F8 = F8 * F3                              ; fv
        F5 = F5 * F7
        F5 = F5 + F8
        F5 = F5 + F12                             ; dic_v
        F14 = F14 * F7
        F8 = F8 + F12
        F8 = F14 + F8, R14 = DM(s_vth-vb0,I5)     ; dic_u
; 2×2 system: f1 in F9, f2 in F7, j11 in F14, j12 in F12, j21 in F5,
; j22 in F8.
        R15 = DM(s_rth-vb0,I5)
        F9 = F10 - F14, R1 = DM(0,I3)             ; a
        F13 = F15 * F13, R2 = DM(q_c0-vb0,I5)
        F9 = F9 + F13, R3 = DM(q_div-vb0,I5)      ; f1
        F4 = F1 * F4, R13 = DM(K_one,I1)
        F7 = F11 - F4
        F7 = F7 - F2                              ; f2
        F3 = F15 * F3
        F14 = F3 + F13                            ; j11
        F12 = F15 * F12                           ; j12
        F5 = F1 * F5                              ; j21
        F8 = F1 * F8
        F8 = F8 + F13                             ; j22
        F2 = F14 * F8
        F3 = F12 * F5
        CALL srecip (DB)
        F0 = F2 - F3                              ; det
        I2 = pj_d
        F2 = F9 * F8
        F3 = F7 * F12
        F2 = F2 + F3
        F2 = F2 * F0                              ; dv
        F3 = F14 * F7
        F4 = F5 * F9
        F3 = F3 + F4
        F13 = F3 * F0, R3 = DM(0,I2)              ; du ; vcrit
        F0 = F10 - F2
        COMP(F0, F3)
        IF GT CALL pnj (DB)
        F1 = PASS F10
        NOP
        I2 = pj_be
        F0 = -F0
        F1 = -F10, R3 = DM(0,I2)
        COMP(F0, F3)
        IF GT CALL pnj (DB)
        NOP
        NOP
        F12 = -F0                                 ; vn
        I2 = pj_bc
        F0 = F11 - F13
        F0 = F0 - F12, R3 = DM(0,I2)
        COMP(F0, F3)
        IF GT CALL pnj (DB)
        R1 = DM(q_vu-vb0,I5)
        NOP
        F11 = F12 + F0                            ; u
        DM(st_vb-vb0,I5) = R12
        RTS (DB)
        DM(st_u-vb0,I5) = R11
        NOP

; --- Functions (tb_sharc_model: exp2, recip, srecip, log2, pnj) ---------

; exp2: F0 = y -> F0 = 2^y, y clipped to [exp_min, exp_max]; 2^n is added
; to the exponent and 2^f comes from a degree-5 polynomial. Clobbers R1-R3.
exp2:
        R1 = DM(K_exp_min,I1)
        F0 = MAX(F0, F1), R1 = DM(K_exp_max,I1)
        F0 = MIN(F0, F1)
        R1 = FIX F0
        F2 = FLOAT R1, R3 = DM(4,I0)
        F0 = F0 - F2, R2 = DM(5,I0)               ; f ; c5
        F2 = F2 * F0
        F2 = F2 + F3, R3 = DM(3,I0)
        F2 = F2 * F0
        F2 = F2 + F3, R3 = DM(2,I0)
        F2 = F2 * F0
        F2 = F2 + F3, R3 = DM(1,I0)
        F2 = F2 * F0
        F2 = F2 + F3, R3 = DM(0,I0)
        F2 = F2 * F0
        R1 = LSHIFT R1 BY 23
        RTS (DB), F2 = F2 + F3
        R0 = R2 + R1
        NOP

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
        F4 = F0 - F2, R0 = DM(5,I0)               ; fA ; pA = c5
        F3 = FLOAT R14, R12 = DM(4,I0)
        F5 = F1 - F3, R1 = DM(5,I0)               ; fB ; pB = c5
        F8 = F0 * F4
        F9 = F1 * F5, F0 = F8 + F12
        F8 = F0 * F4, F1 = F9 + F12, R12 = DM(3,I0)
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
        F2 = F0 * F1
        RTS (DB), F2 = F3 - F2
        F0 = F1 * F2
        NOP

; srecip: signed 1/x. Clobbers R1-R4.
srecip:
        F4 = PASS F0
        CALL recip (DB)
        F0 = ABS F0
        NOP
        F4 = PASS F4
        RTS (DB)
        IF LT F0 = -F0
        NOP

; log2f: x > 0 normal. log2 = e + t·p(t), with m = 1 + t the mantissa.
; Clobbers R1-R3.
log2f:
        R1 = LSHIFT R0 BY -23
        R2 = 127
        R1 = R1 - R2
        F1 = FLOAT R1              ; e
        R2 = 0x7FFFFF
        R0 = R0 AND R2
        R2 = 0x3F800000
        R0 = R0 OR R2              ; m
        R2 = 1.0
        F0 = F0 - F2               ; t
        R2 = DM(log2_c + 6)
        R3 = DM(log2_c + 5)
        F2 = F2 * F0
        F2 = F2 + F3
        R3 = DM(log2_c + 4)
        F2 = F2 * F0
        F2 = F2 + F3
        R3 = DM(log2_c + 3)
        F2 = F2 * F0
        F2 = F2 + F3
        R3 = DM(log2_c + 2)
        F2 = F2 * F0
        F2 = F2 + F3
        R3 = DM(log2_c + 1)
        F2 = F2 * F0
        F2 = F2 + F3
        R3 = DM(log2_c)
        F2 = F2 * F0
        F2 = F2 + F3
        F0 = F0 * F2
        RTS (DB)
        F0 = F1 + F0
        NOP

; pnj: SPICE junction limiting. F0 = vn, F1 = vo, I2 = (vcrit, 2·nvt,
; 1/nvt, nvt·ln 2) -> F0. Clobbers R1-R4 and R8. The caller has already
; checked vn > vcrit (IF GT CALL pnj): otherwise the junction is not limited.
pnj:
        F2 = F0 - F1, R4 = DM(1,I2)               ; d
        F3 = ABS F2
        COMP(F3, F4)
        IF LE RTS
        F1 = PASS F1, R3 = DM(2,I2)
        IF LE JUMP pnj_neg
        F2 = F2 * F3
        R3 = 1.0
        F0 = F2 + F3               ; arg
        IF LE JUMP pnj_crit
        CALL log2f (DB)
        F8 = PASS F1
        NOP
        R3 = DM(3,I2)
        RTS (DB), F0 = F0 * F3
        F0 = F8 + F0
        NOP
pnj_crit:
        RTS (DB)
        R0 = DM(0,I2)
        NOP
pnj_neg:
        CALL log2f (DB)
        F0 = F0 * F3
        NOP
        R3 = DM(3,I2)
        RTS (DB)
        F0 = F0 * F3
        NOP
