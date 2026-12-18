; Load module: measures how many free cycles per sample are left on the
; SHARC (Fuzz Factory phase 0, effects/cpu-load/description.md).
; It goes in the FX1 block, Sound Clone 4 (alg. 89):
;   python3 -B tools/build_firmware.py firmware.bin --load -o output.bin
;
; The audio passes unchanged (the buffer is not touched). For each sample
; (each x0, x1 pair) it spends K turns of a 4-NOP loop:
;   K = 10·Gain + VOL      (Gain and VOL as they arrive: 0-255)
;   cycles per sample ≈ 4·K + 5 (the 5 is the sample loop; see the
;   description)
; SAFE: it only burns cycles if Treble is at 100 (255); with any other
; value, or with the effect off, it does nothing.
;
; process contract (the one from gain.asm): R4 = buffer in pairs, R8 = n
; (ceil(n/2) pairs), R12 = params, DM(2,I6) = pointer to the activation
; flag. Only scratch registers (R0-R2, R8, I4, I12) plus the hardware
; loop (LCNTR; DO pushes the previous counter). Between each write of I4
; and its first use there are at least two instructions.

        .code 0xAC262          ; FX1 block (same address in Sound Clone)

; init(params): no state.
init:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; process(buffer, n, params, active*, ...)
process:
        R2 = DM(2,I6)          ; pointer to the activation flag
        I4 = R2
        R1 = 255               ; Treble value that arms the load
        R0 = PASS R8           ; n
        IF EQ JUMP done        ; empty block
        R2 = DM(I4,M5)         ; *active
        I4 = R12               ; params
        R2 = PASS R2
        IF EQ JUMP done        ; off
        NOP
        R0 = DM(4,I4)          ; params[4] = Treble
        R0 = R0 - R1
        IF NE JUMP done        ; not armed
        R0 = DM(I4,M5)         ; params[0] = Gain
        R1 = DM(1,I4)          ; params[1] = VOL
        R2 = LSHIFT R0 BY 3
        R0 = LSHIFT R0 BY 1
        R0 = R0 + R2           ; 10·Gain
        R0 = R0 + R1           ; K
        IF EQ JUMP done        ; K = 0 (LCNTR = 0 would give 2^32 turns)
        R8 = R8 + 1
        R8 = LSHIFT R8 BY -1   ; pairs = ceil(n/2) = samples in the block
pair:
        LCNTR = R0, DO burn UNTIL LCE
        NOP
        NOP
        NOP
burn:   NOP
        R8 = R8 - 1
        IF NE JUMP pair
done:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; FX1 internal data area: entry pointers and 14 zero words.
        .data 0xB2000
        .word init, process
        .zero 14
