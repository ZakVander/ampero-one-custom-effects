; Fuzz Factory: math subroutines (included by ff_core.inc).
; Each one is the function of the same name in tools/fuzz_sharc_model.py
; with the SAME ORDER OF OPERATIONS. Convention: argument in F0, result in
; F0; they only clobber R0-R3, except where noted.

; Degree-6 Horner of the table at I4 (c0..c6) evaluated at F0: F2 = p.
; Clobbers R3 and I4.
horner6:
        MODIFY(I4,6)
        R2 = DM(I4,M7)             ; c6
        LCNTR = 6, DO horner6_end UNTIL LCE
        F2 = F2 * F0
        R3 = DM(I4,M7)
horner6_end:
        F2 = F2 + F3
        RTS

; log2f: x > 0 normal. log2 = e + t·p(t), with m = 1 + t the mantissa.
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

; exp2f: 2^y with y clipped to [-125, 126]; 2^n is added to the exponent.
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

; recipf: 1/x for x > 0 (magic seed and 3 Newton steps).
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

; rsqrtf: 1/sqrt(x) for x >= 1 (magic seed and 3 Newton steps).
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

; fo_a1: a1 = (k - 1)/(k + 1) of the bilinear section at f = 2^lf (F0 = lf),
; k = tan(pi·f/fs) by polynomial. Also clobbers R4 and I4.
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

; tanh_e: x >= 0 in F0 -> F0 = tanh(x), F4 = 1 - tanh²(x), with
; e = 2^(-2·log2e·x). Also clobbers R4, R8 and I4.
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

; leak: 1 - exp(-1/(tau·fs)) with tau = 2^ltau (F0 = ltau). Clobbers I4.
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

; clip_norm: x >= 0 in F0 -> F0 = T(x), F1 = L(x) from the linear table of
; tanh and its integral. Clobbers R2, R3, R4 and I4.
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
