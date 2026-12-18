; Tone Bender MK III (4x, circuito reducido) en la casilla FX2: Sound Clone 3 (FX2, alg. 88).
;   python3 -B tools/tb4_sharc_model.py --data effects/tone-bender-4x/tb4_data.inc
;   python3 -B tools/sharc_patch.py firmware.bin FX2 88 \
;       effects/tone-bender-4x/tb4_fx2.asm -o salida.bin
; Zonas de la casilla FX2 (docs/custom-effects.md): código de 48 bits,
; datos internos en 0xC1000 (estado y temporales en el primer tramo,
; coeficientes y constantes desde DATA_TABLES) y las tablas de las
; perillas en la SDRAM; las tablas de la base de Q3 en TAB_BASE.

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .equ DATA_TABLES, 0xC1000 + 0x300
        .equ TAB_BASE, 0xC1000 + 0x680      ; tablas de la base (2 x 1024)
        .equ TABLE_BASE, 0x860000          ; SDRAM de la casilla
        .include "tb4_data.inc"
        .include "tb4_core.inc"
