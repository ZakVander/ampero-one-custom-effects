; Paso del HPF de DC: y = (v - dc_x) + R*dc_y. Entra v en F1, sale y en
; F2; usa R2, R4 y R12 y actualiza dc_x y dc_y.
; Compartido por el gate asimétrico y el wave shaper (lo incluye su núcleo).
        R2 = DM(dc_x)
        F2 = F1 - F2
        R4 = DM(dc_y)
        R12 = 0.9985752701759338    ; R = 1 - 2*pi*10/44100 (igual que el modelo)
        F4 = F4 * F12
        F2 = F2 + F4
        DM(dc_x) = R1
        DM(dc_y) = R2
