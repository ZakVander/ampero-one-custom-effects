; Tone Bender MK III (4x, reduced circuit) in the FX1 block.
;   python3 -B tools/tb4_sharc_model.py --data effects/tone-bender-4x/tb4_data.inc
;   python3 -B tools/sharc_patch.py firmware.bin FX1 88 \
;       effects/tone-bender-4x/tb4_fx1.asm -o output.bin
; FX1 block areas (docs/custom-effects.md): 48-bit code, internal data
; at 0xC0000 (state and temporaries in the first part, coefficients and
; constants from DATA_TABLES) and the knob tables in SDRAM; the Q3 base
; tables at TAB_BASE.

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .equ DATA_TABLES, 0xC0000 + 0x300
        .equ TAB_BASE, 0xC0000 + 0x680      ; base tables (2 x 1024)
        .equ TABLE_BASE, 0x840000          ; block SDRAM
        .include "tb4_data.inc"
        .include "tb4_core.inc"
