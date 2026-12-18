; Bazz Fuss en la casilla FX1: Sound Clone 2 (FX1, alg. 87).
;   python3 -B tools/bazz_sharc_model.py --data effects/bazz-fuss/bz_data.inc
;   python3 -B tools/sharc_patch.py firmware.bin FX1 87 \
;       effects/bazz-fuss/bz_fx1.asm -o salida.bin
; Zonas de la casilla FX1 (docs/custom-effects.md): código de 48 bits y
; datos internos en 0xC0000 (estado en el primer tramo, tablas desde TABLE_BASE)
; y las posiciones de los interruptores en la SDRAM.

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .equ TABLE_BASE, 0xC0000 + 0x300
        .equ SDRAM_BASE, 0x840000          ; SDRAM de la casilla (posiciones)
        .include "bz_data.inc"
        .include "bz_core.inc"
