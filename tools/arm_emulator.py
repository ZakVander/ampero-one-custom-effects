#!/usr/bin/env python3
"""Runs functions of the ARM firmware in an emulator (Unicorn).

Loads the ARM section of a built firmware at its addresses and lets the
initialisation of the C library unpack the data, as on the pedal. The
hardware is replaced: messages to the DSP are collected, the flash
controller is modelled (reads; erasing and programming are replaced) over
a byte array, USB-MIDI goes in and out through the firmware's own buffers,
and delays return at once. Timing and interrupts are not modelled.

Unicorn does not fault on unaligned LDM/STM/LDRD/STRD, and the pedal hangs
on them: strict=True checks them, from the second time each piece of code
runs. (A hook on every memory access is not used: with it, Unicorn gives
wrong values to some registers.)

Needs the unicorn and capstone packages; only for tests (tools/tests/test_arm_scenes.py).
"""

import struct
import zlib

import arm_names as an
import fwtool

import capstone
from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_HOOK_BLOCK, UC_HOOK_CODE,
                     UC_HOOK_MEM_READ, UC_HOOK_MEM_UNMAPPED,
                     UC_HOOK_MEM_WRITE, UC_MODE_MCLASS, UC_MODE_THUMB)
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                               UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6,
                               UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9,
                               UC_ARM_REG_R10, UC_ARM_REG_R11,
                               UC_ARM_REG_R12, UC_ARM_REG_SP,
                               UC_CPU_ARM_CORTEX_M7)

ARGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
SAVED = (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
         UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11)
REGISTERS = dict(zip(
    ("r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8", "sb", "sl", "fp",
     "ip", "sp", "lr"),
    (*ARGS, *SAVED, UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_LR)))
STACK = 0x20004C00              # the firmware's
RETURN = 0x0007FF00             # unused end of the ITCM
STATE, PATCH = 0x200091A0, 0x20009480
FACTORY_PATCHES = 0x700000
USER_PATCHES = 0x778000
MAIN = 0x6B8                    # literal: __main of the C library
RT_ENTRY = 0x588                # where it goes after unpacking the data


FLEXSPI = 0x402A8000
INTR, IPCR0, IPCR1, IPCMD = 0x14, 0xA0, 0xA4, 0xB0
IPRXFCR, STS0, IPRXFSTS, RFDR = 0xB8, 0xE0, 0xF0, 0x100
MCR0, TFDR = 0x00, 0x180
RAM = ((0x20000000, 0x80000), (0x20200000, 0x80000), (0x80000000, 0x2000000),
       (0x40000000, 0x400000), (0xE0000000, 0x100000))
CYCLES = 0xE0001004             # counter of the Cortex-M7
USB = 0x202002E6                # state of USB-MIDI
USB_IN, USB_RING = 0x2020A64C, 0x2400
USB_MESSAGE = 192               # MIDI bytes in a 256-byte packet
AUDIO = 0x200190A0
USB_BUSY = STATE + 0x584


class AssertionScreen(Exception):
    """The firmware has called its fatal error screen."""


class PowerCut(Exception):
    """The test has turned the pedal off in the middle of a write."""


class Restart(Exception):
    """The program has restarted the pedal."""


class Pedal:
    def __init__(self, fw, strict=False):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M7)
        for base, size in ((0, 0x80000), (0x20000000, 0x80000),
                           (0x20200000, 0x80000), (0x80000000, 0x2000000),
                           (0x40000000, 0x400000),    # peripherals: memory
                           (0xE0000000, 0x100000)):
            uc.mem_map(base, size)
        block1 = struct.unpack_from("<I", fw, an.ARM_SECTION + 4)[0]
        start = an.ARM_SECTION + an.SUBHEADER
        sections = {n: (o, s) for n, o, s in fwtool.sections(fw)}
        end = sum(sections["arm"])
        uc.mem_write(0, fw[start:start + block1])
        uc.mem_write(0x80000000, fw[start + block1:end])
        self.flash = bytearray(b"\xff" * 0x800000)
        o, s = sections["presets"]
        self.flash[FACTORY_PATCHES:FACTORY_PATCHES + s] = fw[o:o + s]
        self.modules, self.params, self.sysex, self.reads = [], [], [], []
        self.orders = []                        # of the chain, to the DSP
        self.stubs = {}
        self.disasm = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB
                                  | capstone.CS_MODE_MCLASS)
        self._stub_hook = uc.hook_add(UC_HOOK_CODE, self._code, begin=0,
                                      end=0x7FFFF)
        uc.hook_add(UC_HOOK_MEM_UNMAPPED, self._unmapped)
        self.error = None
        self.stub(0x3328, self._module)
        self.stub(0x3CB4, self._param)
        self.stub(0x341C, self._order)
        self.stub(0x27570, lambda *a: 0)        # transfer to the DSP
        self.stub(0x1088E, lambda *a: 0)        # GPIO output
        self.stub(0x25BE0, lambda *a: 0)        # display transfer
        self.stub(0x2C0FC, self._sysex)
        self.writes = []                        # erased sectors
        # Commands of the scene mode to the flash. fault(number, name, addr)
        # can raise PowerCut, or return "ignore" or "stuck".
        self.fault, self.commands, self.enabled = None, 0, False
        self.stuck, self.sending, self.busy = False, None, 0
        self.cycles = 0
        uc.hook_add(UC_HOOK_MEM_READ, self._cycles, begin=CYCLES,
                    end=CYCLES + 3)
        self.stub(0x30660, self._usb_out)
        self.packets = b""
        # ready: flag of the received data. It stays on until it is cleared,
        # also when the FIFO is emptied; a read that starts with it on takes
        # data that has not arrived (early).
        self.fifo, self.flash_error = b"", 0
        self.ready = self.early = self.wedged = False
        uc.hook_add(UC_HOOK_MEM_READ, self._flexspi_read, begin=FLEXSPI,
                    end=FLEXSPI + 0x1FF)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._flexspi_write, begin=FLEXSPI,
                    end=FLEXSPI + 0x1FF)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._reset, begin=0x400F8000,
                    end=0x400F8003)
        self.stub(0x1AC50, lambda *a: 0)
        self.stub(0x42884, self._assert)
        self._start()
        uc.mem_write(AUDIO, struct.pack("<IHB", 0, 64, 1))   # FUN_00005530
        self.checked, self.seen = set(), set()
        if strict:                              # from here: faster
            uc.hook_add(UC_HOOK_BLOCK, self._block)

    def _start(self):
        uc = self.uc
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.emu_start(struct.unpack("<I", uc.mem_read(MAIN, 4))[0] | 1,
                     RT_ENTRY, count=200_000_000)
        pc = uc.reg_read(UC_ARM_REG_PC)
        if self.error or pc != RT_ENTRY:
            raise self.error or RuntimeError(f"start stopped at 0x{pc:X}")

    def stub(self, addr, f):
        """f(r0, r1, r2, r3) instead of the function at addr."""
        if self._stub_hook is None and addr not in self.stubs:
            self.uc.hook_add(UC_HOOK_CODE, self._code, begin=addr, end=addr)
        self.stubs[addr] = f

    # --- The screen (emWin), for gui() ---
    # Of the calls of main() before its loop, those the screen needs; the
    # rest would start the USB again, which the emulator does without them.
    GUI_INIT = (0x1F050, 0x18C48, 0x20E04)
    SCREEN = STATE + 0x538              # number of the screen shown
    FRAMES = 0x81D00000                 # RGB 565, 480 x 800 each (portrait)
    FRAME = 800 * 480 * 2
    EVENT = 0x2007F000                  # free: events built by the tests

    def gui(self):
        """Starts the screen as main() does. Then stubs are only looked up
        at their own addresses (much faster: a hook over all the code would
        run on every instruction), and stub() adds the hook."""
        uc = self.uc
        uc.hook_del(self._stub_hook)
        self._stub_hook = None
        for a in self.stubs:
            uc.hook_add(UC_HOOK_CODE, self._code, begin=a, end=a)

        def locked(uc, access, addr, *_):       # the PLLs
            v = struct.unpack("<I", uc.mem_read(addr & ~3, 4))[0]
            uc.mem_write(addr & ~3, struct.pack("<I", v | 1 << 31))
        uc.hook_add(UC_HOOK_MEM_READ, locked, begin=0x400D8000,
                    end=0x400D80FF)

        def vsync(uc, *_):                      # the LCD has shown a frame
            if uc.reg_read(UC_ARM_REG_PC) == 0x1CCC8:
                v = struct.unpack("<I", uc.mem_read(0x20005360, 4))[0]
                uc.mem_write(0x20005360, struct.pack("<I", v | 1 << 31))
        uc.hook_add(UC_HOOK_MEM_READ, vsync, begin=0x20005360,
                    end=0x20005363)
        self.stub(0x1F06C, lambda *a: 0)        # waits
        self.stub(0x2AE28, lambda *a: 0)        # uses the FPU
        self.stub(0xBD20, lambda *a: 0)         # waits for a peripheral
        for c in self.GUI_INIT:
            c, *a = c if isinstance(c, tuple) else (c,)
            self.call(c, *a, limit=100_000_000)

    def screen_number(self):
        return self.u32(self.SCREEN)

    def go_screen(self, n):
        self.call(0x2B92C, n, limit=2_000_000_000)
        self.draw()

    def draw(self):
        """The main loop of the scene mode, the update of the screen shown
        and the painting of what has changed."""
        self.loop()
        f = self.u32(0x80000014 + 4 * self.screen_number())
        if f:
            self.call(f, limit=2_000_000_000)
        self.call(0x125B8, limit=2_000_000_000)

    def event(self, data):
        """An event of the pedal (8 bytes) to the screen shown."""
        self.uc.mem_write(self.EVENT, bytes(data))
        f = self.u32(0x800000D8 + 4 * self.screen_number())
        return self.call(f, self.EVENT, limit=2_000_000_000) if f else 0

    def touch(self, x, y):
        """A finger on (x, y) of the screen, and then up."""
        for pressed in (1, 0):
            self.event(struct.pack("<HHBBBB", x, 480 - y, 0, 0, pressed,
                                   0x20))
            self.draw()

    def drag(self, y, *xs):
        """A finger down on (xs[0], y), sliding through the other xs, and
        then up."""
        for k, x in enumerate(xs + (xs[-1],)):
            self.event(struct.pack("<HHBBBB", x, 480 - y, 0, 0,
                                   int(k < len(xs)), 0x20))
            self.draw()

    def encoder(self, turns):
        """MENU/VALUE: turns > 0 up, < 0 down, as many steps."""
        for _ in range(abs(turns)):
            self.event((0,) * 6 + (int(turns > 0), 0x30))
            self.draw()

    def encoder_click(self):
        self.event((0,) * 6 + (0, 0x44))
        self.draw()

    def pixels(self):
        """What the LCD shows: rows of 800 RGB 565 values, 480 rows."""
        at = self.u32(0x402B8050)
        if not self.FRAMES <= at < self.FRAMES + 4 * self.FRAME:
            at = self.FRAMES
        px = struct.unpack("<384000H", self.uc.mem_read(at, self.FRAME))
        return [[px[x * 480 + 479 - y] for x in range(800)]
                for y in range(480)]

    def png(self, path):
        """Writes what the LCD shows."""
        rows = b"".join(b"\0" + bytes(
            c for p in row for c in ((p >> 11) * 255 // 31,
                                     (p >> 5 & 63) * 255 // 63,
                                     (p & 31) * 255 // 31))
            for row in self.pixels())

        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(
                ">I", zlib.crc32(kind + data))
        with open(path, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(
                ">IIBBBBB", 800, 480, 8, 2, 0, 0, 0)) + chunk(
                b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))

    def _code(self, uc, addr, size, _):
        f = self.stubs.get(addr)
        if f is None:
            return
        try:
            r = f(*(uc.reg_read(a) for a in ARGS))
        except Exception as e:              # not through the C library
            self.error = e
            uc.emu_stop()
            return
        uc.reg_write(UC_ARM_REG_R0, r & 0xFFFFFFFF)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def _unmapped(self, uc, access, addr, size, value, _):
        self.error = RuntimeError(
            f"access to 0x{addr:X} from 0x{uc.reg_read(UC_ARM_REG_PC):X}")
        return False

    def _module(self, module, effect, on, _):
        self.modules.append((module, effect, on))
        return 1

    def _param(self, module, effect, param, value):
        self.params.append((module, effect, param, value))
        return 1

    def _order(self, order, *_):
        self.orders.append(struct.unpack("<9H", self.uc.mem_read(order, 18)))
        return 1

    def order(self):
        """Of the chain, as it is now."""
        return struct.unpack("<9H", self.uc.mem_read(STATE + 0x2F6, 18))

    def _sysex(self, addr, data, size, _):
        self.sysex.append((addr, bytes(self.uc.mem_read(data, size))))
        return 0

    def _block(self, uc, addr, size, _):
        """Watches the multiple accesses of a block, from its second run."""
        if (addr, size) in self.seen:
            return
        self.seen.add((addr, size))
        for at, length, name, operands in self.disasm.disasm_lite(
                bytes(uc.mem_read(addr, size)), addr):
            name = name.split(".")[0]
            if at in self.checked or not (
                    name.startswith(("ldm", "stm", "ldrd", "strd", "vldm",
                                     "vstm"))) or "[sp" in operands:
                continue
            base, offset = operands.split(", ", 1)[0], "0"
            if "[" in operands:
                inside, after = operands.split("[")[1].split("]")
                base, _, offset = inside.partition(", ")
                offset = "0" if after.startswith(", ") else offset or "0"
            self.checked.add(at)
            uc.hook_add(UC_HOOK_CODE, self._aligned, begin=at, end=at,
                        user_data=(REGISTERS[base.rstrip("!")],
                                   int(offset.lstrip("#"), 0)))
            uc.ctl_remove_cache(addr, addr + size)

    def _aligned(self, uc, pc, size, where):
        """Faults of the Cortex-M7 that Unicorn lets through."""
        addr = uc.reg_read(where[0]) + where[1]
        if addr & 3:
            self.error = RuntimeError(
                f"unaligned multiple access to 0x{addr:X} from 0x{pc:X}")
            uc.emu_stop()

    def _put32(self, offset, value):
        self.uc.mem_write(FLEXSPI + offset, struct.pack("<I", value))

    def _get32(self, offset):
        return struct.unpack("<I", self.uc.mem_read(FLEXSPI + offset, 4))[0]

    def _window(self):
        """Bytes the FIFO gives each time."""
        return 8 * ((self._get32(IPRXFCR) >> 2 & 15) + 1)

    def _flexspi_read(self, uc, access, addr, size, value, _):
        offset = addr - FLEXSPI
        if offset == INTR and self.sending is not None:
            self._put32(INTR, 0x40)
        elif offset == MCR0:
            self._put32(MCR0, self._get32(MCR0) & ~1)   # reset at once
        elif offset == INTR:
            self._arrived()
            self._put32(INTR, self.flash_error or
                        0x20 * (self.ready and not self.wedged) | 1)
        elif offset == STS0:
            self._put32(STS0, 3)
        elif offset == IPRXFSTS:
            self._put32(IPRXFSTS, min(-(-len(self.fifo) // 8), 255))
        elif offset >= RFDR:
            data = b"" if self.early else self.fifo[:128]
            uc.mem_write(FLEXSPI + RFDR, data.ljust(128, b"\0"))

    def _arrived(self):
        if -(-len(self.fifo) // 8) * 8 >= self._window():
            self.ready = True

    def _flexspi_write(self, uc, access, addr, size, value, _):
        offset = addr - FLEXSPI
        if self.sending is not None and offset >= TFDR:
            self.sending[1] += struct.pack("<I", value)
            if len(self.sending[1]) == 256:
                (at, data), self.sending = self.sending, None
                if at is not None:
                    self._program(0, at, data, 0)
        elif offset == MCR0 and value & 1:
            self.stuck, self.sending, self.wedged = False, None, False
            self.ready = self.early = False
        elif offset == IPCMD and value & 1:
            start, n = self._get32(IPCR0), self._get32(IPCR1) & 0xFFFF
            if self._command(self._get32(IPCR1) >> 16 & 15, start):
                return
            self.reads.append((start, n))
            self.early = self.ready
            self.fifo = bytes(self.flash[start:start + n])
        elif offset == INTR and value & 0x20:
            # Clearing the flag also takes data out. With none, the pedal
            # stopped answering (version 8): nothing arrives any more.
            self.wedged |= not self.fifo
            self.ready = self.early = False
            self.fifo = self.fifo[self._window():]
        elif offset == IPRXFCR and value & 1:
            self.fifo = b""

    def _reset(self, uc, access, addr, size, value, _):
        if value & 0x2000:
            self.error = Restart()
            uc.emu_stop()

    def _cycles(self, uc, *_):
        self.cycles = (self.cycles + 50_000) & 0xFFFFFFFF
        uc.mem_write(CYCLES, struct.pack("<I", self.cycles))

    def _command(self, seq, addr):
        """Runs what is not a read: True."""
        name = {3: "enable", 4: "erase", 5: "program", 9: "status"}.get(seq)
        if name is None:
            return False
        if name == "status":
            self.busy = max(self.busy - 1, 0)
            self.fifo = bytes((int(self.stuck or self.busy > 0),))
            self._arrived()
            return True
        result = None
        if self.fault:
            self.commands += 1
            try:
                result = self.fault(self.commands, name, addr)
            except Exception as e:          # not through the C library
                self.error = e
                self.uc.emu_stop()
                return True
        if name == "enable":
            self.enabled = result is None
            return True
        allowed, self.enabled = self.enabled and result is None, False
        self.stuck = result == "stuck"
        self.busy = 3
        if name == "program":
            self.sending = [addr if allowed else None, b""]
        elif allowed:
            self._erase(0, addr)
        return True

    def snapshot(self):
        """Memory as it is now, for power_on()."""
        return [(a, bytes(self.uc.mem_read(a, n))) for a, n in RAM]

    def power_on(self, snapshot):
        """Everything but the flash goes back to how it was."""
        for a, data in snapshot:
            self.uc.mem_write(a, data)
        self.fault, self.stuck, self.sending = None, False, None
        self.enabled, self.busy, self.error = False, 0, None
        self.fifo, self.ready, self.early = b"", False, False
        self.wedged = False

    def _usb_out(self, data, size, *_):
        self.packets += bytes(self.uc.mem_read(data, size & 0xFFFF))
        self.uc.mem_write(USB_BUSY, bytes(2))       # sent at once
        return 0

    def audio(self):
        """One audio interrupt: [(left, right)] of the 64 samples sent to
        the DSP, in 24 bits."""
        self.call(0x53D8, 0)
        v = struct.unpack("<128i", self.uc.mem_read(0x20201AF8, 512))
        return [(a >> 8, b >> 8) for a, b in zip(v[::2], v[1::2])]

    def usb(self, message):
        """Sends a MIDI message through the input buffer and the main loop
        functions; returns the bytes the pedal sends."""
        if len(message) > USB_MESSAGE:
            raise ValueError("the pedal damages messages this long")
        uc = self.uc
        uc.mem_write(USB + 4, struct.pack("<H", 1))      # connected
        at = self.u16(USB + 0xC)
        for b in message:
            uc.mem_write(USB_IN + at, bytes((b,)))
            at = (at + 1) % USB_RING
        uc.mem_write(USB + 0xC, struct.pack("<H", at))
        collect, self.packets = self.stubs.pop(0x2C0FC), b""
        try:
            self.call(0x20BDC)
            before = None
            while before != len(self.packets):
                before = len(self.packets)
                self.call(0x20A78)
        finally:
            self.stubs[0x2C0FC] = collect
        out = b""
        for i in range(0, len(self.packets), 4):
            n = {5: 1, 6: 2}.get(self.packets[i] & 15, 3)
            out += self.packets[i + 1:i + 1 + n]
        return out

    def _erase(self, _, addr, *__):
        addr &= ~0xFFF
        self.writes.append(addr)
        self.flash[addr:addr + 4096] = b"\xff" * 4096
        return 0

    def _program(self, _, addr, data, __):
        if not isinstance(data, bytes):
            data = self.uc.mem_read(data, 256)
        for i, b in enumerate(data):
            self.flash[addr + i] &= b
        return 0

    def loop(self):
        """What the main loop runs of the scene mode."""
        self.call(0x3094C)

    def _assert(self, text, *_):
        raise AssertionScreen(self.string(text))

    def string(self, addr):
        return bytes(self.uc.mem_read(addr, 80)).split(b"\0")[0].decode(
            "latin1")

    def call(self, addr, *args, limit=20_000_000):
        """Calls a function; checks that it keeps r4-r11 and sp."""
        uc = self.uc
        marks = [0x11110000 + k for k in range(len(SAVED))]
        for r, v in zip(SAVED, marks):
            uc.reg_write(r, v)
        for r, v in zip(ARGS, args):
            uc.reg_write(r, v)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, RETURN | 1)
        self.error = None
        try:
            uc.emu_start(addr | 1, RETURN, count=limit)
        except UcError as e:
            raise self.error or RuntimeError(
                f"{e} at 0x{uc.reg_read(UC_ARM_REG_PC):X}")
        if self.error:
            raise self.error
        pc = uc.reg_read(UC_ARM_REG_PC)
        if pc != RETURN:
            raise RuntimeError(f"still running at 0x{pc:X}")
        if uc.reg_read(UC_ARM_REG_SP) != STACK or \
                [uc.reg_read(r) for r in SAVED] != marks:
            raise RuntimeError(f"0x{addr:X} does not keep the registers")
        return uc.reg_read(UC_ARM_REG_R0)

    def u32(self, addr):
        return struct.unpack("<I", self.uc.mem_read(addr, 4))[0]

    def u16(self, addr):
        return struct.unpack("<H", self.uc.mem_read(addr, 2))[0]

    def live(self):
        """[(effect, on, parameters)] of the nine modules."""
        return [(self.u16(STATE + 0x30E + 2 * m),
                 self.uc.mem_read(STATE + 0x48E + m, 1)[0],
                 struct.unpack("<15H", self.uc.mem_read(
                     STATE + 0x326 + 0x1E * m, 30))) for m in range(9)]
