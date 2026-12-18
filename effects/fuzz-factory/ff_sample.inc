; Fuzz Factory: código por muestra (lo incluye ff_core.inc). Cada rutina es
; la homónima de tools/fuzz_sharc_model.py con el MISMO ORDEN DE
; OPERACIONES. Pisan R0-R4, R8, I0-I2 e I4 salvo donde se indica.

; hb_up: interpolador por 2 de la semibanda del descriptor I5 (pos, M, buf,
; coef, pares, retardo). F0 = v -> F0 = salida a, F1 = salida b.
hb_up:
        R1 = DM(0,I5)              ; pos = (pos - 1) mod M
        R2 = DM(1,I5)
        R1 = R1 - 1
        IF LT R1 = R1 + R2
        DM(0,I5) = R1
        R3 = DM(2,I5)
        R3 = R3 + R1
        I0 = R3                    ; &buf[pos]
        R3 = R3 + R2
        I1 = R3                    ; &buf[pos + M]
        DM(I0,M5) = R0
        DM(I1,M7) = R0             ; I1 -> buf[pos + M - 1]
        R3 = DM(3,I5)
        I2 = R3
        R4 = DM(4,I5)
        R8 = 0                     ; acc
        R0 = DM(I0,M6)
        R1 = DM(I1,M7)
        LCNTR = R4, DO hb_up_loop UNTIL LCE
        F2 = F0 + F1, R4 = DM(I2,M6)
        F2 = F2 * F4, R0 = DM(I0,M6)
hb_up_loop:
        F8 = F8 + F2, R1 = DM(I1,M7)
        R4 = DM(I2,M5)             ; coeficiente central
        R1 = DM(0,I5)
        R2 = DM(5,I5)
        R3 = DM(2,I5)
        R3 = R3 + R1
        R3 = R3 + R2
        I0 = R3
        R1 = DM(I0,M5)             ; h[retardo]
        RTS (DB)
        F1 = F4 * F1
        F0 = PASS F8

; hb_down: diezmador por 2 del descriptor I5 (los 6 campos de hb_up y luego
; pos_a, La, buf_a). F0 = a, F1 = b (a primero) -> F0 = salida.
hb_down:
        R2 = DM(6,I5)              ; historia de a
        R3 = DM(7,I5)
        R2 = R2 - 1
        IF LT R2 = R2 + R3
        DM(6,I5) = R2
        R4 = DM(8,I5)
        R4 = R4 + R2
        I0 = R4
        R4 = R4 + R3
        I1 = R4
        DM(I0,M5) = R0
        DM(I1,M5) = R0
        R0 = PASS R1               ; b entra como en hb_up
        R1 = DM(0,I5)
        R2 = DM(1,I5)
        R1 = R1 - 1
        IF LT R1 = R1 + R2
        DM(0,I5) = R1
        R3 = DM(2,I5)
        R3 = R3 + R1
        I0 = R3
        R3 = R3 + R2
        I1 = R3
        DM(I0,M5) = R0
        DM(I1,M7) = R0
        R3 = DM(3,I5)
        I2 = R3
        R4 = DM(4,I5)
        R8 = 0
        R0 = DM(I0,M6)
        R1 = DM(I1,M7)
        LCNTR = R4, DO hb_dn_loop UNTIL LCE
        F2 = F0 + F1, R4 = DM(I2,M6)
        F2 = F2 * F4, R0 = DM(I0,M6)
hb_dn_loop:
        F8 = F8 + F2, R1 = DM(I1,M7)
        R4 = DM(I2,M5)             ; coeficiente central
        R1 = DM(6,I5)
        R2 = DM(5,I5)
        R3 = DM(8,I5)
        R3 = R3 + R1
        R3 = R3 + R2
        I0 = R3
        R1 = DM(I0,M5)             ; a[retardo]
        F1 = F4 * F1
        RTS (DB)
        F0 = F8 + F1
        NOP

; core: una muestra interna. F0 = x -> F0 = salida (antes del diezmado).
core:
; Entrada: dos pasa-altos y dos pasa-bajos de 1.er orden en cascada; estado
; (x1, y1) en pre_s y coeficientes (b, a) en c_pre_ba.
        I0 = pre_s
        I1 = pre_s
        I2 = c_pre_ba
        R1 = DM(I0,M6)
        R2 = DM(I0,M6)
        F1 = F0 - F1, R3 = DM(I2,M6)
        F1 = F3 * F1, R3 = DM(I2,M6)
        F2 = F3 * F2, DM(I1,M6) = R0
        F0 = F1 - F2, R1 = DM(I0,M6)
        DM(I1,M6) = R0
        R2 = DM(I0,M6)
        F1 = F0 - F1, R3 = DM(I2,M6)
        F1 = F3 * F1, R3 = DM(I2,M6)
        F2 = F3 * F2, DM(I1,M6) = R0
        F0 = F1 - F2, R1 = DM(I0,M6)
        DM(I1,M6) = R0
        R2 = DM(I0,M6)
        F1 = F0 + F1, R3 = DM(I2,M6)
        F1 = F3 * F1, R3 = DM(I2,M6)
        F2 = F3 * F2, DM(I1,M6) = R0
        F0 = F1 - F2, R1 = DM(I0,M6)
        DM(I1,M6) = R0
        R2 = DM(I0,M6)
        F1 = F0 + F1, R3 = DM(I2,M6)
        F1 = F3 * F1, R3 = DM(I2,M6)
        F2 = F3 * F2, DM(I1,M6) = R0
        F0 = F1 - F2, R1 = DM(I0,M6)
        DM(I1,M6) = R0
        R2 = DM(I0,M6)
; Envolvente y sus dos polos de suavizado.
        F1 = ABS F0
        R2 = DM(st_env)
        R3 = DM(k_kr)
        R4 = DM(k_ka)
        COMP(F1, F2)
        IF GT F3 = PASS F4
        F1 = F1 - F2
        F1 = F3 * F1
        F2 = F2 + F1
        DM(st_env) = R2
        R3 = DM(k_ks)
        R4 = DM(st_env_m)
        F1 = F2 - F4
        F1 = F3 * F1
        F4 = F4 + F1
        DM(st_env_m) = R4
        R1 = DM(st_env_s)
        F2 = F4 - F1
        F2 = F3 * F2
        F1 = F1 + F2
        DM(st_env_s) = R1
; Sujeción: u = b0 - g·s - c (g con la ganancia del enganche).
        R1 = DM(c_gs)
        F1 = F1 * F0
        R2 = DM(c_b0)
        F2 = F2 - F1
        R3 = DM(st_c)
        F2 = F2 - F3               ; u
        R1 = DM(c_theta)
        COMP(F2, F1)
        IF LE JUMP core_hold
        F4 = F2 - F1
        R1 = DM(c_kc)
        F4 = F1 * F4
        F3 = F3 + F4
core_hold:
        R1 = DM(c_kd)
        F4 = F1 * F3
        F3 = F3 - F4
        DM(st_c) = R3
        CALL adaa (DB)
        F0 = PASS F2
        NOP
        R1 = DM(c_rest)
        F0 = F0 - F1               ; w
; Filtros de salida y suma: nv = -(lp + ke·hp).
        R1 = DM(st_x1)
        F2 = F0 + F1
        R3 = DM(c_lp_b)
        F2 = F3 * F2
        R3 = DM(c_lp_a1)
        R4 = DM(st_lp)
        F4 = F3 * F4
        F2 = F2 - F4
        DM(st_lp) = R2
        F3 = F0 - F1
        R4 = DM(c_hp_b)
        F3 = F4 * F3
        R4 = DM(c_hp_a1)
        R8 = DM(st_hp)
        F8 = F4 * F8
        F3 = F3 - F8
        DM(st_hp) = R3
        DM(st_x1) = R0
        R1 = DM(c_ke)
        F3 = F1 * F3
        F2 = F2 + F3
        F2 = -F2                   ; nv
; Paso-alto de DC.
        R1 = DM(st_dc_x)
        F1 = F2 - F1
        R3 = DM(k_dc_a)
        R4 = DM(st_dc_y)
        F3 = F3 * F4
        F1 = F1 + F3
        DM(st_dc_y) = R1
        CALL osc (DB)
        DM(st_dc_x) = R2
        NOP
        R1 = DM(st_dc_y)
        RTS (DB)
        F0 = F1 + F0
        NOP

; adaa: F0 = u -> F0 = recorte con ADAA de 1.er orden.
adaa:
        DM(t_u) = R0
        F0 = PASS F0
        IF LT JUMP adaa_neg
        R2 = DM(c_ivp)
        JUMP adaa_side (DB)
        R3 = DM(c_vp2)
        NOP
adaa_neg:
        R2 = DM(c_ivn)
        R3 = DM(c_vn2)
adaa_side:
        DM(t_v2) = R3
        F0 = ABS F0
        CALL clip_norm (DB)
        F0 = F0 * F2
        NOP
        R3 = DM(t_v2)
        F1 = F3 * F1               ; f
        DM(t_f) = R1
        R0 = DM(t_u)
        R2 = DM(st_u1)
        F2 = F0 - F2               ; du
        DM(t_du) = R2
        F3 = ABS F0
        R4 = DM(k_adaa_eps)
        F3 = F3 * F4
        R4 = DM(k_adaa_tiny)
        F3 = F3 + F4               ; umbral
        F4 = ABS F2
        COMP(F4, F3)
        IF LE JUMP adaa_mid
        CALL recipf (DB)
        F0 = PASS F4
        NOP
        R1 = DM(t_f)
        R2 = DM(st_f1)
        F1 = F1 - F2
        F0 = F1 * F0
        R2 = DM(t_du)
        F2 = PASS F2
        IF LT F0 = -F0
        JUMP adaa_done
adaa_mid:
        R0 = DM(t_u)
        R1 = DM(st_u1)
        F0 = F0 + F1
        R1 = 0.5
        F0 = F0 * F1               ; m
        F0 = PASS F0
        IF LT JUMP adaa_mneg
        R1 = DM(c_ivp)
        CALL clip_norm (DB)
        F0 = F0 * F1
        NOP
        R1 = DM(c_vp)
        JUMP adaa_done (DB)
        F0 = F1 * F0
        NOP
adaa_mneg:
        F0 = -F0
        R1 = DM(c_ivn)
        CALL clip_norm (DB)
        F0 = F0 * F1
        NOP
        R1 = DM(c_vn)
        F0 = F1 * F0
        F0 = -F0
adaa_done:
        R1 = DM(t_u)
        DM(st_u1) = R1
        R1 = DM(t_f)
        RTS (DB)
        DM(st_f1) = R1
        NOP

; osc: una muestra del pulso polyBLEP -> F0.
osc:
        R0 = DM(st_phase)
        R1 = DM(c_dt)
        F1 = F0 + F1
        R2 = 1.0
        COMP(F1, F2)
        IF GE F1 = F1 - F2
        DM(st_phase) = R1
        R1 = DM(c_vpp)
        F1 = PASS F1
        IF EQ JUMP osc_zero
        DM(t_t) = R0
        CALL blep
        DM(t_b1) = R0
        R0 = DM(t_t)
        R1 = DM(c_duty)
        F0 = F0 - F1               ; t2
        R1 = 1.0
        IF LT F0 = F0 + F1
        CALL blep
        R1 = DM(t_b1)
        F0 = F1 - F0
        R1 = 0.5
        F0 = F0 * F1
        R1 = DM(t_t)
        R2 = DM(c_duty)
        R3 = 0
        R4 = 1.0
        COMP(F1, F2)
        IF LT F3 = PASS F4         ; nivel alto
        F0 = F0 + F3
        F0 = F0 - F2
        R1 = DM(c_vpp)
        RTS (DB)
        F0 = F1 * F0
        NOP
osc_zero:
        RTS (DB)
        R0 = 0
        NOP

; blep: corrección polyBLEP en la fase F0 -> F0.
blep:
        R1 = DM(c_dt)
        COMP(F0, F1)
        IF GE JUMP blep_hi
        R1 = DM(c_inv_dt)
        F0 = F0 * F1               ; q
        F1 = F0 + F0
        F2 = F0 * F0
        F1 = F1 - F2
        R2 = 1.0
        RTS (DB)
        F0 = F1 - F2
        NOP
blep_hi:
        R1 = DM(c_one_m_dt)
        COMP(F0, F1)
        IF LE JUMP blep_zero
        R1 = 1.0
        F0 = F0 - F1
        R1 = DM(c_inv_dt)
        F0 = F0 * F1               ; q
        F1 = F0 * F0
        F1 = F1 + F0
        F1 = F1 + F0
        R2 = 1.0
        RTS (DB)
        F0 = F1 + F2
        NOP
blep_zero:
        RTS (DB)
        R0 = 0
        NOP

; sample: una muestra de la pedalera (x0 en DM(I3,M5)), escrita en los dos
; lugares del par; I3 avanza 2.
sample:
        R0 = DM(I3,M5)
        CALL hb_up (DB)
        I5 = d_up1
        NOP
        DM(t_b) = R1
        CALL hb_up (DB)
        I5 = d_up2
        NOP
        CALL core (DB)
        DM(t_a2) = R1
        NOP
        DM(t_y0) = R0
        CALL core (DB)
        R0 = DM(t_a2)
        NOP
        F1 = PASS F0
        CALL hb_down (DB)
        R0 = DM(t_y0)
        I5 = d_dn1
        DM(t_p) = R0
        CALL hb_up (DB)
        R0 = DM(t_b)
        I5 = d_up2
        CALL core (DB)
        DM(t_a2) = R1
        NOP
        DM(t_y0) = R0
        CALL core (DB)
        R0 = DM(t_a2)
        NOP
        F1 = PASS F0
        CALL hb_down (DB)
        R0 = DM(t_y0)
        I5 = d_dn1
        F1 = PASS F0
        CALL hb_down (DB)
        R0 = DM(t_p)
        I5 = d_dn2
        R1 = DM(c_vol)
        F0 = F1 * F0
        RTS (DB)
        DM(I3,M6) = R0
        DM(I3,M6) = R0
