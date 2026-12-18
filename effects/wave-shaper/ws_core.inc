; Wave Shaper: code shared by FX1 and FX2.
; It is not assembled alone: it is included by ws_fx1.asm and ws_fx2.asm,
; which define the addresses of their block (CODE_BASE, PTRS_BASE,
; DATA_BASE). Design: description.md. Reference model:
; tools/wave_shaper_model.py; this code follows its SAME ORDER OF
; OPERATIONS to match bit for bit in the simulator (tests in
; tools/tests/test_effects.py).
;
; Controls (knobs 0-255):
;   0-4 Taps -> t = (v - 127) / 128 (v = 0 -> -1): output at x = -1, -0.5,
;               0, 0.5 and 1
;   5   Gain -> g = 1 + v * 4/255 (linear, from 1 to 5) and, at the output,
;               1/sqrt(g) (table comp_table.inc)
;   6   Pre-LP -> row of the gate's Pre-Lowpass table (1-20 kHz)
;
; x -> Pre-LP -> x g -> p(u) by Horner -> clip to [-1, 1] -> x 1/sqrt(g)
;   -> DC HPF
;
; process contract: the gate's (gate_core.inc). It only uses ABI scratch
; registers (R0-R2, R4, R8, R12, I4, I12); R4 and R8 are saved in memory
; while the block constants are computed.

        .code CODE_BASE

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
        DM(save_buf) = R4
        DM(save_n) = R8
        I4 = R12               ; params
        R1 = 127
        R2 = 0.0078125         ; 1/128
; Taps: t = (v - 127) * (1/128), with v = 0 taken as -1.
        R0 = DM(I4,M5)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap0) = R0
        R0 = DM(1,I4)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap1) = R0
        R0 = DM(2,I4)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap2) = R0
        R0 = DM(3,I4)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap3) = R0
        R0 = DM(4,I4)
        R0 = PASS R0
        IF EQ R0 = R0 - 1
        R0 = R0 - R1
        F0 = FLOAT R0
        F0 = F0 * F2
        DM(tap4) = R0
; Coefficients (see the model): F2 = d40, F4 = d31, F8 = s04, F12 = s13.
        R0 = DM(tap4)
        R1 = DM(tap0)
        F2 = F0 - F1
        F8 = F1 + F0
        R0 = DM(tap3)
        R1 = DM(tap1)
        F4 = F0 - F1
        F12 = F1 + F0
        R1 = 8.0
        F4 = F4 * F1           ; 8*d31
        R1 = 16.0
        F12 = F12 * F1         ; 16*s13
        R1 = 0.1666666716337204     ; 1/6 (same as the model)
        F0 = F4 - F2           ; c1 = (8*d31 - d40) / 6
        F0 = F0 * F1
        DM(c1) = R0
        R0 = 4.0
        F2 = F2 * F0           ; c3 = (4*d40 - 8*d31) / 6
        F2 = F2 - F4
        F2 = F2 * F1
        DM(c3) = R2
        R0 = DM(tap2)          ; c0 = t2
        DM(c0) = R0
        R2 = 30.0
        F2 = F0 * F2
        F4 = F12 - F8          ; c2 = (16*s13 - s04 - 30*t2) / 6
        F4 = F4 - F2
        F4 = F4 * F1
        DM(c2) = R4
        R2 = 24.0
        F2 = F0 * F2
        R4 = 4.0
        F8 = F8 * F4           ; c4 = (4*s04 - 16*s13 + 24*t2) / 6
        F8 = F8 - F12
        F8 = F8 + F2
        F8 = F8 * F1
        DM(c4) = R8
; Gain: g = v * (4/255) + 1.
        R0 = DM(5,I4)
        F0 = FLOAT R0
        R1 = 0.01568627543747425    ; 4/255 (same as the model)
        F0 = F0 * F1
        R1 = 1.0
        F0 = F0 + F1
        DM(gain) = R0
; Output compensation comp_table[v] (I4 stops pointing to params).
        R12 = DM(6,I4)         ; Pre-LP, for later
        R1 = DM(5,I4)
        R0 = comp_table
        R0 = R0 + R1
        I4 = R0
        NOP
        NOP
        R0 = DM(I4,M5)
        DM(out_gain) = R0
        R0 = PASS R12          ; Pre-LP: lp_table row + 5*value
        .include "../common/lp_row.inc"
        R4 = DM(save_buf)
        R8 = DM(save_n)
        I4 = R4                ; buffer
        R0 = PASS R8
        IF EQ JUMP done        ; empty block
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pares = ceil(n/2)

next_pair:
        R12 = DM(I4,M5)        ; x = x0
        .include "../common/lp_step.inc"
; Gain and polynomial by Horner: lp comes in F0, p(u) goes out in F0.
shape:
        R2 = DM(gain)
        F12 = F0 * F2          ; u = lp * g
        R0 = DM(c4)
        F0 = F0 * F12
        R2 = DM(c3)
        F0 = F0 + F2
        F0 = F0 * F12
        R2 = DM(c2)
        F0 = F0 + F2
        F0 = F0 * F12
        R2 = DM(c1)
        F0 = F0 + F2
        F0 = F0 * F12
        R2 = DM(c0)
        F0 = F0 + F2
        R2 = -1.0              ; clip to [-1, 1]
        F0 = MAX(F0, F2)
        R2 = 1.0
        F0 = MIN(F0, F2)
        R2 = DM(out_gain)          ; output compensation
        F1 = F0 * F2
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
save_buf: .zero 1              ; R4 and R8 while the constants are computed
save_n: .zero 1
tap0:   .zero 1                ; block taps
tap1:   .zero 1
tap2:   .zero 1
tap3:   .zero 1
tap4:   .zero 1
c0:     .zero 1                ; polynomial coefficients
c1:     .zero 1
c2:     .zero 1
c3:     .zero 1
c4:     .zero 1
gain:   .zero 1
out_gain: .zero 1            ; output compensation 1/sqrt(g)
c_b0:   .zero 1                ; Pre-Lowpass coefficient row
c_b1:   .zero 1
c_b2:   .zero 1
c_a1:   .zero 1
c_a2:   .zero 1

        .data DATA_BASE + 0x20
        .include "../asym-gate/lp_table.inc"
        .include "comp_table.inc"
