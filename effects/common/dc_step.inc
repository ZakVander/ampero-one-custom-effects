; DC HPF step: y = (v - dc_x) + R*dc_y. v comes in F1, y goes out in
; F2; uses R2, R4 and R12 and updates dc_x and dc_y.
; Shared by the asymmetric gate and the Wave Shaper (included by their core).
        R2 = DM(dc_x)
        F2 = F1 - F2
        R4 = DM(dc_y)
        R12 = 0.9985752701759338    ; R = 1 - 2*pi*10/44100 (same as the model)
        F4 = F4 * F12
        F2 = F2 + F4
        DM(dc_x) = R1
        DM(dc_y) = R2
