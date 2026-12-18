; Test variant with the fine tables (full fitting grid);
; also takes Sound Clone 3's space (sharc_patch.merge_slots).
; Fuzz Factory (hybrid model) in the FX2 block.
; Same code as ff_fx1.asm with the FX2 areas (docs/custom-effects.md).

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .equ CONST_BASE, 0xC1600
        .equ TABLE_BASE, 0x860000
        .include "ff_data_fine.inc"
        .include "ff_core.inc"
