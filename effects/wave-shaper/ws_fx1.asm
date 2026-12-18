; Wave shaper en la casilla FX1: Sound Clone 5 (FX1, alg. 90).
;   python3 -B tools/sharc_patch.py firmware.bin FX1 90 \
;       effects/wave-shaper/ws_fx1.asm -o salida.bin
; Mismas direcciones que el gate en FX1: las zonas de memoria son las de la
; casilla, no las del algoritmo (docs/sound-clone.md).

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .include "ws_core.inc"
