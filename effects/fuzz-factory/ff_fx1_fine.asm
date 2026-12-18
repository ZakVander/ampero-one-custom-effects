; Test variant with the fine tables (full fitting grid);
; also takes Sound Clone 3's space (sharc_patch.merge_slots).
; Fuzz Factory (hybrid model) in the FX1 block.
;   python3 -B tools/fuzz_sharc_model.py --data effects/fuzz-factory/ff_data_fine.inc
;   python3 -B tools/build_firmware.py firmware.bin -o output.bin --fuzz-fine
; FX1 block areas (docs/custom-effects.md): 48-bit code, internal data
; at 0xC0000 (state and constants) and SDRAM at 0x840000 (tables).

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .equ CONST_BASE, 0xC0600
        .equ TABLE_BASE, 0x840000
        .include "ff_data_fine.inc"
        .include "ff_core.inc"
