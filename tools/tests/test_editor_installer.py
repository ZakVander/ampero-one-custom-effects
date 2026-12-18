"""Tests of the Ampero Editor installer reader (editor_installer), with
synthetic NSIS installers: they need no Hotone files.

Run from the repository root:
  python3 -B -m unittest discover -s tools/tests -v
"""

import hashlib
import os
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import editor_installer as ei  # noqa: E402

ALG = "<?xml version=\"1.0\"?>\r\n<Algorithm Name=\"Ñ\"/>\r\n"
DESC = "<?xml version=\"1.0\"?>\r\n<Catalog ID=\"1\"/>\r\n"


def _deflate(data):
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    return c.compress(data) + c.flush()


def installer(blocks, stub=1024, crc=False):
    """Bytes of an NSIS installer: a stub, the first header and the
    blocks [(data, compressed)]."""
    body = b""
    for data, compressed in blocks:
        payload = _deflate(data) if compressed else data
        body += struct.pack("<I", len(payload) |
                            (ei.COMPRESSED if compressed else 0)) + payload
    if crc:
        body += b"\x12\x34\x56\x78"
    first = (struct.pack("<I", 0) + ei.NSIS_SIGNATURE +
             struct.pack("<II", 1234, ei.FIRST_HEADER + len(body)))
    return b"MZ" + b"\0" * (stub - 2) + first + body


def _blocks(alg=ALG, desc=DESC):
    return [(b"installer script", True), (b"\x89PNG other file", False),
            (alg.encode(), True), (b"x" * 5000, True), (desc.encode(), False)]


class Reader(unittest.TestCase):
    def setUp(self):
        self.files = ei.FILES
        ei.FILES = {"File/algorithm.xml":
                    hashlib.sha256(ALG.encode()).hexdigest(),
                    "File/description_en.xml":
                    hashlib.sha256(DESC.encode()).hexdigest()}
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        ei.FILES = self.files
        self.tmp.cleanup()

    def _file(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def _expected(self):
        return {"File/algorithm.xml": ALG, "File/description_en.xml": DESC}

    def test_blocks(self):
        data = installer(_blocks(), crc=True)
        self.assertEqual([b for b, _ in _blocks()],
                         list(ei.nsis_blocks(data)))

    def test_from_installer(self):
        for crc in (False, True):
            path = self._file("setup.exe", installer(_blocks(), crc=crc))
            self.assertEqual(ei.read_originals(path), self._expected())

    def test_from_zip(self):
        path = os.path.join(self.tmp.name, "setup.zip")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Release Note.pdf", b"%PDF")
            z.writestr("Ampero Editor Setup.exe", installer(_blocks()))
        self.assertEqual(ei.read_originals(path), self._expected())

    def test_from_folder(self):
        for name, text in self._expected().items():
            os.makedirs(os.path.join(self.tmp.name, "File"), exist_ok=True)
            self._file(os.path.join(*name.split("/")), text.encode())
        self.assertEqual(ei.read_originals(self.tmp.name), self._expected())

    def test_rejects_other_versions(self):
        path = self._file("setup.exe", installer(_blocks(alg=ALG + " ")))
        with self.assertRaisesRegex(ei.InstallerError, "V1.6.0"):
            ei.read_originals(path)
        os.makedirs(os.path.join(self.tmp.name, "File"))
        self._file("File/algorithm.xml", b"changed")
        self._file("File/description_en.xml", DESC.encode())
        with self.assertRaisesRegex(ei.InstallerError, "already modified"):
            ei.read_originals(self.tmp.name)

    def test_rejects_other_files(self):
        cases = ((self._file("fw.bin", b"\0" * 4096), "not the Ampero"),
                 (os.path.join(self.tmp.name, "missing.zip"), "cannot read"))
        for path, message in cases:
            with self.assertRaisesRegex(ei.InstallerError, message):
                ei.read_originals(path)
        path = os.path.join(self.tmp.name, "other.zip")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("a.txt", "x")
        with self.assertRaisesRegex(ei.InstallerError, "found 0"):
            ei.read_originals(path)


if __name__ == "__main__":
    unittest.main()
