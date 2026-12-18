; Gate asimétrico en la casilla FX1: reemplaza a Screamood (FX1, alg. 33).
;   python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
;       effects/gate-asimetrico/gate_fx1.asm -o salida.bin
; Direcciones de la casilla (tabla de zonas del programa base, 0x985F8) y
; del código propio de Screamood en FX1.

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .include "gate_core.inc"
