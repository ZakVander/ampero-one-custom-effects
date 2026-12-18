; Variante de prueba con las tablas finas (grilla completa del ajuste);
; ocupa también el espacio de Sound Clone 3 (sharc_patch.merge_slots).
; Fuzz Factory (modelo híbrido) en la casilla FX2: Sound Clone 4 (alg. 89).
; Mismo código que ff_fx1.asm con las zonas de FX2 (docs/custom-effects.md).

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .equ CONST_BASE, 0xC1600
        .equ TABLE_BASE, 0x860000
        .include "ff_data_fina.inc"
        .include "ff_core.inc"
