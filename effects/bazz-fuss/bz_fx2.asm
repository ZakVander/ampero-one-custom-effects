; Bazz Fuss in the FX2 block.
;   python3 -B tools/bazz_sharc_model.py --data effects/bazz-fuss/bz_data.inc
;   python3 -B tools/sharc_patch.py firmware.bin FX2 87 \
;       effects/bazz-fuss/bz_fx2.asm -o output.bin
; FX2 block areas (docs/custom-effects.md): 48-bit code and internal
; data at 0xC1000 (state in the first part, tables from TABLE_BASE)
; and the switch positions in SDRAM.

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .equ TABLE_BASE, 0xC1000 + 0x300
        .equ SDRAM_BASE, 0x860000          ; block SDRAM (positions)
        .include "bz_data.inc"
        .include "bz_core.inc"
