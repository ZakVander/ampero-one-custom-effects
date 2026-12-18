"""Pruebas del codificador (capa 1, sharc_encode).

Ejecutar desde la raíz del repo:
  python3 -B -m unittest discover -s tools/tests -v
La prueba de ida y vuelta usa el firmware de AMPERO_FW (por defecto
~/Documentos/Ampero One_firmware_V3.1.bin) y se omite si no existe.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sharc_encode as asm  # noqa: E402
import sharc_disasm as sd  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documentos/Ampero One_firmware_V3.1.bin"))

# (pc, texto, palabra) tomados del firmware: deben coincidir bit a bit.
KNOWN = [
    (0x08E3A2, "R8 = 0x9800D", 0x0F080009800D),
    (0x08E3A3, "R4 = R4 - R8, DM(I7,M7) = R12", 0x5FFE86002448),
    (0x08E3A5, "R4 = R4 * R8 (UUF), L4 = M13", 0x72FE9A148448),
    (0x08E3A6, "R4 = LSHIFT R4 BY -2", 0x023E7800FE44),
    (0x08E3A8, "R8 = DM(0x1,I2)", 0xA40800000001),
    (0x08E58A, "COMP(R1, R2), DM(2,I4) = R8", 0x68BE1400A012),
    (0x08E397, "BIT TST STKYX 0x4000000", 0x148804000000),
    (0x08E399, "POP LOOP", 0x174000000000),
    (0x08E3B0, "JUMP (M13,I12) (DB)", 0x083F2C000000),
    (0x08E583, "R1 = R1 * R4 (SSI), R0 = I6", 0x717F00170114),
    (0x08E70D, "COMP(R8, R12), MODIFY(I2,M4)", 0x043EA000A08C),
    (0x08E70F, "RTS (DB)", 0x0A3E04000000),
    (0x08E7E1, "F0 = F0 + F2, F2 = F0 - F2, R12 <-> S12", 0x7B3E060F2002),
    (0x08E87D, "F0 = F0 * F4, F10 = F10 + F12, F12 = F10 - F12, R6 = I4",
     0x717E037C0A08),
    (0x1652E1, "CJUMP 0xACA51 (DB)", 0x1804000ACA51),
    (0x165752, "LCNTR = R2, DO 0x165758 UNTIL LCE", 0x0D0200000006),
    (0x1657F0, "R2 = DM(I4,2)", 0x687E11000000),
    (0x16588F, "DM(I5,M6) = R2", 0x5BBE81000000),
    (0x165755, "DM(I5,M6) = 0x0", 0x9B8000000000),
    (0x1654C2, "DM(0xFFFFFFBC,I6) = R2", 0xAD02FFFFFFBC),
    (0x165289, "R14 = DM(0xC01EC)", 0x100E000C01EC),
    (0x16525A, "MODIFY(I7,-16)", 0x1607FFFFFFF0),
    (0x16525D, "R12 = PASS R8, DM(-17,I6) = R3", 0x6CBF79821C80),
    (0x16528C, "IF LT F2 = F2 + F1", 0x010200081221),
    (0, "RFRAME", 0x190000000000),
    (0, "NOP", 0),
]


class KnownWords(unittest.TestCase):
    def test_known_words(self):
        for pc, text, word in KNOWN:
            with self.subTest(text=text):
                self.assertEqual(asm.encode(text, pc), word)
                self.assertEqual(sd.decode(word, pc), text)

    def test_spacing_and_case_do_not_matter(self):
        self.assertEqual(asm.encode("r4=r4-r8 ,dm( i7 , m7 )= r12"),
                         0x5FFE86002448)
        self.assertEqual(asm.encode("R4 = LSHIFT R4 BY-2"), 0x023E7800FE44)

    def test_f_alias_in_moves(self):
        self.assertEqual(asm.encode("DM(I5,M6) = F2"),
                         asm.encode("DM(I5,M6) = R2"))

    def test_relative_jump_with_compute(self):
        w = asm.encode("IF EQ JUMP 0x105, F1 = F1 + F2", 0x100)
        self.assertEqual(sd.decode(w, 0x100), "IF EQ JUMP 0x105, F1 = F1 + F2")

    def test_else_jump_with_move(self):
        text = "IF NE JUMP 0xFE, ELSE F1 = F1 + F2, DM(I1,M2) = R3"
        self.assertEqual(sd.decode(asm.encode(text, 0x100), 0x100), text)


class Errors(unittest.TestCase):
    BAD = [
        "R16 = PASS R1",                          # registro inexistente
        "DM(I8,M0) = R1",                         # DM usa I0-I7
        "FOO R1",                                 # mnemónico desconocido
        "R1 = 0x1FFFFFFFF",                       # dato de más de 32 bits
        "F1 = F1 + F2, DM(-40,I6) = R2",          # desp. de 6 bits + cómputo
        "IF EQ DM(0x10) = R1",                    # dirección 32 bits + cond.
        "IF EQ F1 = F1 + F2, DM(I0,M0) = R1, PM(I8,M8) = R2",  # tipo 1
        "F1 = F1 * F4, R2 = R3 * R4",             # dos cómputos sin forma
        "CALL 0x100, ELSE F1 = F1 + F2, DM(I0,M0) = R1",  # tipo 10 sin CALL
        "",
    ]

    def test_rejected(self):
        for text in self.BAD:
            with self.subTest(text=text):
                with self.assertRaises(asm.AsmError):
                    asm.encode(text, 0x100)

    def test_relative_jump_out_of_range(self):
        with self.assertRaises(asm.AsmError):
            asm.encode("JUMP 0x200, F1 = F1 + F2", 0x100)


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class RoundTrip(unittest.TestCase):
    def test_firmware_roundtrip(self):
        with open(FW, "rb") as f:
            total, unknown, exact, fails = asm.roundtrip(f.read())
        self.assertGreater(total, 100000)
        self.assertLess(unknown, 100)
        self.assertEqual(fails, [])


if __name__ == "__main__":
    unittest.main()
