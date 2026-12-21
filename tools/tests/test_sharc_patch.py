"""Tests of the firmware patch (layer 4, sharc_patch). They need the
firmware (AMPERO_FW, default ~/Documents/Ampero One_firmware_V3.1.bin).

Run from the repository root:
  python3 -B -m unittest discover -s tools/tests -v
"""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sharc_disasm as sd  # noqa: E402
import sharc_ldr as ldr  # noqa: E402
import sharc_patch as patch  # noqa: E402
from sharc_encode import AsmError  # noqa: E402
from test_sharc_ldr import MINIMAL  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documents/Ampero One_firmware_V3.1.bin"))
FX1, SCREAMOOD = 0, 33


def setUpModule():
    if not os.path.exists(FW):
        raise unittest.SkipTest("firmware not available")
    global fw
    with open(FW, "rb") as f:
        fw = f.read()


def _diff(a, b):
    return [k for k in range(len(a)) if a[k] != b[k]]


class Checksum(unittest.TestCase):
    def test_original_is_valid(self):
        self.assertEqual(patch.check_firmware(fw), [])

    def test_detects_corruption(self):
        bad = bytearray(fw)
        bad[0x1000] ^= 1
        self.assertIn("checksum", " ".join(patch.check_firmware(bytes(bad))))
        bad_magic = patch.check_firmware(b"XXXX" + fw[4:])
        self.assertIn("magic", " ".join(bad_magic))


class LibrarySum(unittest.TestCase):
    """The first word of the library is the 32-bit sum of its bytes; if
    it does not match, the DSP does not boot."""

    def test_original_word_is_the_sum(self):
        start, _ = sd.library_span(fw)
        self.assertEqual(struct.unpack_from("<I", fw, start)[0], 0x0E5DEAD7)
        self.assertEqual(sd.library_sum(fw), 0x0E5DEAD7)

    def test_detects_module_change_without_new_sum(self):
        # What happened with the first passthrough.bin: module changed and
        # correct file checksum, but the old library sum.
        start, _ = sd.module_table(fw)[FX1][SCREAMOOD]
        bad = bytearray(fw)
        bad[start + 0x100] ^= 1
        bad[patch.CHECKSUM_OFFSET] = patch.checksum(bad)
        problems = " ".join(patch.check_firmware(bytes(bad)))
        self.assertIn("library", problems)
        self.assertNotIn("checksum", problems)

    def test_patched_firmware_has_new_sum(self):
        new, _, _ = patch.build(fw, "FX1", SCREAMOOD, MINIMAL, "p")
        start, _ = sd.library_span(new)
        self.assertNotEqual(sd.library_sum(new), sd.library_sum(fw))
        self.assertEqual(struct.unpack_from("<I", new, start)[0],
                         sd.library_sum(new))


class Replace(unittest.TestCase):
    def test_same_module_gives_identical_firmware(self):
        start, size = sd.module_table(fw)[FX1][SCREAMOOD]
        new = patch.replace_module(fw, FX1, SCREAMOOD, fw[start:start + size])
        self.assertEqual(new, fw)

    def test_minimal_only_touches_module_entry_and_sums(self):
        new, used, size = patch.build(fw, "FX1", SCREAMOOD, MINIMAL, "p")
        entry, start, _ = sd.module_entries(fw)[FX1][SCREAMOOD]
        lib_start, _ = sd.library_span(fw)
        changed = _diff(fw, new)
        allowed = set(range(start, start + size)) | \
            set(range(entry + 4, entry + 8)) | \
            set(range(lib_start, lib_start + 4)) | {patch.CHECKSUM_OFFSET}
        self.assertTrue(set(changed) <= allowed)
        self.assertEqual(patch.check_firmware(new), [])
        self.assertEqual(new[start + used:start + size], bytes(size - used))
        self.assertEqual(sd.module_table(new)[FX1][SCREAMOOD], (start, used))

    def test_patched_module_parses_and_others_are_untouched(self):
        new, _, _ = patch.build(fw, "FX1", SCREAMOOD, MINIMAL, "p")
        old_tab, new_tab = sd.module_table(fw), sd.module_table(new)
        for t, tab in enumerate(old_tab):
            for n, (o, s) in enumerate(tab):
                if (t, n) != (FX1, SCREAMOOD):
                    self.assertEqual(new[o:o + s], fw[o:o + s])
                    self.assertEqual(new_tab[t][n], (o, s))
        o, s = new_tab[FX1][SCREAMOOD]
        blocks = ldr.parse_blocks(new, o, s)
        self.assertEqual([b.tag for b in blocks], [5, 5, 4, 1, 4, 0])

    def test_too_large_image_is_rejected(self):
        _, size = sd.module_table(fw)[FX1][SCREAMOOD]
        with self.assertRaisesRegex(AsmError, "does not fit"):
            patch.replace_module(fw, FX1, SCREAMOOD, bytes(size + 4))

    def test_invalid_input_firmware_is_rejected(self):
        bad = bytearray(fw)
        bad[patch.CHECKSUM_OFFSET] ^= 0xFF
        with self.assertRaisesRegex(AsmError, "invalid"):
            patch.replace_module(bytes(bad), FX1, SCREAMOOD, b"")



class MergeSlots(unittest.TestCase):
    """Sound Clone 4 (89) also takes Sound Clone 3's space (88), which
    starts using Sound Clone 2's bytes (87)."""

    def test_merge(self):
        new = patch.merge_slots(fw, "FX1", 89)
        self.assertEqual(patch.check_firmware(new), [])
        old, tab = sd.module_table(fw)[FX1], sd.module_table(new)[FX1]
        self.assertEqual(tab[88], old[87])
        self.assertEqual(tab[89], (old[88][0], old[88][1] + old[89][1]))
        start, size = tab[89]
        half = old[88][1]
        self.assertEqual(new[start:start + half], fw[start:start + half])
        self.assertEqual(new[start + half:start + size], bytes(size - half))
        others = [k for k in range(len(old)) if k not in (88, 89)]
        for k in others:
            self.assertEqual(tab[k], old[k])
        for t in (1,):
            self.assertEqual(sd.module_table(new)[t], sd.module_table(fw)[t])

    def test_big_module_fits_only_after_merge(self):
        start, size = sd.module_table(fw)[FX1][89]
        big = fw[start:start + size] + bytes(size)
        with self.assertRaises(AsmError):
            patch.replace_module(fw, FX1, 89, big)
        new = patch.replace_module(patch.merge_slots(fw, "FX1", 89), FX1, 89,
                                   big)
        self.assertEqual(sd.module_table(new)[FX1][89][1], len(big))

    def test_donor_when_previous_changed(self):
        # If 87 is no longer the Sound Clone module, 88 takes 86's bytes.
        start, size = sd.module_table(fw)[FX1][87]
        other = patch.replace_module(fw, FX1, 87, bytes(size))
        new = patch.merge_slots(other, "FX1", 89)
        old, tab = sd.module_table(other)[FX1], sd.module_table(new)[FX1]
        self.assertEqual(tab[88], old[86])
        self.assertEqual(tab[87], old[87])
        self.assertEqual(tab[89], (old[88][0], old[88][1] + old[89][1]))

    def test_rejects_twice_or_other_slots(self):
        with self.assertRaises(AsmError):
            patch.merge_slots(patch.merge_slots(fw, "FX1", 89), "FX1", 89)
        with self.assertRaises(AsmError):
            patch.merge_slots(fw, "FX1", SCREAMOOD)


if __name__ == "__main__":
    unittest.main()


class Fx3Host(unittest.TestCase):
    """A FX3 module (no Sound Clones) placed in the space freed in FX2."""

    def test_leslie_goes_in_fx2s_space(self):
        import build_firmware as bf
        import sharc_disasm as sd
        with open(FW, "rb") as f:
            fw = f.read()
        with open(bf.LS_MODULE[2], encoding="utf-8") as f:
            text = f.read()
        new, free = patch.relocate(fw, [("FX3", 28, text, bf.LS_MODULE[2])],
                                   hosts={"FX3": "FX2"})
        self.assertEqual(set(free), {"FX2"})
        self.assertEqual(patch.check_firmware(new), [])
        old, now = sd.module_table(fw), sd.module_table(new)
        for slot in range(9):
            for k, (a, b) in enumerate(zip(old[slot], now[slot])):
                if (slot, k) != (6, 28) and not (slot == 1 and k >= 87):
                    self.assertEqual(fw[a[0]:a[0] + a[1]],
                                     new[b[0]:b[0] + b[1]], (slot, k))
