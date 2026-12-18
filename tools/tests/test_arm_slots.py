"""Pruebas de arm_slots (efectos propios en ranuras normales de FX1 y
FX2, lado del ARM). Necesitan el firmware (AMPERO_FW).

La verificación completa se hizo emulando el ARM con Ghidra
(tools/ghidra/EmuSlots.java): nombres, valores por defecto, máximos,
textos, vínculos y nombre del efecto de todos los algoritmos de FX1 y FX2;
solo cambian las ranuras de los efectos.

Ejecutar desde la raíz del repo:
  python3 -B -m unittest discover -s tools/tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import arm_names as an  # noqa: E402
import arm_params as ap  # noqa: E402
import arm_slots as sl  # noqa: E402
import build_firmware as bf  # noqa: E402
import sharc_patch as patch  # noqa: E402
from sharc_encode import AsmError  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documentos/Ampero One_firmware_V3.1.bin"))
EFFECTS = [e for e, _ in bf.effects(True, True, True, True, True)]


class Thumb(unittest.TestCase):
    def test_maxval_stub(self):
        """cmp r1,#alg; bne; cmp r2,#p; beq one; ...; push/mov originales;
        b.w entrada + 4; one: movs r0,#1; bx lr."""
        code = sl.maxval_stub(0x16800, sl.FX1, {11: (3, 4)})
        self.assertEqual(code[:12].hex(), "0b29" "03d1" "032a" "05d0"
                         "042a" "03d0")
        self.assertEqual(code[12:16], sl.MAXVAL[sl.FX1][1])
        self.assertEqual(code[16:20], ap._thumb_b_w(0x16810,
                                                    0x16DBA + 4))
        self.assertEqual(code[20:24].hex(), "01207047")

    def test_effect_name_stub(self):
        code = sl.effect_name_stub(0x16800, sl.FX1, {9: 0x1000, 11: 0x2000})
        self.assertEqual(code[:8].hex(), "0929" "05d0" "0b29" "05d0")
        # ldr r0,=tabla; ldr.w r0,[r0,r1,lsl #2]; pop {r4,pc}
        self.assertEqual(code[10:16].hex(), "50f8210010bd")
        self.assertEqual(code.count(b"\x10\xbd"), 3)
        lits = [int.from_bytes(code[k:k + 4], "little")
                for k in range(len(code) - 12, len(code), 4)]
        self.assertEqual(lits, [0x2000627C, 0x1000, 0x2000])

    def test_fx2_names_stub(self):
        code = sl.fx2_names_stub(0x17600, [(31, 9), (82, 82)])
        # cmp r1,#31; bne; movs r1,#9; b lookup; cmp r1,#82; beq lookup
        self.assertEqual(code[:4].hex(), "1f29" "01d1")
        self.assertEqual(code[4:6].hex(), "0921")
        self.assertEqual(code[8:10].hex(), "5229")
        self.assertIn(bytes.fromhex("50f8210050f822007047"), code)
        self.assertEqual(int.from_bytes(code[-4:], "little"), an.FX1_INDEX)

    def test_space(self):
        space = sl.Space([[0x100, 0x110], [0x200, 0x240]])
        self.assertEqual(space.alloc(8, 4), 0x100)       # el más chico
        self.assertEqual(space.alloc(9), 0x200)
        self.assertEqual(space.alloc(4, 4), 0x108)
        self.assertEqual(space.alloc(4, 4, near=(0x220, 0x230)), 0x220)
        with self.assertRaises(AsmError):
            space.alloc(64)


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class Install(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.new = sl.install(cls.fw, EFFECTS)

    def test_caves(self):
        """Los mensajes de aserción de algorithmParaNameConstData.c: unos
        1000 bytes en tramos de 28 a 84."""
        caves = sl.caves(self.fw)
        sizes = [e - s for s, e in caves]
        self.assertGreaterEqual(sum(sizes), 1000)
        self.assertLessEqual(max(sizes), 84)
        self.assertIn([an.CAVE, an.CAVE + len(an.CAVE_ORIGINAL)], caves)

    def test_valid_and_names(self):
        self.assertEqual(patch.check_firmware(self.new), [])
        for e in EFFECTS:
            self.assertEqual(an.param_names(self.new, e.fx1), list(e.params))
            for block, alg in ((sl.FX1, e.fx1), (sl.FX2, e.fx2)):
                self.assertEqual(ap.defaults(self.new, block, alg),
                                 list(e.defaults))

    def test_hooks(self):
        o = an.file_offset(self.new, an.FX2_BRANCH)
        self.assertEqual(self.new[o + 1] & 0xF0, 0xD0)       # beq
        for block in (sl.FX1, sl.FX2):
            for addr, _ in (sl.MAXVAL[block], sl.TEXT[block]):
                o = an.file_offset(self.new, addr)
                self.assertEqual(self.new[o + 1] & 0xF8, 0xF0)   # b.w
            o = an.file_offset(self.new, sl.EFFECT_NAME[block][0])
            self.assertEqual(self.new[o + 4:o + 6].hex(), "00bf")

    def test_rejects(self):
        with self.assertRaises(AsmError):
            sl.install(self.new, EFFECTS)                # ya parcheado
        bad = EFFECTS[0]._replace(fx1=86)
        with self.assertRaisesRegex(AsmError, "Sound Clone"):
            sl.install(self.fw, [bad])
        with self.assertRaisesRegex(AsmError, "misma ranura"):
            sl.install(self.fw, [EFFECTS[0], EFFECTS[1]._replace(
                fx1=EFFECTS[0].fx1)])
        with self.assertRaises(AsmError):
            sl.install(self.fw, [EFFECTS[0]._replace(switches=(7,))])
        with self.assertRaises(AsmError):
            sl.install(self.fw, [EFFECTS[0]._replace(name="x" * 16)])

    def test_linked_slot_is_rejected(self):
        """Una ranura con parámetros vinculados entre los primeros 7."""
        links = [any(sl.sync_links(self.fw, sl.FX1, alg,
                                   min(7, ap.count(self.fw, sl.FX1, alg))))
                 for alg in range(86)]
        alg = links.index(True)
        e = EFFECTS[1]._replace(fx1=alg)            # 7 parámetros
        with self.assertRaisesRegex(AsmError, "vinculados"):
            sl.install(self.fw, [e])


if __name__ == "__main__":
    unittest.main()
