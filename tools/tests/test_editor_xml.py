"""Tests of the Ampero Editor XML adaptation (editor_xml).
They need the V1.6.0 editor: AMPERO_EDITOR (the ZIP downloaded from
Hotone, the installer or a Resource/Ampero folder); by default, the
"Ampero Editor Setup*" ZIP or installer in the repository root.

Run from the repository root:
  python3 -B -m unittest discover -s tools/tests -v
"""

import filecmp
import glob
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import build_firmware as bf  # noqa: E402
import editor_installer as ei  # noqa: E402
import editor_xml as ex  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
EDITOR = os.environ.get("AMPERO_EDITOR") or next(iter(sorted(
    glob.glob(os.path.join(ROOT, "Ampero Editor Setup*")))), "")

TARGETS = (ex.GATE, ex.WAVE_SHAPER, ex.BAZZ, ex.FUZZ, ex.TONE_BENDER)
HEAVY = (ex.BAZZ, ex.FUZZ, ex.TONE_BENDER)


def _read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _others(xml, key, targets=TARGETS):
    """Text of every effect except the ones in the slots."""
    slots = {s for t in targets for s in t.slots}
    return [xml[s:e] for cat, attrs, s, e in ex.algorithms(xml)
            if (cat, attrs.get(key)) not in slots]


def _knobs(block):
    return [ex._attrs(m) for m in re.findall(r"<(?:Knob|Switch)\b([^>]*)>",
                                             block)]


class Files(unittest.TestCase):
    def test_same_files_as_the_reader(self):
        self.assertEqual(set(ei.FILES), {ex.ALGORITHMS, ex.DESCRIPTIONS})

    def test_thumbnails(self):
        """There is a custom 140 px thumbnail (transparent background) for
        each new effect."""
        for t in TARGETS:
            path = ex.thumbnail(t.new_name)
            self.assertIsNotNone(path, t.new_name)
            with open(path, "rb") as f:
                head = f.read(26)
            self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(int.from_bytes(head[16:20], "big"), 140)
            self.assertEqual(head[25], 6, t.new_name)      # RGBA


@unittest.skipUnless(os.path.exists(EDITOR), "editor not available")
class EditorXml(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = cls.tmp.name
        cls.originals = ei.read_originals(EDITOR)
        cls.written = ex.build(cls.originals, cls.out, fuzz=True, bazz=True,
                               tone_bender=True)
        cls.alg_old = cls.originals[ex.ALGORITHMS]
        cls.alg_new = _read(os.path.join(cls.out, ex.ALGORITHMS))
        cls.desc_old = cls.originals[ex.DESCRIPTIONS]
        cls.desc_new = _read(os.path.join(cls.out, ex.DESCRIPTIONS))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_original_matches_the_firmware_numbering(self):
        """Same internal number as the firmware for each slot."""
        for t in TARGETS:
            for module, index in t.slots:
                _, attrs, s, e = ex._find(self.alg_old, module, "Index",
                                          index)
                self.assertEqual(attrs["Name"], t.old_name)
        self.assertEqual(len([a for a in ex.algorithms(self.alg_old)
                              if a[0] == "FX1"]), 91)
        self.assertEqual(ex.GATE.slots, (("FX1", "11"), ("FX2", "33")))
        self.assertEqual(ex.BAZZ.slots, (("FX1", "9"), ("FX2", "31")))

    def test_controls_and_defaults(self):
        for t in TARGETS:
            kinds = [k[4] if len(k) > 4 else "knob" for k in t.knobs]
            for module, index in t.slots:
                _, attrs, s, e = ex._find(self.alg_new, module, "Index",
                                          index)
                self.assertEqual(attrs["Name"], t.new_name)
                block = self.alg_new[s:e]
                self.assertEqual(ex.controls(block), [
                    ("Switch" if k == "switch" else "Knob", n)
                    for k, n in zip(kinds, t.new_params)])
                knobs = _knobs(block)
                self.assertEqual([int(k["DefaultValue"]) for k in knobs],
                                 [k[1] for k in t.knobs])
                self.assertEqual([k["ID"] for k in knobs],
                                 [str(n) for n in range(1, len(knobs) + 1)])
                for k in knobs:
                    if "Image" in k:
                        self.assertEqual(k["Image"], f"Knob/{module}.png")
                # Same indentation and CRLF as the rest of the file.
                self.assertNotIn("\n ", block.replace("\r\n", ""))

    def test_same_as_the_firmware(self):
        effects = {e.name: e for e, _ in bf.effects(True, True, True, True,
                                                    True)}
        for t in TARGETS:
            e = effects[t.new_name]
            self.assertEqual(t.slots, (("FX1", str(e.fx1)),
                                       ("FX2", str(e.fx2))))
            self.assertEqual(t.new_params, e.params)
            self.assertEqual(tuple(k[1] for k in t.knobs), e.defaults)
            switches = tuple(i for i, k in enumerate(t.knobs)
                             if len(k) > 4 and k[4] == "switch")
            self.assertEqual(switches, e.switches)

    def test_wave_shaper_scale(self):
        for module, index in ex.WAVE_SHAPER.slots:
            _, _, s, e = ex._find(self.alg_new, module, "Index", index)
            knobs = _knobs(self.alg_new[s:e])
            self.assertEqual({(k["DisplayMin"], k["DisplayMax"])
                              for k in knobs[:5]}, {("-100.0", "100.0")})
            self.assertEqual((knobs[5]["DisplayMin"],
                              knobs[5]["DisplayMax"]), ("10.0", "50.0"))
            self.assertEqual({(k["Min"], k["Max"]) for k in knobs},
                             {("0.0", "100.0")})

    def test_tone_bender_layout(self):
        """3 knobs in the positions of the 3-knob factory effects
        (Green Drive)."""
        green = ex._find(self.alg_old, "FX1", "Name", "Green Drive")
        green_pos = re.findall(r'CenterX="(\d+)" CenterY="(\d+)"',
                               self.alg_old[green[2]:green[3]])
        for module, index in ex.TONE_BENDER.slots:
            _, _, s, e = ex._find(self.alg_new, module, "Index", index)
            self.assertEqual([(k["CenterX"], k["CenterY"])
                              for k in _knobs(self.alg_new[s:e])],
                             green_pos)

    def test_descriptions(self):
        for t in TARGETS:
            for module, index in t.slots:
                _, attrs, s, e = ex._find(self.desc_new, module, "ID", index)
                self.assertEqual(attrs["Name"], t.new_name)
                text = attrs["description"]
                for name in t.new_params:
                    self.assertIn(name, text)
                self.assertIn(f"replaces {t.old_name}", text)
                self.assertNotIn("Sound Clone", text)
                self.assertEqual("Caution: this is a heavy effect" in text,
                                 t in HEAVY, t.new_name)

    def test_everything_else_is_unchanged(self):
        """Screamood, the Sound Clones, the NR block (with its Smart Gate
        and Custom Gate) and the rest stay the same."""
        self.assertEqual(_others(self.alg_new, "Index"),
                         _others(self.alg_old, "Index"))
        self.assertEqual(_others(self.desc_new, "ID"),
                         _others(self.desc_old, "ID"))
        for new in (self.alg_new, self.desc_new):
            self.assertEqual(new.count("\n"), new.count("\r\n"))
        for name in ("Smart Gate", "Custom Gate"):
            self.assertEqual(ex._find(self.alg_new, "NR", "Name", name)[1][
                "Name"], name)

    def test_images(self):
        self.assertEqual(len(self.written), 2 + 2 * len(TARGETS))
        for t in TARGETS:
            for module, _ in t.slots:
                self.assertTrue(filecmp.cmp(
                    ex.thumbnail(t.new_name),
                    os.path.join(self.out, "Image", module,
                                 t.new_name + ".png"), shallow=False))

    def test_subsets(self):
        """Each effect alone: only its slot changes."""
        flags = {"gate": ex.GATE, "wave_shaper": ex.WAVE_SHAPER,
                 "bazz": ex.BAZZ, "fuzz": ex.FUZZ,
                 "tone_bender": ex.TONE_BENDER}
        for key, target in flags.items():
            with tempfile.TemporaryDirectory() as out:
                written = ex.build(self.originals, out,
                                   **{k: k == key for k in flags})
                alg = _read(os.path.join(out, ex.ALGORITHMS))
            self.assertEqual(len(written), 4, key)
            self.assertEqual(_others(alg, "Index", (target,)),
                             _others(self.alg_old, "Index", (target,)))

    def test_rejects_already_patched(self):
        with self.assertRaises(ex.EditorError):
            ex.patch_algorithms(self.alg_new)
        with self.assertRaises(ex.EditorError):
            ex.patch_descriptions(self.desc_new)


if __name__ == "__main__":
    unittest.main()
