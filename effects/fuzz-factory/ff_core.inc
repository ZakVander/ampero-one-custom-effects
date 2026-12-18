; Fuzz Factory (modelo híbrido): código común a FX1 y FX2. No se ensambla
; solo: lo incluyen ff_fx1.asm y los demás archivos de entrada, que definen
; las direcciones de su casilla (CODE_BASE, PTRS_BASE, DATA_BASE,
; CONST_BASE, TABLE_BASE) e incluyen antes los datos (ff_data*.inc).
; Modelo de referencia: tools/fuzz_sharc_model.py (SharcFuzz); este código
; sigue su MISMO ORDEN DE OPERACIONES para coincidir bit a bit en el
; simulador (pruebas en tools/tests/test_fuzz_sharc.py).
;
; Controles (perillas 0-255 de Sound Clone): 0 Gain = Drive, 1 VOL =
; Volume, 2 Bass = Gate, 3 Middle = Comp, 4 Treble = Stab (las tres a la
; derecha = 0 ohm, lo más estable, como el pedal). Internamente: knobs =
; (vol, drive, gate_r, comp_r, stab_r).
;
; Contrato de process (el del gate, gate_core.inc): R4 = buffer en pares
; (se lee x0 y se escribe en las dos posiciones), R8 = n muestras
; (ceil(n/2) pares), R12 = params, DM(2,I6) = puntero a la bandera de
; encendido. Guarda en memoria los registros no temporales que usa.

        .equ BLOCK, 32

        .code CODE_BASE

; init(params): estado en cero, perillas sin valor y "apagado antes".
init:
        CALL reset_state
        R0 = 0
        DM(was_on) = R0
        DM(knobs_valid) = R0
        I12 = DM(M7,I6)            ; vuelve como el programa base
        JUMP (M14,I12) (DB)
        I7 = I6
        I6 = DM(0x0,I6)

; reset_state: pone en cero el estado de la señal (st_first..st_last).
reset_state:
        I4 = st_first
        R0 = 0
        LCNTR = st_last - st_first, DO reset_end UNTIL LCE
reset_end:
        DM(I4,M6) = R0
        RTS

; process(buffer, n, params, ?, activo*, ...)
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
        R2 = DM(2,I6)              ; puntero a la bandera de encendido
        I4 = R2
        R0 = 0
        R2 = DM(I4,M5)
        R2 = PASS R2
        IF NE JUMP enabled
        DM(was_on) = R0            ; apagado: no tocar el buffer
        JUMP done

enabled:                           ; de apagado a encendido: estado en cero
        R2 = DM(was_on)
        R2 = PASS R2
        IF NE JUMP targets
        CALL reset_state
        R2 = 1
        DM(was_on) = R2

targets:                           ; perillas de 0 a 1 (Stab invertido)
        I4 = R12
        I0 = t_tgt
        R1 = DM(k_inv_param)
        LCNTR = 5, DO targets_p UNTIL LCE
        R0 = DM(I4,M6)
        F0 = FLOAT R0
        F0 = F0 * F1
targets_p:
        DM(I0,M6) = R0
        R1 = 1.0                   ; Gate, Comp y Stab: a la derecha, 0 ohm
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
        IF EQ JUMP done            ; bloque vacío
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

; --- Datos ---------------------------------------------------------------------
; Las tablas y constantes (ff_data*.inc, generadas) las incluye el archivo de
; entrada antes que este, para que sus .equ existan al usarse.

        .data PTRS_BASE
        .word init, process
        .zero 14

        .data DATA_BASE
; Estado de la señal: reset_state lo pone en cero (st_first..st_last).
st_first:
pre_s:  .zero 8                    ; (x1, y1) de las 4 secciones de entrada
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
buf_up1: .zero UP1_BUF           ; historias de las semibandas (dobles)
buf_up2: .zero UP2_BUF
buf_dn1: .zero DN1_BUF
bufa_dn1: .zero DN1_ABUF
buf_dn2: .zero DN2_BUF
bufa_dn2: .zero DN2_ABUF
st_last:
; Descriptores de las semibandas: pos, M, buf, coef, pares, retardo y, en
; los diezmadores, pos_a, La, buf_a.
d_up1:  .word 0, UP1_M, buf_up1, up1_c, UP1_N, UP1_LAG
d_up2:  .word 0, UP2_M, buf_up2, up2_c, UP2_N, UP2_LAG
d_dn1:  .word 0, DN1_M, buf_dn1, dn1_c, DN1_N, DN1_LAG
        .word 0, DN1_LA, bufa_dn1
d_dn2:  .word 0, DN2_M, buf_dn2, dn2_c, DN2_N, DN2_LAG
        .word 0, DN2_LA, bufa_dn2
; Perillas y control.
knobs:  .zero 5
knobs_valid: .zero 1
was_on: .zero 1
t_tgt:  .zero 5
t_pairs: .zero 1
; Coeficientes del bloque.
c_pre_ba: .zero 8                  ; (b, a) de las 4 secciones de entrada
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
c_gs:   .zero 1                    ; g · ganancia del enganche (por muestra)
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
ax_t:   .zero 4                    ; ax_t, ax_off, ax_om, ax_str seguidos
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
t_ll:   .zero 1                    ; log2 del nivel
t_lg:   .zero 1                    ; log2 de la ganancia del enganche
t_gain: .zero 1                    ; ganancia del enganche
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
; Registros no temporales del ABI que usa process.
sv_r3:  .zero 1
sv_r9:  .zero 1
sv_r10: .zero 1
sv_r11: .zero 1
sv_i0:  .zero 1
sv_i1:  .zero 1
sv_i2:  .zero 1
sv_i3:  .zero 1
sv_i5:  .zero 1
