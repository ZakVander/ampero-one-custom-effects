"""Pruebas de las tablas de parámetros del ARM (arm_params): valores por
defecto y la ranura Sound Clone 5 con 7 parámetros. Necesitan el firmware
(AMPERO_FW).

Verificado además en el emulador de Ghidra (tools/ghidra/EmuNames.java,
que también lee valores por defecto y máximos): de todos los parámetros de
todos los bloques solo cambian los de FX1 90 y FX2 90 (y los del gate).

Ejecutar desde la raíz del repo:
  python3 -B -m unittest discover -s tools/tests -v
"""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import arm_names as an  # noqa: E402
import arm_params as ap  # noqa: E402
import fwtool  # noqa: E402
import sharc_patch as patch  # noqa: E402
from sharc_encode import AsmError  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documentos/Ampero One_firmware_V3.1.bin"))
NAMES = ["Tap -1", "Tap -0.5", "Tap 0", "Tap +0.5", "Tap +1", "Gain",
         "Pre-LP"]
VALUES = [0, 25, 50, 75, 100, 0, 100]


SYNC_TABLES = {ap.FX1: 0x200080D8, ap.FX2: 0x200083B0}   # en la DTCM
SYNC_VALUES = {ap.FX1: 0x20008244, ap.FX2: 0x2000851C}


def _dtcm(fw, addr):
    """(base, datos) de la región de la DTCM, descomprimida, que contiene
    addr."""
    _, off, size = fwtool.sections(fw)[0]
    sec = fw[off:off + size]
    w2, w4 = fwtool.u32(sec, 4), fwtool.u32(sec, 12)
    blob1, blob2 = sec[0x1C:0x1C + w2], sec[0x1C + w2:0x1C + w2 + w4]
    for src, dst, n, fn in fwtool.find_region_table(blob1):
        if fn == fwtool.SCATTER_DECOMPRESS and dst <= addr < dst + n:
            data, _ = fwtool.armlink_decompress(blob2,
                                                src - fwtool.BLOB2_BASE, n)
            return dst, data
    raise AssertionError(f"no se encontró la región de 0x{addr:X}")


def _diff(a, b):
    return {k for k in range(len(a)) if a[k] != b[k]}


def _span(fw, addr, n):
    o = an.file_offset(fw, addr)
    return set(range(o, o + n))


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class Defaults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()

    def test_known_values(self):
        # Los de la emulación de FUN_00016790.
        self.assertEqual(ap.defaults(self.fw, ap.FX1, 33), [40, 80, 50, 0, 1])
        self.assertEqual(ap.defaults(self.fw, ap.FX2, 4), [40, 80, 50, 0, 1])
        self.assertEqual(ap.defaults(self.fw, ap.FX1, 0), [25, 50])
        for block in (ap.FX1, ap.FX2):
            for alg in ap.SOUND_CLONE:
                self.assertEqual(ap.defaults(self.fw, block, alg), [50] * 5)
                self.assertEqual(ap.count(self.fw, block, alg), 5)

    def test_set_default_changes_two_bytes(self):
        new = ap.set_default(self.fw, ap.FX1, 33, 2, 100, 50)
        self.assertEqual(ap.defaults(new, ap.FX1, 33), [40, 80, 100, 0, 1])
        self.assertEqual(ap.defaults(new, ap.FX2, 4), [40, 80, 50, 0, 1])
        allowed = _span(self.fw, ap.defaults_addr(self.fw, ap.FX1, 33) + 4,
                        2) | {patch.CHECKSUM_OFFSET}
        self.assertLessEqual(_diff(self.fw, new), allowed)
        self.assertEqual(patch.check_firmware(new), [])

    def test_set_default_rejects(self):
        with self.assertRaisesRegex(AsmError, "no es 40"):
            ap.set_default(self.fw, ap.FX1, 33, 2, 100, 40)
        for v in (-1, 101):
            with self.assertRaises(AsmError):
                ap.set_default(self.fw, ap.FX1, 33, 2, v, 50)


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class InstallSlot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.new = ap.install_slot(cls.fw, NAMES, VALUES, "Wave Shaper")

    def test_slot_90(self):
        self.assertEqual(patch.check_firmware(self.new), [])
        self.assertEqual(an.param_names(self.new, 90), NAMES)
        for block in (ap.FX1, ap.FX2):
            self.assertEqual(ap.count(self.new, block, 90), 7)
            self.assertEqual(ap.defaults(self.new, block, 90), VALUES)

    def test_sound_clone_1_to_4_unchanged(self):
        for alg in range(86, 90):
            self.assertEqual(an.param_names(self.new, alg),
                             list(an.SOUND_CLONE_PARAMS))
            for block in (ap.FX1, ap.FX2):
                self.assertEqual(ap.count(self.new, block, alg), 5)
                self.assertEqual(ap.defaults(self.new, block, alg), [50] * 5)
                self.assertEqual(ap.defaults_addr(self.new, block, alg),
                                 ap.defaults_addr(self.fw, block, 86))
            self.assertEqual(an.param_entries(self.new, alg),
                             an.param_entries(self.fw, 86))

    def test_other_effects_unchanged(self):
        for alg in range(86):
            self.assertEqual(an.param_names(self.new, alg),
                             an.param_names(self.fw, alg), alg)
            for block in (ap.FX1, ap.FX2):
                self.assertEqual(ap.defaults(self.new, block, alg),
                                 ap.defaults(self.fw, block, alg))

    def test_effect_name(self):
        for addr in an.CLONE5_NAMES:
            o = an.file_offset(self.new, addr)
            self.assertEqual(self.new[o:o + 16], b"Wave Shaper" + bytes(5))

    def test_changes_only_expected_regions(self):
        allowed = {patch.CHECKSUM_OFFSET}
        allowed |= _span(self.fw, ap.FX1_INDEX + 4 * 87, 16)
        allowed |= _span(self.fw, ap.FX1_INDEX - 80, 80)
        for block in (ap.FX1, ap.FX2):
            table = struct.unpack_from("<I", self.fw, an.file_offset(
                self.fw, ap.DEFAULTS + 4 * block))[0]
            allowed |= _span(self.fw, table + 4 * 87, 16)
            allowed |= _span(self.fw, ap.defaults_addr(self.fw, block, 87),
                             40)
            allowed |= _span(self.fw, ap.COUNTS[block] + 90, 1)
        for addr in an.CLONE5_NAMES:
            allowed |= _span(self.fw, addr, 16)
        for addr in ap.SYNC_CLONE5.values():
            allowed |= _span(self.fw, addr + 6, 1)
        self.assertLessEqual(_diff(self.fw, self.new), allowed)

    def test_no_linked_parameters(self):
        # Lo que hace FUN_0001B3F8: un byte por parámetro, por el puntero
        # de la DTCM. En la ranura 90, los 7 en 0 (antes el 7.º era 0x64).
        for block, table in SYNC_TABLES.items():
            base, dtcm = _dtcm(self.fw, table)
            ptr = fwtool.u32(dtcm, table - base + 4 * 90)
            self.assertEqual(ptr, ap.SYNC_CLONE5[block])
            o = an.file_offset(self.new, ptr)
            self.assertEqual(self.new[o:o + 7], bytes(7))
            o = an.file_offset(self.fw, ptr)
            self.assertEqual(self.fw[o + 6], 0x64)

    def test_changed_link_value_is_never_read(self):
        # El byte que se pone en 0 es el primero de los valores de vínculo
        # del algoritmo 0, que no tiene parámetros vinculados.
        for block, table in SYNC_TABLES.items():
            base, dtcm = _dtcm(self.fw, table)
            self.assertEqual(fwtool.u32(dtcm, SYNC_VALUES[block] - base),
                             ap.SYNC_CLONE5[block] + 6)
            links = fwtool.u32(dtcm, table - base)
            o = an.file_offset(self.fw, links)
            self.assertEqual(self.fw[o:o + ap.count(self.fw, block, 0)],
                             bytes(ap.count(self.fw, block, 0)))

    def test_six_parameters(self):
        new = ap.install_slot(self.fw, NAMES[:6], VALUES[:6], "Six")
        self.assertEqual(an.param_names(new, 90), NAMES[:6])
        self.assertEqual(ap.defaults(new, ap.FX2, 90), VALUES[:6])

    def test_rejects(self):
        bad = [(NAMES[:5], VALUES[:5], "X"), (NAMES + ["X"], VALUES + [0], "X"),
               (NAMES, VALUES[:6], "X"), (NAMES, VALUES[:6] + [101], "X"),
               (["Twelve chars"] * 7, VALUES, "X"), (NAMES, VALUES, ""),
               (NAMES, VALUES, "Sixteen chars!!!")]
        for names, values, effect in bad:
            with self.assertRaises(AsmError, msg=(names, values, effect)):
                ap.install_slot(self.fw, names, values, effect)
        with self.assertRaisesRegex(AsmError, "Sound Clone"):
            ap.install_slot(self.new, NAMES, VALUES, "Wave Shaper")




@unittest.skipUnless(os.path.exists(FW), "falta el firmware (AMPERO_FW)")
class NameCloneTest(unittest.TestCase):
    """Sound Clone 4 con nombres propios (el fuzz), después del wave
    shaper. Verificado en el emulador de Ghidra: solo cambian FX1 89 y FX2
    89 (con arm_names.rename(..., fx2_also=(89, 90)))."""

    FF = ["Drive", "Volume", "Gate", "Comp", "Stab"]

    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.ws = ap.install_slot(cls.fw, NAMES, VALUES, "Wave Shaper")
        cls.new = ap.name_clone(cls.ws, cls.FF, [50, 50, 50, 50, 100],
                                "Fuzz Factory")

    def test_clone_4(self):
        self.assertEqual(an.param_names(self.new, 89), self.FF)
        for block in (ap.FX1, ap.FX2):
            self.assertEqual(ap.defaults(self.new, block, 89),
                             [50, 50, 50, 50, 100])
        for addr in an.CLONE4_NAMES:
            o = an.file_offset(self.new, addr)
            self.assertEqual(self.new[o:o + 13], b"Fuzz Factory\0")
        self.assertEqual(patch.check_firmware(self.new), [])

    def test_others_unchanged(self):
        for alg in range(an.FX1_ALGORITHMS):
            if alg == 89:
                continue
            self.assertEqual(an.param_names(self.new, alg),
                             an.param_names(self.ws, alg), alg)
            for block in (ap.FX1, ap.FX2):
                self.assertEqual(ap.defaults(self.new, block, alg),
                                 ap.defaults(self.ws, block, alg))

    def test_reuses_known_strings(self):
        known = ap._known_strings(self.ws)
        entries = an.param_entries(self.new, 89)
        for name in ("Volume", "Gate"):
            addr = ap._u32(self.new, entries[self.FF.index(name)])
            self.assertEqual(addr, known[name])

    def test_rejects(self):
        with self.assertRaises(AsmError):
            ap.name_clone(self.fw, self.FF, [50] * 5, "Fuzz")   # sin slot
        with self.assertRaises(AsmError):
            ap.name_clone(self.new, self.FF, [50] * 5, "Fuzz")  # dos veces
        # 1 a 5 nombres (con menos se reduce la cantidad visible), con
        # otros tantos valores.
        for names, values in (([], []), (self.FF + ["X"], [50] * 6),
                              (self.FF[:4], [50] * 5)):
            with self.assertRaises(AsmError):
                ap.name_clone(self.ws, names, values, "Fuzz")
        with self.assertRaises(AsmError):                     # 87 no
            ap.name_clone(self.ws, self.FF, [50] * 5, "Fuzz", 87)

    def test_clone3_with_three_knobs(self):
        """Sound Clone 3 con 3 perillas junto con Sound Clone 4, en una
        sola llamada (comparten el espacio libre)."""
        tb = ["Tone", "Volume", "Fuzz"]
        new = ap.name_clones(self.ws, [
            (an.SOUND_CLONE3, tb, [70, 50, 50], "Tone Bender"),
            (an.SOUND_CLONE4, self.FF, [50, 50, 50, 50, 100], "Fuzz")])
        self.assertEqual(patch.check_firmware(new), [])
        self.assertEqual(an.param_names(new, 88), tb)
        self.assertEqual(an.param_names(new, 89), self.FF)
        for block in (ap.FX1, ap.FX2):
            self.assertEqual(ap.count(new, block, 88), 3)
            self.assertEqual(ap.defaults(new, block, 88), [70, 50, 50])
            self.assertEqual(ap.count(new, block, 89), 5)
            self.assertEqual(ap.defaults(new, block, 89), [50, 50, 50, 50, 100])
        for addr in an.CLONE3_NAMES:
            o = an.file_offset(new, addr)
            self.assertEqual(new[o:o + 12], b"Tone Bender\0")


    def test_with_bazz_defaults_uses_spare_cave(self):
        # Con los valores de Sound Clone 2 (Bazz Fuss) en el espacio libre,
        # los punteros van al mensaje de reserva y el resto se reparte.
        bz = ap.set_clone2_defaults(self.ws, [50, 50, 0, 0, 50])
        new = ap.name_clone(bz, self.FF, [50, 50, 50, 50, 100],
                            "Fuzz Factory")
        self.assertEqual(an.param_names(new, 89), self.FF)
        cave, original = ap.SPARE_CAVE
        self.assertEqual(ap._u32(new, ap.FX1_INDEX + 4 * 89), cave)
        o = an.file_offset(new, cave)
        self.assertEqual(new[o + 20:o + len(original)],
                         bytes(len(original) - 20))
        for block in (ap.FX1, ap.FX2):
            self.assertEqual(ap.defaults(new, block, 87), [50, 50, 0, 0, 50])
            self.assertEqual(ap.defaults(new, block, 89),
                             [50, 50, 50, 50, 100])
        allowed = {patch.CHECKSUM_OFFSET}
        allowed |= _span(bz, cave, len(original))
        allowed |= _span(bz, ap.FX1_INDEX + 4 * 89, 4)
        for block in (ap.FX1, ap.FX2):
            first_d = ap.defaults_addr(bz, block, 86)
            allowed |= _span(bz, first_d + 34, 16)
            table = ap._u32(bz, ap.DEFAULTS + 4 * block)
            allowed |= _span(bz, table + 4 * 89, 4)
        for addr in an.CLONE4_NAMES:
            allowed |= _span(bz, addr, 16)
        self.assertLessEqual(_diff(bz, new), allowed)


@unittest.skipUnless(os.path.exists(FW), "falta el firmware (AMPERO_FW)")
class Clone2Names(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.sw = ap.set_count(ap.set_clone2_switches(cls.fw), ap.FX1, 87,
                              4, 5)
        cls.new = ap.set_clone2_names(cls.sw, ["Gain", "Volume", "R1",
                                               "Transistor"])

    def test_names(self):
        self.assertEqual(an.param_names(self.new, 87),
                         ["Gain", "Volume", "R1", "Transistor"])
        for alg in range(an.FX1_ALGORITHMS):
            if alg != 87:
                self.assertEqual(an.param_names(self.new, alg),
                                 an.param_names(self.fw, alg), alg)

    def test_existing_strings_reused(self):
        array = ap.CLONE2_ARRAY[0]
        ptrs = struct.unpack_from("<4I", self.new,
                                  an.file_offset(self.new, array))
        gain = struct.unpack_from("<I", self.fw, an.file_offset(
            self.fw, an.param_entries(self.fw, 86)[0]))[0]
        self.assertEqual(ptrs[0], gain)
        self.assertEqual(ptrs[2:], (ap.CLONE2_STRINGS[0],
                                    ap.CLONE2_STRINGS[0] + 3))

    def test_changes_only_expected_regions(self):
        allowed = {patch.CHECKSUM_OFFSET}
        allowed |= _span(self.fw, ap.FX1_INDEX + 4 * 87, 4)
        for addr, n in (ap.CLONE2_ARRAY, ap.CLONE2_STRINGS):
            allowed |= _span(self.fw, addr, n)
        self.assertLessEqual(_diff(self.sw, self.new), allowed)

    def test_rejects(self):
        with self.assertRaises(AsmError):           # sin los interruptores
            ap.set_clone2_names(ap.set_count(self.fw, ap.FX1, 87, 4, 5),
                                ["Gain", "Volume", "R1", "Transistor"])
        with self.assertRaises(AsmError):           # cantidad
            ap.set_clone2_names(self.sw, ["Gain", "Volume", "R1"])
        with self.assertRaises(AsmError):           # ya aplicado
            ap.set_clone2_names(self.new, ["Gain", "Volume", "R1",
                                           "Transistor"])
        with self.assertRaises(AsmError):           # no caben las cadenas
            ap.set_clone2_names(self.sw, ["Aaaaaaaaaa", "Bbbbbbbb",
                                          "R1", "Transistor"])


if __name__ == "__main__":
    unittest.main()
