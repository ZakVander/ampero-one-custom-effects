#!/usr/bin/env python3
"""Reads the original Ampero Editor files that editor_xml.py adapts.

The editor's XML files belong to Hotone and are not in the repository:
they are read from what the user already has, in any of these forms:

- the ZIP downloaded from Hotone ("Ampero Editor Setup V1.6.0 for
  Windows....zip"), which holds the installer;
- the installer itself ("Ampero Editor Setup V1.6.0 for Windows.exe");
- the Resource/Ampero folder of an installed (or extracted) editor.

The installer is an NSIS installer without solid compression: after the
"first header" (at a multiple of 512 bytes, with the signature
0xDEADBEEF "NullsoftInst") come the data blocks, each one a 32-bit length
(top bit set: compressed with raw deflate) followed by its bytes. The
first block is the installer script; the others are the files. The two
files needed are found by their SHA-256 (FILES), so no file names have to
be decoded and another editor version is rejected instead of being
patched wrongly.

Only the standard library is used.
"""

import hashlib
import os
import struct
import zipfile
import zlib

# The files editor_xml.py needs (paths inside Resource/Ampero) and their
# SHA-256 in Ampero Editor V1.6.0.
FILES = {
    "File/algorithm.xml":
        "50cc33405c2f6c9702f97ca981937a63e1e737d39d3bf40895be113ab9267c33",
    "File/description_en.xml":
        "d98a15f22ef7120ebbb4abe98070432b4432c6bb7fe3886874c4cf59c555906c",
}
NSIS_SIGNATURE = b"\xef\xbe\xad\xdeNullsoftInst"
FIRST_HEADER = 28           # flags, signature (16), header size, data size
COMPRESSED = 0x80000000


class InstallerError(Exception):
    pass


def nsis_blocks(data):
    """Contents of the data blocks of an NSIS installer (decompressed)."""
    start = next((o for o in range(0, len(data) - FIRST_HEADER, 512)
                  if data[o + 4:o + 20] == NSIS_SIGNATURE), None)
    if start is None:
        raise InstallerError("not the Ampero Editor installer (expected the "
                             "ZIP downloaded from Hotone, the installer "
                             ".exe or a Resource/Ampero folder)")
    size, = struct.unpack_from("<I", data, start + 24)
    pos, end = start + FIRST_HEADER, min(start + size, len(data))
    while pos + 4 <= end:
        length, = struct.unpack_from("<I", data, pos)
        compressed, length = bool(length & COMPRESSED), length & ~COMPRESSED
        pos += 4
        if pos + length > end:          # the trailing CRC, if there is one
            return
        block = data[pos:pos + length]
        pos += length
        if compressed:
            try:
                block = zlib.decompressobj(-15).decompress(block)
            except zlib.error:
                continue                # not deflate: not one of FILES
        yield block


def _from_installer(data):
    wanted = {digest: name for name, digest in FILES.items()}
    found = {}
    for block in nsis_blocks(data):
        name = wanted.get(hashlib.sha256(block).hexdigest())
        if name:
            found[name] = block
            if len(found) == len(FILES):
                return found
    raise InstallerError("the editor files were not found in the installer "
                         "(only Ampero Editor V1.6.0 is supported)")


def _from_zip(path):
    with zipfile.ZipFile(path) as z:
        exes = [n for n in z.namelist() if n.lower().endswith(".exe")]
        if len(exes) != 1:
            raise InstallerError(f"{path}: expected one installer (.exe) "
                                 f"in the ZIP, found {len(exes)}")
        return _from_installer(z.read(exes[0]))


def _from_folder(path):
    found = {}
    for name, digest in FILES.items():
        with open(os.path.join(path, *name.split("/")), "rb") as f:
            data = f.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise InstallerError(
                f"{name} is not the one of Ampero Editor V1.6.0 (another "
                "version, or already modified: reinstall the editor)")
        found[name] = data
    return found


def read_originals(path):
    """{path inside Resource/Ampero: text} of FILES, from the Hotone ZIP,
    the installer or a Resource/Ampero folder."""
    try:
        if os.path.isdir(path):
            found = _from_folder(path)
        elif zipfile.is_zipfile(path):
            found = _from_zip(path)
        else:
            with open(path, "rb") as f:
                found = _from_installer(f.read())
    except OSError as e:
        raise InstallerError(f"cannot read {path}: {e}") from e
    return {name: data.decode("utf-8") for name, data in found.items()}
