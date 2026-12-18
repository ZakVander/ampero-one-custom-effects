"""Pruebas del ensamblador de archivos fuente (capa 2, sharc_asm).

Ejecutar desde la raíz del repo:
  python3 -B -m unittest discover -s tools/tests -v
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sharc_asm as asm  # noqa: E402
import sharc_disasm as sd  # noqa: E402
import sharc_encode as enc  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documentos/Ampero One_firmware_V3.1.bin"))


def blocks(text):
    return [(b.kind, b.addr, b.words) for b in asm.assemble(text).blocks]


class Labels(unittest.TestCase):
    def test_forward_and_backward_labels(self):
        prog = asm.assemble("""
            .code 0x100
        top:
            JUMP fin            ; hacia adelante
            NOP
        fin: JUMP top           // hacia atrás, en la misma línea
        """)
        self.assertEqual(prog.symbols, {"TOP": 0x100, "FIN": 0x102})
        code = prog.blocks[0].words
        self.assertEqual(code[0], enc.encode("JUMP 0x102", 0x100))
        self.assertEqual(code[2], enc.encode("JUMP 0x100", 0x102))

    def test_do_loop_and_relative_jump_use_their_own_pc(self):
        prog = asm.assemble("""
            .code 0x200
            LCNTR = 4, DO fin UNTIL LCE
            F1 = F1 + F2
        fin: F1 = F1 * F3
            IF EQ JUMP fin, F1 = F1 + F2
        """)
        w = prog.blocks[0].words
        self.assertEqual(sd.decode(w[0], 0x200),
                         "LCNTR = 4, DO 0x202 UNTIL LCE")
        self.assertEqual(sd.decode(w[3], 0x203),
                         "IF EQ JUMP 0x202, F1 = F1 + F2")

    def test_symbols_are_case_insensitive(self):
        prog = asm.assemble(".code 0x10\nBucle: JUMP BUCLE\n")
        self.assertEqual(prog.blocks[0].words[0], enc.encode("JUMP 0x10"))


class Data(unittest.TestCase):
    def test_word_float_zero_blocks(self):
        got = blocks("""
            .data 0xC0000
        tabla: .word 1, -1, tabla+2
               .float 0.5, -2.0
        estado: .zero 3
               .word estado
        """)
        self.assertEqual(got, [
            ("data", 0xC0000, [1, 0xFFFFFFFF, 0xC0002,
                               0x3F000000, 0xC0000000]),
            ("zero", 0xC0005, [0, 0, 0]),
            ("data", 0xC0008, [0xC0005]),
        ])

    def test_entry_pointers_to_code(self):
        got = blocks("""
            .code 0xAC100
        init:    RTS
        process: RTS
            .data 0xB2000
            .word init, process
        """)
        self.assertEqual(got[1], ("data", 0xB2000, [0xAC100, 0xAC101]))

    def test_raw_words(self):
        got = blocks(".code 0x10\n.raw 0x123456789ABC, 0\n")
        self.assertEqual(got, [("code", 0x10, [0x123456789ABC, 0])])


class Expressions(unittest.TestCase):
    def test_equ_and_arithmetic(self):
        prog = asm.assemble("""
            .equ OFF, 3
            .equ BASE, 0xC0100
            .code 0x10
            R2 = DM(-OFF-1,I6)
            R2 = DM(OFF+1,I6)
            DM(BASE+2) = R4
            R4 = LSHIFT R4 BY -OFF+1
        """)
        text = [sd.decode(w, 0x10 + k)
                for k, w in enumerate(prog.blocks[0].words)]
        self.assertEqual(text, ["R2 = DM(-4,I6)", "R2 = DM(4,I6)",
                                "DM(0xC0102) = R4", "R4 = LSHIFT R4 BY -2"])

    def test_float_immediates(self):
        w = asm.assemble(".code 0\nR1 = 0.5\nR2 = -1.0\nR3 = 1e-3\n"
                         ).blocks[0].words
        self.assertEqual(w[0], enc.encode("R1 = 0x3F000000"))
        self.assertEqual(w[1], enc.encode("R2 = 0xBF800000"))
        self.assertEqual(w[2], enc.encode("R3 = 0x3A83126F"))

    def test_subtraction_is_not_a_sign(self):
        self.assertEqual(asm._fold("R2 - 3+4"), "R2 - 7")
        self.assertEqual(asm._fold("(-16+2"), "(-14")


class Errors(unittest.TestCase):
    CASES = [
        (".code 0\nJUMP nada\n", 2, "símbolo no definido"),
        (".code 0\na: NOP\na: NOP\n", 3, "símbolo duplicado"),
        ("NOP\n", 1, "falta .code"),
        (".data 0\nNOP\n", 2, "no permitido en .data"),
        (".code 0\n.word 1\n", 2, "no permitido en .code"),
        (".code 0\n.foo 1\n", 2, "directiva desconocida"),
        (".code 0\nR16 = PASS R1\n", 2, "registro"),
        (".code 0\nR2: NOP\n", 2, "nombre reservado"),
        (".code 0\nLCE: NOP\n", 2, "nombre reservado"),
        (".data 0\n.zero 0\n", 2, "positiva"),
        (".data 0\n.float uno\n", 2, "float inválido"),
        ("x:\n.code 0\n", 1, "etiqueta antes"),
    ]

    def test_messages_have_line_numbers(self):
        for text, line, msg in self.CASES:
            with self.subTest(text=text):
                with self.assertRaises(enc.AsmError) as cm:
                    asm.assemble(text, "f.asm")
                self.assertIn(f"f.asm:{line}:", str(cm.exception))
                self.assertIn(msg, str(cm.exception))

    def test_overlapping_blocks(self):
        with self.assertRaisesRegex(enc.AsmError, "solapados"):
            asm.assemble(".code 0x10\nNOP\nNOP\n.code 0x11\nNOP\n")
        with self.assertRaisesRegex(enc.AsmError, "solapados"):
            asm.assemble(".data 0x10\n.zero 4\n.data 0x12\n.word 1\n")

    def test_code_and_data_spaces_do_not_collide(self):
        asm.assemble(".code 0x10\nNOP\n.data 0x10\n.word 1\n")


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class ModuleSource(unittest.TestCase):
    """Desensambla el código de 48 bits de un módulo real (Screamood, FX1 33)
    como fuente, lo vuelve a ensamblar y compara palabra por palabra."""

    def test_reassemble_module_33(self):
        with open(FW, "rb") as f:
            fw = f.read()
        start, size = sd.module_table(fw)[0][33]
        lines, orig = [], {}
        for tag, cnt, addr, pos, _ in sd.ldr_blocks(fw, start, size):
            if tag != 5:
                continue
            lines.append(f".code 0x{addr:X}")
            for k in range(cnt):
                w = int.from_bytes(fw[pos + 6 * k:pos + 6 * k + 6], "little")
                text = sd.decode(w, addr + k)
                lines.append(f".raw 0x{w:X}" if "?" in text else text)
                orig[addr + k] = w
        prog = asm.assemble("\n".join(lines), "fx1_33.asm")
        got = {b.addr + k: w for b in prog.blocks for k, w in
               enumerate(b.words)}
        self.assertEqual(got.keys(), orig.keys())
        for pc, w in orig.items():
            self.assertEqual(sd.decode(got[pc], pc), sd.decode(w, pc),
                             f"0x{pc:X}")


class Include(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _write(self, rel, text):
        path = os.path.join(self.tmp.name, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    @staticmethod
    def _assemble(path):
        with open(path, encoding="utf-8") as f:
            return asm.assemble(f.read(), path)

    def test_include_shares_symbols_and_section(self):
        self._write("sub/tabla.inc", "tabla:  .word 1, 2\n"
                    "        .include \"mas.inc\"\n")
        self._write("sub/mas.inc", "        .float 0.5\n")
        main = self._write("main.asm", "        .data 0x10\n"
                           "        .include \"sub/tabla.inc\"\n"
                           "        .word tabla + 1\n")
        prog = self._assemble(main)
        self.assertEqual(prog.symbols["TABLA"], 0x10)
        self.assertEqual(prog.blocks[0].words,
                         [1, 2, 0x3F000000, 0x11])

    def test_errors_name_the_included_file(self):
        self._write("malo.inc", "        .word 1\n        .word nada\n")
        main = self._write("main.asm", "        .data 0x10\n"
                           "        .include \"malo.inc\"\n")
        with self.assertRaisesRegex(enc.AsmError, r"malo\.inc:2: .*nada"):
            self._assemble(main)

    def test_circular_and_missing(self):
        self._write("a.inc", "        .include \"b.inc\"\n")
        self._write("b.inc", "        .include \"a.inc\"\n")
        main = self._write("main.asm", "        .data 0\n"
                           "        .include \"a.inc\"\n")
        with self.assertRaisesRegex(enc.AsmError, "circular"):
            self._assemble(main)
        with self.assertRaisesRegex(enc.AsmError, "no se puede leer"):
            asm.assemble("        .include \"no-existe.inc\"\n",
                         os.path.join(self.tmp.name, "x.asm"))
        with self.assertRaisesRegex(enc.AsmError, "comillas"):
            asm.assemble("        .include a.inc\n", "x.asm")


if __name__ == "__main__":
    unittest.main()
