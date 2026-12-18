; Tone Bender MK III: code shared by FX1 and FX2. It is not assembled
; alone: it is included by tb_fx1.asm and tb_fx2.asm, which define the
; addresses of their block (CODE_BASE, PTRS_BASE, DATA_BASE, DATA_TABLES,
; TABLE_BASE) and include tb_data.inc (generated) first.
; Design: model.md. Reference model: tools/tb_sharc_model.py
; (SharcToneBender); this code follows its SAME ORDER OF OPERATIONS to
; match bit for bit in the simulator (tools/tests/test_tb_asm.py).
;
; Controls (knobs 0-255): 0 Fuzz -> rf3 and gs (fuzz_t table), 1 Volume
; -> output gain (vol_t), 2 Tone -> 13 coefficients interpolated between
; two rows of tone_t. The tables are in SDRAM; per block they are copied
; to the tw work area (15 words).
; Per 44.1 kHz sample: up 8x (3 half-band filters), 8 steps of the
; circuit, down 8x.
;
; process contract (the gate's, gate_core.inc): R4 = buffer in pairs (x0
; is read and both positions are written), R8 = n samples (ceil(n/2)
; pairs), R12 = params, DM(2,I6) = pointer to the on flag. Saves the
; non-scratch registers it uses in memory.

        .code CODE_BASE

; init(params): state at rest and "off before".
init:
        CALL reset_state
        R0 = 0
        DM(was_on) = R0
        I12 = DM(M7,I6)            ; return like the base program
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; reset_state: signal state at zero (st_first..st_last) and the rest point
; of v1, vb and u (SharcToneBender.reset). Clobbers R0 and I4.
reset_state:
        I4 = st_first
        R0 = 0
        LCNTR = st_last - st_first, DO reset_end UNTIL LCE
reset_end:
        DM(I4,M6) = R0
        I4 = kconst + KBIAS
        NOP
        R0 = DM(K_vo,I4)
        DM(st_v1) = R0
        R0 = DM(K_b3o,I4)
        DM(st_vb) = R0
        R0 = DM(K_uo,I4)
        RTS (DB)
        DM(st_u) = R0
        NOP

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

enabled:                           ; from off to on: rest
        R2 = DM(was_on)
        R2 = PASS R2
        IF NE JUMP knobs
        CALL reset_state
        R2 = 1
        DM(was_on) = R2

; Knobs (SharcToneBender.set_params): rf3 and gs from fuzz_t[Fuzz],
; c_out = vol_t[Volume] and the interpolated Tone row.
knobs:
        I4 = R12
        I1 = kconst + KBIAS
        I3 = tw
        R0 = DM(P_FUZZ,I4)
        R0 = R0 + R0
        R1 = fuzz_t
        R0 = R0 + R1
        I0 = R0
        R1 = DM(P_VOLUME,I4)
        R2 = vol_t
        R1 = R1 + R2
        R2 = DM(I0,M6)             ; rf3
        DM(13,I3) = R2
        R2 = DM(I0,M6)             ; gs
        DM(14,I3) = R2
        I0 = R1
        R2 = DM(P_TONE,I4)
        F2 = FLOAT R2
        R1 = DM(I0,M5)
        DM(c_out) = R1
        R1 = DM(tone_scale)
        F2 = F2 * F1               ; x
        R1 = TRUNC F2              ; i
        R0 = TONE_SEGMENTS - 1
        R0 = R1 - R0
        IF GT R1 = R1 - R0         ; i = min(i, TONE_SEGMENTS − 1)
        F0 = FLOAT R1
        F2 = F2 - F0               ; fr
        R0 = LSHIFT R1 BY 3        ; row = tone_t + 13·i
        R3 = LSHIFT R1 BY 2
        R0 = R0 + R3
        R0 = R0 + R1
        R1 = tone_t
        R0 = R0 + R1
        I0 = R0
        I4 = tw
        NOP
        LCNTR = TONE_WORDS, DO tone_end UNTIL LCE
        R0 = DM(I0,M6)             ; lo
        R1 = DM(TONE_WORDS - 1,I0) ; hi
        F1 = F1 - F0
        F1 = F2 * F1
        F1 = F0 + F1
tone_end:
        DM(I4,M6) = R1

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
; Up 8x: stage 0 circular (hb_up), stage 1 with a loop and stage 2 with the
; hb4_up template. Each stage reads a linear history (the M − 1 old
; samples and the new ones, written directly by the previous stage) and at
; the end moves the old ones to the start (copy_words).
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
; Stage 2: lin_u2 -> blk_b, 4 inputs.
        I2 = up2_c
        I0 = lin_u2
        I4 = blk_b
        CALL hb4_coefs
        R2 = 4
        CALL hb4_up
        I0 = lin_u2
        I1 = lin_u2 + 4
        R2 = 7
        CALL copy_words
; Circuit: 8 steps on blk_b, in place.
        I0 = exp2_c
        I1 = kconst + KBIAS
        I3 = tw
        I5 = vb0
        I4 = blk_b
        LCNTR = 8, DO st_end UNTIL LCE
        CALL step (DB)
        R0 = DM(I4,M5)
        NOP
st_end:
        DM(I4,M6) = R0
; Down: stage 2 with hb4_dn (history dlin2 followed by blk_b), stage 1 with
; a loop and stage 0 circular. The histories store the (a, b) pairs
; interleaved.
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
        .include "tb_step.inc"

; --- Data ----------------------------------------------------------------------

        .data PTRS_BASE
        .word init, process
        .zero 14

        .data DATA_BASE
; Signal state: reset_state zeroes it (st_first..st_last) and then loads
; the rest point of v1, vb and u.
st_first:
buf_u0: .zero HB0_BUF              ; stage 0: doubled circular histories
buf_d0: .zero HB0_BUF
bufa_d0: .zero HB0_ABUF
lin_u1: .zero 13                   ; linear histories: old + new
lin_u2: .zero 11
dlin2:  .zero 14                   ; down: (a, b) interleaved; dlin2 and
blk_b:  .zero 8                    ; blk_b (the 8 steps) are a single
dlin1:  .zero 26                   ; history
st_dh1: .zero 1                    ; histories of C1, C4, C7, C2, C3 and C5
st_dh4: .zero 1                    ; (deviations from the rest point)
st_dh7: .zero 1
st_dh2: .zero 1
st_dh3: .zero 1
st_dh5: .zero 1
st_dc12: .zero 1                   ; nodes of the previous step
st_de2: .zero 1
st_die: .zero 1
st_ibr: .zero 1
st_v1:  .zero 1
st_vb:  .zero 1
st_u:   .zero 1
st_last:
; Temporaries of the step (s_*) and of Q3 (q_*), followed by the state: the
; step reads them with DM(x-vb0,I5), so all of them must stay within −32..31 of vb0.
s_vin:  .zero 1
s_dbeta: .zero 1
s_db1p: .zero 1
s_m:    .zero 1
s_ism:  .zero 1
s_v1:   .zero 1
s_die:  .zero 1
vb0:
s_q:    .zero 1
s_de2:  .zero 1
s_dp:   .zero 1
s_vth:  .zero 1
s_rth:  .zero 1
s_ibr:  .zero 1
s_dc12: .zero 1
s_db1:  .zero 1
s_db10: .zero 1
s_dir3: .zero 1
s_dct:  .zero 1
q_c0:   .zero 1
q_vu:   .zero 1
q_ed:   .zero 1
q_ef:   .zero 1
q_ee:   .zero 1
q_er:   .zero 1
q_erc:  .zero 1
q_div:  .zero 1
; Stage 0 descriptors: pos, M, buf, coef, pairs, delay and, when going
; down, pos_a, La, buf_a.
d_up0:  .word 0, HB0_M, buf_u0, up0_c, HB0_N, HB0_LAG
d_dn0:  .word 0, HB0_M, buf_d0, dn0_c, HB0_N, HB0_LAG
        .word 0, HB0_LA, bufa_d0
; Knob work area: 13 Tone words, rf3 and gs.
tw:     .zero TONE_WORDS + 2
; Control y temporales.
was_on: .zero 1
c_out:  .zero 1                    ; output gain of the block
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
