; Fuzz Factory (hybrid model): code shared by FX1 and FX2. It is not
; assembled alone: it is included by ff_fx1.asm and the other entry files,
; which define the addresses of their block (CODE_BASE, PTRS_BASE,
; DATA_BASE, CONST_BASE, TABLE_BASE) and include the data first
; (ff_data*.inc). Reference model: tools/fuzz_sharc_model.py (SharcFuzz);
; this code follows its SAME ORDER OF OPERATIONS to match bit for bit in
; the simulator (tests in tools/tests/test_fuzz_sharc.py).
;
; Controls (Sound Clone knobs 0-255): 0 Gain = Drive, 1 VOL = Volume,
; 2 Bass = Gate, 3 Middle = Comp, 4 Treble = Stab (the three fully
; clockwise = 0 ohm, the most stable, like the pedal). Internally: knobs =
; (vol, drive, gate_r, comp_r, stab_r).
;
; process contract (the gate's, gate_core.inc): R4 = buffer in pairs (x0
; is read and both positions are written), R8 = n samples (ceil(n/2)
; pairs), R12 = params, DM(2,I6) = pointer to the on flag. Saves the
; non-scratch registers it uses in memory.

        .equ BLOCK, 32

        .code CODE_BASE

; init(params): state at zero, knobs without a value and "off before".
init:
        CALL reset_state
        R0 = 0
        DM(was_on) = R0
        DM(knobs_valid) = R0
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
        DM(sv_r9) = R9
        DM(sv_r10) = R10
        DM(sv_r11) = R11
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
        R2 = DM(2,I6)              ; pointer to the on flag
        I4 = R2
        R0 = 0
        R2 = DM(I4,M5)
        R2 = PASS R2
        IF NE JUMP enabled
        DM(was_on) = R0            ; off: do not touch the buffer
        JUMP done

enabled:                           ; from off to on: state at zero
        R2 = DM(was_on)
        R2 = PASS R2
        IF NE JUMP targets
        CALL reset_state
        R2 = 1
        DM(was_on) = R2

targets:                           ; knobs from 0 to 1 (Stab inverted)
        I4 = R12
        I0 = t_tgt
        R1 = DM(k_inv_param)
        LCNTR = 5, DO targets_p UNTIL LCE
        R0 = DM(I4,M6)
        F0 = FLOAT R0
        F0 = F0 * F1
targets_p:
        DM(I0,M6) = R0
        R1 = 1.0                   ; Gate, Comp and Stab: clockwise, 0 ohm
        R0 = DM(t_tgt + 2)
        F0 = F1 - F0
        DM(t_tgt + 2) = R0
        R0 = DM(t_tgt + 3)
        F0 = F1 - F0
        DM(t_tgt + 3) = R0
        R0 = DM(t_tgt + 4)
        F0 = F1 - F0
        DM(t_tgt + 4) = R0
        R0 = DM(t_tgt + 0)         ; Gain = Drive, VOL = Volume
        R1 = DM(t_tgt + 1)
        DM(t_tgt + 0) = R1
        DM(t_tgt + 1) = R0
        R0 = DM(knobs_valid)
        R0 = PASS R0
        IF NE JUMP pairs
        I0 = t_tgt
        I1 = knobs
        LCNTR = 5, DO targets_k UNTIL LCE
        R0 = DM(I0,M6)
targets_k:
        DM(I1,M6) = R0
        R0 = 1
        DM(knobs_valid) = R0

pairs:
        I3 = R4                    ; buffer
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1       ; pares = ceil(n/2)
        R8 = PASS R8
        IF EQ JUMP done            ; empty block
        DM(t_pairs) = R8
next_pair:
        R0 = DM(count)
        R0 = PASS R0
        IF NE JUMP no_block
        CALL update
        R0 = BLOCK
no_block:
        R0 = R0 - 1
        DM(count) = R0
        CALL sample
        R8 = DM(t_pairs)
        R8 = R8 - 1
        DM(t_pairs) = R8
        IF NE JUMP next_pair

done:
        R3 = DM(sv_r3)
        R9 = DM(sv_r9)
        R10 = DM(sv_r10)
        R11 = DM(sv_r11)
        I0 = DM(sv_i0)
        I1 = DM(sv_i1)
        I2 = DM(sv_i2)
        I3 = DM(sv_i3)
        I5 = DM(sv_i5)
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

        .include "ff_math.inc"
        .include "ff_sample.inc"
        .include "ff_block.inc"

; --- Data ----------------------------------------------------------------------
; The tables and constants (ff_data*.inc, generated) are included by the
; entry file before this one, so their .equ exist when used.

        .data PTRS_BASE
        .word init, process
        .zero 14

        .data DATA_BASE
; Signal state: reset_state zeroes it (st_first..st_last).
st_first:
pre_s:  .zero 8                    ; (x1, y1) of the 4 input sections
st_env: .zero 1
st_env_m: .zero 1
st_env_s: .zero 1
st_c:   .zero 1
st_u1:  .zero 1
st_f1:  .zero 1
st_x1:  .zero 1
st_lp:  .zero 1
st_hp:  .zero 1
st_dc_x: .zero 1
st_dc_y: .zero 1
st_phase: .zero 1
count:  .zero 1
buf_up1: .zero UP1_BUF           ; half-band histories (double)
buf_up2: .zero UP2_BUF
buf_dn1: .zero DN1_BUF
bufa_dn1: .zero DN1_ABUF
buf_dn2: .zero DN2_BUF
bufa_dn2: .zero DN2_ABUF
st_last:
; Half-band descriptors: pos, M, buf, coef, pairs, delay and, in the
; decimators, pos_a, La, buf_a.
d_up1:  .word 0, UP1_M, buf_up1, up1_c, UP1_N, UP1_LAG
d_up2:  .word 0, UP2_M, buf_up2, up2_c, UP2_N, UP2_LAG
d_dn1:  .word 0, DN1_M, buf_dn1, dn1_c, DN1_N, DN1_LAG
        .word 0, DN1_LA, bufa_dn1
d_dn2:  .word 0, DN2_M, buf_dn2, dn2_c, DN2_N, DN2_LAG
        .word 0, DN2_LA, bufa_dn2
; Knobs and control.
knobs:  .zero 5
knobs_valid: .zero 1
was_on: .zero 1
t_tgt:  .zero 5
t_pairs: .zero 1
; Block coefficients.
c_pre_ba: .zero 8                  ; (b, a) of the 4 input sections
c_lp_a1: .zero 1
c_lp_b: .zero 1
c_hp_a1: .zero 1
c_hp_b: .zero 1
c_ke:   .zero 1
c_vp:   .zero 1
c_vn:   .zero 1
c_ivp:  .zero 1
c_ivn:  .zero 1
c_vp2:  .zero 1
c_vn2:  .zero 1
c_b0:   .zero 1
c_rest: .zero 1
c_g:    .zero 1
c_gs:   .zero 1                    ; g · lock gain (per sample)
c_theta: .zero 1
c_kc:   .zero 1
c_kd:   .zero 1
c_vpp:  .zero 1
c_dt:   .zero 1
c_duty: .zero 1
c_inv_dt: .zero 1
c_one_m_dt: .zero 1
c_vol:  .zero 1
; Temporales.
t_cv:   .zero 4
ax_t:   .zero 4                    ; ax_t, ax_off, ax_om, ax_str consecutive
ax_off: .zero 4
ax_om:  .zero 4
ax_str: .zero 4
t_base: .zero 1
cn_w:     .zero 16
cn_i:     .zero 16
t_acc:  .zero FF_BYTES
vals:   .zero FF_BYTES
lv:     .zero 6
t_level: .zero 1
t_ll:   .zero 1                    ; log2 of the level
t_lg:   .zero 1                    ; log2 of the lock gain
t_gain: .zero 1                    ; lock gain
t_vb:   .zero 1
t_s0:   .zero 1
t_a0:   .zero 1
t_a:    .zero 1
t_v2:   .zero 1
t_ws:   .zero 1
t_av:   .zero 3
t_ov:   .zero 3
t_fade: .zero 1
t_gate: .zero 1
t_u:    .zero 1
t_f:    .zero 1
t_du:   .zero 1
t_t:    .zero 1
t_b1:   .zero 1
t_b:    .zero 1
t_a2:   .zero 1
t_y0:   .zero 1
t_p:    .zero 1
; Non-scratch ABI registers used by process.
sv_r3:  .zero 1
sv_r9:  .zero 1
sv_r10: .zero 1
sv_r11: .zero 1
sv_i0:  .zero 1
sv_i1:  .zero 1
sv_i2:  .zero 1
sv_i3:  .zero 1
sv_i5:  .zero 1
