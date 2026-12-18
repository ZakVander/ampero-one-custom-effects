; Gain module for the FX1 block (replaces Screamood, alg. 33).
;
; Second test on the pedal: with the effect on, the Gain knob (params[0],
; 0-255) scales the signal from 0 (silence) to 1 (same as off). If the
; volume follows the knob, it confirms that our code runs, that the
; parameters arrive as 0-255 and that the buffer is what we think it is.
;
; Build the firmware (from the repository root):
;   python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
;       effects/gain/gain.asm -o work/patched/gain.bin
;
; process contract, copied from the Custom Gate (FX1 11, 0x164121):
;   R4 = buffer of floats in (x0, x1) pairs; R8 = n samples (ceil(n/2)
;   pairs); R12 = params (integers); DM(2,I6) = pointer to the activation
;   flag (if it is 0, the buffer is not touched). Output: g*x0 in both
;   positions of the pair, like the original gates.
; Only C ABI scratch registers are used (R0-R2, R4, R8, R12, I4, I12), so
; there is nothing to save. M5 = 0 and M7 = -1 are set by the base
; program's C environment. Between each write of I4 and its first use there
; are at least two instructions.

        .code 0xAC262          ; where Screamood's own code starts

; init(params): no state to prepare (g is computed in every block).
init:
        I12 = DM(M7,I6)        ; return address
        JUMP (M14,I12) (DB)    ; return; the next 2 run before it
        I7 = I6                ; frees the frame (same as RFRAME)
        I6 = DM(0x0,I6)

; process(buffer, n, params, active*, ...)
process:
        R2 = DM(2,I6)          ; pointer to the activation flag
        I4 = R2
        R1 = 0.003921568627    ; 1/255 (the same scale as the Custom Gate)
        R0 = PASS R8           ; n
        IF EQ JUMP done        ; empty block
        R2 = DM(I4,M5)         ; *active
        I4 = R12               ; params
        R2 = PASS R2
        IF EQ JUMP done        ; off: do not touch the buffer
        R0 = DM(I4,M5)         ; params[0] = Gain, 0-255
        I4 = R4                ; buffer
        F0 = FLOAT R0
        F0 = F0 * F1           ; g = Gain/255
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pairs = ceil(n/2), like the Custom Gate
next_pair:
        R1 = DM(I4,M5)         ; x0
        F1 = F1 * F0           ; g*x0
        DM(I4,M5) = R1         ; writes both positions of the pair
        DM(1,I4) = R1
        MODIFY(I4,2)
        R8 = R8 - 1
        IF NE JUMP next_pair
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
