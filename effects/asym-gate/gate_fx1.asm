; Asymmetric gate in the FX1 block (first version: replaced Screamood, FX1 alg. 33).
;   python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
;       effects/asym-gate/gate_fx1.asm -o output.bin
; Addresses of the block (area table of the base program, 0x985F8) and of
; Screamood's own code in FX1.

        .equ CODE_BASE, 0xAC262
        .equ PTRS_BASE, 0xB2000
        .equ DATA_BASE, 0xC0000
        .include "gate_core.inc"
