"""Tests of the .ldr image (layer 3, sharc_ldr). They need the firmware
(AMPERO_FW, default ~/Documents/Ampero One_firmware_V3.1.bin).

Run from the repository root:
  python3 -B -m unittest discover -s tools/tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sharc_asm as asm  # noqa: E402
import sharc_disasm as sd  # noqa: E402
import sharc_ldr as ldr  # noqa: E402
from sharc_encode import AsmError  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documents/Ampero One_firmware_V3.1.bin"))

# Minimal program to test the format. It is NOT a flashable module: the
# base program does not call with CALL (it saves the return address on the
# data stack), so a real module returns with I12 = DM(M7,I6) / JUMP
# (M14,I12) (DB) / RFRAME, like the originals.
MINIMAL = """
        .code 0xAC100
init:   RTS (DB)
        NOP
        NOP
process:
        RTS (DB)
        NOP
        NOP
        .data 0xB2000
        .word init, process
        .zero 14
        .data 0xC0000
gain:   .float 1.0, 0.5, 0.25
"""


def setUpModule():
    if not os.path.exists(FW):
        raise unittest.SkipTest("firmware not available")
    global fw, zones, template
    with open(FW, "rb") as f:
        fw = f.read()
    zones = ldr.read_zones(fw, 0)
    start, size = sd.module_table(fw)[0][33]
    template = fw[start:start + size]


class Format(unittest.TestCase):
    def test_every_module_rebuilds_byte_for_byte(self):
        for t, tab in enumerate(sd.module_table(fw)):
            for n, (start, size) in enumerate(tab):
                img = fw[start:start + size]
                blocks = ldr.parse_blocks(img, 0, size)
                with self.subTest(slot=sd.TYPES[t], module=n):
                    self.assertEqual(
                        ldr.build_image(img[:sd.KERNEL_SIZE], blocks), img)

    def test_l48_block_matches_original_encoding(self):
        for b in ldr.parse_blocks(template, 0, len(template)):
            if b.tag == ldr.TAG_L48:
                words = [int.from_bytes(b.payload[6 * k:6 * k + 6], "little")
                         for k in range(b.count)]
                self.assertEqual(ldr.l48_block(b.addr, words), b)


class Zones(unittest.TestCase):
    def test_fx1_zones_from_firmware(self):
        self.assertEqual(zones.code, [(0xAC00B, 0x154B)])
        self.assertEqual(zones.data, [(0xB2000, 0x10), (0xC0000, 0x1000),
                                      (0x840000, 0x20000)])

    def test_minimal_passes_the_checks(self):
        prog = asm.assemble(MINIMAL)
        header = ldr.parse_blocks(template, 0, len(template))[0]
        ldr.check_program(prog, zones, header)


class Image(unittest.TestCase):
    def test_minimal_image(self):
        prog = asm.assemble(MINIMAL)
        img = ldr.module_image(prog, template, zones)
        tb = ldr.parse_blocks(template, 0, len(template))
        got = ldr.parse_blocks(img, 0, len(img))
        self.assertEqual(img[:sd.KERNEL_SIZE], template[:sd.KERNEL_SIZE])
        self.assertEqual(got[0], tb[0])      # eh_ges header
        self.assertEqual(got[-1], tb[-1])    # FINAL_INIT
        self.assertEqual([(b.tag, b.count, b.addr) for b in got[1:-1]], [
            (ldr.TAG_L48, 6, 0xAC100),
            (ldr.TAG_L32, 2, 0xB2000),
            (ldr.TAG_ZERO, 14, 0xB2002),
            (ldr.TAG_L32, 3, 0xC0000),
        ])
        code = got[1].payload
        self.assertEqual(sd.decode(int.from_bytes(code[:6], "little"),
                                   0xAC100), "RTS (DB)")
        self.assertEqual(got[2].payload, bytes.fromhex("00c10a0003c10a00"))

    def test_odd_code_block_is_padded(self):
        prog = asm.assemble(MINIMAL.replace("        NOP\n        NOP\n"
                                                "        .data 0xB2000",
                                                "        NOP\n"
                                                "        .data 0xB2000"))
        img = ldr.module_image(prog, template, zones)
        code = ldr.parse_blocks(img, 0, len(img))[1]
        self.assertEqual((code.count, len(code.payload)), (5, 36))


class Rejected(unittest.TestCase):
    CASES = [
        ("code outside", ".code 0xAC100", ".code 0xAD560", "outside the"),
        ("overwrites header", ".code 0xAC100", ".code 0xAC010", "header"),
        ("too much internal data", ".zero 14", ".zero 15", "outside the"),
        ("data outside", ".data 0xC0000", ".data 0xC0FFE", "outside the"),
        ("zero pointers", ".word init, process", ".word 0, 0",
         "does not point"),
        ("pointer outside the code", ".word init, process",
         ".word init, 0xAC200", "does not point"),
    ]

    def test_rejected(self):
        for name, old, new, msg in self.CASES:
            with self.subTest(name):
                prog = asm.assemble(MINIMAL.replace(old, new))
                with self.assertRaisesRegex(AsmError, msg):
                    ldr.module_image(prog, template, zones)

    def test_missing_pointer_block(self):
        src = MINIMAL.replace("        .word init, process\n", "")
        src = src.replace(".zero 14", ".zero 16")
        with self.assertRaisesRegex(AsmError, "missing pointer"):
            ldr.module_image(asm.assemble(src), template, zones)

    def test_sdram_is_allowed(self):
        src = MINIMAL + "        .data 0x840000\n        .zero 100\n"
        ldr.module_image(asm.assemble(src), template, zones)


if __name__ == "__main__":
    unittest.main()
