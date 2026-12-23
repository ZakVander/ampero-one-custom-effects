"""Tests of arm_slots (custom effects in normal FX1 and FX2 slots, ARM
side). They need the firmware (AMPERO_FW).

The complete verification was done by emulating the ARM with Ghidra
(tools/ghidra/EmuSlots.java): names, default values, maxima, texts, links
and effect name of every FX1 and FX2 algorithm; only the effects' slots
change.

Run from the repository root:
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
    "~/Documents/Ampero One_firmware_V3.1.bin"))
EFFECTS = [e for e, _ in bf.effects(True, True, True, True, True)]


class Thumb(unittest.TestCase):
    def test_maxval_stub(self):
        """cmp r1,#alg; bne; cmp r2,#p; beq one; ...; push/mov originales;
        b.w entry + 4; one: movs r0,#1; bx lr."""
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
        # ldr r0,=table; ldr.w r0,[r0,r1,lsl #2]; pop {r4,pc}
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
        self.assertEqual(space.alloc(8, 4), 0x100)       # the smallest
        self.assertEqual(space.alloc(9), 0x200)
        self.assertEqual(space.alloc(4, 4), 0x108)
        self.assertEqual(space.alloc(4, 4, near=(0x220, 0x230)), 0x220)
        with self.assertRaises(AsmError):
            space.alloc(64)


@unittest.skipUnless(os.path.exists(FW), "firmware not available")
class Install(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.new = sl.install(cls.fw, EFFECTS)

    def test_caves(self):
        """The assertion messages of algorithmParaNameConstData.c: about
        1000 bytes in chunks of 28 to 84."""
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
            sl.install(self.new, EFFECTS)                # already patched
        bad = EFFECTS[0]._replace(fx1=86)
        with self.assertRaisesRegex(AsmError, "Sound Clone"):
            sl.install(self.fw, [bad])
        with self.assertRaisesRegex(AsmError, "same slot"):
            sl.install(self.fw, [EFFECTS[0], EFFECTS[1]._replace(
                fx1=EFFECTS[0].fx1)])
        with self.assertRaises(AsmError):
            sl.install(self.fw, [EFFECTS[0]._replace(switches=(7,))])
        with self.assertRaises(AsmError):
            sl.install(self.fw, [EFFECTS[0]._replace(name="x" * 16)])

    def test_linked_slot_is_rejected(self):
        """A slot with linked parameters among the first 7."""
        links = [any(sl.sync_links(self.fw, sl.FX1, alg,
                                   min(7, ap.count(self.fw, sl.FX1, alg))))
                 for alg in range(86)]
        alg = links.index(True)
        e = EFFECTS[1]._replace(fx1=alg)            # 7 parameters
        with self.assertRaisesRegex(AsmError, "linked parameters"):
            sl.install(self.fw, [e])


if __name__ == "__main__":
    unittest.main()


class OnlyFx1(unittest.TestCase):
    """Sustain+ replaces Fast Gate in FX1 and leaves FX2 as it was, checked
    by emulating the pedal's own functions."""

    @classmethod
    def setUpClass(cls):
        try:
            import arm_emulator as emu
        except ImportError as e:
            raise unittest.SkipTest(f"no emulator: {e}")
        with open(FW, "rb") as f:
            cls.fw = f.read()
        effects = [e for e, _ in bf.effects(sustain_plus=True)]
        cls.old = emu.Pedal(sl.install(cls.fw, effects[:-1]))
        cls.new = emu.Pedal(sl.install(cls.fw, effects))

    def info(self, p, block, alg):
        n = p.call(0x18954, block, alg)
        values = p.u32(p.u32(ap.DEFAULTS + 4 * block) + 4 * alg)
        return (p.string(p.call(0x15A68, block, alg)),
                [p.string(p.call(0x1758C, block, alg, k)) for k in range(n)],
                [p.u16(values + 2 * k) for k in range(n)],
                [p.call(0x168CC, block, alg, k) for k in range(n)])

    def test_only_that_slot_changes(self):
        self.assertEqual(self.info(self.new, sl.FX1, bf.SP_SLOT), (
            bf.SP_EFFECT, list(bf.SP_PARAMS), list(bf.SP_DEFAULTS),
            [100, 1] + [100] * 7))
        for block in (sl.FX1, sl.FX2):
            for alg in range(86):
                if (block, alg) != (sl.FX1, bf.SP_SLOT):
                    self.assertEqual(self.info(self.new, block, alg),
                                     self.info(self.old, block, alg))


class Fx3(unittest.TestCase):
    """The Leslie in FX3 (in place of Dirty Octa), checked by emulating the
    pedal's own functions: GetPareNum, GetParaName, GetParaMaxVal, the
    default values, SyncTab and the effect name."""

    @classmethod
    def setUpClass(cls):
        try:
            import arm_emulator as emu
        except ImportError as e:
            raise unittest.SkipTest(f"no emulator: {e}")
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.fx3 = sl.Fx3Effect(bf.LS_EFFECT, bf.LS_SLOT, bf.LS_PARAMS,
                               bf.LS_DEFAULTS)
        cls.old = emu.Pedal(cls.fw)
        cls.new = emu.Pedal(sl.install(cls.fw, EFFECTS, cls.fx3))

    def info(self, p, alg):
        n = p.call(0x18954, sl.FX3, alg)
        table = p.u32(ap.DEFAULTS + 4 * sl.FX3)
        values = p.u32(table + 4 * alg)
        return (p.string(p.call(0x15A68, sl.FX3, alg)),
                [p.string(p.call(0x1758C, sl.FX3, alg, k)) for k in range(n)],
                [p.u16(values + 2 * k) for k in range(n)],
                [p.call(0x168CC, sl.FX3, alg, k) for k in range(n)],
                p.call(0x1B3F8, sl.FX3, alg, 0x2003F000))

    def test_the_leslie(self):
        name, params, values, maxima, links = self.info(self.new, 28)
        self.assertEqual(name, "Leslie")
        self.assertEqual(params, list(bf.LS_PARAMS))
        self.assertEqual(values, list(bf.LS_DEFAULTS))
        self.assertEqual(maxima, [100] * 9)
        self.assertEqual(links, 0)
        self.assertEqual(self.info(self.old, 28)[:2],
                         ("Dirty Octa", ["Oct 1", "Oct 2", "Dry"]))

    def test_the_other_fx3_effects_do_not_change(self):
        for alg in range(sl.FX3_ALGORITHMS):
            if alg != 28:
                self.assertEqual(self.info(self.new, alg),
                                 self.info(self.old, alg), alg)

    def test_rejects(self):
        with self.assertRaises(AsmError):
            sl.install(self.fw, EFFECTS, self.fx3._replace(alg=37))
        with self.assertRaises(AsmError):
            sl.install(self.fw, EFFECTS, self.fx3._replace(defaults=(1,)))
