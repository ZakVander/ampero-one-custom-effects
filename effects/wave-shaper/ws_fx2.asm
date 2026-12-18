; Wave shaper en la casilla FX2: Sound Clone 5 (FX2, alg. 90).
;   python3 -B tools/sharc_patch.py firmware.bin FX2 90 \
;       effects/wave-shaper/ws_fx2.asm -o salida.bin
; Mismas direcciones que el gate en FX2 (zonas de la casilla).

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .include "ws_core.inc"
