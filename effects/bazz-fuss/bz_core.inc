; Bazz Fuss: code shared by FX1 and FX2. It is not assembled alone: it is
; included by bz_fx1.asm and bz_fx2.asm, which define the addresses of
; their block (CODE_BASE, PTRS_BASE, DATA_BASE, TABLE_BASE) and include
; bz_data.inc (generated) first.
; Design: model.md. Reference model: tools/bazz_sharc_model.py
; (SharcBazz); this code follows its SAME ORDER OF OPERATIONS to match bit
; for bit in the simulator (tools/tests/test_bazz_asm.py).
;
; Controls (knobs 0-255): 0 Gain -> A from the gains table, 1 VOL -> linear
; output, 2 R1 (10k / 100k) and 3 transistor: switches (0 or 1; on with any
; value other than 0).
; Each switch position has its data in SDRAM (kconst and the table nodes);
; when it is chosen kconst is copied to the internal work area and the rows
; are computed from the nodes (expand_row), 2^ROWS_SHIFT rows per pair of
; each block, with the output muted; when done, the state goes back to
; zero. The work area starts empty with cur_pos = −1 (the first block
; already copies); init does not touch cur_pos or the copy. Per 44.1 kHz
; sample: up 16x (4 half-band filters), 16 steps of the circuit by table,
; down 16x.
;
; process contract (the gate's, gate_core.inc): R4 = buffer in pairs (x0
; is read and both positions are written), R8 = n samples (ceil(n/2)
; pairs), R12 = params, DM(2,I6) = pointer to the on flag. Saves the
; non-scratch registers it uses in memory.

        .code CODE_BASE

; init(params): state at zero and "off before".
init:
        CALL reset_state
        R0 = 0
        DM(was_on) = R0
        I12 = DM(M7,I6)            ; return like the base program
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; reset_state: zeroes the signal state (st_first..st_last).
reset_state:
        I4 = st_first
        R0 = 0
        LCNTR = st_last - st_first, DO reset_end UNTIL LCE
reset_end:
        DM(I4,M6) = R0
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
        R0 = I0
        DM(sv_i0) = R0
        R0 = I1
        DM(sv_i1) = R0
        R0 = I2
        DM(sv_i2) = R0
        R0 = I3
        DM(sv_i3) = R0
        R0 = I5
        DM(sv_i5) = R0
        R0 = M0
        DM(sv_m0) = R0
        R2 = DM(2,I6)              ; pointer to the on flag
        I4 = R2
        R0 = 0
        NOP
        R2 = DM(I4,M5)
        R2 = PASS R2
        IF NE JUMP enabled
        DM(was_on) = R0            ; off: do not touch the buffer
        JUMP done

enabled:                           ; from off to on: state at zero
        R2 = DM(was_on)
        R2 = PASS R2
        IF NE JUMP select
        CALL reset_state
        R2 = 1
        DM(was_on) = R2

select:                            ; position = R1 + 2·transistor
        I4 = R12
        R2 = 1
        NOP
        R0 = DM(2,I4)              ; switch 2: R1
        R1 = DM(3,I4)              ; switch 3: transistor
        R0 = PASS R0
        IF NE R0 = PASS R2
        R1 = PASS R1
        IF NE R1 = PASS R2
        R1 = R1 + R1
        R0 = R0 + R1
        R1 = DM(cur_pos)
        R1 = R0 - R1
        IF EQ JUMP copying
        DM(cur_pos) = R0           ; changed: kconst now and the rows in pieces
        R1 = var_ptr
        R0 = R0 + R1
        I4 = R0
        I0 = kconst
        R2 = KWORDS
        R1 = DM(I4,M5)
        I1 = R1
        NOP
        NOP
        CALL copy_words
        R0 = I1
        DM(copy_src) = R0
        R0 = rows_pos
        DM(copy_dst) = R0
        R0 = ROWS_TOTAL
        DM(copy_left) = R0
        R0 = 0
        DM(copy_idx) = R0

copying:                           ; copy in progress: some rows and silence
        R1 = DM(copy_left)
        R1 = PASS R1
        IF EQ JUMP knobs
        R0 = R8 + 1
        R0 = LSHIFT R0 BY -1       ; pares = ceil(n/2)
        R0 = PASS R0
        IF EQ JUMP done            ; empty block
        DM(t_pairs) = R0
        DM(t_buf) = R4
        R0 = LSHIFT R0 BY ROWS_SHIFT
        R2 = R1 - R0
        IF LE R0 = PASS R1         ; rows = min(the ones left, maximum)
        R1 = R1 - R0
        DM(copy_left) = R1
        DM(t_rows) = R0
        I0 = DM(copy_src)
        I4 = DM(copy_dst)
exp_loop:
        CALL expand_row
        R0 = DM(copy_idx)
        R0 = R0 + 1
        DM(copy_idx) = R0
        R1 = NROWS
        R1 = R0 - R1
        IF NE JUMP exp_next
        MODIFY(I0,REC_WORDS)       ; repeated end node: to the other side
exp_next:
        R2 = DM(t_rows)
        R2 = R2 - 1
        DM(t_rows) = R2
        IF NE JUMP exp_loop
        R0 = I0
        DM(copy_src) = R0
        R0 = I4
        DM(copy_dst) = R0
        R4 = DM(t_buf)
        I4 = R4
        R0 = 0
        R2 = DM(t_pairs)
        LCNTR = R2, DO mute_end UNTIL LCE
        DM(I4,M6) = R0
mute_end:
        DM(I4,M6) = R0
        R1 = DM(copy_left)
        R1 = PASS R1
        IF NE JUMP done
        CALL reset_state           ; copy done
        JUMP done

knobs:                             ; a = gains[Gain], output = VOL·k_vol
        I4 = R12
        R0 = gains
        NOP
        R1 = DM(I4,M6)
        R0 = R0 + R1
        I5 = R0
        R1 = DM(I4,M5)
        F1 = FLOAT R1
        R0 = DM(I5,M5)
        DM(c_gain) = R0
        R2 = DM(kconst + 12)           ; k_vol
        F1 = F1 * F2
        DM(c_out) = R1

pairs:
        DM(t_buf) = R4
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1       ; pares = ceil(n/2)
        R8 = PASS R8
        IF EQ JUMP done            ; empty block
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
        M0 = DM(sv_m0)
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; sample: one 44.1 kHz sample of the pair at t_buf (advances t_buf).
; Up 16x: stage 0 circular (hb_up), stage 1 with a loop, stages 2 and 3
; with the hb4_up template. Each stage reads a linear history (the M − 1
; old samples and the new ones, written directly by the previous stage)
; and at the end moves the old ones to the start (copy_words).
sample:
        I3 = DM(t_buf)
        I5 = d_up0
        NOP
        R0 = DM(I3,M5)             ; x0
        CALL hb_up
        DM(lin_u1 + 11) = R0
        DM(lin_u1 + 12) = R1
; Stage 1 (6 pairs): lin_u1 -> lin_u2 + 7, 2 inputs.
        I0 = lin_u1
        I1 = lin_u1 + 11
        I2 = up1_c
        I4 = lin_u2 + 7
        LCNTR = 2, DO u1_out UNTIL LCE
        R8 = R8 - R8, R0 = DM(I0,M6)
        R1 = DM(I1,M7)
        LCNTR = 6, DO u1_pair UNTIL LCE
        F2 = F0 + F1, R4 = DM(I2,M6)
        F2 = F2 * F4, R0 = DM(I0,M6)
u1_pair:
        F8 = F8 + F2, R1 = DM(I1,M7)
        R4 = DM(0,I2)              ; central
        R1 = DM(-1,I0)             ; x[i − 5]
        F1 = F4 * F1, DM(I4,M6) = R8
        DM(I4,M6) = R1
        MODIFY(I2,-6)
        MODIFY(I0,-6)
u1_out:
        MODIFY(I1,8)
        I0 = lin_u1
        I1 = lin_u1 + 2
        R2 = 11
        CALL copy_words
; Stage 2: lin_u2 -> lin_u3 + 7, 4 inputs.
        I2 = up2_c
        I0 = lin_u2
        I4 = lin_u3 + 7
        CALL hb4_coefs
        R2 = 4
        CALL hb4_up
        I0 = lin_u2
        I1 = lin_u2 + 4
        R2 = 7
        CALL copy_words
; Stage 3: lin_u3 -> blk_b, 8 inputs.
        I2 = up3_c
        I0 = lin_u3
        I4 = blk_b
        CALL hb4_coefs
        R2 = 8
        CALL hb4_up
        I0 = lin_u3
        I1 = lin_u3 + 8
        R2 = 7
        CALL copy_words
; Circuit: 16 steps on blk_b, in place.
        .include "bz_step.inc"
; Down: stages 3 and 2 with hb4_dn, stage 1 with a loop, stage 0 circular.
; The histories store the (a, b) pairs interleaved.
        I2 = dn3_c
        I0 = dlin3 + 1
        I4 = dlin2 + 14
        CALL hb4_coefs
        R2 = 8
        CALL hb4_dn
        I0 = dlin3
        I1 = dlin3 + 16
        R2 = 14
        CALL copy_words
        I2 = dn2_c
        I0 = dlin2 + 1
        I4 = dlin1 + 22
        CALL hb4_coefs
        R2 = 4
        CALL hb4_dn
        I0 = dlin2
        I1 = dlin2 + 8
        R2 = 14
        CALL copy_words
; Stage 1 (6 pairs): dlin1 -> out2, 2 outputs.
        I0 = dlin1 + 1
        I1 = dlin1 + 23
        I2 = dn1_c
        I4 = out2
        M0 = -2
        M4 = 2
        LCNTR = 2, DO d1_out UNTIL LCE
        R8 = R8 - R8, R0 = DM(I0,M4)
        R1 = DM(I1,M0)
        LCNTR = 6, DO d1_pair UNTIL LCE
        F2 = F0 + F1, R4 = DM(I2,M6)
        F2 = F2 * F4, R0 = DM(I0,M4)
d1_pair:
        F8 = F8 + F2, R1 = DM(I1,M0)
        R4 = DM(0,I2)              ; central
        R1 = DM(-3,I0)             ; a[i − 5]
        F1 = F4 * F1
        F8 = F8 + F1
        DM(I4,M6) = R8
        MODIFY(I2,-6)
        MODIFY(I0,-12)
d1_out:
        MODIFY(I1,16)
        I0 = dlin1
        I1 = dlin1 + 4
        R2 = 22
        CALL copy_words
        I5 = d_dn0
        R0 = DM(out2)
        R1 = DM(out2 + 1)
        CALL hb_down
        R1 = DM(c_out)             ; y = output · down
        F0 = F1 * F0
        I3 = DM(t_buf)
        NOP
        NOP
        DM(I3,M6) = R0             ; writes both positions of the pair
        DM(I3,M6) = R0
        R0 = I3
        RTS (DB)
        DM(t_buf) = R0
        NOP

; copy_words: I0 = destination, I1 = source, R2 = words (> 2).
copy_words:
        LCNTR = R2, DO cw_end UNTIL LCE
        R0 = DM(I1,M6)
cw_end:
        DM(I0,M6) = R0
        RTS

; expand_row: one row (16 words at I4) from the nodes I0 (k) and I0 +
; REC_WORDS (k + 1): for each curve, (c3, c2, c1, c0) of the Hermite with
; m0 = du·d0 and m1 = du·d1, in the order of cubic32 (bazz_sharc_model.py).
; Advances I0 by one node. Clobbers R0-R8 and I2.
expand_row:
        R4 = DM(8,I0)              ; du
        I2 = I0
        NOP
        LCNTR = 4, DO er_end UNTIL LCE
        R0 = DM(0,I2)              ; y0
        R1 = DM(4,I2)              ; d0
        R2 = DM(9,I2)              ; y1
        R3 = DM(13,I2)             ; d1
        F1 = F1 * F4               ; m0
        F3 = F3 * F4               ; m1
        F5 = F0 - F2
        F5 = F5 + F5
        F5 = F5 + F1
        F5 = F5 + F3               ; c3
        F6 = F2 - F0
        F7 = F6 + F6
        F7 = F7 + F6
        F8 = F1 + F1
        F7 = F7 - F8
        F7 = F7 - F3               ; c2
        DM(I4,M6) = R5
        DM(I4,M6) = R7
        DM(I4,M6) = R1
        MODIFY(I2,1)
er_end:
        DM(I4,M6) = R0
        MODIFY(I0,REC_WORDS)
        RTS

; hb4_coefs: coefficients of a 4-pair half-band filter from I2: c0-c3 in
; F4-F7, center in F3 and F11 = 0, for hb4_up and hb4_dn.
hb4_coefs:
        R4 = DM(0,I2)
        R5 = DM(1,I2)
        R6 = DM(2,I2)
        R7 = DM(3,I2)
        RTS (DB)
        R3 = DM(4,I2)
        R11 = R11 - R11

; hb4_up: up by 2 with 4 pairs (HalfbandUp), R2 inputs. I0 = linear
; history (7 old and the new ones), I4 = output (a, b per input). Clobbers
; R0, R1, R8-R10, R12-R15.
hb4_up:
        M4 = 2
        LCNTR = R2, DO hb4u_end UNTIL LCE
        R8 = DM(I0,M6)             ; old 0 (I0 advances 1)
        R12 = DM(6,I0)             ; new 0
        F0 = F8 + F12, R9 = DM(0,I0)
        F14 = F0 * F4, R13 = DM(5,I0)
        F1 = F9 + F13, R8 = DM(1,I0)
        F15 = F1 * F5, F10 = F11 + F14, R12 = DM(4,I0)
        F0 = F8 + F12, R9 = DM(2,I0)
        F14 = F0 * F6, F10 = F10 + F15, R13 = DM(3,I0)  ; new 3 = x[i − 3]
        F1 = F9 + F13
        F15 = F1 * F7, F10 = F10 + F14
        F12 = F3 * F13             ; b = central·x[i − 3]
        F10 = F10 + F15, DM(1,I4) = R12
hb4u_end:
        DM(I4,M4) = R10            ; a
        RTS

; hb4_dn: down by 2 with 4 pairs (HalfbandDown), R2 outputs. I0 = linear
; interleaved history (a, b) + 1, I4 = output. Clobbers R0-R2, R8-R10, R12-R15.
hb4_dn:
        M4 = 2
        LCNTR = R2, DO hb4d_end UNTIL LCE
        R8 = DM(I0,M4)             ; old 0 (I0 advances 2)
        R12 = DM(12,I0)            ; new 0
        F0 = F8 + F12, R9 = DM(0,I0)
        F14 = F0 * F4, R13 = DM(10,I0)
        F1 = F9 + F13, R8 = DM(2,I0)
        F15 = F1 * F5, F10 = F11 + F14, R12 = DM(8,I0)
        F0 = F8 + F12, R9 = DM(4,I0)
        F14 = F0 * F6, F10 = F10 + F15, R13 = DM(6,I0)
        F1 = F9 + F13, R2 = DM(5,I0)       ; a[i − 3]
        F15 = F1 * F7, F10 = F10 + F14
        F12 = F3 * F2
        F10 = F10 + F15
        F10 = F10 + F12
hb4d_end:
        DM(I4,M6) = R10
        RTS

        .include "../common/halfband.inc"

; --- Data ----------------------------------------------------------------------

        .data PTRS_BASE
        .word init, process
        .zero 14

        .data DATA_BASE
; Signal state: reset_state zeroes it (st_first..st_last).
st_first:
buf_u0: .zero HB0_BUF              ; stage 0: doubled circular histories
buf_d0: .zero HB0_BUF
bufa_d0: .zero HB0_ABUF
lin_u1: .zero 13                   ; linear histories: old + new
lin_u2: .zero 11
lin_u3: .zero 15
dlin3:  .zero 14                   ; down: (a, b) interleaved
blk_b:  .zero 16                   ; the 16 steps of the circuit
dlin2:  .zero 22
dlin1:  .zero 26
st_e:   .zero 1                    ; state of C1 (e) and of C2 (s2)
st_s2:  .zero 1
st_last:
c_gain: .zero 1                    ; A·0.5 of the block (at st_e + 2)
; Stage 0 descriptors: pos, M, buf, coef, pairs, delay and, when going
; down, pos_a, La, buf_a.
d_up0:  .word 0, HB0_M, buf_u0, up0_c, HB0_N, HB0_LAG
d_dn0:  .word 0, HB0_M, buf_d0, dn0_c, HB0_N, HB0_LAG
        .word 0, HB0_LA, bufa_d0
; Control y temporales.
was_on: .zero 1
cur_pos: .word -1                  ; position in the work area
copy_left: .zero 1                 ; rows left to compute
copy_src: .zero 1                  ; next node (SDRAM)
copy_dst: .zero 1                  ; next row
copy_idx: .zero 1                  ; rows already computed
t_rows: .zero 1
c_out:  .zero 1                    ; VOL·k_vol of the block
t_buf:  .zero 1
t_pairs: .zero 1
out2:   .zero 2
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
sv_m0:  .zero 1
