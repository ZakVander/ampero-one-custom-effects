"""The monitor in the SHARC base program (tools/sharc_core.py,
core/monitor.asm)."""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sharc_core as core  # noqa: E402
import sharc_disasm as sd  # noqa: E402
import sharc_ldr as ldr  # noqa: E402
import sharc_patch as patch  # noqa: E402
import sharc_sim as sim  # noqa: E402
from sharc_encode import AsmError  # noqa: E402
from test_build_firmware import FW  # noqa: E402

RETURN = 0x125789               # after the CALL; any address of VISA
STEP = 1 / 256


class Fade(unittest.TestCase):
    """The code of the monitor, in the simulator."""

    def setUp(self):
        self.prog = core.monitor_program()
        self.s = {k: v for k, v in self.prog.symbols.items()}
        self.m = sim.Machine(self.prog)
        self.m.write(self.s["REPLACED"], 0x1234)

    def block(self, samples):
        """One CALL of fade with those samples in the chain."""
        m, chain = self.m, self.s["CHAIN"]
        m.write_floats(chain, samples)
        m.reg.update(I7=sim.STACK_TOP, R0=11, R1=12, R4=13, R8=14, R9=15,
                     R10=16, I4=17, R2=0)
        m.pcstack.append(RETURN)
        m.run(self.s["FADE"], RETURN)
        for r, v in dict(R0=11, R1=12, R4=13, R8=14, R9=15, R10=16,
                         I4=17).items():
            self.assertEqual(m.reg[r], v, r)
        self.assertEqual(m.reg["I7"], sim.STACK_TOP)
        self.assertEqual(m.reg["R2"], 0x1234)   # what the CALL replaced
        self.assertEqual(m.pcstack, [])
        self.assertEqual(m.loops, [])
        return m.read_floats(chain, 128)

    def gain(self):
        return sim.bits_to_float(self.m.read(self.s["GAIN"]))

    def message(self, value):
        """Message 0x30010020 with a value, as the dispatcher calls it."""
        m, msg = self.m, 0x99500
        m.write(msg, core.MONITOR_ID)
        for k in range(8):
            m.write(msg + 1 + k, value >> (4 * k) & 0xF if k < 4 else 0)
        m.reg["I5"] = msg
        m.run(self.s["MESSAGE"], self.s["COMMON_RETURN"])

    def test_power_on_fades_in_and_then_does_nothing(self):
        x = [0.5] * 128
        got = self.block(x)
        for k in range(128):
            self.assertAlmostEqual(got[k], 0.5 * (k + 1) * STEP, places=6)
        got = self.block(x)
        for k in range(128):
            self.assertAlmostEqual(got[k], 0.5 * min(1, (k + 129) * STEP),
                                   places=6)
        self.assertEqual(self.gain(), 1.0)
        x = [0.25 * (k % 7 - 3) for k in range(128)]
        self.assertEqual(self.block(x), x)     # ON: untouched

    def test_off_and_on_again(self):
        self.block([0.0] * 128)
        self.block([0.0] * 128)                 # at 1
        self.message(1)
        self.assertEqual(self.m.read(self.s["OFF"]), 1)
        x = [-0.75] * 128
        down = self.block(x) + self.block(x)
        for k in range(256):
            self.assertAlmostEqual(down[k], -0.75 * (1 - (k + 1) * STEP),
                                   places=6)
        self.assertEqual(self.block(x), [0.0] * 128)    # OFF: silence
        self.message(0)
        up = self.block(x)
        for k in range(128):
            self.assertAlmostEqual(up[k], -0.75 * (k + 1) * STEP, places=6)

    def test_the_message_takes_the_first_nibble(self):
        self.message(0x11)
        self.assertEqual(self.m.read(self.s["OFF"]), 1)
        self.message(0x10)
        self.assertEqual(self.m.read(self.s["OFF"]), 0)


@unittest.skipUnless(os.path.exists(FW), "firmware not available")
class Install(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.out = core.install_monitor(cls.fw)

    def test_the_firmware_is_valid(self):
        self.assertEqual(patch.check_firmware(self.out), [])
        self.assertEqual(len(self.out), len(self.fw))

    def test_library_and_table_only_move(self):
        a, n = sd.library_span(self.fw)
        b, m = sd.library_span(self.out)
        self.assertEqual(n, m)
        self.assertEqual(self.fw[a:a + n], self.out[b:b + m])
        end = sd.SEC2_OFFSET + sd.SEC2_SIZE
        grow = b - a
        self.assertGreater(grow, 0)
        self.assertEqual(self.fw[a + n:end - grow], self.out[b + m:end])
        self.assertEqual(self.fw[end - grow:end], bytes(grow))
        head = bytearray(self.out[:sd.SEC2_OFFSET])
        head[0x0E] = self.fw[0x0E]              # the checksum of the file
        self.assertEqual(self.fw[:sd.SEC2_OFFSET], bytes(head))
        self.assertEqual(self.fw[end:], self.out[end:])

    def test_the_two_changes_of_the_base_program(self):
        old, new = sd.core_image(self.fw), sd.core_image(self.out)
        s = core.monitor_program().symbols
        before = {b.addr: b for b in ldr.parse_blocks(old, 0, len(old))}
        after = {b.addr: b for b in ldr.parse_blocks(new, 0, len(new))}
        changed = [a for a in before if before[a] != after.get(a)]
        self.assertEqual(len(changed), 2)
        k, at = core._block_with(list(after.values()), core.TAG_L16,
                                 core.CALL_AT, 2)
        w = core._visa48(list(after.values())[k].payload, at)
        self.assertEqual(sd.decode(w, core.CALL_AT), f"CALL 0x{s['FADE']:X}")
        entry = core.TABLE + core.MONITOR_ID - core.FIRST_ID
        k, at = core._block_with(list(after.values()), ldr.TAG_L32, entry, 4)
        self.assertEqual(struct.unpack_from(
            "<I", list(after.values())[k].payload, at)[0], s["MESSAGE"])
        self.assertIn(s["MESSAGE"], after)          # the new code
        self.assertIn(s["OFF"], after)              # its data, zeroed

    def test_only_once(self):
        with self.assertRaises(AsmError):
            core.install_monitor(self.out)


if __name__ == "__main__":
    unittest.main()
