"""Pruebas del firmware completo (build_firmware) y del parche del pedal
(arm_pedal). Necesitan el firmware (AMPERO_FW).

Los efectos propios van en ranuras normales de FX1 y FX2 (Custom Gate,
Behemoth M, Smart Gate, Basshammer 1 y 2); la huella del firmware probado
está en firmware/LATEST_VERSION.md (test_firmware_version).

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
import arm_slots  # noqa: E402
import sharc_asm as asm  # noqa: E402
import sharc_ldr as ldr  # noqa: E402
import arm_pedal  # noqa: E402
import build_firmware as bf  # noqa: E402
import fwtool  # noqa: E402
import sharc_disasm as sd  # noqa: E402
import sharc_patch as patch  # noqa: E402
import tb_sharc_model as sm  # noqa: E402
from sharc_encode import AsmError  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documentos/Ampero One_firmware_V3.1.bin"))


def _diff(a, b):
    return {k for k in range(len(a)) if a[k] != b[k]}


def _span(fw, addr, n):
    o = an.file_offset(fw, addr)
    return set(range(o, o + n))


def _modules_changed(a, b):
    old, new = sd.module_table(a), sd.module_table(b)
    return [(t, n) for t, tab in enumerate(old)
            for n, (o, sz) in enumerate(tab)
            if b[o:o + sz] != a[o:o + sz] or new[t][n] != (o, sz)]


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class Pedal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.pedal = an.file_offset(cls.fw, arm_pedal.PEDAL_SHIFT)

    def test_encoding(self):
        # Bytes de docs/arm-analysis.md: #4 original, #2 exp4, #1 exp2.
        self.assertEqual(arm_pedal.asrs_r1(4).hex(), "0911")
        self.assertEqual(arm_pedal.asrs_r1(2).hex(), "8910")
        self.assertEqual(arm_pedal.asrs_r1(1).hex(), "4910")

    def test_exp2_is_the_tested_firmware(self):
        new = arm_pedal.set_threshold(self.fw, 2)
        self.assertEqual(_diff(self.fw, new), {
            self.pedal, self.pedal + 1, patch.CHECKSUM_OFFSET})
        self.assertEqual(new[self.pedal:self.pedal + 2].hex(), "4910")
        self.assertEqual(new[patch.CHECKSUM_OFFSET], 0x22)

    def test_exp4_checksum(self):
        new = arm_pedal.set_threshold(self.fw, 4)
        self.assertEqual(new[patch.CHECKSUM_OFFSET], 0x62)

    def test_cmp_encoding(self):
        # Bytes del desensamblado (docs/pedal-confirm-counter.md).
        self.assertEqual(arm_pedal.cmp_r3(255).hex(), "ff2b")
        self.assertEqual(arm_pedal.cmp_r3(63).hex(), "3f2b")
        self.assertEqual(arm_pedal.cmp_r3(0).hex(), "002b")
        o = an.file_offset(self.fw, arm_pedal.CONFIRM_CMP)
        self.assertEqual(self.fw[o:o + 2].hex(), "ff2b")

    def test_confirm_count_changes_one_byte(self):
        base = arm_pedal.set_threshold(self.fw, 2)
        new = arm_pedal.set_confirm_count(base, 63)
        o = an.file_offset(self.fw, arm_pedal.CONFIRM_CMP)
        self.assertEqual(_diff(base, new), {o, patch.CHECKSUM_OFFSET})
        self.assertEqual(new[o], 63)
        self.assertEqual(patch.check_firmware(new), [])

    def test_confirm_and_threshold_are_independent(self):
        a = arm_pedal.set_confirm_count(arm_pedal.set_threshold(self.fw, 2),
                                        16)
        b = arm_pedal.set_threshold(arm_pedal.set_confirm_count(self.fw, 16),
                                    2)
        self.assertEqual(a, b)

    def test_rejects_bad_confirm_or_patched_firmware(self):
        for n in (-1, 256):
            with self.assertRaises(AsmError, msg=n):
                arm_pedal.set_confirm_count(self.fw, n)
        with self.assertRaisesRegex(AsmError, "esperado"):
            arm_pedal.set_confirm_count(
                arm_pedal.set_confirm_count(self.fw, 63), 63)

    def test_rejects_bad_threshold_or_patched_firmware(self):
        for counts in (0, 1, 3, 32):
            with self.assertRaises(AsmError, msg=counts):
                arm_pedal.set_threshold(self.fw, counts)
        with self.assertRaisesRegex(AsmError, "esperado"):
            arm_pedal.set_threshold(arm_pedal.set_threshold(self.fw, 2), 2)


# Pasa-bajos (dos secciones de 2.º orden, ~3.5 Hz) y zona muerta (3
# cuentas): bytes verificados con el desensamblador y el emulador de Ghidra
# (tools/ghidra/EmuPedal.java, 0 diferencias con el modelo).
LPF_CODE = ("4fea0c1108310902c91a03ebe113d11aa2ebe11289e2"
            "00bf00bf00bf00bf00bf00bf")
CAVE_CODE = ("0ff2380cdcf80000111a00eb2120ccf80000dcf80410081aa1eb2021"
             "ccf8041009130120baf802c0a1eb0c0c0cf1020cbcf1040f01d8baf8"
             "021082e50000000000000000")


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class Lowpass(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.block = an.file_offset(cls.fw, arm_pedal.LPF_START)
        cls.cave = an.file_offset(cls.fw, arm_pedal.CAVE)
        cls.spans = (_span(cls.fw, arm_pedal.LPF_START, 34)
                     | _span(cls.fw, arm_pedal.CAVE, 68))

    def test_encoding(self):
        self.assertEqual(arm_pedal.lowpass_code().hex(), LPF_CODE)
        self.assertEqual(arm_pedal.cave_code().hex(), CAVE_CODE)

    def test_original_bytes(self):
        n = arm_pedal.LPF_END - arm_pedal.LPF_START
        self.assertEqual(self.fw[self.block:self.block + n],
                         arm_pedal.LPF_ORIGINAL)
        self.assertEqual(self.fw[self.cave:self.cave + 68],
                         arm_pedal.CAVE_ORIGINAL)
        # El literal de 0x4B18 sigue justo después y no se toca.
        self.assertEqual(arm_pedal.CAVE + 68, 0x4B18)

    def test_state_at_end_aligned_and_zero(self):
        self.assertEqual(arm_pedal.STATE % 4, 0)
        self.assertEqual(arm_pedal.STATE + 8, arm_pedal.CAVE + 68)
        code = arm_pedal.cave_code()
        self.assertEqual(code[-8:], bytes(8))
        self.assertEqual(len(code), 68)

    def test_only_the_two_spans_change(self):
        new = arm_pedal.set_lowpass(self.fw)
        changed = _diff(self.fw, new) - {patch.CHECKSUM_OFFSET}
        self.assertTrue(changed <= self.spans)
        self.assertEqual(new[self.block:self.block + 34].hex(), LPF_CODE)
        self.assertEqual(new[self.cave:self.cave + 68].hex(), CAVE_CODE)
        self.assertEqual(patch.check_firmware(new), [])

    def test_deadband_only_changes_two_immediates(self):
        a = arm_pedal.cave_code(d=3)
        b = arm_pedal.cave_code(d=6)
        self.assertEqual({k for k in range(68) if a[k] != b[k]},
                         {0x24 + 10, 0x24 + 14})

    def test_second_order_layout(self):
        # Con 2 etapas la zona muerta va justo después de "asrs r1,r2,#12".
        code = arm_pedal.cave_code((8, 8), 4)
        self.assertEqual(code[:2], arm_pedal.asrs_imm(1, 2, 12))
        self.assertEqual(code[2:26], arm_pedal.deadband_code(
            4, arm_pedal.CAVE + 2))

    def test_rejects_bad_parameters(self):
        for d in (0, -1, 129):
            with self.assertRaises(AsmError, msg=d):
                arm_pedal.set_lowpass(self.fw, d)
        for ks in ((8,), (8, 8, 8), (7, 7, 8, 8, 8, 8), (8, 12),
                   (11, 11, 11, 11)):
            with self.assertRaises(AsmError, msg=ks):
                arm_pedal.set_lowpass(self.fw, 3, ks)

    def test_rejects_hysteresis_patches(self):
        for fw in (arm_pedal.set_threshold(self.fw, 4),
                   arm_pedal.set_confirm_count(self.fw, 63),
                   arm_pedal.set_lowpass(self.fw)):
            with self.assertRaisesRegex(AsmError, "esperado"):
                arm_pedal.set_lowpass(fw)

    def test_build_option(self):
        base = bf.build(self.fw, pedal=False)
        lpf = bf.build(self.fw, lowpass=True)
        self.assertEqual(lpf, arm_pedal.set_lowpass(base))
        self.assertEqual(
            bf.build(self.fw, lowpass=True, deadband=4,
                     lpf_filter="2o-4hz"),
            arm_pedal.set_lowpass(base, 4, (8, 8)))
        # El resto del firmware es el mismo que el adoptado.
        rest = _diff(bf.build(self.fw), lpf) - {patch.CHECKSUM_OFFSET}
        self.assertTrue(rest <= self.spans)

    def test_build_rejects_mixed_options(self):
        for kw in ({"confirm": 63}, {"counts": 4}):
            with self.assertRaisesRegex(AsmError, "reemplaza"):
                bf.build(self.fw, lowpass=True, **kw)
        with self.assertRaisesRegex(AsmError, "requieren"):
            bf.build(self.fw, pedal=False, lowpass=True)
        for kw in ({"deadband": 4}, {"lpf_filter": "2o-4hz"}):
            with self.assertRaisesRegex(AsmError, "parte del pasa-bajos"):
                bf.build(self.fw, **kw)
        with self.assertRaisesRegex(AsmError, "filtro inválido"):
            bf.build(self.fw, lowpass=True, lpf_filter="3hz")


ALL = {"fuzz": True, "bazz": True, "tone_bender": True}
SLOTS = {"gate": (bf.GATE_SLOT, bf.GATE_MODULES),
         "wave_shaper": (bf.WS_SLOT, bf.WS_MODULES),
         "bazz": (bf.BZ_SLOT, bf.BZ_MODULES),
         "fuzz": (bf.FF_SLOT, bf.FF_MODULES),
         "tone_bender": (bf.TB_SLOT, bf.TB_MODULES)}


def _image(fw, slot_name, number, path):
    """Imagen del módulo propio, con el núcleo de su módulo original."""
    slot = sd.TYPES.index(slot_name)
    o, n = sd.module_table(fw)[slot][number]
    with open(path, encoding="utf-8") as f:
        prog = asm.assemble(f.read(), path)
    return ldr.module_image(prog, fw[o:o + n], ldr.read_zones(fw, slot))


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class Build(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.full = bf.build(cls.fw)
        cls.all = bf.build(cls.fw, **ALL)
        cls.gate = bf.build(cls.fw, pedal=False)
        cls.pedal = an.file_offset(cls.fw, arm_pedal.PEDAL_SHIFT)

    def test_valid(self):
        for new in (self.full, self.all, self.gate):
            self.assertEqual(patch.check_firmware(new), [])

    def test_pedal_and_effects_are_independent(self):
        confirm = an.file_offset(self.fw, arm_pedal.CONFIRM_CMP)
        self.assertEqual(_diff(self.gate, self.full), {
            self.pedal, self.pedal + 1, confirm, patch.CHECKSUM_OFFSET})
        self.assertEqual(bf.build(self.fw, gate=False, wave_shaper=False),
                         arm_pedal.set_confirm_count(
                             arm_pedal.set_threshold(self.fw, 4), 63))
        self.assertEqual(bf.build(self.fw, pedal=False, gate=False,
                                  wave_shaper=False), self.fw)

    def test_modules(self):
        """Cada módulo propio está en su ranura (FX1 y FX2), Sound Clone
        2-5 usan los bytes de Sound Clone 1 y nada más cambia."""
        old, new = sd.module_table(self.fw), sd.module_table(self.all)
        own = {}
        for (fx1, fx2), modules in SLOTS.values():
            for (slot_name, number, path), alg in zip(modules, (fx1, fx2)):
                self.assertEqual(number, alg)
                own[(sd.TYPES.index(slot_name), number)] = path
        for t in (0, 1):
            for k in range(87, 91):
                self.assertEqual(new[t][k], old[t][86])
            for n, (o, sz) in enumerate(new[t]):
                if (t, n) in own:
                    img = _image(self.fw, sd.TYPES[t], n, own[(t, n)])
                    self.assertEqual(self.all[o:o + sz], img, (t, n))
                elif not 87 <= n <= 90:
                    self.assertEqual(new[t][n], old[t][n], (t, n))
                    self.assertEqual(self.all[o:o + sz],
                                     self.fw[o:o + sz], (t, n))
        # Fuera de FX1 y FX2, la biblioteca no cambia.
        for t in range(2, len(old)):
            self.assertEqual(new[t], old[t])

    def test_factory_effects_unchanged(self):
        """Screamood, los Sound Clone y los efectos no reemplazados
        conservan nombres, cantidad y valores."""
        replaced = {ap.FX1: {s[0][0] for s in SLOTS.values()},
                    ap.FX2: {s[0][1] for s in SLOTS.values()}}
        for block in (ap.FX1, ap.FX2):
            for alg in range(91):
                if alg in replaced[block]:
                    continue
                self.assertEqual(ap.count(self.all, block, alg),
                                 ap.count(self.fw, block, alg))
                self.assertEqual(ap.defaults(self.all, block, alg),
                                 ap.defaults(self.fw, block, alg))
        for alg in range(an.FX1_ALGORITHMS):
            if alg not in replaced[ap.FX1]:
                self.assertEqual(an.param_names(self.all, alg),
                                 an.param_names(self.fw, alg), alg)

    def test_parameters(self):
        effects = bf.effects(**{k: True for k in SLOTS})
        self.assertEqual(len(effects), 5)
        for e, _ in effects:
            self.assertEqual(an.param_names(self.all, e.fx1), list(e.params))
            for block, alg in ((ap.FX1, e.fx1), (ap.FX2, e.fx2)):
                self.assertEqual(ap.count(self.all, block, alg),
                                 len(e.params))
                self.assertEqual(ap.defaults(self.all, block, alg),
                                 list(e.defaults))
                self.assertEqual(arm_slots.sync_links(
                    self.all, block, alg, len(e.params)),
                    bytes(len(e.params)))

    def test_tone_bender_parameters_match_the_module(self):
        import tb_sharc_model as sm
        self.assertEqual(
            [bf.TB_PARAMS.index(n) for n in ("Tone", "Volume", "Fuzz")],
            [sm.P_TONE, sm.P_VOLUME, sm.P_FUZZ])
        self.assertEqual([os.path.basename(p) for _, _, p in bf.TB_MODULES],
                         ["tb4_fx1.asm", "tb4_fx2.asm"])

    def test_arm_changes_only_expected_regions(self):
        """Fuera del SHARC solo cambian los espacios de arm_slots, los
        desvíos, los índices de nombres, los punteros a valores por
        defecto, las cantidades y el pedal."""
        _, sharc, size = fwtool.sections(self.fw)[1]
        allowed = set(range(sharc, sharc + size)) | {patch.CHECKSUM_OFFSET}
        for s_, e_ in arm_slots.caves(self.fw):
            allowed |= _span(self.fw, s_, e_ - s_)
        for addr, n in [(an.FX2_BRANCH, 2)] + \
                [(arm_slots.MAXVAL[b][0], 4) for b in (0, 1)] + \
                [(arm_slots.TEXT[b][0], 4) for b in (0, 1)] + \
                [(arm_slots.EFFECT_NAME[b][0], 6) for b in (0, 1)]:
            allowed |= _span(self.fw, addr, n)
        for (fx1, fx2), _ in SLOTS.values():
            allowed |= _span(self.fw, an.FX1_INDEX + 4 * fx1, 4)
            for block, alg in ((ap.FX1, fx1), (ap.FX2, fx2)):
                table = struct.unpack_from("<I", self.fw, an.file_offset(
                    self.fw, ap.DEFAULTS + 4 * block))[0]
                allowed |= _span(self.fw, table + 4 * alg, 4)
                allowed |= _span(self.fw, ap.COUNTS[block] + alg, 1)
        allowed |= {self.pedal, self.pedal + 1,
                    an.file_offset(self.fw, arm_pedal.CONFIRM_CMP)}
        self.assertLessEqual(_diff(self.fw, self.all), allowed)

    def test_each_effect_alone(self):
        for key in SLOTS:
            kw = {k: k == key for k in SLOTS}
            new = bf.build(self.fw, pedal=False, **kw)
            self.assertEqual(patch.check_firmware(new), [])
            ((fx1, fx2), _), = [SLOTS[key]]
            changed = [(t, n) for t, n in _modules_changed(self.fw, new)
                       if not 87 <= n <= 90]
            self.assertEqual(changed, [(0, fx1), (1, fx2)])

    def test_cpu_load_with_everything(self):
        new = bf.build(self.fw, cpu_load=True, **ALL)
        self.assertEqual(patch.check_firmware(new), [])
        o, sz = sd.module_table(new)[0][89]
        self.assertEqual(new[o:o + sz], _image(
            self.fw, "FX1", 89, bf.CPU_LOAD_MODULE[0][2]))
        o, sz = sd.module_table(new)[1][89]          # FX2 89: Sound Clone
        o1, sz1 = sd.module_table(self.fw)[1][86]
        self.assertEqual(new[o:o + sz], self.fw[o1:o1 + sz1])

    def test_confirm_variant(self):
        variant = bf.build(self.fw, confirm=15)
        o = an.file_offset(self.fw, arm_pedal.CONFIRM_CMP)
        self.assertEqual(_diff(self.full, variant),
                         {o, patch.CHECKSUM_OFFSET})
        with self.assertRaises(AsmError):
            bf.build(self.fw, pedal=False, confirm=63)

    def test_threshold_variant(self):
        variant = bf.build(self.fw, counts=2)
        # asrs #2 (89 10) -> asrs #1 (49 10): solo cambia el primer byte.
        self.assertEqual(_diff(self.full, variant),
                         {self.pedal, patch.CHECKSUM_OFFSET})
        self.assertEqual(variant[self.pedal:self.pedal + 2].hex(), "4910")
        with self.assertRaises(AsmError):
            bf.build(self.fw, pedal=False, counts=4)
        with self.assertRaises(AsmError):
            bf.build(self.fw, counts=3)

    def test_rejects_patched_firmware(self):
        for new in (self.full, self.all, self.gate):
            with self.assertRaises(AsmError):
                bf.build(new)


if __name__ == "__main__":
    unittest.main()
