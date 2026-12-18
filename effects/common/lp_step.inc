; Pre-Lowpass step (2nd-order biquad). x comes in R12, goes out in F0;
; uses R1, R2 and R4 and updates lp_x1, lp_x2, lp_y1 and lp_y2.
; Shared by the asymmetric gate and the Wave Shaper (included by their core).
; Pre-Lowpass: acc = b0*x + b1*x1 + b2*x2 - a1*y1 - a2*y2 (in that order)
        R2 = DM(c_b0)
        F0 = F2 * F12
        R2 = DM(c_b1)
        R4 = DM(lp_x1)
        F1 = F2 * F4
        F0 = F0 + F1
        R2 = DM(c_b2)
        R4 = DM(lp_x2)
        F1 = F2 * F4
        F0 = F0 + F1
        R2 = DM(c_a1)
        R4 = DM(lp_y1)
        F1 = F2 * F4
        F0 = F0 - F1
        R2 = DM(c_a2)
        R4 = DM(lp_y2)
        F1 = F2 * F4
        F0 = F0 - F1
        R4 = DM(lp_x1)         ; shift the state
        DM(lp_x2) = R4
        DM(lp_x1) = R12
        R4 = DM(lp_y1)
        DM(lp_y2) = R4
        DM(lp_y1) = R0
