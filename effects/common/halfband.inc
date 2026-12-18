; Half-band filters by 2 (up and down) with descriptors in memory. Copy of
; the Fuzz Factory routines (ff_sample.inc);
; model: tools/sharc_halfband.py (HalfbandUp/HalfbandDown), SAME ORDER OF
; OPERATIONS. They clobber R0-R4, R8 and I0-I2; I5 = descriptor.
;
; Upsampling descriptor: pos, M, buf, coef, pairs, delay. The downsampling
; one adds pos_a, La, buf_a (history of phase a). Double histories (written
; at pos and at pos + M) so they can be read without modulo.

; hb_up: interpolator by 2 of the half-band filter of descriptor I5 (pos, M,
; buf, coef, pairs, delay). F0 = v -> F0 = output a, F1 = output b.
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
        R4 = DM(I2,M5)             ; center coefficient
        R1 = DM(0,I5)
        R2 = DM(5,I5)
        R3 = DM(2,I5)
        R3 = R3 + R1
        R3 = R3 + R2
        I0 = R3
        R1 = DM(I0,M5)             ; h[delay]
        RTS (DB)
        F1 = F4 * F1
        F0 = PASS F8

; hb_down: decimator by 2 of descriptor I5 (the 6 fields of hb_up and then
; pos_a, La, buf_a). F0 = a, F1 = b (a first) -> F0 = output.
hb_down:
        R2 = DM(6,I5)              ; history of a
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
        R0 = PASS R1               ; b goes in as in hb_up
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
        R4 = DM(I2,M5)             ; center coefficient
        R1 = DM(6,I5)
        R2 = DM(5,I5)
        R3 = DM(8,I5)
        R3 = R3 + R1
        R3 = R3 + R2
        I0 = R3
        R1 = DM(I0,M5)             ; a[delay]
        F1 = F4 * F1
        RTS (DB)
        F0 = F8 + F1
        NOP

