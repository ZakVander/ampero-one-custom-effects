; Chooses the lp_table row (R0 = knob value 0-255) and copies its
; coefficients to c_b0..c_a2. Leaves I4 pointing to the row: goes at the end
; of the constant computation. Uses R0, R1 and I4.
; Shared by the asymmetric gate and the Wave Shaper (included by their core).
        R1 = R0 + R0
        R1 = R1 + R1
        R1 = R1 + R0
        R0 = lp_table
        R0 = R0 + R1
        I4 = R0
        NOP
        NOP
        R0 = DM(I4,M5)         ; copies the row: b0, b1, b2, a1, a2
        DM(c_b0) = R0
        R0 = DM(1,I4)
        DM(c_b1) = R0
        R0 = DM(2,I4)
        DM(c_b2) = R0
        R0 = DM(3,I4)
        DM(c_a1) = R0
        R0 = DM(4,I4)
        DM(c_a2) = R0
