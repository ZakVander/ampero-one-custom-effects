; Leslie (rotary speaker) in the FX3 block, in place of Dirty Octa (28).
;   python3 -B tools/leslie_model.py data effects/leslie/leslie_data.inc
; Design and reference: tools/leslie_model.py (class Leslie): this code
; follows its SAME ORDER OF OPERATIONS; tools/tests/test_leslie_asm.py
; compares them in the simulator. A port of setBfree's b_whirl (GPLv2+).
;
; Made for a guitar after an amp: stopped, it sounds like the input
; (see CROSSOVER in the model).
;
; Knobs (0-255): Speed, Ramp, Balance, Depth, Drive, Level, Width, Mix,
; Tone (P_*). Output in stereo: x0 left, x1 right (FX3 is stereo: Twirl P
; writes different values to the two positions of each pair).
;
; process contract (as the other modules): R4 = buffer in pairs (x0 is
; read), R8 = n words (ceil(n/2) pairs), R12 = params, DM(2,I6) = pointer
; to the on flag. Saves the non-scratch registers it uses in memory.
;
; FX3 areas (docs/custom-effects.md): 48-bit code from 0xB1560 (0xAA0
; words; the first 7 are the module's header), internal data at 0xBA000
; (the two entry pointers), data 2 at 0xC5000 (0x1000 words: constants,
; state, the tables of this Depth and the four output buffers) and SDRAM
; at 0x886000 (the constant tables, read per block).

        .equ CODE_BASE, 0xB1570
        .equ PTRS_BASE, 0xBA000
        .equ CONST_BASE, 0xC5000
        .equ STATE_BASE, 0xC5040       ; the state (72 words)
        .equ W_BASE, 0xC5090           ; 257 rows of 5 weights
        .equ HD_BASE, 0xC5595          ; 257 distances of the horn
        .equ DD_BASE, 0xC569A          ; 257 distances of the drum
        .equ BUF_BASE, 0xC579F         ; HL, HR, DL, DR: 512 words each
        .equ TABLE_BASE, 0x886000
        .include "leslie_data.inc"
        .equ B_HL, BUF_BASE
        .equ B_HR, BUF_BASE + 512
        .equ B_DL, BUF_BASE + 1024
        .equ B_DR, BUF_BASE + 1536

        .code CODE_BASE

; init(params): signal state at rest, rotors at the speed of the knob and
; the tables of Depth made in the first block.
init:
        DM(sv_i0) = I0                 ; reset_state uses I0
        CALL reset_state
        I4 = R4
        R0 = -1
        DM(s_depth) = R0
        R0 = DM(P_SPEED,I4)
        R1 = t_speed
        R0 = R0 + R1
        I4 = R0
        R0 = DM(c_misc + M_DRUM_RATIO)
        F1 = DM(I4,M5)
        DM(s_hinc) = F1
        F1 = F1 * F0
        DM(s_dinc) = F1
        R0 = 0
        DM(was_on) = R0
        I0 = DM(sv_i0)
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; reset_state: buffers, histories and filters at zero, the rotors facing
; the microphone (Leslie.reset). Clobbers R0, I0.
reset_state:
        I0 = st_first
        R0 = 0
        LCNTR = st_last - st_first, DO rs_a UNTIL LCE
rs_a:
        DM(I0,M6) = R0
        I0 = BUF_BASE
        LCNTR = 2048, DO rs_b UNTIL LCE
rs_b:
        DM(I0,M6) = R0
        R0 = DM(c_misc + M_HALF)
        DM(s_hang) = R0
        RTS (DB)
        DM(s_dang) = R0
        NOP

; blend: the tables of Depth R0 (0-255) in data 2 (Leslie.blend).
; Clobbers R0-R2, I0, I1, I4.
blend:
        DM(s_depth) = R0
        F0 = FLOAT R0
        R1 = DM(c_misc + M_INV255)
        F0 = F0 * F1                   ; depth
        I4 = t_rad
        I0 = W_BASE
        LCNTR = WDS, DO bl_row UNTIL LCE
        I1 = c_rmean
        LCNTR = 5, DO bl_w UNTIL LCE
        F1 = DM(I4,M6)
        F2 = DM(I1,M6)
        F1 = F1 - F2
        F1 = F0 * F1
        F1 = F2 + F1
bl_w:
        DM(I0,M6) = F1
        NOP
bl_row:
        NOP
        I4 = W_BASE                    ; last row = first row
        LCNTR = 5, DO bl_last UNTIL LCE
        F1 = DM(I4,M6)
bl_last:
        DM(I0,M6) = F1
        I4 = t_hn
        I0 = HD_BASE
        R2 = DM(c_hmean)
        CALL blend_line
        I4 = t_dr
        I0 = DD_BASE
        R2 = DM(c_dmean)
; blend_line: I0[k] = F2 + F0 (I4[k] - F2), 256 values and I0[256] = I0[0].
blend_line:
        LCNTR = WDS, DO bln UNTIL LCE
        F1 = DM(I4,M6)
        F1 = F1 - F2
        F1 = F0 * F1
        F1 = F2 + F1
bln:
        DM(I0,M6) = F1
        F1 = DM(-WDS,I0)
        RTS (DB)
        DM(I0,M5) = F1
        NOP

; rotor: F0 = speed (turns per sample) one block nearer to target F1;
; F2/F3 = N/(FS tau) going up/down, F9 = factor of Ramp (Leslie.rotor).
; Clobbers F2-F7.
rotor:
        F4 = F1 - F0
        IF LE F2 = PASS F3             ; target <= speed: going down
        F2 = F2 * F9                   ; y
        F5 = F2 * F2
        F6 = F5 * F2
        R7 = DM(c_misc + M_HALF)
        F5 = F5 * F7
        R7 = DM(c_misc + M_SIXTH)
        F6 = F6 * F7
        F2 = F2 - F5
        F2 = F2 + F6                   ; 1 - exp(-y)
        F4 = F2 * F4
        F0 = F0 + F4
        F4 = F1 - F0
        F4 = ABS F4
        R5 = DM(c_misc + M_SNAP)
        COMP(F4, F5)
        IF LT F0 = PASS F1
        RTS

; process(buffer, n, params, ?, active*, ...)
process:
        DM(sv_r3) = R3
        DM(sv_r5) = R5
        DM(sv_r6) = R6
        DM(sv_r7) = R7
        DM(sv_r9) = R9
        DM(sv_r10) = R10
        DM(sv_r11) = R11
        DM(sv_r13) = R13
        DM(sv_r14) = R14
        DM(sv_r15) = R15
        DM(sv_i0) = I0
        DM(sv_i1) = I1
        DM(sv_i2) = I2
        DM(sv_i3) = I3
        DM(sv_i5) = I5
        R2 = DM(2,I6)                  ; pointer to the on flag
        I4 = R2
        R0 = 0
        NOP
        R2 = DM(I4,M5)
        R2 = PASS R2
        IF NE JUMP enabled
        DM(was_on) = R0                ; off: do not touch the buffer
        JUMP done

enabled:                               ; from off to on: rest
        R2 = DM(was_on)
        R2 = PASS R2
        IF NE JUMP knobs
        CALL reset_state
        R2 = 1
        DM(was_on) = R2

knobs:
        DM(t_buf) = R4
        DM(t_words) = R8
        I5 = R12
        NOP
        R0 = DM(P_DEPTH,I5)
        R1 = DM(s_depth)
        R1 = R0 - R1
        IF NE CALL blend
; Rotors.
        R0 = DM(P_SPEED,I5)
        R1 = t_speed
        R0 = R0 + R1
        I4 = R0
        R0 = DM(P_RAMP,I5)
        R1 = t_ramp
        R0 = R0 + R1
        F13 = DM(I4,M5)                ; target of the horn
        I4 = R0
        NOP
        F9 = DM(I4,M5)                 ; factor of Ramp
        F0 = DM(s_hinc)
        F1 = PASS F13
        F2 = DM(c_kramp)
        F3 = DM(c_kramp + 1)
        CALL rotor
        DM(s_hinc) = F0
        R1 = DM(c_misc + M_DRUM_RATIO)
        F1 = F13 * F1
        F0 = DM(s_dinc)
        F2 = DM(c_kramp + 2)
        F3 = DM(c_kramp + 3)
        CALL rotor
        DM(s_dinc) = F0
; Constants of this block.
        R0 = DM(P_DRIVE,I5)
        F1 = FLOAT R0
        R2 = DM(c_misc + M_DRIVE_K)
        F2 = F2 * F1
        F2 = F2 * F1
        R3 = DM(c_misc + M_ONE)
        F2 = F3 + F2
        DM(s_g) = F2                   ; 1 + K d d
        R1 = t_drive
        R0 = R0 + R1
        I4 = R0
        NOP
        F2 = DM(I4,M5)
        DM(s_comp) = F2
        R0 = DM(P_LEVEL,I5)
        F0 = FLOAT R0
        F0 = F0 * F0
        R1 = DM(c_misc + M_INV16384)
        F0 = F0 * F1                   ; level
        R1 = DM(P_WIDTH,I5)
        F1 = FLOAT R1
        R2 = DM(c_misc + M_INV255)
        F1 = F1 * F2                   ; width
        R3 = DM(P_MIX,I5)
        F3 = FLOAT R3
        F3 = F3 * F2                   ; mix
        F3 = F0 * F3                   ; wet
        R4 = DM(c_misc + M_ONE)
        R5 = DM(c_misc + M_HALF)
        F6 = F4 + F1
        F6 = F3 * F6
        F6 = F6 * F5
        DM(s_ca) = F6
        F6 = F4 - F1
        F6 = F3 * F6
        F6 = F6 * F5
        DM(s_cb) = F6
        F6 = F0 - F3
        DM(s_cd) = F6
        R0 = DM(P_TONE,I5)
        R1 = 128
        R0 = R0 - R1
        F0 = FLOAT R0
        R1 = DM(c_misc + M_INV128)
        F0 = F0 * F1
        DM(s_tonek) = F0
        R0 = DM(P_BALANCE,I5)
        F2 = FLOAT R0
        F2 = F2 * F1
        F2 = MIN(F2, F4)
        DM(s_hg) = F2
        R1 = 255
        R0 = R1 - R0
        F2 = FLOAT R0
        R1 = DM(c_misc + M_INV127)
        F2 = F2 * F1
        F2 = MIN(F2, F4)
        DM(s_dg) = F2
; Pairs.
        R8 = DM(t_words)
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1
        R8 = PASS R8
        IF EQ JUMP done
        DM(t_pairs) = R8
next_pair:
        CALL sample
        R8 = DM(t_pairs)
        R8 = R8 - 1
        DM(t_pairs) = R8
        IF NE JUMP next_pair

done:
        R3 = DM(sv_r3)
        R5 = DM(sv_r5)
        R6 = DM(sv_r6)
        R7 = DM(sv_r7)
        R9 = DM(sv_r9)
        R10 = DM(sv_r10)
        R11 = DM(sv_r11)
        R13 = DM(sv_r13)
        R14 = DM(sv_r14)
        R15 = DM(sv_r15)
        I0 = DM(sv_i0)
        I1 = DM(sv_i1)
        I2 = DM(sv_i2)
        I3 = DM(sv_i3)
        I5 = DM(sv_i5)
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; biquad: F0 = filter (coefficients at I1: a1, a2, b0, b1, b2; state at
; I2: w1, w2) of F0, as b_whirl's eq_iir. Clobbers F1-F5.
biquad:
        F1 = DM(0,I1)
        F2 = DM(0,I2)
        F3 = F1 * F2
        F0 = F0 - F3
        F1 = DM(1,I1)
        F4 = DM(1,I2)
        F3 = F1 * F4
        F0 = F0 - F3                   ; t
        F1 = DM(2,I1)
        F3 = F1 * F0
        F1 = DM(3,I1)
        F5 = F1 * F2
        F3 = F3 + F5
        F1 = DM(4,I1)
        F5 = F1 * F4
        F3 = F3 + F5
        DM(1,I2) = F2
        DM(0,I2) = F0
        RTS (DB)
        F0 = PASS F3
        NOP

; place: F0 = position in the tables (below WDS) of the angle F8 (turns,
; below 2). F11 = WDS. Clobbers F1.
place:
        F0 = F8 * F11
        F1 = F0 - F11
        RTS (DB)
        IF GE F0 = PASS F1
        NOP

; write_tap: x F7 at the delay of the distance (table R14, position F0)
; plus F10 in the buffer R15 (Leslie.write). Clobbers R1-R6, I4.
write_tap:
        R4 = TRUNC F0
        F5 = FLOAT R4
        F5 = F0 - F5
        R4 = R4 + R14
        I4 = R4
        NOP
        F1 = DM(I4,M6)
        F2 = DM(I4,M5)
        F2 = F2 - F1
        F2 = F5 * F2
        F1 = F1 + F2                   ; distance
        F1 = F10 + F1
        R3 = DM(s_pos)
        F3 = FLOAT R3
        F1 = F1 + F3                   ; t
        R4 = TRUNC F1
        F3 = FLOAT R4
        F3 = F1 - F3
        F3 = F7 * F3                   ; q
        F2 = F7 - F3                   ; x - q
        R5 = WBS_MASK
        R6 = R4 AND R5
        R6 = R6 + R15
        I4 = R6
        R4 = R4 + 1
        R6 = R4 AND R5
        F1 = DM(I4,M5)
        F1 = F1 + F2
        DM(I4,M5) = F1
        R6 = R6 + R15
        I4 = R6
        NOP
        F1 = DM(I4,M5)
        F1 = F1 + F3
        RTS (DB)
        DM(I4,M5) = F1
        NOP

; horn_tap: the path of the horn from angle F8 with the pattern mirrored if
; R9 is not 0, the input and its past at I0 (5 words), spacing F10, buffer
; R15 (Leslie.horn). Clobbers R0-R7, I4.
horn_tap:
        CALL place
        R3 = DM(c_misc + M_FWDS1)
        F3 = F3 - F0
        F2 = PASS F0
        R9 = PASS R9
        IF NE F2 = PASS F3             ; mirrored: WDS - 1 - h
        F4 = F2 + F11
        F2 = PASS F2
        IF LT F2 = PASS F4
        R4 = TRUNC F2
        F5 = FLOAT R4
        F5 = F2 - F5                   ; f
        R6 = LSHIFT R4 BY 2
        R4 = R6 + R4                   ; 5 k
        R6 = W_BASE
        R4 = R4 + R6
        I4 = R4
        F7 = F7 - F7                   ; xa
        LCNTR = 5, DO ht_w UNTIL LCE
        F1 = DM(I4,M6)                 ; lo
        F2 = DM(4,I4)                  ; hi
        F2 = F2 - F1
        F2 = F5 * F2
        F1 = F1 + F2
        F3 = DM(I0,M6)
        F1 = F1 * F3
ht_w:
        F7 = F7 + F1
        MODIFY(I0,-5)
        R14 = HD_BASE
        JUMP write_tap

; sample: one pair at t_buf (advances t_buf).
sample:
        I3 = DM(t_buf)
        R11 = DM(c_misc + M_FWDS)
        F12 = DM(I3,M5)                ; dry
        R0 = DM(s_g)
        F0 = F0 * F12                  ; u
        R1 = DM(c_misc + M_CLIP)
        F0 = MIN(F0, F1)
        F1 = -F1
        F0 = MAX(F0, F1)
        F1 = F0 * F0
        F1 = F1 * F0
        R2 = DM(c_misc + M_K427)
        F1 = F2 * F1
        F0 = F0 - F1
        R1 = DM(s_comp)
        F0 = F0 * F1                   ; x
        DM(s_x) = F0
; Crossover: the drum gets the low-pass, the horn the rest; then Tone.
        I1 = c_xo
        I2 = s_w
        CALL biquad
        DM(s_lo) = F0
        R1 = DM(s_x)
        F0 = F1 - F0                   ; h = x - lo
        R1 = DM(s_tone)
        F1 = F1 - F0
        R2 = DM(c_misc + M_TONE_POLE)
        F1 = F2 * F1
        F1 = F0 + F1
        DM(s_tone) = F1
        F2 = F0 - F1
        R3 = DM(s_tonek)
        F2 = F3 * F2
        F0 = F0 + F2                   ; h
        DM(s_stage) = F0
; Horn: three stages of two paths.
        I0 = s_hist
        I1 = c_phase
        I2 = c_hsp
        I5 = c_stage
        I3 = s_zh
        LCNTR = 3, DO hs_end UNTIL LCE
        R0 = DM(s_stage)
        R1 = DM(I5,M6)                 ; reflection gain of the stage
        F0 = F0 * F1
        DM(0,I0) = R0
        R8 = DM(s_hang)
        R1 = DM(I1,M6)
        F8 = F8 + F1
        R10 = DM(I2,M6)
        R9 = DM(I5,M6)
        R15 = B_HL
        CALL horn_tap
        R8 = DM(s_hang)
        R1 = DM(I1,M6)
        F8 = F8 + F1
        R10 = DM(I2,M6)
        R9 = DM(I5,M6)
        R15 = B_HR
        CALL horn_tap
        R0 = DM(3,I0)
        DM(4,I0) = R0
        R0 = DM(2,I0)
        DM(3,I0) = R0
        R0 = DM(1,I0)
        DM(2,I0) = R0
        R0 = DM(0,I0)
        DM(1,I0) = R0
        R0 = DM(s_stage)
        R1 = DM(c_misc + M_POINT4)
        F2 = F0 * F1
        R3 = DM(I3,M5)
        F3 = F1 * F3
        F2 = F2 + F3
        DM(I3,M6) = R0
        DM(s_stage) = R2
hs_end:
        MODIFY(I0,5)
; Drum: three stages of two paths.
        R0 = DM(s_lo)
        DM(s_stage) = R0
        I1 = c_phase
        I2 = c_dsp
        I3 = s_zd
        I5 = c_stage
        LCNTR = 3, DO ds_end UNTIL LCE
        R0 = DM(s_stage)
        R1 = DM(I5,M6)
        F0 = F0 * F1
        DM(s_v) = F0                   ; stage times its reflection gain
        MODIFY(I5,2)
        R8 = DM(s_dang)
        R1 = DM(I1,M6)
        F8 = F8 + F1
        CALL place
        R10 = DM(I2,M6)
        R7 = DM(s_v)
        R14 = DD_BASE
        R15 = B_DL
        CALL write_tap
        R8 = DM(s_dang)
        R1 = DM(I1,M6)
        F8 = F8 + F1
        CALL place
        R10 = DM(I2,M6)
        R7 = DM(s_v)
        R14 = DD_BASE
        R15 = B_DR
        CALL write_tap
        R0 = DM(s_stage)
        R1 = DM(c_misc + M_POINT4)
        F2 = F0 * F1
        R3 = DM(I3,M5)
        F3 = F1 * F3
        F2 = F2 + F3
        DM(I3,M6) = R0
ds_end:
        DM(s_stage) = R2
; The outputs of this sample.
        R0 = DM(s_pos)
        R1 = B_HL
        R1 = R0 + R1
        I0 = R1                        ; HL[pos], HR at +512...
        R6 = DM(c_misc + M_HORN_GAIN)
        R7 = DM(c_misc + M_DRUM_GAIN)
        F1 = DM(0,I0)
        F13 = F6 * F1                  ; hl
        F1 = DM(512,I0)
        F14 = F6 * F1                  ; hr
        F1 = DM(1024,I0)
        F9 = F7 * F1                   ; dl
        F1 = DM(1536,I0)
        F10 = F7 * F1                  ; dr
        R0 = 0
        DM(0,I0) = R0
        DM(512,I0) = R0
        DM(1024,I0) = R0
        DM(1536,I0) = R0
        R0 = DM(s_pos)
        R0 = R0 + 1
        R1 = WBS_MASK
        R0 = R0 AND R1
        DM(s_pos) = R0
        R2 = DM(c_misc + M_ONE)
        R0 = DM(s_hang)
        R1 = DM(s_hinc)
        F0 = F0 + F1
        F1 = F0 - F2
        IF GE F0 = PASS F1
        DM(s_hang) = F0
        R0 = DM(s_dang)
        R1 = DM(s_dinc)
        F0 = F0 + F1
        F1 = F0 - F2
        IF GE F0 = PASS F1
        DM(s_dang) = F0
        R0 = DM(s_hg)
        R1 = DM(s_dg)
        F2 = F0 * F13
        F3 = F1 * F9
        F2 = F2 + F3                   ; lw
        F3 = F0 * F14
        F4 = F1 * F10
        F3 = F3 + F4                   ; rw
        R4 = DM(s_ca)
        R5 = DM(s_cb)
        R6 = DM(s_cd)
        F6 = F6 * F12                  ; cd dry
        F0 = F4 * F2
        F1 = F5 * F3
        F0 = F0 + F1
        F0 = F0 + F6                   ; left
        F1 = F5 * F2
        F7 = F4 * F3
        F1 = F1 + F7
        F1 = F1 + F6                   ; right
        I3 = DM(t_buf)
        NOP
        DM(0,I3) = R0
        DM(1,I3) = R1
        MODIFY(I3,2)
        RTS (DB)
        DM(t_buf) = I3
        NOP

        .data PTRS_BASE
        .word init, process
        .zero 14

        .data STATE_BASE
sv_r3:  .zero 1
sv_r5:  .zero 1
sv_r6:  .zero 1
sv_r7:  .zero 1
sv_r9:  .zero 1
sv_r10: .zero 1
sv_r11: .zero 1
sv_r13: .zero 1
sv_r14: .zero 1
sv_r15: .zero 1
sv_i0:  .zero 1
sv_i1:  .zero 1
sv_i2:  .zero 1
sv_i3:  .zero 1
sv_i5:  .zero 1
t_buf:  .zero 1
t_words: .zero 1
t_pairs: .zero 1
was_on: .zero 1
s_depth: .zero 1
s_hinc: .zero 1
s_dinc: .zero 1
s_g:    .zero 1
s_comp: .zero 1
s_ca:   .zero 1
s_cb:   .zero 1
s_cd:   .zero 1
s_tonek: .zero 1
s_hg:   .zero 1
s_dg:   .zero 1
s_x:    .zero 1
s_lo:   .zero 1
s_v:    .zero 1
s_stage: .zero 1
st_first:
s_pos:  .zero 1
s_hang: .zero 1
s_dang: .zero 1
s_tone: .zero 1
s_w:    .zero 2
s_zh:   .zero 3
s_zd:   .zero 3
s_hist: .zero 15
st_last:

        .data W_BASE
        .zero WROWS
        .data HD_BASE
        .zero WDS1
        .data DD_BASE
        .zero WDS1
        .data BUF_BASE
        .zero 2048
