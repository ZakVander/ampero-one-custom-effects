#!/usr/bin/env python3
"""Filtro del pedal de expresión interno en el ARM (parches "whammy").

Umbral:

En 0x45B8 (ITCM) la lectura del ADC del pedal se desplaza con
"asrs r1,r1,#4": solo se informa un cambio de posición cuando el valor se
mueve 16 cuentas o más, y el Classic PS salta de a pasos grandes. Con #1
(2 cuentas, "exp2") el pitch se mueve casi como un glissando y sigue estable
con el pedal quieto. Ver docs/arm-analysis.md.

El resultado de asrs solo decide el beq siguiente (r1 se sobrescribe en los
dos caminos), así que cambiar el desplazamiento no afecta a nada más.

Contador de confirmación: después del umbral, el valor nuevo solo se acepta
si el pedal sigue fuera de la zona muerta durante más de N interrupciones
seguidas ("cmp r3,#0xff" en 0x45BE: N = 255). Mientras tanto la salida se
congela y luego salta: es el escalón que queda con exp2. Ver
docs/pedal-confirm-counter.md.

Pasa-bajos (set_lowpass): reemplaza la zona muerta y el contador del canal
1 por polos en cascada (por defecto dos secciones de 2.º orden, ~3.5 Hz) y
una zona muerta de D cuentas sin contador. Ver tools/pedal_lpf_model.py y
docs/pedal-lpf.md. Es incompatible con los dos parches anteriores, que
están dentro del bloque.

- Bloque del canal 1 (0x45AA-0x45CB): primera sección (acc1 en r3, acc2 en
  r2) y salto a CAVE.
- CAVE (0x4AD4-0x4B17, 68 bytes): nombre de archivo y mensaje de las
  aserciones de FUN_00004a8c, que solo se usan al llamar al manejador de
  aserciones (pantalla de error fatal). Segunda sección (si la hay), zona
  muerta y vuelta a 0x4616. Al final, acc3 y acc4 (STATE, en la ITCM: la
  MPU de FUN_000057d0 da acceso completo a 0x0-0x7FFFF), en 0 al encender.
  El literal de 0x4B18 no se toca.
"""

import struct

import pedal_lpf_model as lpf
import sharc_patch as patch
from arm_names import file_offset
from sharc_encode import AsmError

PEDAL_SHIFT = 0x45B8            # asrs r1,r1,#4 en el firmware V3.1
ORIGINAL_SHIFT = 4              # 16 cuentas
COUNTS = {2: 1, 4: 2, 8: 3, 16: 4}   # cuentas -> desplazamiento (#0 = 32)
CONFIRM_CMP = 0x45BE            # cmp r3,#0xff en el firmware V3.1
ORIGINAL_CONFIRM = 255
LPF_START, LPF_END = 0x45AA, 0x45CC    # bloque del canal 1 (34 bytes)
LPF_EXIT = 0x4616                      # recorte "< 3 -> 0" y guardado
LPF_ORIGINAL = bytes.fromhex(
    "6246baf802c0bceb020100d54942091105d05b1cff2b28dd91b2002326e0"
    "002323e0")
CAVE = 0x4AD4
CAVE_ORIGINAL = (b"..\\..\\Drivers\\audio\\AlgorEncodeNumber.c\0"
                 b"Paratype < MAX_ALGOR_NUM\0\0\0\0")
STATE = 0x4B10                         # acc3, acc4 (palabras de la ITCM)
HELD = 2                               # [r10,#2]: salida guardada, canal 1
R0, R1, R2, R3, R10, R12 = 0, 1, 2, 3, 10, 12
COND_HI = 0b1000


def asrs_r1(shift):
    """asrs r1,r1,#shift en Thumb de 16 bits (T1)."""
    return struct.pack("<H", 0x1000 | shift << 6 | 1 << 3 | 1)


def cmp_r3(imm):
    """cmp r3,#imm en Thumb de 16 bits (T1)."""
    return struct.pack("<H", 0x2800 | 3 << 8 | imm)


def _t32(hw1, hw2):
    return struct.pack("<HH", hw1, hw2)


def lsl_w(rd, rm, imm5):
    """lsl.w rd,rm,#imm5 (T2)."""
    return _t32(0xEA4F, (imm5 >> 2) << 12 | rd << 8 | (imm5 & 3) << 6 | rm)


def adds_imm8(rdn, imm8):
    """adds rdn,#imm8 (T2, registros bajos)."""
    return struct.pack("<H", 0x3000 | rdn << 8 | imm8)


def subs_reg(rd, rn, rm):
    """subs rd,rn,rm (T1, registros bajos)."""
    return struct.pack("<H", 0x1A00 | rm << 6 | rn << 3 | rd)


def lsls_imm(rd, rm, imm5):
    """lsls rd,rm,#imm5 (T1, registros bajos)."""
    return struct.pack("<H", imm5 << 6 | rm << 3 | rd)


NOP = struct.pack("<H", 0xBF00)        # nop (T1)


def add_w_asr(rd, rn, rm, imm5):
    """add.w rd,rn,rm,asr #imm5 (T3)."""
    return _t32(0xEB00 | rn, (imm5 >> 2) << 12 | rd << 8 | (imm5 & 3) << 6
                | 2 << 4 | rm)


def sub_w_asr(rd, rn, rm, imm5):
    """sub.w rd,rn,rm,asr #imm5 (T2)."""
    return _t32(0xEBA0 | rn, (imm5 >> 2) << 12 | rd << 8 | (imm5 & 3) << 6
                | 2 << 4 | rm)


def asrs_imm(rd, rm, imm5):
    """asrs rd,rm,#imm5 (T1, registros bajos)."""
    return struct.pack("<H", 0x1000 | imm5 << 6 | rm << 3 | rd)


def sub_w(rd, rn, rm):
    """sub.w rd,rn,rm (T2, sin desplazamiento)."""
    return _t32(0xEBA0 | rn, rd << 8 | rm)


def add_w_imm8(rd, rn, imm8):
    """add.w rd,rn,#imm8 (T3, inmediato < 256)."""
    if not 0 <= imm8 <= 255:
        raise AsmError(f"inmediato fuera de rango: {imm8}")
    return _t32(0xF100 | rn, rd << 8 | imm8)


def cmp_w_imm8(rn, imm8):
    """cmp.w rn,#imm8 (T2, inmediato < 256)."""
    if not 0 <= imm8 <= 255:
        raise AsmError(f"inmediato fuera de rango: {imm8}")
    return _t32(0xF1B0 | rn, 0x0F00 | imm8)


def ldrh_w(rt, rn, imm12):
    """ldrh.w rt,[rn,#imm12] (T2)."""
    return _t32(0xF8B0 | rn, rt << 12 | imm12)


def adr_w(rd, src, dst):
    """adr.w rd,dst desde src (T3, hacia adelante)."""
    off = dst - ((src + 4) & ~3)
    if not 0 <= off < 4096:
        raise AsmError(f"adr fuera de alcance: {src:#x} -> {dst:#x}")
    i, imm3, imm8 = off >> 11, off >> 8 & 7, off & 0xFF
    return _t32(0xF20F | i << 10, imm3 << 12 | rd << 8 | imm8)


def ldr_w(rt, rn, imm12):
    """ldr.w rt,[rn,#imm12] (T3)."""
    return _t32(0xF8D0 | rn, rt << 12 | imm12)


def str_w(rt, rn, imm12):
    """str.w rt,[rn,#imm12] (T3)."""
    return _t32(0xF8C0 | rn, rt << 12 | imm12)


def movs_imm8(rd, imm8):
    """movs rd,#imm8 (T1, registros bajos)."""
    return struct.pack("<H", 0x2000 | rd << 8 | imm8)


def b_cond(cond, src, dst):
    """b<cond> dst desde src (T1, -256..254)."""
    off = dst - (src + 4)
    if off % 2 or not -256 <= off < 256:
        raise AsmError(f"salto fuera de alcance: {src:#x} -> {dst:#x}")
    return struct.pack("<H", 0xD000 | cond << 8 | (off >> 1) & 0xFF)


def b_t2(src, dst):
    """b dst desde src (T2, ±2 KB)."""
    off = dst - (src + 4)
    if off % 2 or not -2048 <= off < 2048:
        raise AsmError(f"salto fuera de alcance: {src:#x} -> {dst:#x}")
    return struct.pack("<H", 0xE000 | (off >> 1) & 0x7FF)


def _check(ks, d):
    if len(ks) not in (2, 4) or any(k not in lpf.K_RANGE for k in ks):
        raise AsmError(f"filtro inválido: {ks} (2 o 4 etapas, k de "
                       f"{lpf.K_RANGE.start} a {lpf.K_RANGE.stop - 1})")
    if lpf.stall(ks) > lpf.BIAS:
        raise AsmError(f"filtro inválido: {ks} (el error de redondeo "
                       "supera media cuenta)")
    if not 1 <= d <= lpf.DEADBAND_MAX:
        raise AsmError(f"zona muerta inválida: {d} (1 a "
                       f"{lpf.DEADBAND_MAX})")


def lowpass_code(ks=lpf.STAGES):
    """Bloque del canal 1: primera sección (pedal_lpf_model.lowpass,
    etapas 1 y 2). r12 = x, r3 = acc1, r2 = acc2; salta a CAVE. El resto
    del bloque (inalcanzable) se rellena con nop."""
    code = b"".join((
        lsl_w(R1, R12, lpf.F - 8),
        adds_imm8(R1, lpf.BIAS >> 8),
        lsls_imm(R1, R1, 8),
        subs_reg(R1, R1, R3),
        add_w_asr(R3, R3, R1, ks[0]),
        subs_reg(R1, R2, R3),
        sub_w_asr(R2, R2, R1, ks[1]),
    ))
    code += b_t2(LPF_START + len(code), CAVE)
    size = LPF_END - LPF_START
    return code + NOP * ((size - len(code)) // 2)


def stages_code(ks=lpf.STAGES, at=CAVE):
    """Segunda sección (etapas 3 y 4) con acc3 y acc4 en STATE; deja y en
    r1. Solo quedan libres r1 y r12: r0 (el índice del canal, que aquí vale
    1) se usa como temporal y se restaura. Con 2 etapas, solo y = acc2 >>
    F."""
    if len(ks) == 2:
        return asrs_imm(R1, R2, lpf.F)
    return b"".join((
        adr_w(R12, at, STATE),
        ldr_w(R0, R12, 0),                  # acc3
        subs_reg(R1, R2, R0),               # acc2 - acc3
        add_w_asr(R0, R0, R1, ks[2]),
        str_w(R0, R12, 0),
        ldr_w(R1, R12, 4),                  # acc4
        subs_reg(R0, R1, R0),               # acc4 - acc3
        sub_w_asr(R1, R1, R0, ks[3]),
        str_w(R1, R12, 4),
        asrs_imm(R1, R1, lpf.F),            # y
        movs_imm8(R0, 1),                   # índice del canal 1
    ))


def deadband_code(d=lpf.DEADBAND, at=CAVE):
    """Zona muerta (pedal_lpf_model.deadband) en `at`: r1 = y, r10 =
    salidas guardadas. Si |y - retenido| < d deja el retenido en r1;
    vuelve a LPF_EXIT. Usa r12 como temporal."""
    head = b"".join((
        ldrh_w(R12, R10, HELD),             # retenido
        sub_w(R12, R1, R12),                # y - retenido
        add_w_imm8(R12, R12, d - 1),
        cmp_w_imm8(R12, 2 * d - 2),
    ))
    exit_at = at + len(head) + 2 + 4        # después de bhi y ldrh.w
    code = head + b_cond(COND_HI, at + len(head), exit_at)
    code += ldrh_w(R1, R10, HELD)
    return code + b_t2(exit_at, LPF_EXIT)


def cave_code(ks=lpf.STAGES, d=lpf.DEADBAND):
    """Contenido completo de CAVE: segunda sección, zona muerta, relleno
    con nop y el estado (acc3, acc4) en 0."""
    _check(ks, d)
    code = stages_code(ks)
    code += deadband_code(d, CAVE + len(code))
    room = STATE - CAVE
    if len(code) > room:
        raise AsmError(f"el código ocupa {len(code)} bytes ({room} libres)")
    return code + NOP * ((room - len(code)) // 2) + bytes(8)


def _patch(fw, addr, original, new, what):
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("firmware de entrada inválido: " + "; ".join(problems))
    o = file_offset(fw, addr)
    if fw[o:o + len(original)] != original:
        raise AsmError(f"{what} no tiene el contenido esperado "
                       "(¿otra versión o ya parcheado?)")
    out = bytearray(fw)
    out[o:o + len(new)] = new
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def set_confirm_count(fw, n):
    """Firmware nuevo que acepta el valor tras más de n interrupciones
    seguidas fuera del umbral (original: 255)."""
    if not 0 <= n <= 255:
        raise AsmError(f"contador inválido: {n} (0 a 255)")
    return _patch(fw, CONFIRM_CMP, cmp_r3(ORIGINAL_CONFIRM), cmp_r3(n),
                  "el contador del pedal")


def set_threshold(fw, counts):
    """Firmware nuevo con el umbral del pedal en `counts` cuentas."""
    if counts not in COUNTS:
        raise AsmError(f"umbral inválido: {counts} (válidos: "
                       f"{sorted(COUNTS)})")
    return _patch(fw, PEDAL_SHIFT, asrs_r1(ORIGINAL_SHIFT),
                  asrs_r1(COUNTS[counts]), "el umbral del pedal")


def set_lowpass(fw, d=lpf.DEADBAND, ks=lpf.STAGES):
    """Firmware nuevo con el pasa-bajos (etapas ks) y la zona muerta de d
    cuentas en lugar de la histéresis del pedal interno. Requiere el bloque
    original (sin set_threshold ni set_confirm_count)."""
    cave = cave_code(ks, d)                 # valida antes de tocar nada
    fw = _patch(fw, LPF_START, LPF_ORIGINAL, lowpass_code(ks),
                "el bloque del pedal")
    return _patch(fw, CAVE, CAVE_ORIGINAL, cave,
                  "los mensajes de aserción de 0x4AD4")
