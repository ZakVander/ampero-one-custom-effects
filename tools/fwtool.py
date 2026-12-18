#!/usr/bin/env python3
"""Tool for the Ampero One firmware (FRMW format).

Usage:
  fwtool.py info     <firmware.bin>
  fwtool.py checksum <firmware.bin> [--fix]
  fwtool.py extract  <firmware.bin> <output_directory>

See docs/firmware-format.md and docs/arm-analysis.md.
"""
import struct
import sys
from pathlib import Path

HDR_SIZE = 0x30          # the size (0x04) and the sum cover from here on
CHECKSUM_OFF = 0x0E      # 8-bit sum of file[0x30:0x30+size]
NUM_SECTIONS = 4
SECTION_NAMES = ("arm", "sharc", "models", "presets")


def u32(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


def sections(fw):
    """Returns [(name, absolute_offset, size)] from the table at 0x30."""
    out = []
    for i in range(NUM_SECTIONS):
        rel, size = struct.unpack_from("<II", fw, HDR_SIZE + 8 * i)
        out.append((SECTION_NAMES[i], HDR_SIZE + rel, size))
    return out


def compute_checksum(fw):
    size = u32(fw, 0x04)
    return sum(fw[HDR_SIZE:HDR_SIZE + size]) & 0xFF


def cmd_info(fw):
    assert fw[:4] == b"FRMW", "wrong magic"
    print(f"file size      : {len(fw):#x}")
    print(f"size (0x04)    : {u32(fw, 0x04):#x}")
    print(f"version        : {fw[0x0B]}.{fw[0x0A]}")
    print(f"model          : {fw[0x10:0x20].rstrip(bytes(1)).decode()}")
    print(f"checksum 0x0E  : {fw[CHECKSUM_OFF]:#04x} "
          f"(computed {compute_checksum(fw):#04x})")
    for name, off, size in sections(fw):
        print(f"  {name:8s} {off:#010x} size {size:#x}")


def cmd_checksum(path, fw, fix):
    calc = compute_checksum(fw)
    print(f"stored {fw[CHECKSUM_OFF]:#04x}, computed {calc:#04x}")
    if fix and fw[CHECKSUM_OFF] != calc:
        fw = bytearray(fw)
        fw[CHECKSUM_OFF] = calc
        Path(path).write_bytes(fw)
        print("fixed")
    return 0 if fw[CHECKSUM_OFF] == calc else 1


def armlink_decompress(src, pos, size):
    """armlink LZ decompressor (boot routine 0x43C)."""
    out = bytearray()
    while len(out) < size:
        b = src[pos]; pos += 1
        lit = b & 7
        if lit == 0:
            lit = src[pos]; pos += 1
        run = b >> 4
        if run == 0:
            run = src[pos]; pos += 1
        out += src[pos:pos + lit - 1]; pos += lit - 1
        if b & 8:
            back = len(out) - src[pos]; pos += 1
            for _ in range(run + 2):
                out.append(out[back]); back += 1
        else:
            out += bytes(run)
    return bytes(out[:size]), pos


# __scatterload routines in V3.1 (block 1). They may change between
# versions: if they do not match, check the boot code in Ghidra.
SCATTER_COPY, SCATTER_DECOMPRESS = 0x498, 0x43C
BLOB2_BASE = 0x80000000


def find_region_table(blob1):
    """__main at 0x400 stores the table as relative offsets."""
    start = (u32(blob1, 0x434) + 0x434) & 0xFFFFFFFF
    end = (u32(blob1, 0x438) + 0x434) & 0xFFFFFFFF
    return [struct.unpack_from("<4I", blob1, t) for t in range(start, end, 16)]


def cmd_extract(fw, outdir):
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    _, off, size = sections(fw)[0]
    sec = fw[off:off + size]
    w2, w4 = u32(sec, 4), u32(sec, 12)
    blob1 = sec[0x1C:0x1C + w2]
    blob2 = sec[0x1C + w2:0x1C + w2 + w4]
    (out / "blob1_0x0.bin").write_bytes(blob1)
    (out / f"blob2_{BLOB2_BASE:#x}.bin").write_bytes(blob2)
    print(f"block 1: {len(blob1):#x} bytes at 0x0")
    print(f"block 2: {len(blob2):#x} bytes at {BLOB2_BASE:#x}")
    for src, dst, n, fn in find_region_table(blob1):
        if fn not in (SCATTER_COPY, SCATTER_DECOMPRESS) or src == dst:
            continue
        pos = src - BLOB2_BASE
        if fn == SCATTER_COPY:
            data, end = blob2[pos:pos + n], pos + n
        else:
            data, end = armlink_decompress(blob2, pos, n)
        name = f"ram_{dst:#010x}.bin"
        (out / name).write_bytes(data)
        kind = "copy" if fn == SCATTER_COPY else "decompressed"
        print(f"{name}: {n:#x} bytes ({kind}, source {src:#x}.."
              f"{BLOB2_BASE + end:#x})")


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd, path = argv[1], argv[2]
    fw = Path(path).read_bytes()
    if cmd == "info":
        cmd_info(fw)
    elif cmd == "checksum":
        return cmd_checksum(path, fw, "--fix" in argv[3:])
    elif cmd == "extract" and len(argv) == 4:
        cmd_extract(fw, argv[3])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
