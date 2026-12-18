; Paso del Pre-Lowpass (biquad de 2.º orden). Entra x en R12, sale en F0;
; usa R1, R2 y R4 y actualiza lp_x1, lp_x2, lp_y1 y lp_y2.
; Compartido por el gate asimétrico y el wave shaper (lo incluye su núcleo).
; Pre-Lowpass: acc = b0*x + b1*x1 + b2*x2 - a1*y1 - a2*y2 (en ese orden)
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
        R4 = DM(lp_x1)         ; desplaza el estado
        DM(lp_x2) = R4
        DM(lp_x1) = R12
        R4 = DM(lp_y1)
        DM(lp_y2) = R4
        DM(lp_y1) = R0
