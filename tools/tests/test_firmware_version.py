"""La huella de firmware/ULTIMA_VERSION.md coincide con lo que genera
build_firmware.py. Necesita el firmware oficial (AMPERO_FW).

Ejecutar desde la raíz del repo:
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
    "~/Documentos/Ampero One_firmware_V3.1.bin"))
VERSION_FILE = os.path.join(os.path.dirname(__file__), "..", "..",
                            "firmware", "ULTIMA_VERSION.md")


def recorded():
    """Valores de la tabla "Huella" de ULTIMA_VERSION.md."""
    with open(VERSION_FILE, encoding="utf-8") as f:
        text = f.read()

    def value(label):
        m = re.search(rf"^\| {re.escape(label)} \| `?([^`|]+?)`? \|", text,
                      re.MULTILINE)
        if not m:
            raise AssertionError(f"falta '{label}' en {VERSION_FILE}")
        return m.group(1).strip()

    return {"base": value("SHA-256 de la base"),
            "sha256": value("SHA-256 del firmware"),
            "checksum": value("Checksum (byte `0x0E`)"),
            "size": value("Tamaño")}


# La versión probada: los cinco efectos propios (como build_firmware.py
# --bazz --fuzz --tone-bender).
OPTIONS = {"bazz": True, "fuzz": True, "tone_bender": True}


def actual(fw):
    new = bf.build(fw, **OPTIONS)
    return {"base": hashlib.sha256(fw).hexdigest(),
            "sha256": hashlib.sha256(new).hexdigest(),
            "checksum": f"0x{new[patch.CHECKSUM_OFFSET]:02X}",
            "size": f"{len(new)} bytes"}


class Recorded(unittest.TestCase):
    def test_file_is_readable(self):
        r = recorded()
        self.assertRegex(r["sha256"], r"^[0-9a-f]{64}$")
        self.assertRegex(r["base"], r"^[0-9a-f]{64}$")


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class LatestVersion(unittest.TestCase):
    def test_matches_the_build(self):
        with open(FW, "rb") as f:
            got = actual(f.read())
        self.assertEqual(recorded(), got,
                         "firmware/ULTIMA_VERSION.md no está al día; "
                         f"valores actuales: {got}")


if __name__ == "__main__":
    unittest.main()
