; Tone Bender MK III (4x, circuito reducido) en la casilla FX1: Sound Clone 3 (FX1, alg. 88).
;   python3 -B tools/tb4_sharc_model.py --data effects/tone-bender-4x/tb4_data.inc
;   python3 -B tools/sharc_patch.py firmware.bin FX1 88 \
;       effects/tone-bender-4x/tb4_fx1.asm -o salida.bin
; Zonas de la casilla FX1 (docs/custom-effects.md): código de 48 bits,
; datos internos en 0xC0000 (estado y temporales en el primer tramo,
; coeficientes y constantes desde DATA_TABLES) y las tablas de las
; perillas en la SDRAM; las tablas de la base de Q3 en TAB_BASE.

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .equ DATA_TABLES, 0xC0000 + 0x300
        .equ TAB_BASE, 0xC0000 + 0x680      ; tablas de la base (2 x 1024)
        .equ TABLE_BASE, 0x840000          ; SDRAM de la casilla
        .include "tb4_data.inc"
        .include "tb4_core.inc"
