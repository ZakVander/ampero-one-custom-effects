; Tone Bender MK III (8x reference) in the FX2 block.
;   python3 -B tools/tb_sharc_model.py --data effects/tone-bender/tb_data.inc
;   python3 -B tools/sharc_patch.py firmware.bin FX2 88 \
;       effects/tone-bender/tb_fx2.asm -o output.bin
; FX2 block areas (docs/custom-effects.md): 48-bit code, internal data
; at 0xC1000 (state and temporaries in the first part, coefficients and
; constants from DATA_TABLES) and the knob tables in SDRAM.

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .equ DATA_TABLES, 0xC1000 + 0x300
        .equ TABLE_BASE, 0x860000          ; block SDRAM
        .include "tb_data.inc"
        .include "tb_core.inc"
