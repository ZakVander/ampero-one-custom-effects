; Asymmetric gate in the FX2 block (first version: replaced Screamood, FX2
; alg. 4; FX2 numbers its algorithms in a different order from FX1).
;   python3 -B tools/sharc_patch.py firmware.bin FX2 4 \
;       effects/asym-gate/gate_fx2.asm -o output.bin
; Same offset inside the window as in FX1 (Screamood FX2 has the same
; structure as FX1 33, shifted to the FX2 window).

        .equ CODE_BASE, 0xAD7B7
        .equ PTRS_BASE, 0xB4000
        .equ DATA_BASE, 0xC1000
        .include "gate_core.inc"
