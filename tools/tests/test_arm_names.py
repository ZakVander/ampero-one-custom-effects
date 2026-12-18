"""Pruebas del cambio de nombres de Screamood en el ARM (arm_names).
Necesitan el firmware (AMPERO_FW).

La rutina de FX2 se verificó además en el emulador de Ghidra
(tools/ghidra/EmuNames.java), con uno, dos y tres algoritmos: de los
nombres de todos los bloques solo cambian los de FX1 33 y FX2 4 (y, con el
wave shaper, los de FX1 90 y FX2 90; con el Bazz Fuss, los de FX1 87 y
FX2 87).

Ejecutar desde la raíz del repo:
  python3 -B -m unittest discover -s tools/tests -v
"""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import arm_names as an  # noqa: E402
import fwtool  # noqa: E402
import sharc_patch as patch  # noqa: E402
from sharc_encode import AsmError  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documentos/Ampero One_firmware_V3.1.bin"))
NEW = ["Upper", "Lower", "Pre-LP", "Octave up", "Aggressive"]
FX1 = an.SCREAMOOD["FX1"]
FX2_INDEX = 0x20006984          # índice por algoritmo de la tabla de FX2


def _diff(a, b):
    return {k for k in range(len(a)) if a[k] != b[k]}


def _dtcm(fw):
    """La región de la DTCM que contiene el índice de FX2, descomprimida."""
    _, off, size = fwtool.sections(fw)[0]
    sec = fw[off:off + size]
    w2, w4 = fwtool.u32(sec, 4), fwtool.u32(sec, 12)
    blob1, blob2 = sec[0x1C:0x1C + w2], sec[0x1C + w2:0x1C + w2 + w4]
    for src, dst, n, fn in fwtool.find_region_table(blob1):
        if fn == fwtool.SCATTER_DECOMPRESS and dst <= FX2_INDEX < dst + n:
            data, _ = fwtool.armlink_decompress(blob2,
                                                src - fwtool.BLOB2_BASE, n)
            return dst, data
    raise AssertionError("no se encontró la región del índice de FX2")


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class Rename(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.new = an.rename(cls.fw, NEW, "Asym Gate")

    def _at(self, fw, addr, n):
        o = an.file_offset(fw, addr)
        return fw[o:o + n]

    def test_known_names(self):
        self.assertEqual(an.param_names(self.fw, FX1),
                         list(an.SCREAMOOD_PARAMS))
        self.assertEqual(an.param_names(self.fw, 85),
                         ["Range", "Position", "Mix", "Level"])

    def test_screamood_is_algorithm_4_of_fx2(self):
        # Lo que da por hecho la rutina: el caso FX2 lee el índice
        # 0x20006984 y su entrada 4 son los parámetros de Screamood.
        self.assertEqual(struct.unpack("<I", self._at(self.fw, 0x1770C, 4)),
                         (FX2_INDEX,))
        base, dtcm = _dtcm(self.fw)
        table = fwtool.u32(dtcm, FX2_INDEX - base + 4 * an.SCREAMOOD["FX2"])
        names = [an._string(self.fw, fwtool.u32(dtcm, table - base + 4 * k))
                 for k in range(5)]
        self.assertEqual(names, list(an.SCREAMOOD_PARAMS))

    def test_new_names_and_valid_firmware(self):
        self.assertEqual(an.param_names(self.new, FX1), NEW)
        self.assertEqual(patch.check_firmware(self.new), [])

    def test_other_effects_keep_their_names(self):
        for alg in range(an.FX1_ALGORITHMS):
            if alg != FX1:
                self.assertEqual(an.param_names(self.new, alg),
                                 an.param_names(self.fw, alg), alg)

    def test_fx2_branch_and_stub(self):
        # Bytes verificados con el desensamblador y el emulador de Ghidra:
        # cmp r1,#4; beq 0x1766E; b 0x17700; ldr r0,[0x17678];
        # ldr.w r0,[r0,r2,lsl #2]; bx lr; literal = arreglo de FX1 33.
        self.assertEqual(self._at(self.new, an.FX2_BRANCH, 2).hex(), "b5d0")
        stub = self._at(self.new, an.STUB, 20)
        self.assertEqual(stub[:16].hex(), "042900d048e0024850f8220070470000")
        table = struct.unpack("<I", stub[16:])[0]
        self.assertEqual(table, an.param_entries(self.new, FX1)[0])

    def test_fx2_stub_clone_range(self):
        # Verificado en el emulador (EmuNames.java): cmp r1,#4; beq L0;
        # cmp r1,#89; bcc 0x17700; cmp r1,#90; bhi 0x17700;
        # ldr r0,=FX1_INDEX; ldr.w r0,[r0,r1,lsl #2]; b buscar;
        # L0: ldr r0,=arreglo; buscar: ldr.w r0,[r0,r2,lsl #2]; bx lr.
        stub = an.fx2_stub_range(0x80365E44, (89, 90))
        self.assertEqual(stub.hex(), "042907d0592947d35a2945d80348"
                         "50f8210000e0024850f822007047" "08623680"
                         "445e3680")
        self.assertLessEqual(len(stub), len(an.CAVE_ORIGINAL)
                             - an.NAMES_SPACE)
        with self.assertRaises(AsmError):
            an.fx2_stub_range(0x80365E44, (88, 90))

    def test_fx2_stub_tables_two_algorithms(self):
        # Verificado en el emulador: cmp r1,#4; beq L0; cmp r1,#90; beq L1;
        # b 0x17700; L0: ldr r0,[0x17680]; b buscar; L1: ldr r0,[0x17684];
        # buscar: ldr.w r0,[r0,r2,lsl #2]; bx lr; dos literales.
        stub = an.fx2_stub_tables([(4, 0x80365E44), (90, 0x803661B8)])
        self.assertEqual(stub.hex(), "042902d05a2902d046e0034800e00348"
                         "50f822007047" "0000" "445e3680" "b8613680")
        self.assertGreater(len(an.fx2_stub_tables(
            [(4, 0), (90, 0), (87, 0)])), 40)

    def test_fx2_stub_two_algorithms(self):
        # Misma forma que la verificada en el emulador con (90, 87):
        # cmp r1,#4; beq S; cmp r1,#90; beq F;
        # b 0x17700; F: ldr r0,=FX1_INDEX; ldr.w r0,[r0,r1,lsl #2];
        # b buscar; S: ldr r0,=arreglo; buscar: ldr.w r0,[r0,r2,lsl #2];
        # bx lr; literales FX1_INDEX y arreglo.
        stub = an.fx2_stub(0x80365E44, (90,))
        self.assertEqual(stub.hex(), "042906d05a2900d046e00448"
                         "50f8210000e00348" "50f822007047" "0000"
                         "08623680" "445e3680")

    def test_choose_fx2_stub(self):
        # Gate y wave shaper: literales; + fuzz: rango 89-90; + bazz:
        # lista; fuzz + bazz: rango 87-90 (88 sin cambiar).
        s = an.param_entries(self.fw, FX1)[0]
        self.assertEqual(an.choose_fx2_stub(self.fw, s, (90,)),
                         an.fx2_stub_tables([(4, s), (90, an._u32(
                             self.fw, an.FX1_INDEX + 4 * 90))]))
        self.assertEqual(an.choose_fx2_stub(self.fw, s, (89, 90)),
                         an.fx2_stub_range(s, (89, 90)))
        self.assertEqual(an.choose_fx2_stub(self.fw, s, (90, 87)),
                         an.fx2_stub(s, (90, 87)))
        self.assertEqual(an.choose_fx2_stub(self.fw, s, (89, 90, 87)),
                         an.fx2_stub_range(s, (87, 88, 89, 90)))
        self.assertGreater(len(an.fx2_stub(s, (89, 90, 87))), 40)

    def test_fx2_stub_three_algorithms_fit(self):
        # Gate, wave shaper y Bazz Fuss: los 40 bytes justos.
        stub = an.fx2_stub(0x80365E44, (90, 87))
        self.assertEqual(len(stub), len(an.CAVE_ORIGINAL) - an.NAMES_SPACE)
        self.assertEqual(stub[:12].hex(), "042908d05a2902d0572900d0")

    def test_effect_name(self):
        self.assertEqual(self._at(self.new, an.EFFECT_NAME, 12),
                         b"Asym Gate\0\0\0")
        same = an.rename(self.fw, NEW)
        self.assertEqual(self._at(same, an.EFFECT_NAME, 12),
                         an.EFFECT_ORIGINAL)

    def test_only_expected_bytes_change(self):
        allowed = {patch.CHECKSUM_OFFSET}
        for addr, n in ([(an.CAVE, len(an.CAVE_ORIGINAL)),
                         (an.FX2_BRANCH, 2), (an.EFFECT_NAME, 12)]
                        + [(e, 4) for e in an.param_entries(self.fw, FX1)]):
            o = an.file_offset(self.fw, addr)
            allowed |= set(range(o, o + n))
        self.assertLessEqual(_diff(self.fw, self.new), allowed)

    def test_branch_range(self):
        with self.assertRaises(AsmError):
            an._thumb_branch(an.EQ, 0x17000, 0x17200)
        with self.assertRaises(AsmError):
            an._thumb_branch(an.EQ, 0x17000, 0x17001)

    def test_rejects_bad_names(self):
        for names in (NEW[:4], NEW + ["X"], ["A" * 13] + NEW[1:],
                      ["Ñandú"] + NEW[1:], [""] + NEW[1:],
                      ["Twelve chars"] * 5):
            with self.assertRaises(AsmError, msg=names):
                an.rename(self.fw, names)
        for effect in ("", "Twelve chars", "Ñandú"):
            with self.assertRaises(AsmError, msg=effect):
                an.rename(self.fw, NEW, effect)

    def test_rejects_wrong_or_patched_firmware(self):
        with self.assertRaisesRegex(AsmError, "nombres actuales"):
            an.rename(self.new, NEW)
        for addr in (an.CAVE, an.FX2_BRANCH, an.FX2_PATH):
            bad = bytearray(self.fw)
            bad[an.file_offset(self.fw, addr)] ^= 1
            bad[patch.CHECKSUM_OFFSET] = patch.checksum(bad)
            with self.assertRaisesRegex(AsmError, "esperado"):
                an.rename(bytes(bad), NEW)
        bad = bytearray(self.fw)
        bad[an.file_offset(self.fw, an.EFFECT_NAME)] ^= 1
        bad[patch.CHECKSUM_OFFSET] = patch.checksum(bad)
        an.rename(bytes(bad), NEW)                    # sin --effect: no importa
        with self.assertRaisesRegex(AsmError, "esperado"):
            an.rename(bytes(bad), NEW, "Asym Gate")


if __name__ == "__main__":
    unittest.main()
