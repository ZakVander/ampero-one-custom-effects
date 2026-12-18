; Fuzz Factory: subrutinas de cálculo (las incluye ff_core.inc).
; Cada una es la función homónima de tools/fuzz_sharc_model.py con el MISMO
; ORDEN DE OPERACIONES. Convención: argumento en F0, resultado en F0;
; pisan solo R0-R3, salvo donde se indica.

; Horner de grado 6 de la tabla en I4 (c0..c6) evaluado en F0: F2 = p.
; Pisa R3 e I4.
horner6:
        MODIFY(I4,6)
        R2 = DM(I4,M7)             ; c6
        LCNTR = 6, DO horner6_end UNTIL LCE
        F2 = F2 * F0
        R3 = DM(I4,M7)
horner6_end:
        F2 = F2 + F3
        RTS

; log2f: x > 0 normal. log2 = e + t·p(t), con m = 1 + t la mantisa.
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
        I4 = log2_c
        CALL horner6
        F0 = F0 * F2
        RTS (DB)
        F0 = F1 + F0
        NOP

; exp2f: 2^y con y recortado a [-125, 126]; 2^n se suma al exponente.
exp2f:
        R1 = -125.0
        F0 = MAX(F0, F1)
        R1 = 126.0
        F0 = MIN(F0, F1)
        R1 = FIX F0                ; n
        F2 = FLOAT R1
        F0 = F0 - F2               ; f
        I4 = exp2_c
        CALL horner6
        R1 = LSHIFT R1 BY 23
        RTS (DB)
        R0 = R2 + R1
        NOP

; recipf: 1/x para x > 0 (semilla mágica y 3 pasos de Newton).
recipf:
        R1 = 0x7EF311C3
        R1 = R1 - R0
        R3 = 2.0
        F2 = F0 * F1
        F2 = F3 - F2
        F1 = F1 * F2
        F2 = F0 * F1
        F2 = F3 - F2
        F1 = F1 * F2
        F2 = F0 * F1
        RTS (DB)
        F2 = F3 - F2
        F0 = F1 * F2

; rsqrtf: 1/raíz(x) para x >= 1 (semilla mágica y 3 pasos de Newton).
rsqrtf:
        R1 = LSHIFT R0 BY -1
        R2 = 0x5F3759DF
        R1 = R2 - R1
        LCNTR = 3, DO rsqrt_end UNTIL LCE
        F2 = F1 * F1
        F2 = F0 * F2
        R3 = 0.5
        F2 = F3 * F2
        R3 = 1.5
        F2 = F3 - F2
rsqrt_end:
        F1 = F1 * F2
        RTS (DB)
        F0 = PASS F1
        NOP

; fo_a1: a1 = (k - 1)/(k + 1) de la sección bilineal en f = 2^lf (F0 = lf),
; k = tan(pi·f/fs) por polinomio. Pisa además R4 e I4.
fo_a1:
        R1 = DM(k_log2_pi_fsi)
        CALL exp2f (DB)
        F0 = F0 + F1
        NOP
        R1 = 0.4
        F0 = MIN(F0, F1)           ; x
        F4 = F0 * F0               ; x²
        I4 = tan_c + 4
        R2 = DM(I4,M7)
        LCNTR = 4, DO fo_a1_tan UNTIL LCE
        F2 = F2 * F4
        R3 = DM(I4,M7)
fo_a1_tan:
        F2 = F2 + F3
        F2 = F0 * F2               ; k
        R1 = 1.0
        F4 = F2 - F1               ; num
        CALL recipf (DB)
        F0 = F2 + F1               ; den
        NOP
        RTS (DB)
        F0 = F4 * F0
        NOP

; tanh_e: x >= 0 en F0 -> F0 = tanh(x), F4 = 1 - tanh²(x), con
; e = 2^(-2·log2e·x). Pisa además R4, R8 e I4.
tanh_e:
        R1 = DM(k_m2log2e)
        CALL exp2f (DB)
        F0 = F1 * F0
        NOP
        R1 = 1.0
        F8 = F1 - F0               ; 1 - e
        R4 = 4.0
        F4 = F4 * F0               ; 4·e
        CALL recipf (DB)
        F0 = F1 + F0               ; d = 1 + e
        NOP
        F1 = F0 * F0               ; inv·inv
        F4 = F4 * F1
        RTS (DB)
        F0 = F8 * F0
        NOP

; leak: 1 - exp(-1/(tau·fs)) con tau = 2^ltau (F0 = ltau). Pisa I4.
leak:
        F0 = -F0
        R1 = DM(k_log2_fsi)
        CALL exp2f (DB)
        F0 = F0 - F1
        NOP
        R1 = DM(k_mlog2e)
        CALL exp2f (DB)
        F0 = F1 * F0
        NOP
        RTS (DB)
        R1 = 1.0
        F0 = F1 - F0

; clip_norm: x >= 0 en F0 -> F0 = T(x), F1 = L(x) de la tabla lineal de
; tanh y su integral. Pisa R2, R3, R4 e I4.
clip_norm:
        R1 = DM(k_clip_x)
        COMP(F0, F1)
        IF LT JUMP clip_in
        F0 = F0 - F1
        R1 = DM(clip_l + CLIP_N)
        RTS (DB)
        F1 = F1 + F0
        R0 = 1.0
clip_in:
        R1 = DM(k_inv_h)
        F0 = F0 * F1               ; y
        R1 = TRUNC F0              ; k
        F2 = FLOAT R1
        F0 = F0 - F2               ; d
        R2 = clip_t
        R2 = R2 + R1
        I4 = R2
        R2 = DM(I4,M6)             ; t0
        R3 = DM(I4,M5)             ; T[k+1]
        F3 = F3 - F2               ; dt
        F4 = F0 * F3
        F4 = F2 + F4               ; t
        R1 = DM(k_half_h)
        F3 = F1 * F3
        F3 = F3 * F0
        R1 = DM(k_clip_h)
        F2 = F1 * F2
        F3 = F3 + F2               ; q
        F3 = F0 * F3
        MODIFY(I4,CLIP_N)
        R1 = DM(I4,M5)             ; L[k]
        RTS (DB)
        F1 = F1 + F3
        F0 = PASS F4
