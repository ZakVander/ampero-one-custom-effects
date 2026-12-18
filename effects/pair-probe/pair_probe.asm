; Pair probe (x0, x1) for the FX1 block (replaces Screamood, alg. 33).
;
; Third test on the pedal: find out what the two halves of each buffer pair
; are and which one reaches the output. A single firmware with 4 variants
; chosen live with Screamood's switches (any value other than 0 counts as
; on); Gain is g = params[0]/255:
;
;   Fat  Air   position 0   position 1   question
;   off  off   g*x0         g*x0         reference (same as gain.asm)
;   on   off   g*x1         g*x1         what signal is x1?
;   off  on    g*x0         x1 intact    does the output come from position 0?
;   on   on    x0 intact    g*x1         does the output come from position 1?
;
; Build the firmware (from the repository root):
;   python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
;       effects/pair-probe/pair_probe.asm -o work/patched/pair_probe.bin
;
; Same contract as gain.asm (see that file): R4 = buffer of floats in
; pairs, R8 = n samples, R12 = params (Gain, Tone, Volume, Fat, Air),
; DM(2,I6) = pointer to the activation flag. Only ABI scratch registers
; (R0-R2, R4, R8, R12, I4, I12); between each write of I4 and its first use
; there are at least two instructions.

        .code 0xAC262          ; where Screamood's own code starts

; init(params): no state to prepare.
init:
        I12 = DM(M7,I6)        ; return address
        JUMP (M14,I12) (DB)    ; return; the next 2 run before it
        I7 = I6                ; frees the frame (same as RFRAME)
        I6 = DM(0x0,I6)

; process(buffer, n, params, active*, ...)
process:
        R2 = DM(2,I6)          ; pointer to the activation flag
        I4 = R2
        R1 = 0.003921568627    ; 1/255
        R0 = PASS R8           ; n
        IF EQ JUMP done        ; empty block
        R2 = DM(I4,M5)         ; *active
        I4 = R12               ; params
        R2 = PASS R2
        IF EQ JUMP done        ; off: do not touch the buffer
        R0 = DM(I4,M5)         ; params[0] = Gain, 0-255
        R12 = DM(3,I4)         ; params[3] = Fat
        R2 = DM(4,I4)          ; params[4] = Air
        I4 = R4                ; buffer
        F0 = FLOAT R0
        F0 = F0 * F1           ; g = Gain/255
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pairs = ceil(n/2), like the Custom Gate
        R2 = PASS R2
        IF NE JUMP air_on
        R12 = PASS R12
        IF NE JUMP both_x1

both_x0:                       ; Fat off, Air off: g*x0 in both
        R1 = DM(I4,M5)
        F1 = F1 * F0
        DM(I4,M5) = R1
        DM(1,I4) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP both_x0
        JUMP done

both_x1:                       ; Fat on, Air off: g*x1 in both
        R1 = DM(1,I4)
        F1 = F1 * F0
        DM(I4,M5) = R1
        DM(1,I4) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP both_x1
        JUMP done

air_on:
        R12 = PASS R12
        IF NE JUMP only_pos1

only_pos0:                     ; Fat off, Air on: g*x0 only in position 0
        R1 = DM(I4,M5)
        F1 = F1 * F0
        DM(I4,M5) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP only_pos0
        JUMP done

only_pos1:                     ; Fat on, Air on: g*x1 only in position 1
        R1 = DM(1,I4)
        F1 = F1 * F0
        DM(1,I4) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP only_pos1

done:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; FX1 internal data area: entry pointers and 14 zero words,
; like in all the original modules.
        .data 0xB2000
        .word init, process
        .zero 14
