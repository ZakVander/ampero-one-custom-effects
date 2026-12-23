; Sustain+ (guitar feedback and sustainer) in the FX1 block, in place of Fast
; Gate (10).
;   python3 -B tools/sustain_plus_model.py data \
;       effects/sustain-plus/sustain_plus_data.inc
; Design and reference: tools/sustain_plus_model.py (class SustainPlus);
; every routine here says which method it is. The test
; tools/tests/test_sustain_plus_asm.py compares them in the simulator.
;
; Knobs (0-255; Mode 0 or 1): Amount, Mode, Harmonic, Attack, Release,
; Growl, Wander, Sens, Track (P_*).
;
; process contract (as the other modules): R4 = buffer in pairs (x0 is read,
; both are written), R8 = n words (ceil(n/2) pairs), R12 = params, DM(2,I6) =
; pointer to the on flag. Saves the non-scratch registers it uses in memory.
; The pedal sends 64 pairs; with fewer, or more, it also works.
;
; FX1 areas (docs/custom-effects.md): code from 0xAC00B (the first 7 words are
; the module's header), the two entry pointers at 0xB2000 and data 2 at
; 0xC0000 (0x1000 words: constants, state and buffers).

        .equ CODE_BASE, 0xAC020
        .equ PTRS_BASE, 0xB2000
        .equ CONST_BASE, 0xC0000
        .equ RING, 0xC0400             ; 1024 samples at FS/4, twice
        .equ SNAP, 0xC0C00             ; the 1024 samples of a chord
        .equ RING_MASK, 1023
        .equ LAGS, 42                  ; lags per block (four blocks)
        .equ PASSES, 21                ; two lags per pass
; A voice: 6 oscillators of 6 words (re, im, weight, its target, cos, sin)
        .equ V_ENV, 36
        .equ V_GAIN, 37
        .equ V_PULL, 38
        .equ V_DCX, 39
        .equ V_DCY, 40
        .equ V_SIZE, 41
        .include "sustain_plus_data.inc"

        .code CODE_BASE

; init(params)
init:
        DM(sv_i0) = I0                 ; reset_state uses I0
        CALL reset_state
        R0 = -1
        DM(s_growl) = R0
        R0 = 0
        DM(was_on) = R0
        I0 = DM(sv_i0)
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; reset_state: SustainPlus.__init__. Clobbers R0, R1, I0.
reset_state:
        I0 = st_first
        R0 = 0
        LCNTR = st_last - st_first, DO rs_a UNTIL LCE
rs_a:
        DM(I0,M6) = R0
        I0 = RING
        LCNTR = LONG + LONG + LONG, DO rs_b UNTIL LCE
rs_b:
        DM(I0,M6) = R0
        R0 = 1.0                       ; oscillators and turns at (1, 0)
        I0 = voice_a
        LCNTR = 6, DO rs_c UNTIL LCE
        DM(0,I0) = R0
        DM(4,I0) = R0
        DM(V_SIZE,I0) = R0
        DM(V_SIZE + 4,I0) = R0
rs_c:
        MODIFY(I0,6)
        DM(s_lift) = R0
        R0 = voice_a
        DM(s_voice) = R0
        R0 = voice_b
        DM(s_old) = R0
        R0 = 999
        DM(s_since) = R0
        R0 = 1
        DM(s_seed) = R0
        R0 = RING + LONG - WINDOW - LAG_MAX - 1
        RTS (DB)
        DM(s_window) = R0
        NOP

; --- Mathematics (argument and result in F0; they clobber R0-R3 and I4) ----

; Degree-6 polynomial of the table at I4 at F0: F2.
horner6:
        MODIFY(I4,6)
        R2 = DM(I4,M7)
        LCNTR = 6, DO horner6_end UNTIL LCE
        F2 = F2 * F0
        R3 = DM(I4,M7)
horner6_end:
        F2 = F2 + F3
        RTS

; log2f: x > 0 normal.
log2f:
        R1 = LSHIFT R0 BY -23
        R2 = 127
        R1 = R1 - R2
        F1 = FLOAT R1                  ; exponent
        R2 = 0x7FFFFF
        R0 = R0 AND R2
        R2 = 0x3F800000
        R0 = R0 OR R2                  ; mantissa
        R2 = 1.0
        F0 = F0 - F2
        I4 = log2_c
        CALL horner6
        F0 = F0 * F2
        RTS (DB)
        F0 = F1 + F0
        NOP

; exp2f: 2^y, y clipped to [-125, 126].
exp2f:
        R1 = -125.0
        F0 = MAX(F0, F1)
        R1 = 126.0
        F0 = MIN(F0, F1)
        R1 = FIX F0
        F2 = FLOAT R1
        F0 = F0 - F2
        I4 = exp2_c
        CALL horner6
        R1 = LSHIFT R1 BY 23
        RTS (DB)
        R0 = R2 + R1
        NOP

; recipf: 1/x for x > 0 (does not touch I4).
recipf:
        R1 = 0x7EF311C3
        R1 = R1 - R0
        R3 = 2.0
        F2 = F0 * F1
        F2 = F3 - F2
        F1 = F1 * F2
        F2 = F0 * F1
        F2 = F3 - F2
        F1 = F1 * F2
        F2 = F0 * F1
        RTS (DB)
        F2 = F3 - F2
        F0 = F1 * F2

; sqrtf: x >= 0 (from 1e-30: at 0 the iteration would overflow). F1 =
; 1/sqrt(x).
sqrtf:
        R1 = 1.0e-30
        F0 = MAX(F0, F1)
        R1 = LSHIFT R0 BY -1
        R2 = 0x5F3759DF
        R1 = R2 - R1
        LCNTR = 3, DO sqrtf_end UNTIL LCE
        F2 = F1 * F1
        F2 = F0 * F2
        R3 = 0.5
        F2 = F3 * F2
        R3 = 1.5
        F2 = F3 - F2
sqrtf_end:
        F1 = F1 * F2
        RTS (DB)
        F0 = F0 * F1
        NOP

; near(F0, F1, F2 = 2^(cents/1200)): condition LT if they are nearer.
near:
        F3 = MAX(F0, F1)
        F0 = MIN(F0, F1)
        F0 = F0 * F2
        COMP(F3, F0)
        RTS

; soft_clip: F0 = _clip(F0). Clobbers F1, F2.
soft_clip:
        R1 = 1.0
        F0 = MIN(F0, F1)
        F1 = -F1
        F0 = MAX(F0, F1)
        F1 = F0 * F0
        F1 = F1 * F0
        R2 = 0.3333333333333333
        F1 = F1 * F2
        RTS (DB)
        F0 = F0 - F1
        NOP

; --- process ----------------------------------------------------------------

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
        DM(s_buf) = R4
        R2 = DM(was_on)
        R2 = PASS R2
        IF NE JUMP running
        CALL reset_state
        R2 = 1
        DM(was_on) = R2
running:
        I5 = R12
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1
        DM(s_left) = R8
next_chunk:                            ; up to BLOCK pairs
        R8 = DM(s_left)
        R8 = PASS R8
        IF LE JUMP done
        R0 = BLOCK
        R1 = R8 - R0
        IF GT R8 = PASS R0
        IF LT R1 = R1 - R1
        DM(s_left) = R1
        DM(s_n) = R8
        I0 = DM(s_buf)
        I1 = xbuf
        R9 = 0
        LCNTR = R8, DO copy_in UNTIL LCE
        R0 = DM(I0,2)
        F1 = F0 * F0
        F9 = F9 + F1
copy_in:
        DM(I1,M6) = R0
; A sample that is not a number would stay for ever in the state, here and in
; every effect that follows: such a block is silence, and all starts again.
        CALL finite
        IF EQ JUMP broken_input
        CALL control
        CALL hear
        I2 = DM(s_voice)
        CALL sing
        I2 = DM(s_old)
        R1 = 0.00001
        R0 = DM(V_GAIN,I2)
        COMP(F0, F1)
        IF LE JUMP copy_out
        CALL sing
copy_out:
        I0 = DM(s_buf)
        R8 = DM(s_n)
        R9 = 0
        LCNTR = R8, DO copy_end UNTIL LCE
        R0 = DM(I0,M6)
        F1 = F0 * F0
        F9 = F9 + F1
copy_end:
        DM(I0,M6) = R0
        CALL finite
        IF EQ JUMP broken_output
chunk_done:
        R0 = DM(s_buf)
        R8 = DM(s_n)
        R0 = R0 + R8
        R0 = R0 + R8
        DM(s_buf) = R0
        JUMP next_chunk
broken_input:
        I0 = xbuf
        R8 = DM(s_n)
        R0 = 0
        LCNTR = R8, DO br_zero UNTIL LCE
br_zero:
        DM(I0,M6) = R0
broken_output:                         ; the guitar alone
        CALL reset_state
        I0 = DM(s_buf)
        I1 = xbuf
        R8 = DM(s_n)
        LCNTR = R8, DO br_copy UNTIL LCE
        R0 = DM(I1,M6)
        DM(I0,M6) = R0
br_copy:
        DM(I0,M6) = R0
        JUMP chunk_done

; finite: condition EQ if F9 is infinite or not a number. Clobbers R0, R1.
finite:
        R1 = 0x7F800000
        R0 = R9 AND R1
        R0 = R0 - R1
        RTS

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

; --- Once per sample --------------------------------------------------------

; hear: the low-passes of block(), and one of every four samples to RING.
hear:
        I0 = xbuf
        I2 = t_lp1
        I3 = s_lp
        CALL lowpass
        I0 = mix
        I2 = t_lp2
        I3 = s_lp + 2
        CALL lowpass
        R8 = DM(s_n)
        R8 = LSHIFT R8 BY -2
        R8 = PASS R8
        IF EQ JUMP li_none
        I0 = mix
        R4 = DM(s_pos)
        R5 = RING
        R6 = RING_MASK
        LCNTR = R8, DO li_end UNTIL LCE
        R1 = R4 + R5
        I1 = R1
        R4 = R4 + 1
        R4 = R4 AND R6
        R0 = DM(I0,4)
        DM(0,I1) = R0
li_end:
        DM(LONG,I1) = R0
        DM(s_pos) = R4
li_none:
        RTS

; lowpass: I0 to mix, coefficients (b0, a1, a2) at I2, state at I3.
; b1 = 2 b0 and b2 = b0. Clobbers R0-R9, I1.
lowpass:
        I1 = mix
        R8 = DM(s_n)
        R4 = DM(0,I2)
        R5 = DM(1,I2)
        R6 = DM(2,I2)
        R1 = DM(0,I3)
        R2 = DM(1,I3)
        LCNTR = R8, DO lp_end UNTIL LCE
        R0 = DM(I0,M6)
        F3 = F4 * F0                   ; b0 x
        F7 = F3 + F1                   ; y
        F9 = F5 * F7
        F1 = F3 + F3
        F1 = F1 - F9
        F1 = F1 + F2
        F9 = F6 * F7
        F2 = F3 - F9
lp_end:
        DM(I1,M6) = F7
        DM(0,I3) = R1
        RTS (DB)
        DM(1,I3) = R2
        NOP

; sing: _add: the voice at I2 to x0 of the buffer. Clobbers R0-R15, I0, I1,
; I3.
sing:
        I1 = mix
        R0 = 0
        R8 = DM(s_n)
        LCNTR = R8, DO si_zero UNTIL LCE
si_zero:
        DM(I1,M6) = R0
        DM(s_osc) = I2
        R2 = DM(V_PULL,I2)
        R7 = 0.5
        R10 = 1.5
        LCNTR = 6, DO si_osc UNTIL LCE
        R0 = DM(0,I2)                  ; re
        R1 = DM(1,I2)                  ; im
        R11 = DM(2,I2)                 ; weight
        R14 = DM(3,I2)
        F14 = F14 - F11
        R3 = K_INV_N
        F14 = F14 * F3
        R4 = DM(4,I2)                  ; cos
        R5 = DM(5,I2)                  ; sin
        I0 = xbuf
        I1 = mix
        R8 = DM(s_n)
        LCNTR = R8, DO si_in UNTIL LCE
        F8 = F0 * F4, R6 = DM(I0,M6)
        F12 = F1 * F5
        F13 = F2 * F6, F9 = F8 - F12
        F8 = F0 * F5, F3 = F9 + F13    ; re'
        F12 = F1 * F4
        F1 = F8 + F12                  ; im'
        F8 = F3 * F3
        F12 = F1 * F1
        F12 = F8 + F12
        F12 = F12 * F7
        F6 = F10 - F12                 ; back to the unit circle
        F0 = F3 * F6, F11 = F11 + F14, R13 = DM(I1,M5)
        F1 = F1 * F6
        F8 = F0 * F11
        F13 = F8 + F13
si_in:
        DM(I1,M6) = F13
        DM(0,I2) = R0
        DM(1,I2) = R1
        DM(2,I2) = R11
si_osc:
        MODIFY(I2,6)
; Growl, no DC, level.
        I2 = DM(s_osc)
        R0 = DM(s_swell)
        R1 = DM(V_ENV,I2)
        F1 = F0 * F1                   ; the gain at the end
        R9 = DM(V_GAIN,I2)
        DM(V_GAIN,I2) = R1
        F1 = F1 - F9
        R3 = K_INV_N
        F10 = F1 * F3                  ; its step
        R4 = DM(s_drive)
        R5 = DM(s_bias)
        R6 = DM(s_makeup)
        R7 = 0.3333333333333333
        R11 = 1.0
        F12 = -F11
        R13 = 0.9985
        R14 = DM(V_DCX,I2)
        R15 = DM(V_DCY,I2)
        I0 = DM(s_buf)
        I1 = mix
        R8 = DM(s_n)
        LCNTR = R8, DO si_out UNTIL LCE
        F9 = F9 + F10, R0 = DM(I1,M6)
        F0 = F4 * F0
        F0 = F0 + F5
        F0 = MIN(F0, F11)
        F0 = MAX(F0, F12)
        F1 = F0 * F0
        F1 = F1 * F0
        F1 = F1 * F7
        F0 = F0 - F1
        F0 = F6 * F0
        F1 = F0 - F14
        F15 = F13 * F15
        F15 = F1 + F15
        F14 = PASS F0, R2 = DM(I0,M5)
        F1 = F9 * F15
        F2 = F2 + F1
si_out:
        DM(I0,2) = F2
        DM(V_DCX,I2) = R14
        RTS (DB)
        DM(V_DCY,I2) = R15
        NOP

; --- Pitch detection ---------------------------------------------------------

; correlate: a quarter of the correlations of pitch(): r[lag] = sum of
; x[i] x[lag + i] over WINDOW, for LAGS lags from s_lag. Two lags per pass, so
; that each sample is loaded once: one cycle per product. Clobbers R0-R15,
; I0, I1, I3.
correlate:
        R6 = DM(s_window)
        R4 = DM(s_lag)
        R7 = R6 + R4
        R5 = r_buf
        R5 = R5 + R4
        I3 = R5
        R5 = LAGS
        R4 = R4 + R5
        DM(s_lag) = R4
        R2 = 2
        LCNTR = PASSES, DO co_end UNTIL LCE
        I0 = R6
        I1 = R7
        R7 = R7 + R2
        R9 = 0
        R12 = 0
        R13 = 0
        F0 = DM(I0,M6)
        F4 = DM(I1,M6)
        LCNTR = 128, DO co_in UNTIL LCE
        F8 = F0 * F4, F13 = F9 + F13, F5 = DM(I1,M6)
        F9 = F0 * F5, F12 = F8 + F12, F1 = DM(I0,M6)
        F8 = F1 * F5, F13 = F9 + F13, F4 = DM(I1,M6)
co_in:
        F9 = F1 * F4, F12 = F8 + F12, F0 = DM(I0,M6)
        F13 = F9 + F13
        DM(I3,M6) = F12
co_end:
        DM(I3,M6) = F13
        RTS

; find_pitch: the rest of pitch(): F0 = Hz, F1 = clarity (0, 0 if there is
; none). Clobbers R0-R15, I0-I4.
find_pitch:
        I0 = DM(s_window)
        R8 = 0
        LCNTR = WINDOW, DO fp_e0 UNTIL LCE
        R0 = DM(I0,M6)
        F0 = F0 * F0
fp_e0:
        F8 = F8 + F0                   ; e0
        R1 = 0.000000001
        COMP(F8, F1)
        IF LT JUMP fp_none
        F9 = PASS F8                   ; e
        I0 = DM(s_window)
        R0 = DM(s_window)
        R1 = WINDOW
        R0 = R0 + R1
        I1 = R0
        I3 = r_buf
        LCNTR = LAG_MAX + 1, DO fp_norm UNTIL LCE
        F0 = F8 + F9
        CALL recipf
        R1 = DM(I3,M5)
        F1 = F1 + F1
        F1 = F0 * F1
        DM(I3,M6) = R1                 ; n[lag]
        R0 = DM(I1,M6)
        R1 = DM(I0,M6)
        F0 = F0 * F0
        F1 = F1 * F1
        F0 = F0 - F1
fp_norm:
        F9 = F9 + F0
; Past the peak at zero.
        I0 = r_buf + 1
        R8 = 1
        R4 = LAG_MAX
fp_zero:
        R0 = R8 - R4
        IF GE JUMP fp_none
        R0 = DM(I0,M6)
        F0 = PASS F0
        IF LE JUMP fp_past
        R8 = R8 + 1
        JUMP fp_zero
fp_past:
        R0 = LAG_MIN
        R1 = R8 - R0
        IF LT R8 = PASS R0
; The peaks: (lag, value) of each one's top at tops.
        R0 = r_buf - 1
        R0 = R0 + R8
        I0 = R0
        I3 = tops
        R13 = 0                        ; how many
        R12 = 0                        ; the best
        R4 = DM(I0,M6)                 ; l
        R5 = DM(I0,M6)                 ; m
fp_peak:
        R0 = LAG_MAX
        R0 = R8 - R0
        IF GE JUMP fp_choose
        R6 = DM(I0,M6)                 ; r
        F5 = PASS F5
        IF LE JUMP fp_next
        COMP(F4, F5)
        IF GE JUMP fp_next
        COMP(F5, F6)
        IF LT JUMP fp_next
        F9 = F4 - F6
        R7 = 0.0
        F0 = F5 + F5
        F0 = F0 - F4
        F0 = F0 - F6                   ; -d
        F0 = PASS F0
        IF LE JUMP fp_flat
        CALL recipf
        R1 = -0.5
        F7 = F9 * F1
        F7 = F7 * F0                   ; s
fp_flat:
        F0 = FLOAT R8
        F0 = F0 + F7
        DM(I3,M6) = R0
        R1 = 0.25
        F0 = F1 * F9
        F0 = F0 * F7
        F0 = F5 - F0
        DM(I3,M6) = R0
        F12 = MAX(F12, F0)
        R13 = R13 + 1
fp_next:
        R4 = R5
        R5 = R6
        R8 = R8 + 1
        JUMP fp_peak
fp_choose:                             ; the first one nearly as good
        R13 = PASS R13
        IF EQ JUMP fp_none
        R1 = 0.92
        F1 = F1 * F12
        I0 = tops
fp_first:
        R10 = DM(I0,M6)                ; its lag: the period
        R11 = DM(I0,M6)                ; its value: the clarity
        COMP(F11, F1)
        IF LT JUMP fp_first
; High notes: a later period gives the same with less error.
        R1 = 0.85
        F12 = F1 * F12
        F0 = PASS F10
        CALL recipf
        F9 = PASS F0                   ; 1 / period
        I0 = tops
fp_later:
        R4 = DM(I0,M6)
        R5 = DM(I0,M6)
        COMP(F5, F12)
        IF LE JUMP fp_skip
        F6 = F4 * F9
        R7 = FIX F6                    ; k
        R0 = 1
        R0 = R7 - R0
        IF LE JUMP fp_skip
        F7 = FLOAT R7
        F6 = F6 - F7
        F6 = ABS F6
        R0 = 0.12
        COMP(F6, F0)
        IF GE JUMP fp_skip
        F0 = PASS F7
        CALL recipf
        F10 = F4 * F0
        F0 = PASS F10
        CALL recipf
        F9 = PASS F0
fp_skip:
        R13 = R13 - 1
        IF NE JUMP fp_later
        R0 = K_RATE
        F0 = F0 * F9
        RTS (DB)
        F1 = PASS F11
        NOP
fp_none:
        R0 = 0
        RTS (DB)
        R1 = 0
        NOP

; --- Chords ------------------------------------------------------------------

; take_chord: the last LONG samples with a Hann window to SNAP. Clobbers
; R0-R7, I0, I1.
take_chord:
        R0 = DM(s_pos)
        R1 = RING
        R0 = R0 + R1
        I0 = R0
        I1 = SNAP
        R4 = K_WIN_C
        R5 = K_WIN_S
        R6 = 0.5                       ; 0.5 cos, 0.5 sin
        R7 = 0
        R2 = 0.5
        LCNTR = LONG, DO tc_end UNTIL LCE
        R0 = DM(I0,M6)
        F1 = F2 - F6
        F0 = F0 * F1
        DM(I1,M6) = R0
        F0 = F6 * F4
        F1 = F7 * F5
        F3 = F6 * F5
        F6 = F0 - F1
        F1 = F7 * F4
tc_end:
        F7 = F3 + F1
        R0 = 0
        RTS (DB)
        DM(s_partial) = R0
        NOP

; partial: the power of the next semitone (the loop of strongest()).
; Clobbers R0-R15, I0, I3.
partial:
        R14 = DM(s_partial)
        R0 = PARTIALS
        R0 = R14 - R0
        IF GE JUMP pa_done
        R1 = t_turn
        R1 = R1 + R14
        I3 = R1
        I0 = SNAP
        R4 = 0                         ; a, b
        R5 = 0
        R0 = DM(0,I3)                  ; c
        R10 = DM(I0,M6)
        LCNTR = 512, DO pa_end UNTIL LCE
        F8 = F0 * F4
        F9 = F10 - F5, R10 = DM(I0,M6)
        F5 = F8 + F9
        F8 = F0 * F5
        F9 = F10 - F4, R10 = DM(I0,M6)
pa_end:
        F4 = F8 + F9
        F1 = F4 * F4                   ; a a + b b - c a b
        F2 = F5 * F5
        F1 = F1 + F2
        F2 = F0 * F4
        F2 = F2 * F5
        F1 = F1 - F2
        R2 = power
        R2 = R2 + R14
        I3 = R2
        R14 = R14 + 1
        DM(s_partial) = R14
        DM(0,I3) = R1
pa_done:
        RTS

; strongest: F0 = Hz, with every power known. Clobbers R0-R9, I0, I4.
strongest:
        I0 = power + 1
        R4 = 0
        R5 = -1.0
        R6 = 1
        LCNTR = PARTIALS - 2, DO st_max UNTIL LCE
        R4 = R4 + 1
        R0 = DM(I0,M6)
        COMP(F0, F5)
        IF GT R6 = PASS R4
        IF GT F5 = PASS F0
st_max:
        NOP
        R0 = power - 1
        R0 = R0 + R6
        I0 = R0
        R1 = 1.0e-30
        R0 = DM(0,I0)
        F0 = MAX(F0, F1)
        CALL log2f
        F7 = PASS F0                   ; l
        R1 = 1.0e-30
        R0 = DM(1,I0)
        F0 = MAX(F0, F1)
        CALL log2f
        F8 = PASS F0                   ; m
        R1 = 1.0e-30
        R0 = DM(2,I0)
        F0 = MAX(F0, F1)
        CALL log2f
        F9 = F7 - F0                   ; l - r
        F1 = F8 + F8
        F1 = F1 - F7
        F0 = F1 - F0                   ; -d
        R8 = 0
        F0 = PASS F0
        IF LE JUMP st_flat
        CALL recipf
        R1 = -0.5
        F8 = F9 * F1
        F8 = F8 * F0
        F8 = MAX(F8, F1)
        F1 = -F1
        F8 = MIN(F8, F1)
st_flat:
        R0 = 0.08333333333333333
        F0 = F8 * F0
        CALL exp2f
        R1 = t_partials
        R1 = R1 + R6
        I0 = R1
        NOP
        R1 = DM(0,I0)
        RTS (DB)
        F0 = F0 * F1
        NOP

; --- The note ----------------------------------------------------------------

; start_note: _start(F0). Clobbers R0-R3, I0, I1.
start_note:
        DM(s_f0) = R0
        I0 = DM(s_voice)               ; the weaker voice takes the new note
        I1 = DM(s_old)
        R0 = DM(V_GAIN,I0)
        R1 = DM(V_GAIN,I1)
        COMP(F0, F1)
        IF LT JUMP sn_same
        DM(s_voice) = I1
        DM(s_old) = I0
sn_same:
        I0 = DM(s_old)
        R0 = 0
        NOP
        DM(V_PULL,I0) = R0
        DM(s_grown) = R0
        DM(s_fade) = R0
        DM(s_other) = R0
        DM(s_seen) = R0
        DM(s_duck) = R0
        DM(s_age) = R0
        R1 = DM(s_level)
        DM(s_peak) = R1
        R0 = DM(s_on)                  ; no attack: as loud as the last one
        R0 = PASS R0
        IF EQ JUMP sn_ref
        R0 = DM(s_since)
        R2 = 60
        R0 = R0 - R2
        IF GE JUMP sn_kept
sn_ref:
        DM(s_ref) = R1
sn_kept:
        R0 = 1
        DM(s_on) = R0
        DM(s_clearing) = R0
        R1 = 1.0                       ; lift
        R0 = DM(s_mode)
        R0 = PASS R0
        IF NE JUMP sn_sustain
        R0 = K_OLD_I
        DM(s_old_fade) = R0
        R0 = DM(s_f0)
        R2 = K_LIFT
sn_lift:
        F3 = F0 * F1
        COMP(F3, F2)
        IF GE JUMP sn_end
        F1 = F1 + F1
        JUMP sn_lift
sn_sustain:
        R0 = K_OLD_II
        DM(s_old_fade) = R0
sn_end:
        RTS (DB)
        DM(s_lift) = R1
        NOP

; octave: F0 = the note s_f moved F5 times (F6 = 1/F5) towards s_f0;
; condition LT if that is within F2 of s_f0. Also F7 = it. Clobbers R0-R3.
octave:
        R0 = DM(s_f)
        R1 = DM(s_f0)
        COMP(F0, F1)
        IF GT F5 = PASS F6
        F0 = F0 * F5
        F7 = PASS F0
        JUMP near

; follow: _follow(s_f). Clobbers R0-R7, I0, I1.
follow:
        R0 = DM(s_on)
        R0 = PASS R0
        IF EQ JUMP fo_silent
        R0 = DM(s_since)
        R1 = 60
        R0 = R0 - R1
        IF LT JUMP fo_attack
        R5 = 2.0
        R6 = 0.5
        R2 = K_NEAR_100
        CALL octave
        IF LT JUMP fo_octave
        R5 = 4.0
        R6 = 0.25
        R2 = K_NEAR_100
        CALL octave
        IF LT JUMP fo_octave
        R5 = 3.0
        R6 = 0.3333333333333333
        R2 = K_NEAR_35
        CALL octave
        IF GE JUMP fo_attack
        RTS
fo_octave:
        DM(s_f) = R7
fo_attack:
        R0 = DM(s_f)
        R1 = DM(s_f0)
        R2 = K_NEAR_130
        CALL near
        IF GE JUMP fo_another
        R0 = DM(s_age)                 ; the same note
        R1 = 40
        R0 = R0 - R1
        IF GE JUMP fo_track
        R2 = 0.5
        JUMP fo_move
fo_track:
        R2 = DM(s_track)
        R1 = 0.6
        F2 = F1 * F2
fo_move:
        R0 = DM(s_f)
        R1 = DM(s_f0)
        F0 = F0 - F1
        F0 = F2 * F0
        F0 = F1 + F0
        DM(s_f0) = R0
        R0 = 0
        DM(s_other) = R0
        DM(s_seen) = R0
        R1 = DM(s_since)
        R2 = 28
        R1 = R1 - R2
        IF LT RTS
        DM(s_duck) = R0
        RTS
fo_silent:
        R1 = DM(s_f0)                  ; perhaps still the last note
        F1 = PASS F1
        IF EQ JUMP fo_count
        R0 = DM(s_since)
        R2 = 28
        R0 = R0 - R2
        IF GE JUMP fo_count
        R0 = DM(s_f)
        R2 = K_NEAR_60
        CALL near
        IF LT RTS
        JUMP fo_count
fo_another:
        R0 = DM(s_since)               ; the string is dying
        R1 = 60
        R0 = R0 - R1
        IF LE JUMP fo_count
        R0 = DM(s_peak)
        R1 = 0.1
        F0 = F0 * F1
        R1 = DM(s_level)
        COMP(F1, F0)
        IF LT RTS
fo_count:
        R4 = 1                         ; times in a row
        R0 = DM(s_seen)
        R0 = PASS R0
        IF EQ JUMP fo_seen
        R0 = DM(s_f)
        R1 = DM(s_other)
        R2 = K_NEAR_60
        CALL near
        IF GE JUMP fo_seen
        R4 = DM(s_seen)
        R4 = R4 + 1
fo_seen:
        DM(s_seen) = R4
        R0 = DM(s_f)
        DM(s_other) = R0
        R5 = 2                         ; and how many are needed
        R0 = DM(s_on)
        R0 = PASS R0
        IF EQ JUMP fo_enough
        R5 = 3
        R0 = DM(s_since)
        R1 = 60
        R0 = R0 - R1
        IF LT JUMP fo_enough
        R5 = 5
        R0 = DM(s_clear)
        R1 = 0.93
        COMP(F0, F1)
        IF GE JUMP fo_enough
        R5 = 10
fo_enough:
        R4 = R4 - R5
        IF LT RTS
        R0 = DM(s_f)
        JUMP start_note

; --- Once per block ----------------------------------------------------------

; growl: _shape_for(R0). Clobbers R0-R9, I0, I1.
growl:
        DM(s_growl) = R0
        F0 = FLOAT R0
        R1 = K_INV255
        F0 = F0 * F1
        R1 = 0.35
        F6 = F0 * F1
        DM(s_bias) = F6
        F0 = F0 * F0
        R1 = 1.6
        F0 = F0 * F1
        R1 = 0.05
        F5 = F0 + F1
        DM(s_drive) = F5
        I0 = t_sin
        I1 = mix
        R7 = 0
        LCNTR = 64, DO gr_sum UNTIL LCE
        R0 = DM(I0,M6)
        F0 = F5 * F0
        F0 = F0 + F6
        CALL soft_clip
        DM(I1,M6) = R0
        F7 = F7 + F0
        NOP
gr_sum:
        NOP
        R1 = 0.015625
        F7 = F7 * F1                   ; mean
        I1 = mix
        R0 = 0
        LCNTR = 64, DO gr_var UNTIL LCE
        R2 = DM(I1,M6)
        F2 = F2 - F7
        F2 = F2 * F2
gr_var:
        F0 = F0 + F2
        F0 = F0 * F1                   ; variance
        F0 = F0 + F0
        CALL sqrtf
        RTS (DB)
        DM(s_makeup) = F1
        NOP

; noise: F0 = _noise(), from -1 to 1. Clobbers R1.
noise:
        R0 = DM(s_seed)
        R1 = LSHIFT R0 BY 13
        R0 = R0 XOR R1
        R1 = LSHIFT R0 BY -17
        R0 = R0 XOR R1
        R1 = LSHIFT R0 BY 5
        R0 = R0 XOR R1
        DM(s_seed) = R0
        F0 = FLOAT R0
        RTS (DB)
        R1 = 4.656612873077393e-10
        F0 = F0 * F1

; stop_fast, stop_tail: _stop (a hand, or a string that dies out).
stop_fast:
        R0 = 1
        DM(s_muted) = R0
        R0 = K_FAST
        JUMP stop_end
stop_tail:
        R0 = DM(P_RELEASE,I5)          ; exp(-N/FS/(0.2 50^release))
        F0 = FLOAT R0
        R1 = K_INV255
        F0 = F0 * F1
        R1 = K_LOG50
        F0 = F0 * F1
        F0 = -F0
        CALL exp2f
        R1 = K_TAIL_0
        F0 = F0 * F1
        CALL exp2f
stop_end:
        DM(s_fade) = R0
        R0 = 0
        RTS (DB)
        DM(s_on) = R0
        NOP

; control: _control. xbuf is the block, I5 the params. Clobbers all but I5.
control:
        R0 = DM(P_GROWL,I5)
        R1 = DM(s_growl)
        R1 = R0 - R1
        IF NE CALL growl
        R0 = DM(P_MODE,I5)
        R1 = 1
        R0 = PASS R0
        IF NE R0 = PASS R1
        DM(s_mode) = R0
        R0 = DM(P_TRACK,I5)
        F0 = FLOAT R0
        R1 = K_INV255
        F0 = F0 * F1
        DM(s_track) = R0
        R0 = DM(P_AMOUNT,I5)
        F0 = FLOAT R0
        F0 = F0 * F1
        DM(s_amount) = R0
        R0 = DM(s_count)
        R0 = R0 + 1
        DM(s_count) = R0
        R0 = DM(s_since)
        R0 = R0 + 1
        DM(s_since) = R0
        R0 = DM(s_age)
        R0 = R0 + 1
        DM(s_age) = R0
; Level of the last ten blocks.
        I0 = xbuf
        R8 = 0
        R4 = DM(s_n)
        LCNTR = R4, DO ct_energy UNTIL LCE
        R0 = DM(I0,M6)
        F0 = F0 * F0
ct_energy:
        F8 = F8 + F0
        R0 = DM(s_ei)
        R1 = energy
        R1 = R0 + R1
        I0 = R1
        R0 = R0 + 1
        R1 = 10
        R1 = R0 - R1
        IF EQ R0 = PASS R1
        DM(s_ei) = R0
        DM(0,I0) = R8
        I0 = energy
        R0 = 0
        LCNTR = 10, DO ct_sum UNTIL LCE
        R1 = DM(I0,M6)
ct_sum:
        F0 = F0 + F1
        R1 = K_INV_10N
        F0 = F0 * F1
        CALL sqrtf
        F11 = PASS F0                  ; F11 = level from here on
        DM(s_level) = R0
        R0 = DM(s_li)
        R1 = levels
        R1 = R0 + R1
        I0 = R1
        R0 = R0 + 1
        R1 = 28
        R1 = R0 - R1
        IF EQ R0 = PASS R1
        DM(s_li) = R0
        R0 = DM(0,I0)
        DM(s_before) = R0
        DM(0,I0) = R11
        I0 = levels
        F10 = PASS F11
        LCNTR = 28, DO ct_min UNTIL LCE
        R1 = DM(I0,M6)
ct_min:
        F10 = MIN(F10, F1)
; Thresholds.
        R0 = DM(P_SENS,I5)
        F0 = FLOAT R0
        R1 = K_INV255
        F0 = F0 * F1
        R1 = K_START_1
        F0 = F0 * F1
        R1 = K_START_0
        F0 = F0 + F1
        CALL exp2f
        DM(s_start) = R0
        R1 = K_END
        F1 = F0 * F1
        DM(s_end) = R1
; An attack?
        COMP(F11, F0)
        IF LE JUMP no_attack
        F1 = F10 + F10
        COMP(F11, F1)
        IF LE JUMP no_attack
        R0 = DM(s_since)
        R1 = 40
        R0 = R0 - R1
        IF LE JUMP no_attack
        R0 = 0
        DM(s_since) = R0
        DM(s_unclear) = R0
        DM(s_muted) = R0
        R2 = DM(s_age)
        R2 = R2 - R1
        IF LE JUMP ct_duck
        R0 = DM(s_on)
ct_duck:
        DM(s_duck) = R0
no_attack:
; The chord that is being looked at: two semitones.
        R0 = DM(s_chord)
        R0 = PASS R0
        IF EQ JUMP ct_pitch
        CALL partial
        CALL partial
ct_pitch:
        R0 = DM(s_count)
        R1 = 3
        R0 = R0 AND R1
        IF NE JUMP ct_part
        DM(s_lag) = R0
        R0 = DM(s_pos)
        R1 = RING + LONG - WINDOW - LAG_MAX - 1
        R0 = R0 + R1
        DM(s_window) = R0
ct_part:
        CALL correlate
        R11 = DM(s_level)
        R0 = DM(s_count)
        R1 = 3
        R0 = R0 AND R1
        R0 = R0 - R1
        IF NE JUMP the_note
        CALL find_pitch
        DM(s_f) = R0
        DM(s_clear) = R1
        R11 = DM(s_level)
; steady: the rest of a string being stopped is not another note.
        R9 = 1
        R0 = DM(s_muted)
        R0 = PASS R0
        IF EQ JUMP ct_steady
        R0 = DM(s_before)
        R1 = 0.7
        F0 = F0 * F1
        COMP(F11, F0)
        IF GT JUMP ct_steady
        R9 = 0
ct_steady:
        R0 = DM(s_clear)
        R1 = K_CLEAR
        COMP(F0, F1)
        IF LE JUMP ct_unclear
        R0 = 0
        DM(s_unclear) = R0
        R0 = DM(s_since)
        R1 = 14
        R0 = R0 - R1
        IF LE JUMP the_note
        R0 = DM(s_on)
        R1 = DM(s_start)
        R0 = PASS R0
        IF EQ JUMP ct_off
        R1 = DM(s_end)
        R9 = 1
ct_off:
        R9 = PASS R9
        IF EQ JUMP the_note
        COMP(F11, F1)
        IF LE JUMP the_note
        CALL follow
        JUMP the_note
ct_unclear:
        R9 = PASS R9
        IF EQ JUMP ct_quiet
        R0 = DM(s_start)
        COMP(F11, F0)
        IF LE JUMP ct_quiet
        R4 = DM(s_unclear)
        R0 = 4
        R4 = R4 + R0
        DM(s_unclear) = R4
        R0 = LISTEN
        R4 = R4 - R0
        IF LT JUMP ct_no_chord
        R0 = DM(s_on)                  ; once after each attack
        R0 = PASS R0
        IF EQ JUMP ct_wanted
        R0 = DM(s_age)
        R1 = DM(s_since)
        R0 = R0 - R1
        IF GT JUMP ct_wanted
ct_no_chord:
        R0 = 0
        DM(s_chord) = R0
        JUMP the_note
ct_quiet:
        R0 = 0
        DM(s_unclear) = R0
        JUMP the_note
ct_wanted:
        R4 = DM(s_chord)               ; the block it began at, or 0
        R4 = PASS R4
        IF NE JUMP ct_waiting
        R0 = DM(s_count)
        DM(s_chord) = R0
        CALL take_chord
        JUMP the_note
ct_waiting:
        R0 = DM(s_count)
        R0 = R0 - R4
        R1 = CHORD_WAIT
        R0 = R0 - R1
        IF LT JUMP the_note
        CALL strongest
        DM(s_f) = R0
        R0 = 0
        DM(s_chord) = R0
        R0 = DM(s_on)
        R0 = PASS R0
        IF EQ JUMP ct_new
        R0 = DM(s_f)
        R1 = DM(s_f0)
        R2 = K_NEAR_130
        CALL near
        IF GE JUMP ct_new
        R0 = 0                         ; the same note goes on
        DM(s_age) = R0
        JUMP the_note
ct_new:
        R0 = DM(s_f)
        CALL start_note

; How loud it was, and whether it ends.
the_note:
        R11 = DM(s_level)
        R0 = DM(s_on)
        R0 = PASS R0
        IF EQ JUMP envelope
        R10 = DM(s_ref)
        COMP(F11, F10)
        IF GT JUMP tn_louder
        R0 = DM(s_age)
        R1 = 50
        R0 = R0 - R1
        IF GE JUMP tn_held
        R0 = DM(s_since)
        R1 = 110
        R0 = R0 - R1
        IF GE JUMP tn_held
tn_louder:
        DM(s_ref) = R11
        R0 = DM(s_peak)
        F0 = MAX(F0, F11)
        DM(s_peak) = R0
        JUMP tn_end
tn_held:
        R0 = DM(s_mode)
        R0 = PASS R0
        IF EQ JUMP tn_end
        R4 = DM(s_amount)
        R1 = 0.97
        COMP(F4, F1)
        IF GE JUMP tn_end
        R1 = K_LOG25                   ; the note still fades, slower
        F0 = F4 * F1
        F0 = -F0
        CALL exp2f
        R1 = K_HOLD_0
        F0 = F0 * F1
        CALL exp2f
        F0 = F0 * F10
        DM(s_ref) = R0
tn_end:
        R0 = DM(s_mode)
        R0 = PASS R0
        IF EQ JUMP tn_ends
        R0 = DM(P_RELEASE,I5)
        R1 = 250
        R0 = R0 - R1
        IF GE JUMP envelope            ; for ever
tn_ends:
        R9 = DM(s_before)
        R0 = DM(s_since)
        R1 = 60
        R0 = R0 - R1
        IF LE JUMP tn_low
        R0 = 0.16
        F0 = F0 * F9
        COMP(F11, F0)
        IF GE JUMP tn_low
        CALL stop_fast
        JUMP envelope
tn_low:
        R0 = DM(s_end)
        COMP(F11, F0)
        IF GE JUMP envelope
        R0 = 0.4
        F0 = F0 * F9
        COMP(F11, F0)
        IF LT JUMP tn_mute
        R1 = 1.0e-9                    ; a palm mute falls fast from the start
        F0 = MAX(F11, F1)
        CALL log2f
        F8 = PASS F0
        R0 = DM(s_ref)
        R1 = 1.0e-9
        F0 = MAX(F0, F1)
        CALL log2f
        F8 = F0 - F8
        R0 = DM(s_age)
        F0 = FLOAT R0
        R1 = K_PALM
        F0 = F0 * F1
        COMP(F8, F0)
        IF GT JUMP tn_mute
        CALL stop_tail
        JUMP envelope
tn_mute:
        CALL stop_fast

envelope:
        I1 = DM(s_voice)
        R0 = DM(s_clearing)
        R0 = PASS R0
        IF EQ JUMP en_clear
        R0 = 0
        DM(V_PULL,I1) = R0
        R1 = DM(V_ENV,I1)
        R2 = 0.7
        F1 = F1 * F2
        R2 = DM(V_GAIN,I1)
        R3 = 0.0003
        COMP(F2, F3)
        IF GE JUMP en_clearing
        DM(V_GAIN,I1) = R0
        DM(V_DCX,I1) = R0
        DM(V_DCY,I1) = R0
        DM(V_ENV,I1) = R0
        DM(s_clearing) = R0            ; and it starts in this same block
        JUMP en_clear
en_clearing:
        DM(V_ENV,I1) = R1
        JUMP drift
en_clear:
        R0 = DM(s_on)
        R0 = PASS R0
        IF NE JUMP en_on
        R0 = DM(V_ENV,I1)
        R1 = DM(s_fade)
        F0 = F0 * F1
        R1 = 0.000001                  ; silence, not a tail of numbers ever
        COMP(F0, F1)                   ; smaller for the effects that follow
        IF LT F0 = F0 - F0
        DM(V_ENV,I1) = R0
        JUMP drift
en_on:
        R4 = DM(P_ATTACK,I5)
        F4 = FLOAT R4
        R1 = K_INV255
        F4 = F4 * F1
        R8 = DM(s_mode)
        R1 = K_LOG50
        R5 = K_GROW_II
        R8 = PASS R8
        IF NE JUMP en_grow
        R1 = K_LOG40
        R5 = K_GROW_I
en_grow:
        F0 = F4 * F1
        F0 = -F0
        CALL exp2f
        F0 = F0 * F5
        R1 = DM(s_grown)
        F0 = F0 + F1
        R1 = 1.0
        F0 = MIN(F0, F1)
        DM(s_grown) = R0
        F1 = F0 + F0
        R2 = 3.0
        F1 = F2 - F1
        F0 = F0 * F0
        F6 = F0 * F1                   ; shape
        R10 = DM(s_ref)
        R7 = DM(s_amount)
        R0 = DM(s_mode)
        R0 = PASS R0
        IF NE JUMP en_sustain
        R1 = 1.4
        F7 = F7 * F1
        F7 = F7 * F10
        JUMP en_target
en_sustain:
        F0 = PASS F10
        CALL recipf
        F0 = F0 * F11
        F0 = F0 * F0
        R1 = 1.0
        F0 = F1 - F0
        R1 = 0
        F0 = MAX(F0, F1)
        CALL sqrtf                     ; what the string lost
        R1 = 4.0
        F7 = F7 * F1
        R1 = 1.0
        F7 = MIN(F7, F1)
        F7 = F7 * F0
        F7 = F7 * F10
en_target:
        F7 = F7 * F6
        R1 = K_SQRT2
        F7 = F7 * F1
        R5 = 0.047                     ; how fast it may fall
        R0 = DM(s_duck)
        R0 = PASS R0
        IF EQ JUMP en_move
        R0 = DM(s_since)
        R1 = 100
        R0 = R0 - R1
        IF GE JUMP en_move
        R1 = 0.1
        F7 = F7 * F1
        R5 = 0.11
en_move:
        R1 = K_MOST
        F7 = MIN(F7, F1)
        R0 = DM(V_ENV,I1)
        R1 = 0.135
        COMP(F7, F0)
        IF GT F5 = PASS F1
        F7 = F7 - F0
        F7 = F7 * F5
        F0 = F0 + F7
        DM(V_ENV,I1) = R0

drift:
        R4 = DM(P_WANDER,I5)
        F4 = FLOAT R4
        R1 = K_INV255
        F4 = F4 * F1
        R5 = 9.0
        R6 = 0.006
        CALL noise
        F0 = F0 * F5
        R1 = DM(s_drift)
        F0 = F0 - F1
        F0 = F0 * F6
        F7 = F1 + F0
        DM(s_drift) = R7
        CALL noise
        F0 = F0 * F5
        R1 = DM(s_drift + 1)
        F0 = F0 - F1
        F0 = F0 * F6
        F0 = F1 + F0
        DM(s_drift + 1) = R0
        R1 = K_SWELL
        F0 = F0 * F1
        F0 = F0 * F4
        CALL exp2f
        DM(s_swell) = R0
        R1 = K_BEND
        F0 = F7 * F1
        F0 = F0 * F4
        CALL exp2f                     ; bend
        R1 = DM(s_f0)
        F0 = F0 * F1
        R1 = DM(s_lift)
        F14 = F0 * F1                  ; base: the lowest oscillator
        I0 = DM(s_old)
        R1 = DM(s_old_fade)
        R0 = DM(V_ENV,I0)
        F0 = F0 * F1
        DM(V_ENV,I0) = R0
        R0 = DM(s_clearing)
        R0 = PASS R0
        IF NE RTS
; Weights of the harmonics.
        I1 = DM(s_voice)
        R0 = DM(P_HARMONIC,I5)
        F0 = FLOAT R0
        R1 = K_INV255
        F0 = F0 * F1
        R1 = 4.0
        F0 = F0 * F1
        R4 = TRUNC F0
        R1 = 3
        R2 = R4 - R1
        IF GT R4 = PASS R1
        F5 = FLOAT R4
        F5 = F0 - F5                   ; part
        R1 = LSHIFT R4 BY 1
        R4 = R1 + R4
        R4 = LSHIFT R4 BY 1            ; 6 i
        R1 = t_shapes
        R4 = R4 + R1
        I0 = R4
        R6 = 1.0
        F6 = F6 - F5                   ; 1 - part
        F13 = PASS F14
        R12 = 5000.0
        R15 = 0
        R10 = 0
        LCNTR = 6, DO we_sum UNTIL LCE
        R1 = DM(0,I0)
        R2 = DM(6,I0)
        F1 = F6 * F1
        F2 = F5 * F2
        F1 = F1 + F2
        COMP(F13, F12)                 ; nothing above 5 kHz
        IF GE F1 = PASS F15
        F2 = F1 * F1
        F10 = F10 + F2
        F13 = F13 + F14
        DM(3,I1) = R1
        MODIFY(I1,6)
we_sum:
        MODIFY(I0,1)
        I1 = DM(s_voice)
        R1 = 1.0
        F0 = PASS F10
        IF NE JUMP we_size
        DM(3,I1) = R1
        JUMP we_turns
we_size:
        CALL sqrtf                     ; F1 = 1 / size
we_turns:
; cos and sin of the turn per sample, and of its multiples.
        R0 = K_TURN
        F0 = F0 * F14
        F2 = F0 * F0
        R3 = -0.001388888888888889
        F3 = F3 * F2
        R4 = 0.041666666666666664
        F3 = F3 + F4
        F3 = F3 * F2
        R4 = 0.5
        F3 = F3 - F4
        F3 = F3 * F2
        R4 = 1.0
        F4 = F3 + F4                   ; cos
        R3 = 0.008333333333333333
        F3 = F3 * F2
        R5 = 0.16666666666666666
        F3 = F3 - F5
        F3 = F3 * F2
        F3 = F3 * F0
        F5 = F3 + F0                   ; sin
        F6 = PASS F4
        F7 = PASS F5
        LCNTR = 6, DO we_turn UNTIL LCE
        R0 = DM(3,I1)
        F0 = F0 * F1
        DM(3,I1) = R0
        DM(4,I1) = R6
        DM(5,I1) = R7
        F0 = F6 * F4
        F2 = F7 * F5
        F3 = F6 * F5
        F6 = F0 - F2
        F2 = F7 * F4
        F7 = F3 + F2
we_turn:
        MODIFY(I1,6)
; How much the guitar pulls their phase.
        I1 = DM(s_voice)
        R4 = 0
        R0 = DM(s_on)
        R0 = PASS R0
        IF EQ JUMP pu_known
        R0 = DM(s_clear)
        R1 = 0.8
        COMP(F0, F1)
        IF LE JUMP pu_known
        R0 = DM(s_level)
        R1 = DM(s_end)
        F1 = F1 + F1
        COMP(F0, F1)
        IF LE JUMP pu_known
        R1 = 0.000001
        F0 = MAX(F0, F1)
        CALL recipf
        R1 = K_PULL
        F0 = F0 * F1
        R1 = DM(s_f0)
        F4 = F0 * F1
        R0 = DM(s_age)
        R1 = 40
        R0 = R0 - R1
        IF LT JUMP pu_known
        R1 = DM(s_track)
        F4 = F4 * F1
pu_known:
        R0 = DM(V_GAIN,I1)
        R1 = 0.001
        COMP(F0, F1)
        IF LT JUMP pu_set
        R0 = DM(V_PULL,I1)             ; little by little, or it clicks
        F4 = F4 - F0
        R1 = 0.1
        F4 = F4 * F1
        F4 = F0 + F4
pu_set:
        RTS (DB)
        DM(V_PULL,I1) = R4
        NOP

        .data PTRS_BASE
        .word init, process
        .zero 14

        .data t_lp2 + 3                ; after the tables
log2_c:
        .float 1.4426907300949097, -0.721095621585846, 0.4772253632545471, -0.337839275598526
        .float 0.2136702984571457, -0.09488458186388016, 0.020236095413565636
exp2_c:
        .float 1.0, 0.6931471824645996, 0.24022650718688965, 0.05550340563058853
        .float 0.009618048556149006, 0.0013395278947427869, 0.0001546310231788084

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
was_on: .zero 1
s_buf:  .zero 1                        ; the pairs that are left
s_left: .zero 1
s_n:    .zero 1                        ; pairs of this chunk
s_osc:  .zero 1
s_mode: .zero 1                        ; knobs, 0 to 1
s_track: .zero 1
s_amount: .zero 1
s_growl: .zero 1                       ; the knob s_drive... are for
s_drive: .zero 1
s_bias: .zero 1
s_makeup: .zero 1
s_level: .zero 1                       ; of this block
s_before: .zero 1
s_start: .zero 1
s_end:  .zero 1
s_f:    .zero 1
s_swell: .zero 1
st_first:                              ; the state (SustainPlus.__init__)
s_window: .zero 1
s_lag:  .zero 1
s_pos:  .zero 1
s_count: .zero 1
s_since: .zero 1
s_age:  .zero 1
s_on:   .zero 1
s_f0:   .zero 1
s_ref:  .zero 1
s_peak: .zero 1
s_grown: .zero 1
s_fade: .zero 1
s_old_fade: .zero 1
s_clearing: .zero 1
s_duck: .zero 1
s_muted: .zero 1
s_other: .zero 1
s_seen: .zero 1
s_clear: .zero 1
s_lift: .zero 1
s_unclear: .zero 1
s_chord: .zero 1
s_partial: .zero 1
s_seed: .zero 1
s_drift: .zero 2
s_ei:   .zero 1
s_li:   .zero 1
s_voice: .zero 1
s_old:  .zero 1
s_lp:   .zero 4
energy: .zero 10
levels: .zero 28
voice_a: .zero V_SIZE
voice_b: .zero V_SIZE
r_buf:  .zero 168                      ; correlations, 4 LAGS
st_last:
tops:   .zero 162                      ; (lag, value) of each peak
power:  .zero PARTIALS
xbuf:   .zero BLOCK
mix:    .zero BLOCK
d_end:
        .data RING
        .zero LONG + LONG
        .data SNAP
        .zero LONG
