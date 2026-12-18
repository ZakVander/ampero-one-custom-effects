; Gate asimétrico en la casilla FX2: reemplaza a Screamood (FX2, alg. 4;
; FX2 numera los algoritmos en otro orden que FX1).
;   python3 -B tools/sharc_patch.py firmware.bin FX2 4 \
;       effects/gate-asimetrico/gate_fx2.asm -o salida.bin
; Mismo desplazamiento dentro de la ventana que en FX1 (Screamood FX2 tiene
; la misma estructura que FX1 33, desplazada a la ventana de FX2).

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .include "gate_core.inc"
