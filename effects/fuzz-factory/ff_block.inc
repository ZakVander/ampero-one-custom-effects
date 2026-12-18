; Fuzz Factory: recálculo por bloque (lo incluye ff_core.inc): la función
; SharcFuzz._block de tools/fuzz_sharc_model.py, con el MISMO ORDEN DE
; OPERACIONES. Pisa R0-R4, R8-R12, I0-I2, I4 e I5.

; bracket: I5 = eje (grilla, n - 2, paso en el índice), F0 = v -> F0 = t,
; R1 = k·paso, R2 = k. El inverso del paso se calcula (recipf).
bracket:
        R1 = DM(0,I5)
        I4 = R1
        R3 = DM(1,I5)
        R2 = DM(I4,M5)             ; g[0]
        F0 = MAX(F0, F2)
        R2 = R1 + R3
        I4 = R2
        R4 = DM(2,I5)
        R2 = DM(1,I4)              ; g[n - 1]
        F0 = MIN(F0, F2)
        R8 = R1 + 1
        I4 = R8                    ; -> g[k + 1]
        R1 = 0
        R2 = 0
        R3 = PASS R3
        IF EQ JUMP br_found
br_loop:
        R8 = DM(I4,M6)
        COMP(F0, F8)
        IF LT JUMP br_found
        R1 = R1 + R4
        R2 = R2 + 1
        R3 = R3 - 1
        IF NE JUMP br_loop
br_found:
        R8 = DM(0,I5)
        R8 = R8 + R2
        I4 = R8
        R8 = DM(I4,M6)             ; g[k]
        F4 = F0 - F8               ; v - g[k]
        R0 = DM(I4,M5)             ; g[k + 1]
        F0 = F0 - F8               ; paso
        R12 = PASS R1
        R8 = PASS R2
        CALL recipf
        F0 = F4 * F0
        R1 = PASS R12
        RTS (DB)
        R2 = PASS R8
        NOP

; corners: I5 = 4 ejes seguidos, t_cv = los 4 valores -> cn_w (pesos) y cn_i
; (desplazamiento del registro) de las 16 esquinas; el bit a de la esquina
; elige el punto de arriba en el eje a.
corners:
        I0 = t_cv
        I1 = ax_t
        LCNTR = 4, DO corners_ax UNTIL LCE
        R0 = DM(I0,M6)
        CALL bracket
        DM(4,I1) = R1              ; ax_off
        R2 = DM(2,I5)
        DM(12,I1) = R2             ; ax_str
        R1 = 1.0
        F1 = F1 - F0
        DM(8,I1) = R1              ; ax_om = 1 - t
        DM(I1,M6) = R0             ; ax_t
corners_ax:
        MODIFY(I5,3)
        R1 = DM(ax_off + 0)
        R2 = DM(ax_off + 1)
        R1 = R1 + R2
        R2 = DM(ax_off + 2)
        R1 = R1 + R2
        R2 = DM(ax_off + 3)
        R1 = R1 + R2
        DM(t_base) = R1
        I0 = cn_w
        I1 = cn_i
        R12 = 0                    ; esquina
        LCNTR = 16, DO corners_c UNTIL LCE
        R1 = DM(t_base)
        R2 = 1
        R3 = R12 AND R2
        R4 = DM(ax_om + 0)
        R0 = DM(ax_t + 0)
        IF NE F4 = PASS F0
        R3 = R12 AND R2
        R0 = DM(ax_str + 0)
        IF NE R1 = R1 + R0
        F8 = PASS F4
        R2 = 2
        R3 = R12 AND R2
        R4 = DM(ax_om + 1)
        R0 = DM(ax_t + 1)
        IF NE F4 = PASS F0
        R3 = R12 AND R2
        R0 = DM(ax_str + 1)
        IF NE R1 = R1 + R0
        F8 = F8 * F4
        R2 = 4
        R3 = R12 AND R2
        R4 = DM(ax_om + 2)
        R0 = DM(ax_t + 2)
        IF NE F4 = PASS F0
        R3 = R12 AND R2
        R0 = DM(ax_str + 2)
        IF NE R1 = R1 + R0
        F8 = F8 * F4
        R2 = 8
        R3 = R12 AND R2
        R4 = DM(ax_om + 3)
        R0 = DM(ax_t + 3)
        IF NE F4 = PASS F0
        R3 = R12 AND R2
        R0 = DM(ax_str + 3)
        IF NE R1 = R1 + R0
        F8 = F8 * F4
        DM(I0,M6) = R8
        DM(I1,M6) = R1
corners_c:
        R12 = R12 + 1
        RTS

; fields: Σ peso·byte por campo (esquinas en orden) y valor = d + e·Σ.
fields:
        I2 = t_acc
        R12 = ff_rows
        R3 = 0xFF
        LCNTR = FF_RW, DO fields_w UNTIL LCE
        R8 = 0
        R9 = 0
        R10 = 0
        R11 = 0
        I0 = cn_w
        I1 = cn_i
        LCNTR = 16, DO fields_c UNTIL LCE
        R0 = DM(I1,M6)
        R0 = R0 + R12
        I4 = R0
        R1 = DM(I0,M6)             ; peso
        R0 = DM(I4,M5)             ; palabra
        R2 = R0 AND R3
        F2 = FLOAT R2
        F2 = F1 * F2
        F8 = F8 + F2
        R2 = LSHIFT R0 BY -8
        R2 = R2 AND R3
        F2 = FLOAT R2
        F2 = F1 * F2
        F9 = F9 + F2
        R2 = LSHIFT R0 BY -16
        R2 = R2 AND R3
        F2 = FLOAT R2
        F2 = F1 * F2
        F10 = F10 + F2
        R2 = LSHIFT R0 BY -24
        F2 = FLOAT R2
        F2 = F1 * F2
fields_c:
        F11 = F11 + F2
        DM(I2,M6) = R8
        DM(I2,M6) = R9
        DM(I2,M6) = R10
        DM(I2,M6) = R11
fields_w:
        R12 = R12 + 1
        I0 = t_acc
        I1 = ff_d
        I2 = ff_e
        I4 = vals
        LCNTR = N_FIELDS, DO fields_v UNTIL LCE
        R0 = DM(I0,M6)
        R1 = DM(I2,M6)
        F0 = F1 * F0
        R1 = DM(I1,M6)
        F0 = F1 + F0
fields_v:
        DM(I4,M6) = R0
        RTS

; level: nivel de la nota (t_level) y su log2 (t_ll).
level:
        R0 = DM(vals + FI_LNORM)
        CALL exp2f
        R1 = DM(st_env_s)
        F0 = F1 * F0
        DM(t_level) = R0
        R1 = DM(k_min_level)
        F0 = MAX(F0, F1)
        CALL log2f
        RTS (DB)
        DM(t_ll) = R0
        NOP

; lock: enganche (SharcFuzz._lock_rel y _lock_gain) -> t_lg y t_gain. La
; tabla está en el relleno de los registros: el valor j en el registro
; j >> 2, palabra LOCK_WORD, bits 16 + 4·(j & 3).
lock:
        R0 = DM(knobs + 4)         ; stab, gate, comp, drive
        DM(t_cv + 0) = R0
        R0 = DM(knobs + 2)
        DM(t_cv + 1) = R0
        R0 = DM(knobs + 3)
        DM(t_cv + 2) = R0
        R0 = DM(knobs + 1)
        DM(t_cv + 3) = R0
        I5 = ax_lock
        CALL corners
        R8 = 0                     ; Σ peso·valor
        R3 = 0xF
        I0 = cn_w
        I1 = cn_i
        LCNTR = 16, DO lock_c UNTIL LCE
        R0 = DM(I1,M6)             ; j
        R2 = LSHIFT R0 BY -2
        R4 = LSHIFT R2 BY 3
        R2 = LSHIFT R2 BY 2
        R2 = R2 + R4               ; 12·(j >> 2)
        R4 = ff_rows + LOCK_WORD
        R2 = R2 + R4
        I4 = R2
        R4 = DM(I4,M5)
        R4 = LSHIFT R4 BY -16
        R2 = 1
        R2 = R0 AND R2
        IF NE R4 = LSHIFT R4 BY -4
        R2 = 2
        R2 = R0 AND R2
        IF NE R4 = LSHIFT R4 BY -8
        R4 = R4 AND R3
        F4 = FLOAT R4
        R1 = DM(I0,M6)             ; peso
        F4 = F1 * F4
lock_c:
        F8 = F8 + F4
        R1 = DM(k_lock_step2)
        F8 = F1 * F8
        R1 = DM(k_lock_lo2)
        F8 = F1 + F8
        R1 = DM(k_lock_h2)
        F8 = F8 - F1               ; rel
        R2 = DM(knobs + 4)
        R3 = DM(k_lock_stab_inv)
        F2 = F2 * F3
        R3 = 1.0
        F2 = MIN(F2, F3)
        F8 = F8 * F2
        R3 = 0
        F8 = MIN(F8, F3)           ; rel <= 0
        R0 = DM(t_ll)
        F0 = F1 - F0               ; a = H - l
        F2 = -F0
        F2 = F2 - F8               ; -a - rel = l - R
        R4 = 4.0
        F2 = F4 * F2
        F4 = -F8
        F2 = F4 + F2               ; b = (H - R) + 4·(l - R)
        F0 = MIN(F0, F2)
        F0 = MAX(F0, F3)
        CALL exp2f (DB)
        DM(t_lg) = R0
        NOP
        RTS (DB)
        DM(t_gain) = R0
        NOP

; level_fields: campos del nivel interpolados en log2(nivel·ganancia) ->
; lv[6].
level_fields:
        R0 = DM(t_ll)
        R1 = DM(t_lg)
        F0 = F0 + F1
        I5 = ax_level
        CALL bracket
        R2 = vals + FI_LEVEL0
        R2 = R2 + R1
        I0 = R2
        I1 = lv
        LCNTR = 6, DO level_f UNTIL LCE
        R2 = DM(6,I0)
        R1 = DM(I0,M6)
        F2 = F2 - F1
        F2 = F0 * F2
        F2 = F1 + F2
level_f:
        DM(I1,M6) = R2
        RTS

; set_filters: coeficientes de la entrada (b, a en c_pre_ba) y de los
; filtros de salida.
set_filters:
        I1 = vals + FI_LFL1
        I2 = c_pre_ba + 1
        LCNTR = 4, DO set_pre UNTIL LCE
        R0 = DM(I1,M6)
        CALL fo_a1
        DM(I2,M6) = R0
set_pre:
        MODIFY(I2,1)
        R0 = DM(vals + FI_LFP)
        CALL fo_a1
        DM(c_lp_a1) = R0
        R1 = 1.0
        F0 = F1 + F0
        R1 = 0.5
        F0 = F0 * F1
        DM(c_lp_b) = R0
        R0 = DM(vals + FI_LFE)
        CALL fo_a1
        DM(c_hp_a1) = R0
        R1 = 1.0
        F0 = F1 - F0
        R1 = 0.5
        F0 = F0 * F1
        DM(c_hp_b) = R0
        R0 = DM(vals + FI_KE)
        DM(c_ke) = R0
        R3 = 0.5
        R2 = 1.0
        R0 = DM(c_pre_ba + 1)
        F0 = F2 - F0
        F0 = F0 * F3
        DM(c_pre_ba + 0) = R0
        R0 = DM(c_pre_ba + 3)
        F0 = F2 - F0
        F0 = F0 * F3
        DM(c_pre_ba + 2) = R0
        R0 = DM(c_pre_ba + 5)
        F0 = F2 + F0
        F0 = F0 * F3
        DM(c_pre_ba + 4) = R0
        R0 = DM(c_pre_ba + 7)
        F0 = F2 + F0
        F0 = F0 * F3
        RTS (DB)
        DM(c_pre_ba + 6) = R0
        NOP

; set_core: parámetros del núcleo del bloque.
set_core:
        R0 = DM(lv + 1)            ; vp
        CALL exp2f
        DM(c_vp) = R0
        F1 = F0 * F0
        DM(c_vp2) = R1
        CALL recipf
        DM(c_ivp) = R0
        R0 = DM(lv + 2)            ; vn
        CALL exp2f
        DM(c_vn) = R0
        F1 = F0 * F0
        DM(c_vn2) = R1
        CALL recipf
        DM(c_ivn) = R0
        R0 = DM(lv + 0)            ; b0
        F0 = PASS F0
        IF LT JUMP set_core_neg
        R1 = DM(c_vp)
        JUMP set_core_lim (DB)
        R2 = DM(c_ivp)
        NOP
set_core_neg:
        R1 = DM(c_vn)
        R2 = DM(c_ivn)
set_core_lim:
        DM(t_vb) = R1
        R3 = 10.0
        F3 = F3 * F1               ; lim
        F4 = -F3
        F0 = MAX(F0, F4)
        F0 = MIN(F0, F3)
        DM(c_b0) = R0
        F0 = ABS F0
        CALL tanh_e (DB)
        F0 = F0 * F2
        NOP
        DM(t_s0) = R4
        R1 = DM(t_vb)
        F0 = F1 * F0               ; rest
        R1 = DM(c_b0)
        F1 = PASS F1
        IF LT F0 = -F0
        DM(c_rest) = R0
        R0 = DM(vals + FI_LA0)
        CALL exp2f
        DM(t_a0) = R0
        R0 = DM(t_s0)
        CALL recipf
        R1 = DM(t_a0)
        F0 = F1 * F0
        DM(c_g) = R0
        R1 = DM(t_gain)
        F1 = F0 * F1
        DM(c_gs) = R1
        R0 = DM(vals + FI_LNORM)
        CALL exp2f (DB)
        F0 = -F0
        NOP
        R1 = DM(k_amin)
        F0 = F1 * F0               ; amin
        R1 = DM(st_env_s)
        R2 = DM(k_inv_csine)
        F1 = F1 * F2
        R2 = DM(t_gain)
        F1 = F1 * F2               ; a
        F0 = MAX(F1, F0)
        DM(t_a) = R0
        R0 = DM(lv + 3)            ; r
        CALL exp2f
        R1 = DM(c_g)
        F0 = F0 * F1
        R1 = DM(t_a)
        F0 = F0 * F1
        R1 = DM(c_b0)
        F0 = F1 + F0
        DM(c_theta) = R0
; Cota de la sujeción: c <= max(b0 + margen·g·amp - theta, 0).
        R0 = DM(st_env)
        R1 = DM(k_inv_csine)
        F0 = F0 * F1
        R1 = DM(t_gain)
        F0 = F0 * F1               ; amp
        R1 = DM(k_c_margin)
        R2 = DM(c_g)
        F1 = F1 * F2
        F0 = F1 * F0
        R1 = DM(c_b0)
        F0 = F1 + F0
        R1 = DM(c_theta)
        F0 = F0 - F1
        R1 = 0
        F0 = MAX(F0, F1)
        R1 = DM(st_c)
        F1 = MIN(F1, F0)
        DM(st_c) = R1
        R0 = DM(lv + 4)            ; tc
        CALL leak
        DM(c_kc) = R0
        R0 = DM(lv + 5)            ; td
        CALL leak
        DM(c_kd) = R0
; f1 = F(u1) con los v nuevos.
        R0 = DM(st_u1)
        F0 = PASS F0
        IF LT JUMP set_core_uneg
        R2 = DM(c_ivp)
        JUMP set_core_f1 (DB)
        R3 = DM(c_vp2)
        NOP
set_core_uneg:
        R2 = DM(c_ivn)
        R3 = DM(c_vn2)
set_core_f1:
        DM(t_v2) = R3
        F0 = ABS F0
        CALL clip_norm (DB)
        F0 = F0 * F2
        NOP
        R3 = DM(t_v2)
        F1 = F3 * F1
        RTS (DB)
        DM(st_f1) = R1
        NOP

; set_osc: oscilador del bloque (esquinas que oscilan, desvanecido y
; apagado por la nota). t_cv = (stab, gate, comp, drive), como lo dejó lock
; (nada lo pisa en el medio).
set_osc:
        I5 = ax_osc
        CALL corners
        R8 = 0                     ; peso
        R9 = 0                     ; log2 Vpp
        R10 = 0                    ; log2 f
        R11 = 0                    ; ciclo
        R3 = 0xFF
        R12 = ff_osc
        I0 = cn_w
        I1 = cn_i
        LCNTR = 16, DO set_osc_c UNTIL LCE
        R0 = DM(I1,M6)
        R0 = R0 + R12
        I4 = R0
        R1 = DM(I0,M6)
        R0 = DM(I4,M5)
        R2 = R0 AND R3
        IF EQ JUMP set_osc_c (DB)
        NOP
        NOP
        F8 = F8 + F1
        R2 = R2 - 1
        F2 = FLOAT R2
        F2 = F1 * F2
        F9 = F9 + F2
        R2 = LSHIFT R0 BY -8
        R2 = R2 AND R3
        F2 = FLOAT R2
        F2 = F1 * F2
        F10 = F10 + F2
        R2 = LSHIFT R0 BY -16
        R2 = R2 AND R3
        F2 = FLOAT R2
        F2 = F1 * F2
        F11 = F11 + F2
set_osc_c:
        NOP
        F8 = PASS F8
        IF NE JUMP set_osc_live
        R0 = 0
        DM(c_vpp) = R0
        R0 = DM(k_osc_dt0)
        DM(c_dt) = R0
        R0 = 0.5
        JUMP set_osc_dt (DB)
        DM(c_duty) = R0
        NOP
set_osc_live:
        DM(t_ws) = R8
        DM(t_av + 0) = R9
        DM(t_av + 1) = R10
        DM(t_av + 2) = R11
        CALL recipf (DB)
        F0 = PASS F8
        NOP
        I0 = t_av
        I1 = osc_de
        I2 = t_ov
        LCNTR = 3, DO set_osc_v UNTIL LCE
        R1 = DM(I0,M6)
        F1 = F1 * F0
        R2 = DM(1,I1)              ; e
        F1 = F2 * F1
        R2 = DM(I1,M6)             ; d
        MODIFY(I1,1)
        F1 = F2 + F1
set_osc_v:
        DM(I2,M6) = R1
        R0 = DM(t_ws)
        R1 = DM(k_fade_lo)
        F0 = F0 - F1
        R1 = DM(k_fade_k)
        F0 = F0 * F1
        R1 = 0
        F0 = MAX(F0, F1)
        R1 = 1.0
        F0 = MIN(F0, F1)
        R2 = DM(knobs + 4)
        R3 = DM(k_osc_stab_inv)
        F2 = F2 * F3
        F2 = MIN(F2, F1)
        F0 = F0 * F2
        DM(t_fade) = R0
        R0 = DM(t_level)
        R1 = DM(t_gain)
        F0 = F0 * F1               ; nivel con el enganche
        R1 = DM(k_osc_inv_l0)
        F0 = F0 * F1
        R1 = DM(k_min_ratio)
        F0 = MAX(F0, F1)
        CALL log2f
        R1 = DM(k_osc_two_p)
        F0 = F1 * F0
        CALL exp2f
        R1 = 1.0
        CALL rsqrtf (DB)
        F0 = F1 + F0
        NOP
        DM(t_gate) = R0
        R0 = DM(t_ov + 0)
        CALL exp2f
        R1 = DM(t_fade)
        F0 = F1 * F0
        R1 = DM(t_gate)
        F0 = F0 * F1
        DM(c_vpp) = R0
        R0 = DM(t_ov + 1)
        R1 = DM(k_log2_fsi)
        CALL exp2f (DB)
        F0 = F0 - F1
        NOP
        R1 = 0.25
        F0 = MIN(F0, F1)
        DM(c_dt) = R0
        F1 = F0 + F0               ; 2·dt
        R0 = DM(t_ov + 2)
        F0 = MAX(F0, F1)
        R2 = 1.0
        F2 = F2 - F1
        F0 = MIN(F0, F2)
        DM(c_duty) = R0
set_osc_dt:
        R0 = DM(c_dt)
        CALL recipf
        DM(c_inv_dt) = R0
        R0 = DM(c_dt)
        R1 = 1.0
        F1 = F1 - F0
        RTS (DB)
        DM(c_one_m_dt) = R1
        NOP

; update: SharcFuzz._block.
update:
        I0 = t_tgt
        I1 = knobs
        R2 = DM(k_knob_a)
        LCNTR = 5, DO update_k UNTIL LCE
        R0 = DM(I0,M6)
        R1 = DM(I1,M5)
        F0 = F0 - F1
        F0 = F0 * F2
        F1 = F1 + F0
update_k:
        DM(I1,M6) = R1
        R0 = DM(knobs + 2)         ; gate, comp, drive, stab
        DM(t_cv + 0) = R0
        R0 = DM(knobs + 3)
        DM(t_cv + 1) = R0
        R0 = DM(knobs + 1)
        DM(t_cv + 2) = R0
        R0 = DM(knobs + 4)
        DM(t_cv + 3) = R0
        I5 = ax_core
        CALL corners
        CALL fields
        CALL level
        CALL lock
        CALL level_fields
        CALL set_filters
        CALL set_core
        CALL set_osc
        R0 = DM(knobs + 0)
        I5 = ax_vol
        CALL bracket
        R2 = vol_gain
        R2 = R2 + R1
        I4 = R2
        R1 = DM(I4,M6)             ; g[k]
        R2 = DM(I4,M5)             ; g[k + 1]
        F2 = F2 - F1
        F2 = F0 * F2
        F1 = F1 + F2
        RTS (DB)
        DM(c_vol) = R1
        NOP
