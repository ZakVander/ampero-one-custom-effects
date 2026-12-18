#!/usr/bin/env python3
"""Ensamblador mínimo de SHARC, capa 4: parche del firmware.

Reemplaza un módulo de la biblioteca de la sección SHARC por una imagen .ldr
nueva, sin mover nada: la imagen se escribe en el lugar del módulo original
(tiene que caber), se actualiza su tamaño en la tabla de módulos y el
sobrante se rellena con ceros. Después se recalculan las dos sumas de
verificación, en este orden:

1. La primera palabra de la biblioteca: suma de 32 bits de sus bytes. La
   comprueba el programa base del SHARC al arrancar; si no coincide, el DSP
   no arranca (reintenta la carga para siempre).
2. El checksum del archivo (byte 0x0E = suma de 8 bits de
   file[0x30:0x30+tamaño]), que comprueba el editor.

Uso:
  sharc_patch.py firmware.bin FX1 33 fuente.asm -o salida.bin
  sharc_patch.py --check firmware.bin
"""

import argparse
import struct
import sys

import sharc_asm as asm
import sharc_disasm as sd
import sharc_ldr as ldr
from sharc_encode import AsmError

MAGIC, MODEL = b"FRMW", b"Ampero One"
SIZE_OFFSET, CHECKSUM_OFFSET, DATA_START = 0x04, 0x0E, 0x30


def checksum(fw):
    size = struct.unpack_from("<I", fw, SIZE_OFFSET)[0]
    return sum(fw[DATA_START:DATA_START + size]) & 0xFF


def check_firmware(fw):
    """Lista de problemas de la cabecera (vacía si el archivo es válido)."""
    problems = []
    if fw[:4] != MAGIC:
        problems.append("magic distinto de FRMW")
    if fw[0x10:0x10 + len(MODEL)] != MODEL:
        problems.append("el modelo no es Ampero One")
    size = struct.unpack_from("<I", fw, SIZE_OFFSET)[0]
    if DATA_START + size != len(fw):
        problems.append(f"tamaño declarado 0x{size:X} no coincide con el "
                        f"archivo (0x{len(fw) - DATA_START:X})")
    lib_start, _ = sd.library_span(fw)
    stored = struct.unpack_from("<I", fw, lib_start)[0]
    if stored != sd.library_sum(fw):
        problems.append(f"suma de la biblioteca del SHARC 0x{stored:08X}, "
                        f"se esperaba 0x{sd.library_sum(fw):08X}")
    if fw[CHECKSUM_OFFSET] != checksum(fw):
        problems.append(f"checksum 0x{fw[CHECKSUM_OFFSET]:02X}, se esperaba "
                        f"0x{checksum(fw):02X}")
    return problems


def replace_module(fw, slot, number, img):
    """Firmware nuevo con el módulo (slot, number) reemplazado por img."""
    problems = check_firmware(fw)
    if problems:
        raise AsmError("firmware de entrada inválido: " + "; ".join(problems))
    entry, start, size = sd.module_entries(fw)[slot][number]
    if len(img) > size:
        raise AsmError(f"la imagen ocupa {len(img)} bytes y el módulo "
                       f"original {size}: no cabe en su lugar")
    if len(img) % 4:
        raise AsmError("el tamaño de la imagen no es múltiplo de 4")
    out = bytearray(fw)
    out[start:start + size] = img + bytes(size - len(img))
    struct.pack_into("<I", out, entry + 4, len(img))
    lib_start, _ = sd.library_span(out)
    struct.pack_into("<I", out, lib_start, sd.library_sum(out))
    out[CHECKSUM_OFFSET] = checksum(out)
    return bytes(out)


def merge_slots(fw, slot_name, number):
    """Firmware nuevo en el que el módulo `number` ocupa también el lugar
    del anterior (number - 1), que pasa a usar los bytes de otro módulo
    idéntico: el de number - 2 si lo sigue siendo (así el firmware del
    fuzz fino no cambió) y si no, el primero idéntico de la tabla (Sound
    Clone 1 cuando el Bazz Fuss ocupa Sound Clone 2). Solo si number - 1 y
    number son idénticos y seguidos (las ranuras de Sound Clone): así el
    anterior sigue funcionando igual. La biblioteca no cambia de tamaño;
    nunca se probó si el cargador acepta un módulo más grande que los
    originales."""
    problems = check_firmware(fw)
    if problems:
        raise AsmError("firmware de entrada inválido: " + "; ".join(problems))
    slot = sd.TYPES.index(slot_name.upper())
    table = sd.module_entries(fw)[slot]
    (e1, o1, s1), (e0, o0, s0) = table[number - 1:number + 1]
    if fw[o1:o1 + s1] != fw[o0:o0 + s0] or o1 + s1 != o0:
        raise AsmError(f"{slot_name} {number - 1} y {number} no son módulos "
                       "idénticos y seguidos (¿ya parcheado?)")
    order = [number - 2] + [k for k in range(len(table))
                            if k not in (number - 2, number - 1, number)]
    donors = [(o, sz) for _, o, sz in (table[k] for k in order)
              if sz == s1 and o not in (o1, o0) and
              fw[o:o + sz] == fw[o1:o1 + s1]]
    if not donors:
        raise AsmError(f"no hay otro módulo de {slot_name} idéntico a "
                       f"{number - 1}")
    o2, s2 = donors[0]
    base, _ = sd.library_span(fw)
    out = bytearray(fw)
    struct.pack_into("<2I", out, e1, o2 - base, s2)
    struct.pack_into("<2I", out, e0, o1 - base, s1 + s0)
    # El lugar unido empieza con el módulo (idéntico) y sigue en cero.
    out[o1 + s1:o0 + s0] = bytes(s0)
    lib_start, _ = sd.library_span(out)
    struct.pack_into("<I", out, lib_start, sd.library_sum(out))
    out[CHECKSUM_OFFSET] = checksum(out)
    return bytes(out)


SOUND_CLONES = range(86, 91)    # Sound Clone 1-5 de FX1 y FX2


def _finish(out):
    lib_start, _ = sd.library_span(out)
    struct.pack_into("<I", out, lib_start, sd.library_sum(out))
    out[CHECKSUM_OFFSET] = checksum(out)
    return bytes(out)


def share_clones(fw, slot_name):
    """(firmware nuevo, (inicio, fin)): Sound Clone 2-5 de la casilla
    pasan a usar los bytes de Sound Clone 1 (los cinco módulos son
    idénticos, así que funcionan igual) y el lugar que ocupaban, seguido,
    queda en cero para otros módulos."""
    problems = check_firmware(fw)
    if problems:
        raise AsmError("firmware de entrada inválido: " + "; ".join(problems))
    slot = sd.TYPES.index(slot_name.upper())
    table = sd.module_entries(fw)[slot]
    _, o1, s1 = table[SOUND_CLONES[0]]
    end = o1 + s1
    for k in SOUND_CLONES[1:]:
        _, o, sz = table[k]
        if o != end or fw[o:o + sz] != fw[o1:o1 + s1]:
            raise AsmError(f"{slot_name} {k} no es una copia de Sound Clone 1"
                           " seguida a la anterior (¿ya parcheado?)")
        end = o + sz
    base, _ = sd.library_span(fw)
    out = bytearray(fw)
    for k in SOUND_CLONES[1:]:
        struct.pack_into("<2I", out, table[k][0], o1 - base, s1)
    start = o1 + s1
    out[start:end] = bytes(end - start)
    return _finish(out), (start, end)


def place_module(fw, slot_name, number, img, at):
    """Firmware nuevo con el módulo (slot, number) en el offset absoluto
    `at` de la biblioteca (un lugar libre, en cero): el módulo original
    queda donde estaba, sin uso."""
    if len(img) % 4 or at % 4:
        raise AsmError("la imagen y su lugar tienen que ser múltiplos de 4")
    slot = sd.TYPES.index(slot_name.upper())
    entry, _, _ = sd.module_entries(fw)[slot][number]
    base, size = sd.library_span(fw)
    if not base + 4 <= at <= base + size - len(img) or \
            any(fw[at:at + len(img)]):
        raise AsmError("el lugar del módulo no está libre")
    out = bytearray(fw)
    out[at:at + len(img)] = img
    struct.pack_into("<2I", out, entry, at - base, len(img))
    return _finish(out)


def relocate(fw, modules):
    """Firmware nuevo con los módulos [(casilla, número, texto fuente,
    nombre)] ensamblados y ubicados en el lugar que liberan los Sound
    Clone de su casilla (share_clones); cada uno toma el núcleo y la
    cabecera de su módulo original. Devuelve (firmware, {casilla: bytes
    libres que quedan})."""
    free = {}
    for slot_name, number, text, name in modules:
        slot_name = slot_name.upper()
        if slot_name not in free:
            fw, span = share_clones(fw, slot_name)
            free[slot_name] = list(span)
        slot = sd.TYPES.index(slot_name)
        start, size = sd.module_table(fw)[slot][number]
        prog = asm.assemble(text, name)
        img = ldr.module_image(prog, fw[start:start + size],
                               ldr.read_zones(fw, slot))
        at, end = free[slot_name]
        if at + len(img) > end:
            raise AsmError(f"{name}: no cabe en el lugar libre de "
                           f"{slot_name} ({end - at} bytes)")
        fw = place_module(fw, slot_name, number, img, at)
        free[slot_name][0] = at + len(img)
    return fw, {k: e - s for k, (s, e) in free.items()}


def build(fw, slot_name, number, source_text, source_name):
    """Capas 2 a 4: del texto fuente al firmware parcheado."""
    slot = sd.TYPES.index(slot_name.upper())
    start, size = sd.module_table(fw)[slot][number]
    prog = asm.assemble(source_text, source_name)
    img = ldr.module_image(prog, fw[start:start + size],
                           ldr.read_zones(fw, slot))
    return replace_module(fw, slot, number, img), len(img), size


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("firmware")
    ap.add_argument("slot", nargs="?", help="casilla: FX1, FX2, AMP, ...")
    ap.add_argument("number", nargs="?", type=int,
                    help="módulo que se reemplaza")
    ap.add_argument("source", nargs="?")
    ap.add_argument("-o", "--output")
    ap.add_argument("--check", action="store_true",
                    help="solo verifica la cabecera y las sumas")
    a = ap.parse_args()
    with open(a.firmware, "rb") as f:
        fw = f.read()
    if a.check:
        problems = check_firmware(fw)
        print("\n".join(problems) or f"correcto (checksum 0x{fw[0x0E]:02X})")
        sys.exit(1 if problems else 0)
    if not (a.slot and a.number is not None and a.source and a.output):
        ap.error("faltan casilla, número, fuente u -o")
    try:
        with open(a.source, encoding="utf-8") as f:
            new, used, size = build(fw, a.slot, a.number, f.read(), a.source)
    except AsmError as e:
        sys.exit(f"error: {e}")
    with open(a.output, "wb") as f:
        f.write(new)
    print(f"{a.output}: módulo {a.slot.upper()} {a.number} reemplazado "
          f"({used} de {size} bytes), checksum 0x{new[0x0E]:02X}")


if __name__ == "__main__":
    main()
