; Variante de prueba con las tablas finas (grilla completa del ajuste);
; ocupa también el espacio de Sound Clone 3 (sharc_patch.merge_slots).
; Fuzz Factory (modelo híbrido) en la casilla FX1: Sound Clone 4 (alg. 89).
;   python3 -B tools/fuzz_sharc_model.py --data effects/fuzz-factory/ff_data_fina.inc
;   python3 -B tools/build_firmware.py firmware.bin -o salida.bin --fuzz-fina
; Zonas de la casilla FX1 (docs/custom-effects.md): código de 48 bits, datos
; internos en 0xC0000 (estado y constantes) y SDRAM en 0x840000 (tablas).

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .equ CONST_BASE, 0xC0600
        .equ TABLE_BASE, 0x840000
        .include "ff_data_fina.inc"
        .include "ff_core.inc"
