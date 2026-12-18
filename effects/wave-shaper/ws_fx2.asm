; Wave Shaper in the FX2 block.
;   python3 -B tools/sharc_patch.py firmware.bin FX2 90 \
;       effects/wave-shaper/ws_fx2.asm -o output.bin
; Same addresses as the gate in FX2 (the block's areas).

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .include "ws_core.inc"
