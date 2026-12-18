#!/usr/bin/env python3
"""Cambia en el ARM los nombres de Screamood (efecto y parámetros), en FX1
y en FX2.

- Parámetros de FX1: la tabla de FX1 (0x80365C6C, en el bloque 2 del ARM,
  sin comprimir) tiene un puntero a cadena por parámetro, en el orden
  interno de los algoritmos (cantidad por algoritmo en 0x80366374). Las
  cadenas están compartidas entre efectos ("Gain" la usan 36 parámetros):
  se escriben cadenas nuevas y se cambian los punteros de Screamood.
- Parámetros de FX2: su tabla está en la DTCM, comprimida, y no se puede
  editar. Se desvía el salto del caso FX2 de GetParaName (0x176FA) a una
  rutina: si el algoritmo es 4 (Screamood en FX2) devuelve el nombre del
  arreglo de FX1 33 (los mismos nombres); si no, sigue por el camino
  original. Con fx2_also, otros algoritmos de FX2 toman también los nombres
  de su mismo algoritmo en FX1 (las ranuras 90 del wave shaper, 89 del
  fuzz y 87 del Bazz Fuss); ver choose_fx2_stub.
- Nombre del efecto: las tablas de FX1 y FX2 apuntan a la misma cadena
  "Screamood" (solo esas dos referencias), así que se edita el texto.

Las cadenas nuevas y la rutina van en el espacio de los dos
mensajes de aserción de GetParaName (0x1763C-0x1768F, en la ITCM): el
manejador de aserciones solo los muestra en una pantalla de error fatal.
Antes de escribir se verifica que todos los bytes a cambiar sean los del
firmware V3.1.

Uso:
  arm_names.py entrada.bin Upper Lower Pre-LP "Octave up" Aggressive \\
      --effect "Asym Gate" -o salida.bin
"""

import argparse
import struct
import sys

import sharc_patch as patch
from sharc_encode import AsmError

# Bloques de la sección ARM (subcabecera en 0x50): bloque 1 en la ITCM
# (dirección 0) y bloque 2 en la SDRAM (0x80000000).
ARM_SECTION, SUBHEADER = 0x50, 0x1C
FX1_NAMES = 0x80365C6C          # tabla de punteros a nombres de FX1
FX1_INDEX = 0x80366208          # por algoritmo: su primera entrada
FX1_COUNTS = 0x80366374         # parámetros por algoritmo de FX1 (bytes)
FX1_ALGORITHMS = 91
NAME_MAX = 12                   # el nombre más largo del firmware
# Espacio para las cadenas: los mensajes de aserción de GetParaName.
CAVE, CAVE_ORIGINAL = 0x1763C, (
    b"algor < algorithmParaAlgorCun[algorType]\0\0\0\0"
    b"ParaNum <= GetPareNum(algorType, algor)\0")
NAMES_SPACE = 44                # el primer mensaje; el segundo: la rutina
# Caso FX2 de GetParaName: "cmp r0,#1; beq 0x17700" y en 0x17700 el camino
# por la tabla de la DTCM (literal 0x20006984 en 0x1770C).
FX2_BRANCH, FX2_BRANCH_ORIGINAL = 0x176FA, bytes.fromhex("01d0")
FX2_PATH, FX2_PATH_ORIGINAL = 0x17700, bytes.fromhex(
    "024850f8210050f822007047" "8469" "0020")
STUB = CAVE + NAMES_SPACE       # 0x17668, alineado a 4
EFFECT_NAME = 0x8049876C        # "Screamood", compartida por FX1 y FX2
EFFECT_ORIGINAL = b"Screamood\0\0\0"
SCREAMOOD = {"FX1": 33, "FX2": 4}
SCREAMOOD_PARAMS = ("Gain", "Tone", "Volume", "Fat", "Air")
# Sound Clone 5 de FX: algoritmo 90 en FX1 y en FX2 (posición de clon 5,
# compartida por los dos bloques). Ver docs/sound-clone.md.
SOUND_CLONE5 = 90
SOUND_CLONE_PARAMS = ("Gain", "VOL", "Bass", "Middle", "Treble")
# Cadenas "Sound Clone 5" del nombre del efecto (casos FX1 y FX2 de
# FUN_00015a68), que se muestran mientras la posición de clon esté vacía.
CLONE5_NAMES = (0x15CD8, 0x15D9C)
CLONE5_ORIGINAL = b"Sound Clone 5\0\0\0"
SOUND_CLONE4 = 89
CLONE4_NAMES = (0x15CC8, 0x15D8C)           # lo mismo para Sound Clone 4
CLONE4_ORIGINAL = b"Sound Clone 4\0\0\0"
SOUND_CLONE3 = 88
CLONE3_NAMES = (0x15CB8, 0x15D7C)           # y para Sound Clone 3
CLONE3_ORIGINAL = b"Sound Clone 3\0\0\0"
# Lo mismo para Sound Clone 2 (algoritmo 87), 16 bytes antes de cada una.
SOUND_CLONE2 = 87
CLONE2_NAMES = (0x15CA8, 0x15D6C)
CLONE2_ORIGINAL = b"Sound Clone 2\0\0\0"


def rename_clone2(fw, effect):
    """Firmware nuevo con el nombre de efecto de Sound Clone 2 cambiado en
    FX1 y FX2."""
    out = bytearray(fw)
    for addr in CLONE2_NAMES:
        replace_text(fw, out, addr, CLONE2_ORIGINAL, effect,
                     "el nombre de Sound Clone 2")
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def file_offset(fw, addr):
    """Posición en el archivo de una dirección del ARM."""
    block1 = struct.unpack_from("<I", fw, ARM_SECTION + 4)[0]
    base = ARM_SECTION + SUBHEADER
    if addr < block1:
        return base + addr
    if 0x80000000 <= addr:
        return base + block1 + (addr - 0x80000000)
    raise AsmError(f"dirección fuera de la sección ARM: 0x{addr:X}")


def _u32(fw, addr):
    return struct.unpack_from("<I", fw, file_offset(fw, addr))[0]


def _string(fw, addr):
    o = file_offset(fw, addr)
    return fw[o:fw.index(b"\0", o)].decode("latin1")


def param_entries(fw, algorithm):
    """Direcciones de las entradas de la tabla de FX1 de un algoritmo (por
    el índice, como GetParaName)."""
    if not 0 <= algorithm < FX1_ALGORITHMS:
        raise AsmError(f"algoritmo de FX1 inválido: {algorithm}")
    first = _u32(fw, FX1_INDEX + 4 * algorithm)
    n = fw[file_offset(fw, FX1_COUNTS + algorithm)]
    return [first + 4 * k for k in range(n)]


def param_names(fw, algorithm):
    return [_string(fw, _u32(fw, e)) for e in param_entries(fw, algorithm)]


def _check_names(names, count):
    if len(names) != count:
        raise AsmError(f"el efecto tiene {count} parámetros y se dieron "
                       f"{len(names)} nombres")
    blob = check_name_list(names)
    if len(blob) > NAMES_SPACE:
        raise AsmError(f"los nombres ocupan {len(blob)} bytes y caben "
                       f"{NAMES_SPACE}")
    return blob


def check_name_list(names):
    """Valida nombres de parámetros; devuelve sus cadenas seguidas."""
    for n in names:
        if not n or len(n) > NAME_MAX or not n.isascii() or \
                not n.isprintable():
            raise AsmError(f"nombre inválido (ASCII, 1 a {NAME_MAX} "
                           f"caracteres): {n!r}")
    return b"".join(n.encode() + b"\0" for n in names)


def _thumb_branch(cond, at, target):
    """B<cond> de 16 bits (T1): alcance de -256 a +254 bytes."""
    off = target - (at + 4)
    if off % 2 or not -256 <= off <= 254:
        raise AsmError(f"salto fuera de alcance: 0x{at:X} -> 0x{target:X}")
    return struct.pack("<H", 0xD000 | cond << 8 | (off >> 1) & 0xFF)


EQ, NE, CC, HI = 0, 1, 3, 8


def _ldr_literal(at, literal):
    """LDR r0,[pc,#imm] de 16 bits (T1)."""
    off = literal - ((at + 4) & ~3)
    if off % 4 or not 0 <= off <= 1020:
        raise AsmError(f"literal fuera de alcance: 0x{at:X} -> 0x{literal:X}")
    return struct.pack("<H", 0x4800 | off // 4)


def _branch(at, target):
    """B de 16 bits (T2): alcance de -2048 a +2046 bytes."""
    off = target - (at + 4)
    if off % 2 or not -2048 <= off <= 2046:
        raise AsmError(f"salto fuera de alcance: 0x{at:X} -> 0x{target:X}")
    return struct.pack("<H", 0xE000 | (off >> 1) & 0x7FF)


def fx2_stub_tables(tables):
    """Rutina del caso FX2 con los arreglos explícitos, un literal por
    algoritmo (la del firmware probado con el wave shaper; con 3
    algoritmos no cabe). tables:
    [(algoritmo de FX2, dirección de su arreglo de punteros a nombres)].
    Si r1 es uno de esos algoritmos devuelve arreglo[r2]; si no, sigue por
    el camino original:

        cmp r1,#a0 ; beq L0 ; ... ; b original
        L0: ldr r0,=arreglo0 ; b buscar ; ... ; Ln: ldr r0,=arreglo_n
        buscar: ldr.w r0,[r0,r2,lsl #2] ; bx lr ; literales
    """
    n = len(tables)
    loads = STUB + 4 * n + 2                   # primer "ldr r0,=..."
    lookup = loads + 4 * n - 2
    literals = (lookup + 6 + 3) & ~3
    code = b""
    for k, (alg, _) in enumerate(tables):
        code += struct.pack("<H", 0x2900 | alg)                  # cmp r1,#
        code += _thumb_branch(EQ, STUB + len(code), loads + 4 * k)
    code += _branch(STUB + len(code), FX2_PATH)
    for k in range(n):
        code += _ldr_literal(STUB + len(code), literals + 4 * k)
        if k < n - 1:
            code += _branch(STUB + len(code), lookup)
    code += bytes.fromhex("50f82200")             # ldr.w r0,[r0,r2,lsl #2]
    code += bytes.fromhex("7047")                 # bx lr
    code = code.ljust(literals - STUB, b"\0")
    return code + struct.pack(f"<{n}I", *(addr for _, addr in tables))


def fx2_stub_range(screamood, clones):
    """Rutina del caso FX2 (r1 = algoritmo, r2 = parámetro). screamood:
    arreglo de punteros a nombres para FX2 4. clones: algoritmos seguidos
    de FX2 (Sound Clone) que toman los nombres de su mismo algoritmo en
    FX1, leyendo el índice de FX1 (FX1_INDEX). Si no, sigue por el camino
    original:

        cmp r1,#4 ; beq L0
        [cmp r1,#lo ; blo original ; cmp r1,#hi ; bhi original
         ldr r0,=FX1_INDEX ; ldr.w r0,[r0,r1,lsl #2] ; b buscar]
        b original                   (sin clones)
        L0: ldr r0,=screamood
        buscar: ldr.w r0,[r0,r2,lsl #2] ; bx lr ; literales
    """
    lo, hi = (min(clones), max(clones)) if clones else (0, -1)
    if clones and sorted(clones) != list(range(lo, hi + 1)):
        raise AsmError(f"los algoritmos de FX2 {clones} no son seguidos")
    head = 16 if clones else 2          # lo que sigue a "cmp; beq"
    l0 = STUB + 4 + head
    lookup = l0 + 2
    literals = (lookup + 6 + 3) & ~3
    code = struct.pack("<H", 0x2900 | SCREAMOOD["FX2"])
    code += _thumb_branch(EQ, STUB + 2, l0)
    if clones:
        code += struct.pack("<H", 0x2900 | lo)
        code += _thumb_branch(CC, STUB + len(code), FX2_PATH)
        code += struct.pack("<H", 0x2900 | hi)
        code += _thumb_branch(HI, STUB + len(code), FX2_PATH)
        code += _ldr_literal(STUB + len(code), literals)
        code += bytes.fromhex("50f82100")         # ldr.w r0,[r0,r1,lsl #2]
        code += _branch(STUB + len(code), lookup)
    else:
        code += _branch(STUB + len(code), FX2_PATH)
    code += _ldr_literal(STUB + len(code), literals + 4 * bool(clones))
    code += bytes.fromhex("50f82200")             # ldr.w r0,[r0,r2,lsl #2]
    code += bytes.fromhex("7047")                 # bx lr
    code = code.ljust(literals - STUB, b"\0")
    if clones:
        code += struct.pack("<I", FX1_INDEX)
    return code + struct.pack("<I", screamood)


def fx2_stub(screamood, fx1_algs=()):
    """Rutina del caso FX2 con una comparación por algoritmo, para cuando
    la de fx2_stub_tables no cabe y los algoritmos no son seguidos (gate,
    wave shaper y Bazz Fuss). Si r1 es 4
    devuelve screamood[r2] (el arreglo de FX1 33); si es uno de fx1_algs,
    devuelve el nombre de ese mismo algoritmo en FX1 (FX1_INDEX[r1][r2]);
    si no, sigue por el camino original:

        cmp r1,#4 ; beq S ; cmp r1,#a ; beq F ; ... ; b original
        [F: ldr r0,=FX1_INDEX ; ldr.w r0,[r0,r1,lsl #2] ; b buscar]
        S: ldr r0,=screamood
        buscar: ldr.w r0,[r0,r2,lsl #2] ; bx lr ; literales
    """
    algs = list(fx1_algs)
    cmps = 4 * (1 + len(algs)) + 2
    fx1 = STUB + cmps                           # F
    s = fx1 + (8 if algs else 0)                # S
    lookup = s + 2
    literals = (lookup + 6 + 3) & ~3
    code = struct.pack("<H", 0x2900 | SCREAMOOD["FX2"])
    code += _thumb_branch(EQ, STUB + len(code), s)
    for alg in algs:
        code += struct.pack("<H", 0x2900 | alg)                  # cmp r1,#
        code += _thumb_branch(EQ, STUB + len(code), fx1)
    code += _branch(STUB + len(code), FX2_PATH)
    lits = [screamood]
    if algs:
        lits = [FX1_INDEX, screamood]
        code += _ldr_literal(STUB + len(code), literals)
        code += bytes.fromhex("50f82100")         # ldr.w r0,[r0,r1,lsl #2]
        code += _branch(STUB + len(code), lookup)
    code += _ldr_literal(STUB + len(code), literals + 4 * (len(lits) - 1))
    code += bytes.fromhex("50f82200")             # ldr.w r0,[r0,r2,lsl #2]
    code += bytes.fromhex("7047")                 # bx lr
    code = code.ljust(literals - STUB, b"\0")
    return code + struct.pack(f"<{len(lits)}I", *lits)


def _clone_gap_ok(fw, algs):
    """Si el rango min(algs)..max(algs) solo agrega Sound Clone con sus
    nombres originales (en FX2 son los mismos que en FX1: verificado en
    el emulador), que dan igual leídos de FX1."""
    gap = set(range(min(algs), max(algs) + 1)) - set(algs)
    return all(86 <= alg <= 90 and
               param_names(fw, alg) == list(SOUND_CLONE_PARAMS)
               for alg in gap)


def choose_fx2_stub(fw, screamood, algs=()):
    """Rutina del caso FX2 para los algoritmos algs (que toman los nombres
    de su mismo algoritmo en FX1). Se usa la primera forma que cabe, en el
    orden en que se probaron, para que los firmwares ya probados no
    cambien: un literal por algoritmo (gate y wave shaper), el rango de
    Sound Clone si son seguidos (Fuzz Factory), la lista de comparaciones
    (Bazz Fuss) y, si tampoco cabe, el rango con los Sound Clone del medio
    sin cambiar (Fuzz Factory y Bazz Fuss: 87-90 con el 88)."""
    space = len(CAVE_ORIGINAL) - NAMES_SPACE
    tables = [(SCREAMOOD["FX2"], screamood)]
    tables += [(alg, _u32(fw, FX1_INDEX + 4 * alg)) for alg in algs]
    stub = fx2_stub_tables(tables)
    if len(stub) <= space:
        return stub
    lo, hi = min(algs), max(algs)
    if sorted(algs) == list(range(lo, hi + 1)):
        stub = fx2_stub_range(screamood, tuple(algs))
        if len(stub) <= space:
            return stub
    stub = fx2_stub(screamood, algs)
    if len(stub) <= space or not _clone_gap_ok(fw, algs):
        return stub
    return fx2_stub_range(screamood, tuple(range(lo, hi + 1)))


def _expect(fw, addr, original, what):
    o = file_offset(fw, addr)
    if fw[o:o + len(original)] != original:
        raise AsmError(f"{what} no tiene el contenido esperado "
                       "(¿otra versión o ya parcheado?)")
    return o


def _check_current(fw, algorithm, expected):
    old = param_names(fw, algorithm)
    if old != list(expected):
        raise AsmError(f"los nombres actuales de FX1 {algorithm} son {old}, "
                       f"se esperaba {list(expected)}")


def rename(fw, names, effect=None, fx2_also=()):
    """Firmware nuevo con los nombres de Screamood cambiados en FX1 y FX2.
    effect: nombre nuevo del efecto (None lo deja como está).
    fx2_also: algoritmos de FX2 que toman los nombres de su mismo
    algoritmo en FX1 (la ranura 90 después de arm_params.install_slot,
    Sound Clone 4 después de arm_params.name_clone y Sound Clone 2 después
    de arm_params.set_clone2_names)."""
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("firmware de entrada inválido: " + "; ".join(problems))
    entries = param_entries(fw, SCREAMOOD["FX1"])
    blob = _check_names(names, len(entries))
    _check_current(fw, SCREAMOOD["FX1"], SCREAMOOD_PARAMS)
    cave = _expect(fw, CAVE, CAVE_ORIGINAL, "el espacio de las aserciones")
    branch = _expect(fw, FX2_BRANCH, FX2_BRANCH_ORIGINAL, "el caso FX2")
    _expect(fw, FX2_PATH, FX2_PATH_ORIGINAL, "el camino de FX2")
    stub = choose_fx2_stub(fw, entries[0], tuple(fx2_also))
    space = len(CAVE_ORIGINAL) - NAMES_SPACE
    if len(stub) > space:
        raise AsmError(f"la rutina de FX2 ocupa {len(stub)} bytes y caben "
                       f"{space}")
    out = bytearray(fw)
    out[cave:cave + len(CAVE_ORIGINAL)] = (blob.ljust(NAMES_SPACE, b"\0")
                                           + stub).ljust(
                                               len(CAVE_ORIGINAL), b"\0")
    addrs = [CAVE + sum(len(n) + 1 for n in names[:k])
             for k in range(len(names))]
    for entry, addr in zip(entries, addrs):
        struct.pack_into("<I", out, file_offset(fw, entry), addr)
    out[branch:branch + 2] = _thumb_branch(EQ, FX2_BRANCH, STUB)
    if effect is not None:
        replace_text(fw, out, EFFECT_NAME, EFFECT_ORIGINAL, effect,
                     "el nombre del efecto")
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def replace_text(fw, out, addr, original, text, what):
    """Cambia una cadena en su lugar (cabe lo que cabía, con su 0 final)."""
    if not text or len(text) >= len(original) or \
            not text.isascii() or not text.isprintable():
        raise AsmError(f"{what}: nombre inválido (ASCII, 1 a "
                       f"{len(original) - 1} caracteres): {text!r}")
    o = _expect(fw, addr, original, what)
    out[o:o + len(original)] = text.encode().ljust(len(original), b"\0")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("firmware")
    ap.add_argument("names", nargs="+", help="nombres de los 5 parámetros")
    ap.add_argument("--effect", help="nombre nuevo del efecto")
    ap.add_argument("-o", "--output", required=True)
    a = ap.parse_args()
    with open(a.firmware, "rb") as f:
        fw = f.read()
    try:
        new = rename(fw, a.names, a.effect)
    except AsmError as e:
        sys.exit(f"error: {e}")
    with open(a.output, "wb") as f:
        f.write(new)
    print(f"{a.output}: {param_names(new, SCREAMOOD['FX1'])}, "
          f"checksum 0x{new[patch.CHECKSUM_OFFSET]:02X}")


if __name__ == "__main__":
    main()
