; Wave Shaper in the FX1 block.
;   python3 -B tools/sharc_patch.py firmware.bin FX1 90 \
;       effects/wave-shaper/ws_fx1.asm -o output.bin
; Same addresses as the gate in FX1: the memory areas belong to the
; block, not to the algorithm (docs/sound-clone.md).

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .include "ws_core.inc"
