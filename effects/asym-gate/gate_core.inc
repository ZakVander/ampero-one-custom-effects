; Asymmetric gate: code shared by FX1 and FX2.
; It is not assembled alone: it is included by gate_fx1.asm and
; gate_fx2.asm, which define the addresses of their block (CODE_BASE,
; PTRS_BASE, DATA_BASE). Design: description.md. Reference model:
; tools/gate_model.py; this code follows its SAME ORDER OF OPERATIONS to
; match bit for bit in the simulator (tools/sharc_sim.py, tests in
; tools/tests/test_effects.py).
;
; Controls (Screamood's; knobs 0-255, switches 0 / not 0):
;   Gain   -> th_1 = p^3         Fat -> Octave up: Off = gate, On = octave
;   Tone   -> th_2 = -p^3        Air -> Aggressive
;   Volume -> row of the Pre-Lowpass table (lp_table.inc)
;
; process contract (see effects/gain/gain.asm): R4 = buffer of floats in
; pairs (x0 is read and both positions are written), R8 = n samples,
; R12 = params, DM(2,I6) = pointer to the on flag. It only uses ABI
; scratch registers (R0-R2, R4, R8, R12, I4, I12); the state and the block
; constants live in memory. Between each write of I4 and its first use
; there are at least two instructions.

        .code CODE_BASE        ; where Screamood's own code starts

; init(params): state at zero and effect "off in the previous block".
init:
        R0 = 0
        DM(lp_x1) = R0
        DM(lp_x2) = R0
        DM(lp_y1) = R0
        DM(lp_y2) = R0
        DM(dc_x) = R0
        DM(dc_y) = R0
        DM(was_on) = R0
init_done:
        I12 = DM(M7,I6)        ; return like the base program
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; process(buffer, n, params, ?, active*, ...)
process:
        R2 = DM(2,I6)          ; pointer to the on flag
        I4 = R2
        R0 = 0
        NOP
        R2 = DM(I4,M5)         ; *active
        R2 = PASS R2
        IF NE JUMP enabled
        DM(was_on) = R0        ; off: do not touch the buffer
        JUMP done

enabled:                       ; when going from off to on, clear
        R2 = DM(was_on)
        R2 = PASS R2
        IF NE JUMP params
        DM(lp_x1) = R0
        DM(lp_x2) = R0
        DM(lp_y1) = R0
        DM(lp_y2) = R0
        DM(dc_x) = R0
        DM(dc_y) = R0
        R2 = 1
        DM(was_on) = R2

params:                        ; block constants
        I4 = R12               ; params
        R1 = 0.003921568859368563   ; 1/255 (same as the model)
        NOP
        R0 = DM(I4,M5)         ; Gain -> th_1 = (p*p)*p
        F0 = FLOAT R0
        F0 = F0 * F1
        F2 = F0 * F0
        F0 = F2 * F0
        DM(th1) = R0
        DM(sub1) = R0
        R0 = DM(1,I4)          ; Tone -> th_2 = (p*p)*p
        F0 = FLOAT R0
        F0 = F0 * F1
        F2 = F0 * F0
        F0 = F2 * F0
        DM(sub2) = R0
        F0 = -F0
        DM(nth2) = R0          ; compared with -th_2
        R2 = DM(4,I4)          ; Air: Aggressive On -> not subtracted
        R2 = PASS R2
        IF EQ JUMP octave
        R0 = 0
        DM(sub1) = R0
        DM(sub2) = R0
octave:
        R2 = 1.0               ; Fat: Octave up On -> the lower branch
        R0 = DM(3,I4)          ; is inverted
        R0 = PASS R0
        IF NE F2 = -F2
        DM(sign) = R2
        R0 = DM(2,I4)          ; Volume -> lp_table row + 5*value
        .include "../common/lp_row.inc"
        I4 = R4                ; buffer
        R0 = PASS R8
        IF EQ JUMP done        ; empty block
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pares = ceil(n/2)

next_pair:
        R12 = DM(I4,M5)        ; x = x0
        .include "../common/lp_step.inc"
; Split by thresholds: upper if lp > th_1, lower if lp < -th_2, otherwise
; 0. Both candidates are always computed. lp comes in F0 and the result
; goes out in F1 (the split and dc_block labels delimit the piece so it
; can be tested alone in the simulator).
split:
        R1 = DM(sub1)
        F1 = F0 - F1           ; superior: lp - sub1
        R2 = DM(sub2)
        F2 = F0 + F2           ; lower: (lp + sub2) * sign
        R4 = DM(sign)
        F2 = F2 * F4
        R12 = 0
        R4 = DM(nth2)
        COMP(F0, F4)
        IF GE F2 = PASS F12    ; not below -th_2: 0
        R4 = DM(th1)
        COMP(F0, F4)
        IF LE F1 = PASS F2     ; not above th_1
; DC HPF (v comes in F1, y goes out in R2)
dc_block:
        .include "../common/dc_step.inc"
        DM(I4,M5) = R2         ; writes both positions of the pair
        DM(1,I4) = R2
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP next_pair

done:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; Internal data area of the block: entry pointers and 14 zero words, like
; in all the original modules.
        .data PTRS_BASE
        .word init, process
        .zero 14

; Module data (the block's 0x1000-word area).
        .data DATA_BASE
lp_x1:  .zero 1                ; Pre-Lowpass state
lp_x2:  .zero 1
lp_y1:  .zero 1
lp_y2:  .zero 1
dc_x:   .zero 1                ; DC HPF state
dc_y:   .zero 1
was_on: .zero 1                ; on flag of the previous block
th1:    .zero 1                ; block constants
nth2:   .zero 1
sub1:   .zero 1
sub2:   .zero 1
sign:   .zero 1
c_b0:   .zero 1                ; chosen coefficient row
c_b1:   .zero 1
c_b2:   .zero 1
c_a1:   .zero 1
c_a2:   .zero 1

        .data DATA_BASE + 0x20
        .include "lp_table.inc"
