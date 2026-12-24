@ Jumps from the firmware (tools/arm_scenes.py). The first words are the
@ table the patcher reads. Each entry calls the C code and then, if it has
@ not handled the call, runs the instructions the jump replaced.
    .syntax unified
    .cpu cortex-m7
    .thumb
    .section .entry, "ax"

    .word 0x364e4353            @ "SCN6"
    .word on_foot + 1
    .word on_patch + 1
    .word on_sysex + 1
    .word on_audio + 1
    .word on_save + 1
    .word on_home + 1
    .word on_loop + 1
    .word flash_write + 1       @ instead of FUN_0000f8e4(source, address, n)
    .word scenes_title + 1      @ the name on the home screen
    .word on_usb1 + 1           @ instead of the interrupts 112 and 113
    .word on_usb2 + 1
    .word scenes_save_screen + 1 @ instead of FUN_00044a04(message)
    .word on_fault + 1          @ instead of the empty loops of the faults
    .word on_fault + 1
    .word on_fault + 1
    .word on_fault + 1
    .word scenes_global + 1     @ instead of FUN_00046fac(message), GLOBAL
    .word scenes_global_update + 1 @ and of its update, FUN_00019258()
    .word scenes_ui_update + 1  @ screen 12, empty in the firmware
    .word scenes_ui_enter + 1
    .word scenes_ui_exit + 1
    .word scenes_ui_event + 1

    .macro ask function         @ returns to the caller if it gives 1
    push {r0, r1, r2, lr}
    bl \function
    mov r12, r0
    pop {r0, r1, r2, lr}
    cmp r12, #0
    it ne
    bxne lr
    .endm

on_foot:                        @ FUN_0000ed28(event): the footswitches
    push {r0, r1, r2, lr}
    bl scenes_foot
    mov r12, r0
    pop {r0, r1, r2, lr}
    cmp r12, #0
    itt ne
    movne r0, #1
    bxne lr
    push {r0, r1, r2, r3, r4, r5, r6, r7, r8, lr}
    ldr pc, =0x0000ed2c + 1

on_patch:                       @ FUN_00023fb4(patch)
    push {r0, r1, r2, lr}
    mov r0, r6                  @ its number, in FUN_00025878
    mov r1, lr
    bl scenes_patch
    pop {r0, r1, r2, lr}
    push {r4, r5, r6, r7, r8, r9, r10, r11, lr}
    ldr pc, =0x00023fb8 + 1

on_sysex:                       @ FUN_0002bc6c(message), command 0x11
    ask scenes_sysex
    push {r3, r4, r5, r6, r7, r8, r9, r10, r11, lr}
    ldr pc, =0x0002bc70 + 1

    .macro usb handler          @ sp: what the processor has stacked
    mov r0, sp
    mov r1, lr
    push {r4, lr}
    bl scenes_usb
    pop {r4, lr}
    ldr pc, =\handler + 1
    .endm
on_usb1:
    usb 0x000306b8
on_usb2:
    usb 0x000306ac

on_fault:                       @ processor faults: does not return
    mov r0, sp                  @ what the processor has stacked
    mov r1, lr
    ldr r2, =fault_stack + 8192 - 32
    stmia r2, {r4-r11}
    mov sp, r2
    b scenes_fault
    .ltorg

on_audio:                       @ FUN_00034e78(out, samples), interrupt
    ask scenes_audio
    push {r4, r5, r6, r7, r8, r9, r10, r11, r12, lr}
    ldr pc, =0x00034e7c + 1
    .ltorg

on_save:                        @ FUN_00028980(patch)
    push {r0, r1, r2, lr}
    mov r1, lr
    bl scenes_save
    mov r12, r0
    pop {r0, r1, r2, lr}
    cmp r12, #0
    itt ne
    movne r0, #0
    bxne lr
    push {r4, r5, r6, r7, r8, r9, r10, lr}
    ldr pc, =0x00028984 + 1

on_home:                        @ FUN_00022f78(event): the home screen
    push {r0, r1, r2, r3, r4, lr}
    bl scenes_home
    mov r12, r0
    pop {r0, r1, r2, r3, r4, lr}
    cmp r12, #0
    itt ne
    movne r0, #0
    bxne lr
    push {r2, r3, r4, r5, r6, r7, r8, lr}
    ldr pc, =0x00022f7c + 1

on_loop:                        @ FUN_0003094c(), each main loop
    push {r4, lr}
    mov r4, sp
    ldr r0, =decoder_stack + 32768
    mov sp, r0
    bl scenes_tick
    mov sp, r4
    pop {r4, lr}
    push {r4, lr}
    ldr r4, =0x20200000
    ldr pc, =0x00030950 + 1
    .ltorg
