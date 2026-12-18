; Bazz Fuss in the FX1 block.
;   python3 -B tools/bazz_sharc_model.py --data effects/bazz-fuss/bz_data.inc
;   python3 -B tools/sharc_patch.py firmware.bin FX1 87 \
;       effects/bazz-fuss/bz_fx1.asm -o output.bin
; FX1 block areas (docs/custom-effects.md): 48-bit code and internal
; data at 0xC0000 (state in the first part, tables from TABLE_BASE)
; and the switch positions in SDRAM.

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .equ TABLE_BASE, 0xC0000 + 0x300
        .equ SDRAM_BASE, 0x840000          ; block SDRAM (positions)
        .include "bz_data.inc"
        .include "bz_core.inc"
