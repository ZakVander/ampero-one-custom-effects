; Tone Bender MK III at 4x (reduced circuit): code shared by FX1 and FX2.
; It is not assembled alone: it is included by tb4_fx1.asm and
; tb4_fx2.asm, which define the addresses of their block (CODE_BASE,
; PTRS_BASE, DATA_BASE, DATA_TABLES, TAB_BASE, TABLE_BASE) and include
; tb4_data.inc (generated) first.
; Design: model.md. Reference model: tools/tb4_sharc_model.py
; (SharcToneBender4); this code follows its SAME ORDER OF OPERATIONS to
; match bit for bit in the simulator (tools/tests/test_tb4_asm.py).
;
; Controls (knobs 0-255): Fuzz -> rf3, gs and 1/(q_nom + rf3) (fuzz_t),
; Volume -> output gain (vol_t), Tone -> 13 coefficients interpolated
; between two rows of tone_t and 1/a. If Fuzz changes, the Q3 base tables
; are rebuilt one Newton step every BUILD_EVERY samples (build_point).
; Per 44.1 kHz sample: up 4x (2 half-band filters), 4 steps of the
; circuit, down 4x. When turned on, the output is muted until the tables
; are built (BUILD_FAST steps per sample).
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
        R0 = -1
        DM(b_fuzz) = R0            ; forces the build with the first block
        I12 = DM(M7,I6)            ; return like the base program
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; reset_state: signal state at zero (st_first..st_last), the rest point of
; v1, vb and u and the tables pending a build (SharcToneBender4.reset).
; Clobbers R0 and I4.
reset_state:
        I4 = st_first
        R0 = 0
        LCNTR = st_last - st_first, DO reset_end UNTIL LCE
reset_end:
        DM(I4,M6) = R0
        DM(b_valid) = R0
        DM(b_k) = R0
        DM(b_it) = R0
        DM(b_div) = R0
        I4 = kconst + KBIAS
        NOP
        R0 = DM(K_v_start,I4)
        DM(b_v) = R0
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

; Knobs (SharcToneBender4.set_params): rf3, gs and irn from fuzz_t[Fuzz]
; (if Fuzz changed, the build starts over), c_out = vol_t[Volume], the
; interpolated Tone row and ia = 1/a.
knobs:
        I4 = R12
        I1 = kconst + KBIAS
        I3 = tw
        R0 = DM(P_FUZZ,I4)
        R1 = DM(b_fuzz)
        R2 = R0 - R1
        IF EQ JUMP kn_same
        DM(b_fuzz) = R0
        R1 = 0
        DM(b_k) = R1
        DM(b_it) = R1
kn_same:
        R1 = R0 + R0
        R0 = R1 + R0               ; 3·Fuzz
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
        R2 = DM(I0,M6)             ; irn
        DM(15,I3) = R2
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
        R0 = DM(0,I3)              ; a
        CALL recip
        DM(16,I3) = R0             ; ia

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
; Up 4x: stage 0 circular (hb_up) and stage 1 with a loop, which writes its
; 4 outputs at the end of the down window (p_d1 + 22); the circuit
; processes them there, in place. The stage 1 histories are windows that
; advance inside long buffers (p_u1 by 2 words, p_d1 by 4): only when the
; end is reached is the history copied to the start.
sample:
        R2 = DM(p_u1)
        R3 = lin_u1 + U1_SLIDE
        R3 = R2 - R3
        IF LE JUMP smp_u1ok
        I0 = lin_u1
        I1 = R2
        R2 = 11
        CALL copy_words
        R2 = lin_u1
        DM(p_u1) = R2
smp_u1ok:
        R2 = DM(p_d1)
        R3 = dlin1 + D1_SLIDE
        R3 = R2 - R3
        IF LE JUMP smp_d1ok
        I0 = dlin1
        I1 = R2
        R2 = 22
        CALL copy_words
        R2 = dlin1
        DM(p_d1) = R2
smp_d1ok:
        I4 = DM(p_u1)
        I3 = DM(t_buf)
        I5 = d_up0
        R0 = DM(I3,M5)             ; x0
        CALL hb_up
        DM(11,I4) = R0
        DM(12,I4) = R1
; Stage 1 (6 pairs): window p_u1 -> p_d1 + 22, 2 inputs.
        R2 = I4
        I0 = R2
        R3 = 11
        R2 = R2 + R3
        I1 = R2
        I2 = up1_c
        R2 = DM(p_d1)
        R3 = 22
        R2 = R2 + R3
        I4 = R2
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
; Base tables and circuit.
        I0 = exp2_c
        I1 = kconst + KBIAS
        I3 = tw
        I5 = vb0
        R0 = DM(b_valid)
        R0 = PASS R0
        IF NE JUMP smp_run
        R0 = BUILD_FAST            ; fast build, output muted
        DM(t_bf) = R0
smp_fast:
        CALL build_point
        R0 = DM(t_bf)
        R0 = R0 - 1
        DM(t_bf) = R0
        IF NE JUMP smp_fast
        I4 = DM(p_d1)
        R0 = 0
        NOP
        DM(22,I4) = R0
        DM(23,I4) = R0
        DM(24,I4) = R0
        JUMP smp_down (DB)
        DM(25,I4) = R0
        NOP
smp_run:                           ; one build step every BUILD_EVERY
        R0 = DM(b_div)
        R0 = R0 - 1
        IF GT JUMP smp_nb (DB)
        DM(b_div) = R0
        NOP
        R0 = BUILD_EVERY
        CALL build_point (DB)
        DM(b_div) = R0
        NOP
smp_nb:
        MODIFY(I4,-4)
        LCNTR = 4, DO st_end UNTIL LCE
        CALL step (DB)
        R0 = DM(I4,M5)
        R4 = DM(K_kv,I1)
st_end:
        DM(I4,M6) = R0
; Down: stage 1 with a loop (window p_d1, (a, b) pairs interleaved) and
; stage 0 circular.
smp_down:
        R2 = DM(p_d1)
        R3 = R2 + 1
        I0 = R3
        R3 = 23
        R3 = R2 + R3
        I1 = R3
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
        R2 = DM(p_u1)              ; the windows advance
        R3 = 2
        R2 = R2 + R3
        DM(p_u1) = R2
        R2 = DM(p_d1)
        R3 = 4
        R2 = R2 + R3
        DM(p_d1) = R2
        I5 = d_dn0
        R0 = DM(out2)
        R1 = DM(out2 + 1)
        CALL hb_down
        R1 = DM(c_out)             ; y = output · down
        F0 = F1 * F0
        R1 = DM(b_valid)
        R1 = PASS R1
        IF EQ R0 = R1              ; tables not built: silence
        I3 = DM(t_buf)
        NOP
        NOP
        DM(I3,M6) = R0             ; writes both positions of the pair
        DM(I3,M6) = R0
        R0 = I3
        DM(t_buf) = R0
        R1 = DM(b_k)
        R2 = NB2
        R1 = R1 - R2
        IF LT RTS
        R0 = 1
        RTS (DB)
        DM(b_valid) = R0
        NOP

; copy_words: I0 = destination, I1 = source, R2 = words (> 2).
copy_words:
        LCNTR = R2, DO cw_end UNTIL LCE
        R0 = DM(I1,M6)
cw_end:
        DM(I0,M6) = R0
        RTS

        .include "../common/halfband.inc"
        .include "tb4_step.inc"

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
lin_u1: .zero U1_LEN               ; stage 1 up: windows of 13
                                   ; (11 old + 2 new) that advance
dlin1:  .zero D1_LEN               ; stage 1 down: windows of 26
                                   ; (the last 4, the circuit steps)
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
; Temporaries of the step (s_*), followed by the state: the step reads them
; with DM(x-vb0,I5), so all of them must stay within −32..31 of vb0.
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
s_lim:  .zero 1
s_h2:   .zero 1
s_dq:   .zero 1
q_c0:   .zero 1
; Temporaries of the collector and of the table build.
c_v:    .zero 1
c_f:    .zero 1
c_s:    .zero 1
c_fv:   .zero 1
c_kd:   .zero 1
c_x:    .zero 1
c_it:   .zero 1
b_ptr:  .zero 1
b_it:   .zero 1
; Stage 0 descriptors: pos, M, buf, coef, pairs, delay and, when going
; down, pos_a, La, buf_a.
d_up0:  .word 0, HB0_M, buf_u0, up0_c, HB0_N, HB0_LAG
d_dn0:  .word 0, HB0_M, buf_d0, dn0_c, HB0_N, HB0_LAG
        .word 0, HB0_LA, bufa_d0
; Knob work area: 13 Tone words, rf3, gs, irn and ia.
tw:     .zero TONE_WORDS + 4
; Control y temporales.
was_on: .zero 1
b_fuzz: .zero 1                    ; Fuzz of the tables (or being built)
b_k:    .zero 1                    ; next point (2·NB: built)
b_v:    .zero 1                    ; b3 of the previous point
b_valid: .zero 1                   ; 0: output muted
c_out:  .zero 1                    ; output gain of the block
t_buf:  .zero 1
t_pairs: .zero 1
t_bf:   .zero 1
b_div:  .zero 1                    ; samples until the next build step
p_u1:   .word lin_u1               ; stage 1 windows
p_d1:   .word dlin1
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

        .data TAB_BASE
tab_n:  .zero NB2               ; Q3 base: (b3, db3/dvth) per vth
tab_s:  .zero NB2               ; (normal path and stage 1 saturated)
