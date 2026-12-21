; MONITOR ON/OFF: a patch of the SHARC base program (docs/direct-monitor.md).
;
; With MONITOR OFF the effects chain still goes to the PC over USB, but it is
; not heard from the outputs: only what comes back from the PC (and the audio
; of the scenes, which the ARM sends with it) and the drum machine.
;
; Where it goes, in the block after the chain of the base program:
;   0x12573F  the USB recording (SPORT4) is written from 0x98C46: the chain
;             times the patch volume, or the dry input.
;   0x125788  <- here: CALL fade. Then the chain goes on to the outputs:
;   0x1257ED  the audio from the ARM (0x98DC6, the USB with the scenes) is
;             added to 0x98C46, times 0.56;
;   0x125819  0x987F4 is added; then 0x98C46 goes to the outputs (SPORT0).
; So multiplying 0x98C46 at 0x125788 changes the outputs and not the
; recording.
;
; The ARM sends the state with message 0x30010020, which the base program
; did not use: its entry in the table of 0x9900A points to message.
;
; Code in the free part of block 0 after the 48-bit code of the base program
; (it ends at 0x8E9FE; the data starts at normal word 0x98000, that is,
; 48-bit 0x90000). Nothing of the program refers to 0x95EFE-0x97FFF.

        .equ CHAIN, 0x98C46     ; 128 floats: 64 stereo samples
        .equ COMMON_RETURN, 0x127A62
        .equ REPLACED, 0x9905A  ; R2 = DM(0x9905A), replaced by the CALL
        .equ SAMPLES, 128

        .data 0x97FF0           ; zero at power on: MONITOR ON
off:    .zero 1                 ; 1: MONITOR OFF (from the ARM)
gain:   .zero 1                 ; gain of the chain now, float; from 0 at
                                ; power on, so it starts with a fade in

        .code 0x8F000

; Message 0x30010020 (I5 = the message): its value in the first nibble, as
; the handler of 0x3001002D (0x1281EE). Back to the common return of the
; dispatcher, which restores what it saved.
message:
        R2 = DM(1,I5)
        R2 = FEXT R2 BY 0:4
        DM(off) = R2
        JUMP COMMON_RETURN

; CALL from 0x125788, in VISA code and out of SIMD. Only R2 changes, as the
; instruction it replaces. Each sample the gain moves 1/256 towards 1 (ON)
; or 0 (OFF): 2 blocks, about 6 ms, so it does not click.
fade:
        DM(I7,M7) = R0
        DM(I7,M7) = R1
        DM(I7,M7) = R4
        DM(I7,M7) = R8
        DM(I7,M7) = R9
        DM(I7,M7) = R10
        DM(I7,M7) = I4
        R0 = DM(gain)
        R1 = DM(off)
        R9 = 1.0
        R10 = 0
        R8 = 0.00390625         ; 1/256
        R1 = PASS R1
        IF NE JUMP down
        COMP(F0, F9)
        IF EQ JUMP done         ; ON and at 1: nothing to do
        JUMP ramp
down:
        F8 = -F8
ramp:
        I4 = CHAIN
        LCNTR = SAMPLES, DO last UNTIL LCE
        F0 = F0 + F8
        F0 = MIN(F0, F9)
        F0 = MAX(F0, F10)
        R4 = DM(I4,M5)
        F4 = F4 * F0
last:   DM(I4,M6) = R4
        DM(gain) = R0
done:
        I4 = DM(1,I7)
        R10 = DM(2,I7)
        R9 = DM(3,I7)
        R8 = DM(4,I7)
        R4 = DM(5,I7)
        R1 = DM(6,I7)
        R0 = DM(7,I7)
        MODIFY(I7,7)
        R2 = DM(REPLACED)
        RTS
