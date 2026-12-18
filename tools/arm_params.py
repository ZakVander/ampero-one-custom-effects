#!/usr/bin/env python3
"""Tablas de parámetros del ARM: cantidad, valores por defecto y, para el
wave shaper, la ranura Sound Clone 5 de FX (FX1 90 y FX2 90) con 7
parámetros.

Tablas (bloque 2 del ARM, sin comprimir; solo se leen):
- Cantidad de parámetros por algoritmo (GetPareNum, FUN_00018954): un byte
  por algoritmo, FX1 en 0x80366374 y FX2 en 0x803663CF.
- Valores por defecto (FUN_00016790): 0x80368CA0 tiene un puntero por tipo
  de bloque a una tabla de punteros por algoritmo, y cada uno apunta a un
  arreglo de valores de 16 bits (0-100), uno por parámetro.
- Nombres de FX1: índice por algoritmo en 0x80366208 (GetParaName) hacia la
  tabla de punteros a cadenas (arm_names.py).
- Parámetros vinculados (SyncTab.c, FUN_0001B3F8, que se llama al mover un
  parámetro): por algoritmo, un byte por parámetro; 0 = sin vínculo, n =
  vinculado al parámetro n - 1. Los punteros están en la DTCM (comprimida,
  0x200080D8 para FX1 y 0x200083B0 para FX2), pero los arreglos están aquí.
  El de Sound Clone 5 tiene 5 bytes: con 7 parámetros, los bytes 6 y 7
  son los que siguen, y el 7.º (0x64, el primer byte del arreglo de
  valores de vínculo del algoritmo 0) vinculaba el parámetro 7 al 99: al
  moverlo, aserción "ParaNum <= GetPareNum" (línea 80 de
  algorithmParaNameConstData.c). Se ponen en 0. Ese arreglo de valores
  solo se lee si el algoritmo 0 tiene vínculos, y no tiene ninguno.

Al elegir un efecto, el ARM recorre los parámetros según la cantidad, tiene
lugar para 15 por bloque y siempre envía 15 al DSP; el rango (0-100) y la
conversión a 0-255 de los parámetros 6 y 7 de la ranura 90 son los de
siempre (verificado emulando FUN_000168CC y FUN_000201EC con la cantidad en
7). Ver effects/wave-shaper/description.md.

Espacio: Sound Clone 1-5 tienen cada uno su copia, idéntica y contigua, de
los nombres (Gain, VOL, Bass, Middle, Treble) y de los valores por defecto
(todos 50). Sound Clone 1-4 pasan a compartir la copia de Sound Clone 1 y
lo que ocupaban las de 2-5 queda para los 7 nombres y valores de la
ranura 90. Esas copias solo se leen a través de sus índices (comprobado
buscando referencias en Ghidra).
"""

import struct

import arm_names as an
import sharc_patch as patch
from sharc_encode import AsmError

COUNTS = {0: an.FX1_COUNTS, 1: 0x803663CF}      # tipo de bloque -> tabla
DEFAULTS = 0x80368CA0           # puntero por tipo -> punteros por algoritmo
FX1_INDEX = an.FX1_INDEX
SOUND_CLONE = range(86, 91)     # Sound Clone 1-5 de FX1 y FX2
# Arreglos de vínculos de Sound Clone 5 (punteros de la DTCM, verificados
# en las pruebas) y su contenido: 5 bytes de Sound Clone 5 y los 2
# siguientes.
SYNC_CLONE5 = {0: 0x80366A08, 1: 0x80366E3E}
SYNC_ORIGINAL = bytes(6) + b"\x64"
MAX_PARAMS = len(SYNC_ORIGINAL)
PARAM_MAX = 100
CLONE_DEFAULT = 50
FX1, FX2 = 0, 1


def _u32(fw, addr):
    return struct.unpack_from("<I", fw, an.file_offset(fw, addr))[0]


def count(fw, block, algorithm):
    return fw[an.file_offset(fw, COUNTS[block] + algorithm)]


def defaults_addr(fw, block, algorithm):
    table = _u32(fw, DEFAULTS + 4 * block)
    return _u32(fw, table + 4 * algorithm)


def defaults(fw, block, algorithm):
    """Valores por defecto (0-100) de un efecto."""
    n = count(fw, block, algorithm)
    o = an.file_offset(fw, defaults_addr(fw, block, algorithm))
    return list(struct.unpack_from(f"<{n}H", fw, o))


def _check_values(values):
    for v in values:
        if not 0 <= v <= PARAM_MAX:
            raise AsmError(f"valor por defecto fuera de 0-{PARAM_MAX}: {v}")


def set_default(fw, block, algorithm, param, value, expected):
    """Firmware nuevo con un valor por defecto cambiado (comprueba que el
    actual sea `expected`)."""
    _check_values([value])
    if defaults(fw, block, algorithm)[param] != expected:
        raise AsmError(f"el valor por defecto {param} del algoritmo "
                       f"{algorithm} no es {expected} (¿ya parcheado?)")
    out = bytearray(fw)
    o = an.file_offset(fw, defaults_addr(fw, block, algorithm) + 2 * param)
    struct.pack_into("<H", out, o, value)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def set_count(fw, block, algorithm, n, expected):
    """Firmware nuevo con otra cantidad de parámetros visibles (comprueba
    que la actual sea `expected` y que n no la supere: los nombres y
    valores por defecto de los primeros n ya existen)."""
    if count(fw, block, algorithm) != expected:
        raise AsmError(f"el algoritmo {algorithm} del bloque {block} no "
                       f"tiene {expected} parámetros (¿ya parcheado?)")
    if not 1 <= n <= expected:
        raise AsmError(f"cantidad inválida: {n}")
    out = bytearray(fw)
    out[an.file_offset(fw, COUNTS[block] + algorithm)] = n
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


CLONE2 = 87
CLONE2_DEFAULTS_AT = 24         # tras los 7 valores del wave shaper


def set_clone2_defaults(fw, values):
    """Firmware nuevo con valores por defecto propios para Sound Clone 2
    (algoritmo 87) en FX1 y FX2, sin tocar los de Sound Clone 1, 3 y 4. Si
    el 87 comparte el arreglo de Sound Clone 1 (install_slot), el suyo va
    en el espacio libre que dejó install_slot (first_d + 24, 5 valores);
    si no, se escribe en su propio arreglo."""
    _check_values(values)
    if len(values) != 5:
        raise AsmError("se esperan 5 valores")
    out = bytearray(fw)
    for block in (FX1, FX2):
        table = _u32(fw, DEFAULTS + 4 * block)
        first_d = defaults_addr(fw, block, SOUND_CLONE[0])
        own = defaults_addr(fw, block, CLONE2)
        if own == first_d:
            own = first_d + CLONE2_DEFAULTS_AT
            o = an.file_offset(fw, own)
            if any(fw[o:o + 10]):
                raise AsmError("el espacio para los valores de Sound Clone 2 "
                               f"del bloque {block} no está libre")
            _put32(out, fw, table + 4 * CLONE2, own)
        elif defaults(fw, block, CLONE2) != [CLONE_DEFAULT] * 5:
            raise AsmError(f"los valores de Sound Clone 2 del bloque {block} "
                           "no son los originales")
        o = an.file_offset(fw, own)
        out[o:o + 10] = struct.pack("<5H", *values)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


# Interruptores de Sound Clone 2: GetParaMaxVal (FUN_000168CC) despacha por
# tipo de bloque a un switch sobre (efecto << 8 | parámetro), compilado como
# árbol de comparaciones (máximo 100 por defecto). Se desvía la entrada de
# los casos FX1 (0x16DBA) y FX2 (0x17036) a una rutina que devuelve 1 para
# los parámetros pedidos del algoritmo 87 y si no hace las 2 instrucciones
# pisadas y vuelve. Las rutinas van sobre dos mensajes de aserción de
# FUN_000168CC (solo se pasan al manejador de aserciones, 0x42884).
MAXVAL_ENTRIES = {FX1: 0x16DBA, FX2: 0x17036}
MAXVAL_ENTRY_ORIGINAL = bytes.fromhex("f8b50c46")  # push {r3-r7,lr}; mov r4,r1
MAXVAL_CAVES = {FX1: (0x1697C, b"algor < algorithmParaAlgorCun[algorType]\0"),
                FX2: (0x169A8, b"ParaNum <= GetPareNum(algorType, algor)\0")}


def _thumb_b_w(addr, target):
    """b.w (T4) de addr a target."""
    off = target - (addr + 4)
    if off % 2 or not -(1 << 24) <= off < (1 << 24):
        raise AsmError(f"b.w fuera de alcance: 0x{addr:X} -> 0x{target:X}")
    v = off & 0x1FFFFFF
    s, i1, i2 = v >> 24, (v >> 23) & 1, (v >> 22) & 1
    imm10, imm11 = (v >> 12) & 0x3FF, (v >> 1) & 0x7FF
    j1, j2 = (~(i1 ^ s)) & 1, (~(i2 ^ s)) & 1
    hi = 0xF000 | (s << 10) | imm10
    lo = 0x9000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hi, lo)


def switch_stub(cave, entry, algorithm, params):
    """Rutina (24 bytes) para dos parámetros: si r1 == algorithm y r2 es
    uno de params, r0 = 1 y vuelve; si no, push/mov originales y b.w a
    entry + 4."""
    p0, p1 = params
    code = struct.pack("<8H",
                       0x2900 | algorithm,      # cmp r1,#alg
                       0xD105,                  # bne orig (+16)
                       0x2A00 | p0,             # cmp r2,#p0
                       0xD001,                  # beq ret (+12)
                       0x2A00 | p1,             # cmp r2,#p1
                       0xD101,                  # bne orig (+16)
                       0x2001,                  # movs r0,#1
                       0x4770)                  # bx lr
    code += MAXVAL_ENTRY_ORIGINAL
    return code + _thumb_b_w(cave + len(code), entry + 4)


def set_clone2_switches(fw, params=(2, 3)):
    """Firmware nuevo en el que los parámetros `params` de Sound Clone 2
    (algoritmo 87) de FX1 y FX2 tienen máximo 1 (interruptores, como Fat y
    Air de Screamood: el DSP recibe 0 o 1)."""
    out = bytearray(fw)
    for block in (FX1, FX2):
        entry = MAXVAL_ENTRIES[block]
        cave, original = MAXVAL_CAVES[block]
        o = an.file_offset(fw, entry)
        if fw[o:o + 4] != MAXVAL_ENTRY_ORIGINAL:
            raise AsmError(f"la entrada de GetParaMaxVal del bloque {block} "
                           "no es la esperada (¿ya parcheado?)")
        c = an.file_offset(fw, cave)
        if fw[c:c + len(original)] != original:
            raise AsmError(f"el espacio en 0x{cave:X} no es el mensaje "
                           "esperado (¿ya parcheado?)")
        stub = switch_stub(cave, entry, CLONE2, params)
        out[c:c + len(original)] = stub.ljust(len(original), b"\0")
        out[o:o + 4] = _thumb_b_w(entry, cave)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


# Nombres de Sound Clone 2: lo que queda libre de los dos mensajes tras las
# rutinas de set_clone2_switches. El arreglo de punteros (alineado) va al
# final del de FX2 y las cadenas nuevas al final del de FX1; las que ya
# existen en la tabla de nombres de FX1 se reutilizan. GetParaName de FX1
# lee el arreglo por FX1_INDEX[87]; FX2 lo toma de ahí con la rutina de
# arm_names.rename (fx2_also).
CLONE2_STUB = 24                # bytes de cada rutina de interruptores
CLONE2_ARRAY = (MAXVAL_CAVES[FX2][0] + CLONE2_STUB,
                len(MAXVAL_CAVES[FX2][1]) - CLONE2_STUB)
CLONE2_STRINGS = (MAXVAL_CAVES[FX1][0] + CLONE2_STUB,
                  len(MAXVAL_CAVES[FX1][1]) - CLONE2_STUB)


def _existing_name(fw, name):
    """Dirección de una cadena de la tabla de nombres de FX1 igual a name
    (None si no hay)."""
    for alg in range(an.FX1_ALGORITHMS):
        for e in an.param_entries(fw, alg):
            if an._string(fw, _u32(fw, e)) == name:
                return _u32(fw, e)
    return None


def set_clone2_names(fw, names):
    """Firmware nuevo con los nombres de los parámetros de Sound Clone 2
    (algoritmo 87) de FX1 cambiados (tantos como su cantidad de
    parámetros). Requiere set_clone2_switches."""
    if len(names) != count(fw, FX1, CLONE2):
        raise AsmError(f"Sound Clone 2 tiene {count(fw, FX1, CLONE2)} "
                       f"parámetros y se dieron {len(names)} nombres")
    an.check_name_list(names)
    array, array_space = CLONE2_ARRAY
    strings, strings_space = CLONE2_STRINGS
    if 4 * len(names) > array_space:
        raise AsmError("no caben los punteros de los nombres")
    for addr, n in (CLONE2_ARRAY, CLONE2_STRINGS):
        o = an.file_offset(fw, addr)
        if any(fw[o:o + n]):
            raise AsmError(f"el espacio en 0x{addr:X} no está libre "
                           "(¿falta set_clone2_switches o ya parcheado?)")
    out = bytearray(fw)
    blob, ptrs = b"", []
    for name in names:
        addr = _existing_name(fw, name)
        if addr is None:
            addr = strings + len(blob)
            blob += name.encode() + b"\0"
        ptrs.append(addr)
    if len(blob) > strings_space:
        raise AsmError(f"las cadenas nuevas ocupan {len(blob)} bytes y caben "
                       f"{strings_space}")
    o = an.file_offset(fw, strings)
    out[o:o + len(blob)] = blob
    struct.pack_into(f"<{len(ptrs)}I", out, an.file_offset(fw, array), *ptrs)
    _put32(out, fw, FX1_INDEX + 4 * CLONE2, array)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def _check_sound_clone(fw):
    """Lo que se da por hecho de las tablas de Sound Clone 1-5."""
    first = _u32(fw, FX1_INDEX + 4 * SOUND_CLONE[0])
    for k, alg in enumerate(SOUND_CLONE):
        if an.param_names(fw, alg) != list(an.SOUND_CLONE_PARAMS) or \
                _u32(fw, FX1_INDEX + 4 * alg) != first + 20 * k:
            raise AsmError(f"los nombres de FX1 {alg} no son los de Sound "
                           "Clone esperados (¿otra versión o ya parcheado?)")
        for block in (FX1, FX2):
            first_d = defaults_addr(fw, block, SOUND_CLONE[0])
            if count(fw, block, alg) != 5 or \
                    defaults(fw, block, alg) != [CLONE_DEFAULT] * 5 or \
                    defaults_addr(fw, block, alg) != first_d + 10 * k:
                raise AsmError(f"la tabla del bloque {block}, algoritmo "
                               f"{alg} no es la de Sound Clone esperada")
    if an.FX1_INDEX != first + 20 * len(SOUND_CLONE):
        raise AsmError("los nombres de Sound Clone no terminan en el índice")


def _put32(out, fw, addr, value):
    struct.pack_into("<I", out, an.file_offset(fw, addr), value)


def install_slot(fw, names, values, effect):
    """Firmware nuevo con la ranura Sound Clone 5 de FX1 y FX2 convertida
    en un efecto de len(names) parámetros (6 a 7), con esos nombres,
    valores por defecto y nombre de efecto."""
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("firmware de entrada inválido: " + "; ".join(problems))
    _check_sound_clone(fw)
    n = len(names)
    if not 5 < n <= MAX_PARAMS or len(values) != n:
        raise AsmError("se esperan 6 o 7 nombres y otros tantos valores")
    _check_values(values)
    blob = an.check_name_list(names)
    clone1, clone5 = SOUND_CLONE[0], SOUND_CLONE[-1]
    out = bytearray(fw)
    # Nombres: 2-4 comparten la copia de 1; en el lugar de 2-5 van el
    # arreglo de punteros de la ranura 90 y sus cadenas.
    first = _u32(fw, FX1_INDEX + 4 * clone1)
    free, space = first + 20, 20 * (len(SOUND_CLONE) - 1)
    strings = free + 4 * n
    if 4 * n + len(blob) > space:
        raise AsmError(f"los nombres ocupan {4 * n + len(blob)} bytes y "
                       f"caben {space}")
    o = an.file_offset(fw, free)
    out[o:o + space] = b"\0" * space
    out[o + 4 * n:o + 4 * n + len(blob)] = blob
    offsets = [sum(len(x) + 1 for x in names[:k]) for k in range(n)]
    struct.pack_into(f"<{n}I", out, o, *(strings + k for k in offsets))
    for alg in SOUND_CLONE[1:-1]:
        _put32(out, fw, FX1_INDEX + 4 * alg, first)
    _put32(out, fw, FX1_INDEX + 4 * clone5, free)
    # Valores por defecto y cantidad, en FX1 y FX2.
    for block in (FX1, FX2):
        table = _u32(fw, DEFAULTS + 4 * block)
        first_d = defaults_addr(fw, block, clone1)
        o = an.file_offset(fw, first_d + 10)
        out[o:o + 40] = struct.pack(f"<{n}H", *values).ljust(40, b"\0")
        for alg in SOUND_CLONE[1:-1]:
            _put32(out, fw, table + 4 * alg, first_d)
        _put32(out, fw, table + 4 * clone5, first_d + 10)
        out[an.file_offset(fw, COUNTS[block] + clone5)] = n
        o = an.file_offset(fw, SYNC_CLONE5[block])
        if fw[o:o + len(SYNC_ORIGINAL)] != SYNC_ORIGINAL:
            raise AsmError(f"los vínculos de Sound Clone 5 del bloque {block} "
                           "no son los esperados")
        out[o:o + n] = bytes(n)
    for addr in an.CLONE5_NAMES:
        an.replace_text(fw, out, addr, an.CLONE5_ORIGINAL, effect,
                        "el nombre de Sound Clone 5")
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)


def _known_strings(fw):
    """Cadena -> dirección, de los nombres de parámetros de FX1."""
    found = {}
    for alg in range(an.FX1_ALGORITHMS):
        for e in an.param_entries(fw, alg):
            p = _u32(fw, e)
            found.setdefault(an._string(fw, p), p)
    return found


# Espacio de reserva para name_clone, solo si no cabe en lo que dejó libre
# install_slot (con el Bazz Fuss, que ocupa parte): el mensaje de aserción
# "algorType < MAX_ALGOR_NUM" de GetParaMaxVal (FUN_000168CC), que solo se
# pasa al manejador de aserciones (0x42884), con su relleno. Lo sigue un
# literal (0x16978) que no se toca.
SPARE_CAVE = (0x1695C, b"algorType < MAX_ALGOR_NUM\0\0\0")


def _free_regions(fw):
    """Espacio libre para name_clone: lo que install_slot dejó después de
    los valores por defecto de la ranura 90 (40 bytes por bloque), sin los
    arreglos de valores de otros Sound Clone que ya estén ahí (los de
    Sound Clone 2 con el Bazz Fuss), y al final el mensaje de SPARE_CAVE.
    Devuelve [[dirección, fin], ...]."""
    regions = []
    for block in (FX1, FX2):
        start = defaults_addr(fw, block, SOUND_CLONE[-1])
        end = start + 40
        start += 2 * count(fw, block, SOUND_CLONE[-1])
        for alg in SOUND_CLONE[:-1]:
            own = defaults_addr(fw, block, alg)
            if start <= own < end:
                start = max(start, own + 2 * 5)     # 5 valores de Sound Clone
        o = an.file_offset(fw, start)
        if any(fw[o:o + end - start]):
            raise AsmError(f"el espacio libre del bloque {block} no está "
                           "vacío (¿ya parcheado?)")
        regions.append([start, end])
    cave, original = SPARE_CAVE
    o = an.file_offset(fw, cave)
    if fw[o:o + len(original)] == original:
        regions.append([cave, cave + len(original)])
    return regions


def _alloc(regions, size, align):
    for r in regions:
        at = -(-r[0] // align) * align
        if at + size <= r[1]:
            r[0] = at + size
            return at
    raise AsmError(f"no caben {size} bytes más en el espacio libre")


# Algoritmo de Sound Clone -> (cadenas del nombre del efecto, original).
CLONE_NAMES = {an.SOUND_CLONE3: (an.CLONE3_NAMES, an.CLONE3_ORIGINAL),
               an.SOUND_CLONE4: (an.CLONE4_NAMES, an.CLONE4_ORIGINAL)}


def _find_names(fw, names):
    """Dirección de len(names) punteros seguidos a esos nombres que ya
    estén en los arreglos de FX1, sin los de Sound Clone ni Screamood/gate
    (que los parches cambian); None si no hay."""
    known = _known_strings(fw)
    if any(n not in known for n in names):
        return None
    owned = set()
    for alg in range(an.FX1_ALGORITHMS):
        if alg not in SOUND_CLONE and alg != an.SCREAMOOD["FX1"]:
            owned.update(an.param_entries(fw, alg))
    want = [known[n] for n in names]
    for at in sorted(owned):
        span = [at + 4 * k for k in range(len(names))]
        if all(a in owned for a in span) and \
                [_u32(fw, a) for a in span] == want:
            return at
    return None


def _find_values(fw, values, regions):
    """Dirección de un arreglo de valores por defecto ya existente que
    empiece con values (FX1 o FX2, sin Sound Clone ni Screamood/gate, que
    los parches cambian), fuera del espacio libre; None si no hay."""
    skip = {FX1: set(SOUND_CLONE) | {an.SCREAMOOD["FX1"]},
            FX2: set(SOUND_CLONE) | {an.SCREAMOOD["FX2"]}}
    want = list(values)
    for block in (FX1, FX2):
        for alg in range(an.FX1_ALGORITHMS):
            if alg in skip[block]:
                continue
            try:
                have = defaults(fw, block, alg)
                base = defaults_addr(fw, block, alg)
            except (AsmError, IndexError, struct.error):
                continue
            for i in range(len(have) - len(want) + 1):
                at = base + 2 * i
                if have[i:i + len(want)] == want and \
                        not any(a <= at < b for a, b in regions):
                    return at
    return None


def name_clone(fw, names, values, effect, algorithm=an.SOUND_CLONE4):
    """name_clones con un solo Sound Clone."""
    return name_clones(fw, [(algorithm, names, values, effect)])


def name_clones(fw, clones):
    """Firmware nuevo con Sound Clone 3 y/o 4 de FX1 y FX2 con nombres,
    valores por defecto y nombre de efecto propios. clones: [(algoritmo,
    nombres, valores, efecto)], 1 a 5 nombres (con menos de 5 se reduce la
    cantidad de parámetros visibles en FX1 y FX2). Requiere install_slot:
    usa el espacio que dejó libre tras los valores por defecto de la
    ranura 90 (y SPARE_CAVE si no alcanza, con el Bazz Fuss); por eso
    todos van en una sola llamada. Los nombres que ya existen en la tabla
    de FX1 se reutilizan, y también los punteros a nombres y los valores
    por defecto iguales de otro algoritmo (_find_names, _find_values). Los nombres de FX2 salen de los de FX1 con
    arm_names.rename(..., fx2_also=(...))."""
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("firmware de entrada inválido: " + "; ".join(problems))
    clone1 = SOUND_CLONE[0]
    algs = [c[0] for c in clones]
    if len(set(algs)) != len(algs):
        raise AsmError("un Sound Clone aparece dos veces")
    for algorithm, names, values, _ in clones:
        if algorithm not in CLONE_NAMES or \
                _u32(fw, FX1_INDEX + 4 * algorithm) != \
                _u32(fw, FX1_INDEX + 4 * clone1) or \
                any(defaults_addr(fw, b, algorithm) !=
                    defaults_addr(fw, b, clone1) for b in (FX1, FX2)):
            raise AsmError(f"FX1/FX2 {algorithm} no comparte las tablas de "
                           "Sound Clone 1 (¿falta install_slot o ya "
                           "parcheado?)")
        if not 1 <= len(names) <= 5 or len(values) != len(names):
            raise AsmError("se esperan 1 a 5 nombres y otros tantos valores")
        an.check_name_list(names)
        _check_values(values)
    regions = _free_regions(fw)
    known = _known_strings(fw)
    writes = []
    for algorithm, names, values, _ in clones:
        n = len(names)
        array = _find_names(fw, names)
        if array is None:
            array = _alloc(regions, 4 * n, 4)
            addrs = []
            for name in names:
                if name not in known:
                    known[name] = _alloc(regions, len(name) + 1, 1)
                    writes.append((known[name], name.encode() + b"\0"))
                addrs.append(known[name])
            writes.append((array, struct.pack(f"<{n}I", *addrs)))
        vals = _find_values(fw, values, regions)
        if vals is None:
            vals = _alloc(regions, 2 * n, 2)
            writes.append((vals, struct.pack(f"<{n}H", *values)))
        writes.append((FX1_INDEX + 4 * algorithm, struct.pack("<I", array)))
        for block in (FX1, FX2):
            table = _u32(fw, DEFAULTS + 4 * block)
            writes.append((table + 4 * algorithm, struct.pack("<I", vals)))
    cave, original = SPARE_CAVE
    if len(regions) > 2 and regions[2][0] != cave:
        writes.insert(0, (cave, bytes(len(original))))  # se usa: sin el
    out = bytearray(fw)                                 # mensaje
    for addr, data in writes:
        o = an.file_offset(fw, addr)
        out[o:o + len(data)] = data
    for algorithm, names, _, effect in clones:
        for block in (FX1, FX2):
            if count(fw, block, algorithm) != 5:
                raise AsmError(f"el algoritmo {algorithm} del bloque {block}"
                               " no tiene 5 parámetros (¿ya parcheado?)")
            out[an.file_offset(fw, COUNTS[block] + algorithm)] = len(names)
        addrs, text = CLONE_NAMES[algorithm]
        for addr in addrs:
            an.replace_text(fw, out, addr, text, effect,
                            f"el nombre de Sound Clone {algorithm - 85}")
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)
