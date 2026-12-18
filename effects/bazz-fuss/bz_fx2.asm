; Bazz Fuss en la casilla FX2: Sound Clone 2 (FX2, alg. 87).
;   python3 -B tools/bazz_sharc_model.py --data effects/bazz-fuss/bz_data.inc
;   python3 -B tools/sharc_patch.py firmware.bin FX2 87 \
;       effects/bazz-fuss/bz_fx2.asm -o salida.bin
; Zonas de la casilla FX2 (docs/custom-effects.md): código de 48 bits y
; datos internos en 0xC1000 (estado en el primer tramo, tablas desde TABLE_BASE)
; y las posiciones de los interruptores en la SDRAM.

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .equ TABLE_BASE, 0xC1000 + 0x300
        .equ SDRAM_BASE, 0x860000          ; SDRAM de la casilla (posiciones)
        .include "bz_data.inc"
        .include "bz_core.inc"
