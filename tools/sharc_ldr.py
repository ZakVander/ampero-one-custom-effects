#!/usr/bin/env python3
"""Ensamblador mínimo de SHARC, capa 3: imagen .ldr de un módulo.

Convierte el programa de sharc_asm en la imagen de arranque que el programa
base carga en una casilla de la cadena (FX1, FX2, ...). Del módulo original
que se reemplaza toma el núcleo de arranque, la cabecera "eh_ges" (7
palabras al inicio de la ventana de código) y el FINAL_INIT, que el cargador
del programa base no usa pero forman parte del formato.

Comprueba lo mismo que el cargador (tabla de zonas en 0x985F8 del programa
base) y algo más, porque el cargador descarta sin avisar los bloques cuya
dirección inicial no cae en una zona:
- cada bloque, completo, dentro de una zona de su casilla;
- el código no pisa la cabecera;
- las palabras 0 y 1 de la zona de datos interna son los punteros a init y
  process, y apuntan a código del programa.

Uso:
  sharc_ldr.py firmware.bin FX1 33 fuente.asm -o modulo.ldr
"""

import argparse
import collections
import struct
import sys

import sharc_asm as asm
import sharc_disasm as sd
from sharc_encode import AsmError

LdrBlock = collections.namedtuple("LdrBlock", "tag count addr payload")
Zones = collections.namedtuple("Zones", "code data")  # listas de (inicio, n)

ZONE_TABLE = 0x985F8  # en el programa base: 9 filas de 10 columnas
INTERNAL_DATA_SIZE = 0x10  # constante en el cargador (R14 = 0x10)
TAG_FINAL, TAG_ZERO, TAG_L32, TAG_L48 = 0, 1, 4, 5


# --- Formato --------------------------------------------------------------

def parse_blocks(img, start, size):
    """Bloques de una imagen, con la cabecera y los datos tal cual."""
    out = []
    for tag, _, _, pos, length in sd.ldr_blocks(img, start, size):
        _, count, addr = struct.unpack_from("<3I", img, pos - 12)
        out.append(LdrBlock(tag, count, addr, img[pos:pos + length]))
    return out


def encode_block(b):
    return struct.pack("<3I", b.tag, b.count, b.addr) + b.payload


def build_image(kernel, blocks):
    return kernel + b"".join(encode_block(b) for b in blocks)


def l48_block(addr, words):
    data = b"".join(w.to_bytes(6, "little") for w in words)
    return LdrBlock(TAG_L48, len(words), addr,
                    data + bytes(6 * (len(words) % 2)))


def l32_block(addr, words):
    return LdrBlock(TAG_L32, len(words), addr,
                    struct.pack(f"<{len(words)}I", *words))


# --- Zonas de cada casilla ------------------------------------------------

def read_zones(fw, slot):
    """Zonas de la casilla (índice en sd.TYPES) según el programa base."""
    core = sd.core_image(fw)
    for b in parse_blocks(core, 0, len(core)):
        if b.tag == TAG_L32 and b.addr <= ZONE_TABLE < b.addr + b.count:
            words = struct.unpack_from(f"<{b.count}I", b.payload)
            base = ZONE_TABLE - b.addr
            row = [words[base + 10 * r + slot] for r in range(9)]
            break
    else:
        raise AsmError("no se encontró la tabla de zonas del programa base")
    internal, _, _, c0, cn, d0, dn, s0, sn = row
    return Zones(code=[(c0, cn)],
                 data=[(internal, INTERNAL_DATA_SIZE), (d0, dn), (s0, sn)])


def _inside(addr, n, zones):
    return any(z0 <= addr and addr + n <= z0 + zn for z0, zn in zones)


def check_program(prog, zones, header):
    """Errores de ubicación y de punteros de entrada del programa."""
    code = [(b.addr, len(b.words)) for b in prog.blocks if b.kind == "code"]
    for b in prog.blocks:
        n, space = len(b.words), (zones.code if b.kind == "code"
                                  else zones.data)
        if not _inside(b.addr, n, space):
            raise AsmError(f"bloque {b.kind} 0x{b.addr:X}+{n} fuera de las "
                           f"zonas de la casilla: {_fmt(space)}")
        if b.kind == "code" and b.addr < header.addr + header.count and \
                header.addr < b.addr + n:
            raise AsmError(f"el código en 0x{b.addr:X} pisa la cabecera "
                           f"(0x{header.addr:X}+{header.count})")
    _check_entries(prog, zones.data[0][0], code)


def _check_entries(prog, base, code):
    data = {b.addr + k: w for b in prog.blocks if b.kind == "data"
            for k, w in enumerate(b.words)}
    for k, name in enumerate(("init", "process")):
        ptr = data.get(base + k)
        if ptr is None:
            raise AsmError(f"falta el puntero a {name} en 0x{base + k:X} "
                           f"(.data 0x{base:X} / .word init, process)")
        if not any(a <= ptr < a + n for a, n in code):
            raise AsmError(f"el puntero a {name} (0x{ptr:X}) no apunta al "
                           "código del programa")


def _fmt(zones):
    return ", ".join(f"0x{z0:X}-0x{z0 + zn - 1:X}" for z0, zn in zones)


# --- Módulo -----------------------------------------------------------------

def module_image(prog, template, zones):
    """Imagen .ldr del programa usando el módulo original como plantilla
    (bytes de la imagen original completa)."""
    tb = parse_blocks(template, 0, len(template))
    header, final = tb[0], tb[-1]
    if header.tag != TAG_L48 or header.count != 7 or final.tag != TAG_FINAL:
        raise AsmError("la plantilla no tiene la estructura esperada")
    check_program(prog, zones, header)
    blocks = [header]
    blocks += [l48_block(b.addr, b.words) for b in prog.blocks
               if b.kind == "code"]
    for b in prog.blocks:
        if b.kind == "data":
            blocks.append(l32_block(b.addr, b.words))
        elif b.kind == "zero":
            blocks.append(LdrBlock(TAG_ZERO, len(b.words), b.addr, b""))
    return build_image(template[:sd.KERNEL_SIZE], blocks + [final])


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("firmware")
    ap.add_argument("slot", help="casilla: FX1, FX2, AMP, ...")
    ap.add_argument("number", type=int, help="módulo que se reemplaza")
    ap.add_argument("source")
    ap.add_argument("-o", "--output", required=True)
    a = ap.parse_args()
    with open(a.firmware, "rb") as f:
        fw = f.read()
    slot = sd.TYPES.index(a.slot.upper())
    start, size = sd.module_table(fw)[slot][a.number]
    try:
        with open(a.source, encoding="utf-8") as f:
            prog = asm.assemble(f.read(), a.source)
        img = module_image(prog, fw[start:start + size], read_zones(fw, slot))
    except AsmError as e:
        sys.exit(f"error: {e}")
    with open(a.output, "wb") as f:
        f.write(img)
    print(f"{a.output}: {len(img)} bytes (el original ocupa {size})")


if __name__ == "__main__":
    main()
