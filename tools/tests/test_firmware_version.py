"""The fingerprint in firmware/LATEST_VERSION.md matches what
build_firmware.py produces. Needs the official firmware (AMPERO_FW).

Run from the repository root:
  python3 -B -m unittest discover -s tools/tests -v
"""

import hashlib
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import build_firmware as bf  # noqa: E402
import sharc_patch as patch  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documents/Ampero One_firmware_V3.1.bin"))
VERSION_FILE = os.path.join(os.path.dirname(__file__), "..", "..",
                            "firmware", "LATEST_VERSION.md")


def recorded():
    """Values of the "Fingerprint" table in LATEST_VERSION.md."""
    with open(VERSION_FILE, encoding="utf-8") as f:
        text = f.read()

    def value(label):
        m = re.search(rf"^\| {re.escape(label)} \| `?([^`|]+?)`? \|", text,
                      re.MULTILINE)
        if not m:
            raise AssertionError(f"'{label}' missing from {VERSION_FILE}")
        return m.group(1).strip()

    return {"base": value("Base SHA-256"),
            "sha256": value("Firmware SHA-256"),
            "checksum": value("Checksum (byte `0x0E`)"),
            "size": value("Size"),
            "without_scenes": value("Firmware SHA-256 without `--scenes`")}


# The tested version: all the custom effects and the scene mode (like
# build_firmware.py --bazz --fuzz --tone-bender --leslie --scenes).
OPTIONS = {"bazz": True, "fuzz": True, "tone_bender": True, "leslie": True,
           "scenes": True}


def actual(fw):
    new = bf.build(fw, **OPTIONS)
    plain = bf.build(fw, **dict(OPTIONS, scenes=False))
    return {"base": hashlib.sha256(fw).hexdigest(),
            "sha256": hashlib.sha256(new).hexdigest(),
            "checksum": f"0x{new[patch.CHECKSUM_OFFSET]:02X}",
            "size": f"{len(new)} bytes",
            "without_scenes": hashlib.sha256(plain).hexdigest()}


class Recorded(unittest.TestCase):
    def test_file_is_readable(self):
        r = recorded()
        self.assertRegex(r["sha256"], r"^[0-9a-f]{64}$")
        self.assertRegex(r["base"], r"^[0-9a-f]{64}$")

    def test_build_checks_the_same_base(self):
        self.assertEqual(recorded()["base"], bf.OFFICIAL_SHA256)


@unittest.skipUnless(os.path.exists(FW), "firmware not available")
class LatestVersion(unittest.TestCase):
    def test_matches_the_build(self):
        with open(FW, "rb") as f:
            got = actual(f.read())
        self.assertEqual(recorded(), got,
                         "firmware/LATEST_VERSION.md is out of date; "
                         f"current values: {got}")


if __name__ == "__main__":
    unittest.main()
