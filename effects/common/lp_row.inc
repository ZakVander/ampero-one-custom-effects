; Elige la fila de lp_table (R0 = valor 0-255 de la perilla) y copia sus
; coeficientes a c_b0..c_a2. Deja I4 apuntando a la fila: va al final del
; cálculo de constantes. Usa R0, R1 e I4.
; Compartido por el gate asimétrico y el wave shaper (lo incluye su núcleo).
        R1 = R0 + R0
        R1 = R1 + R1
        R1 = R1 + R0
        R0 = lp_table
        R0 = R0 + R1
        I4 = R0
        NOP
        NOP
        R0 = DM(I4,M5)         ; copia la fila: b0, b1, b2, a1, a2
        DM(c_b0) = R0
        R0 = DM(1,I4)
        DM(c_b1) = R0
        R0 = DM(2,I4)
        DM(c_b2) = R0
        R0 = DM(3,I4)
        DM(c_a1) = R0
        R0 = DM(4,I4)
        DM(c_a2) = R0
