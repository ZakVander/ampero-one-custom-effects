; Passthrough module for the FX1 block (replaces Screamood, alg. 33).
;
; First test on the pedal: init and process return without touching
; anything. It is the same thing the original modules do when the effect
; is off (process does not write the buffer), so with the effect on it has
; to sound the same as with the effect off.
;
; Build the firmware (from the repository root):
;   python3 -B tools/sharc_patch.py firmware.bin FX1 33 \
;       effects/passthrough/passthrough.asm -o work/patched/passthrough.bin
;
; Calling convention of the base program: before jumping it saves the
; previous frame and the return address on the data stack
;   R2 = I6; I6 = I7; JUMP (M13,I12) (DB); DM(I7,M7) = R2; DM(I7,M7) = PC
; so on entry DM(0,I6) is the previous frame and DM(-1,I6) the return
; (M7 = -1 and M14 = 1 are set by the base program's C environment). The
; exit is the same one its 48-bit functions use (e.g. 0x8E454).

        .code 0xAC262          ; where Screamood's own code starts

; init(params): nothing to prepare.
init:
        I12 = DM(M7,I6)        ; return address
        JUMP (M14,I12) (DB)    ; return; the next 2 run before it
        I7 = I6                ; frees the frame (same as RFRAME)
        I6 = DM(0x0,I6)

; process(buffer, n, params, active*, ...): leaves the buffer as it is.
process:
        I12 = DM(M7,I6)
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; FX1 internal data area: entry pointers and 14 zero words,
; like in all the original modules.
        .data 0xB2000
        .word init, process
        .zero 14
