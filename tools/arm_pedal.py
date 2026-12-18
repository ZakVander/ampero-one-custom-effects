#!/usr/bin/env python3
"""Filter of the internal expression pedal in the ARM ("whammy" patches).

Threshold:

At 0x45B8 (ITCM) the pedal ADC reading is shifted with "asrs r1,r1,#4":
a position change is only reported when the value moves 16 counts or
more, and the Classic PS jumps in large steps. With #1 (2 counts, "exp2")
the pitch moves almost like a glissando and stays stable with the pedal at
rest. See docs/arm-analysis.md.

The result of asrs only decides the following beq (r1 is overwritten on
both paths), so changing the shift does not affect anything else.

Confirmation counter: after the threshold, the new value is only accepted
if the pedal stays outside the dead zone for more than N consecutive
interrupts ("cmp r3,#0xff" at 0x45BE: N = 255). Meanwhile the output
freezes and then jumps: that is the step that remains with exp2. See
docs/pedal-confirm-counter.md.

Low-pass (set_lowpass): replaces the dead zone and the counter of channel
1 with cascaded poles (by default two 2nd-order sections, ~3.5 Hz) and a
dead zone of D counts without a counter. See tools/pedal_lpf_model.py and
docs/pedal-lpf.md. It is incompatible with the two previous patches, which
are inside the block.

- Channel 1 block (0x45AA-0x45CB): first section (acc1 in r3, acc2 in
  r2) and jump to CAVE.
- CAVE (0x4AD4-0x4B17, 68 bytes): file name and message of the
  assertions of FUN_00004a8c, which are only used when calling the
  assertion handler (fatal error screen). Second section (if any), dead
  zone and return to 0x4616. At the end, acc3 and acc4 (STATE, in the
  ITCM: the MPU of FUN_000057d0 gives full access to 0x0-0x7FFFF), at 0 at
  power-on. The 0x4B18 literal is not touched.
"""

import struct

import pedal_lpf_model as lpf
import sharc_patch as patch
from arm_names import file_offset
from sharc_encode import AsmError

PEDAL_SHIFT = 0x45B8            # asrs r1,r1,#4 in firmware V3.1
ORIGINAL_SHIFT = 4              # 16 counts
COUNTS = {2: 1, 4: 2, 8: 3, 16: 4}   # counts -> shift (#0 = 32)
CONFIRM_CMP = 0x45BE            # cmp r3,#0xff in firmware V3.1
ORIGINAL_CONFIRM = 255
LPF_START, LPF_END = 0x45AA, 0x45CC    # channel 1 block (34 bytes)
LPF_EXIT = 0x4616                      # "< 3 -> 0" clamp and store
LPF_ORIGINAL = bytes.fromhex(
    "6246baf802c0bceb020100d54942091105d05b1cff2b28dd91b2002326e0"
    "002323e0")
CAVE = 0x4AD4
CAVE_ORIGINAL = (b"..\\..\\Drivers\\audio\\AlgorEncodeNumber.c\0"
                 b"Paratype < MAX_ALGOR_NUM\0\0\0\0")
STATE = 0x4B10                         # acc3, acc4 (ITCM words)
HELD = 2                               # [r10,#2]: stored output, channel 1
R0, R1, R2, R3, R10, R12 = 0, 1, 2, 3, 10, 12
COND_HI = 0b1000


def asrs_r1(shift):
    """asrs r1,r1,#shift in 16-bit Thumb (T1)."""
    return struct.pack("<H", 0x1000 | shift << 6 | 1 << 3 | 1)


def cmp_r3(imm):
    """cmp r3,#imm in 16-bit Thumb (T1)."""
    return struct.pack("<H", 0x2800 | 3 << 8 | imm)


def _t32(hw1, hw2):
    return struct.pack("<HH", hw1, hw2)


def lsl_w(rd, rm, imm5):
    """lsl.w rd,rm,#imm5 (T2)."""
    return _t32(0xEA4F, (imm5 >> 2) << 12 | rd << 8 | (imm5 & 3) << 6 | rm)


def adds_imm8(rdn, imm8):
    """adds rdn,#imm8 (T2, low registers)."""
    return struct.pack("<H", 0x3000 | rdn << 8 | imm8)


def subs_reg(rd, rn, rm):
    """subs rd,rn,rm (T1, low registers)."""
    return struct.pack("<H", 0x1A00 | rm << 6 | rn << 3 | rd)


def lsls_imm(rd, rm, imm5):
    """lsls rd,rm,#imm5 (T1, low registers)."""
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
    """asrs rd,rm,#imm5 (T1, low registers)."""
    return struct.pack("<H", 0x1000 | imm5 << 6 | rm << 3 | rd)


def sub_w(rd, rn, rm):
    """sub.w rd,rn,rm (T2, no shift)."""
    return _t32(0xEBA0 | rn, rd << 8 | rm)


def add_w_imm8(rd, rn, imm8):
    """add.w rd,rn,#imm8 (T3, immediate < 256)."""
    if not 0 <= imm8 <= 255:
        raise AsmError(f"immediate out of range: {imm8}")
    return _t32(0xF100 | rn, rd << 8 | imm8)


def cmp_w_imm8(rn, imm8):
    """cmp.w rn,#imm8 (T2, immediate < 256)."""
    if not 0 <= imm8 <= 255:
        raise AsmError(f"immediate out of range: {imm8}")
    return _t32(0xF1B0 | rn, 0x0F00 | imm8)


def ldrh_w(rt, rn, imm12):
    """ldrh.w rt,[rn,#imm12] (T2)."""
    return _t32(0xF8B0 | rn, rt << 12 | imm12)


def adr_w(rd, src, dst):
    """adr.w rd,dst from src (T3, forward)."""
    off = dst - ((src + 4) & ~3)
    if not 0 <= off < 4096:
        raise AsmError(f"adr out of range: {src:#x} -> {dst:#x}")
    i, imm3, imm8 = off >> 11, off >> 8 & 7, off & 0xFF
    return _t32(0xF20F | i << 10, imm3 << 12 | rd << 8 | imm8)


def ldr_w(rt, rn, imm12):
    """ldr.w rt,[rn,#imm12] (T3)."""
    return _t32(0xF8D0 | rn, rt << 12 | imm12)


def str_w(rt, rn, imm12):
    """str.w rt,[rn,#imm12] (T3)."""
    return _t32(0xF8C0 | rn, rt << 12 | imm12)


def movs_imm8(rd, imm8):
    """movs rd,#imm8 (T1, low registers)."""
    return struct.pack("<H", 0x2000 | rd << 8 | imm8)


def b_cond(cond, src, dst):
    """b<cond> dst from src (T1, -256..254)."""
    off = dst - (src + 4)
    if off % 2 or not -256 <= off < 256:
        raise AsmError(f"branch out of range: {src:#x} -> {dst:#x}")
    return struct.pack("<H", 0xD000 | cond << 8 | (off >> 1) & 0xFF)


def b_t2(src, dst):
    """b dst from src (T2, ±2 KB)."""
    off = dst - (src + 4)
    if off % 2 or not -2048 <= off < 2048:
        raise AsmError(f"branch out of range: {src:#x} -> {dst:#x}")
    return struct.pack("<H", 0xE000 | (off >> 1) & 0x7FF)


def _check(ks, d):
    if len(ks) not in (2, 4) or any(k not in lpf.K_RANGE for k in ks):
        raise AsmError(f"invalid filter: {ks} (2 or 4 stages, k from "
                       f"{lpf.K_RANGE.start} to {lpf.K_RANGE.stop - 1})")
    if lpf.stall(ks) > lpf.BIAS:
        raise AsmError(f"invalid filter: {ks} (the rounding error exceeds "
                       "half a count)")
    if not 1 <= d <= lpf.DEADBAND_MAX:
        raise AsmError(f"invalid dead zone: {d} (1 to "
                       f"{lpf.DEADBAND_MAX})")


def lowpass_code(ks=lpf.STAGES):
    """Channel 1 block: first section (pedal_lpf_model.lowpass, stages 1
    and 2). r12 = x, r3 = acc1, r2 = acc2; jumps to CAVE. The rest of the
    block (unreachable) is filled with nop."""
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
    """Second section (stages 3 and 4) with acc3 and acc4 in STATE; leaves
    y in r1. Only r1 and r12 are free: r0 (the channel index, which is 1
    here) is used as a temporary and restored. With 2 stages, only
    y = acc2 >> F."""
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
        movs_imm8(R0, 1),                   # channel 1 index
    ))


def deadband_code(d=lpf.DEADBAND, at=CAVE):
    """Dead zone (pedal_lpf_model.deadband) at `at`: r1 = y, r10 = stored
    outputs. If |y - held| < d it leaves the held value in r1; returns to
    LPF_EXIT. Uses r12 as a temporary."""
    head = b"".join((
        ldrh_w(R12, R10, HELD),             # held
        sub_w(R12, R1, R12),                # y - held
        add_w_imm8(R12, R12, d - 1),
        cmp_w_imm8(R12, 2 * d - 2),
    ))
    exit_at = at + len(head) + 2 + 4        # after bhi and ldrh.w
    code = head + b_cond(COND_HI, at + len(head), exit_at)
    code += ldrh_w(R1, R10, HELD)
    return code + b_t2(exit_at, LPF_EXIT)


def cave_code(ks=lpf.STAGES, d=lpf.DEADBAND):
    """Complete CAVE contents: second section, dead zone, nop padding and
    the state (acc3, acc4) at 0."""
    _check(ks, d)
    code = stages_code(ks)
    code += deadband_code(d, CAVE + len(code))
    room = STATE - CAVE
    if len(code) > room:
        raise AsmError(f"the code takes {len(code)} bytes ({room} free)")
    return code + NOP * ((room - len(code)) // 2) + bytes(8)


def _patch(fw, addr, original, new, what):
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("invalid input firmware: " + "; ".join(problems))
    o = file_offset(fw, addr)
    if fw[o:o + len(original)] != original:
        raise AsmError(f"{what} does not have the expected contents "
                       "(another version or already patched?)")
    out = bytearray(fw)
    out[o:o + len(new)] = new
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def set_confirm_count(fw, n):
    """New firmware that accepts the value after more than n consecutive
    interrupts outside the threshold (original: 255)."""
    if not 0 <= n <= 255:
        raise AsmError(f"invalid counter: {n} (0 to 255)")
    return _patch(fw, CONFIRM_CMP, cmp_r3(ORIGINAL_CONFIRM), cmp_r3(n),
                  "the pedal counter")


def set_threshold(fw, counts):
    """New firmware with the pedal threshold at `counts` counts."""
    if counts not in COUNTS:
        raise AsmError(f"invalid threshold: {counts} (valid: "
                       f"{sorted(COUNTS)})")
    return _patch(fw, PEDAL_SHIFT, asrs_r1(ORIGINAL_SHIFT),
                  asrs_r1(COUNTS[counts]), "the pedal threshold")


def set_lowpass(fw, d=lpf.DEADBAND, ks=lpf.STAGES):
    """New firmware with the low-pass (stages ks) and the dead zone of d
    counts instead of the internal pedal's hysteresis. Requires the
    original block (without set_threshold or set_confirm_count)."""
    cave = cave_code(ks, d)                 # validates before touching anything
    fw = _patch(fw, LPF_START, LPF_ORIGINAL, lowpass_code(ks),
                "the pedal block")
    return _patch(fw, CAVE, CAVE_ORIGINAL, cave,
                  "the assertion messages at 0x4AD4")
