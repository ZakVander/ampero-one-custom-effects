#!/usr/bin/env python3
"""Efectos propios en ranuras normales de FX1 y FX2 (lado del ARM).

Cada efecto (Effect) reemplaza un algoritmo de FX1 y uno de FX2 (pueden
tener números distintos: el Smart Gate es FX1 9 y FX2 31). install()
cambia, para todos a la vez:

- Cantidad de parámetros: un byte por algoritmo (COUNTS, FX1 y FX2).
- Nombres de FX1: el índice por algoritmo (FX1_INDEX) apunta a un arreglo
  nuevo de punteros a cadenas; las cadenas que ya están en la tabla de FX1
  se reutilizan.
- Nombres de FX2 (su tabla está en la DTCM comprimida): el caso FX2 de
  GetParaName (beq en 0x176FA) salta a una rutina que, para los algoritmos
  de FX2 de los efectos, devuelve el nombre de su algoritmo de FX1.
- Valores por defecto: arreglos nuevos (FX1 y FX2).
- Interruptores: GetParaMaxVal (entradas de FX1 0x16DBA y FX2 0x17036)
  devuelve 1 para ellos, y el texto del valor (FX1 0x17D80, FX2 0x180C8)
  sigue el camino de los interruptores de fábrica (Fat y Air de
  Screamood): "Off"/"On".
- Nombre del efecto: las tablas de nombres de efectos están en la DTCM y
  algunas cadenas se comparten con el bloque NR ("Smart Gate", "Custom
  Gate"), así que no se editan: el caso FX1 (0x15C38) y FX2 (0x15CFA) de
  FUN_00015a68, la única que lee esas tablas, salta a una rutina que
  devuelve el nombre propio.
- Vínculos (SyncTab): se comprueba que los de los parámetros nuevos sean 0.

Todo lo nuevo (arreglos, cadenas y rutinas) va en los mensajes de aserción
de las funciones de algorithmParaNameConstData.c (ruta del archivo y
textos de las condiciones), que solo se pasan al manejador de aserciones
(FUN_00042884), una pantalla de error fatal. Antes de escribir se verifica
que todos los bytes a cambiar sean los del firmware V3.1.
"""

import collections
import struct

import arm_names as an
import arm_params as ap
import fwtool
import sharc_patch as patch
from sharc_encode import AsmError

Effect = collections.namedtuple(
    "Effect", "name fx1 fx2 params defaults switches")

FX1, FX2 = ap.FX1, ap.FX2
PARAM_MAX = 15                  # el ARM tiene lugar para 15 por bloque

# Mensajes de aserción de algorithmParaNameConstData.c: ruta y textos de
# las condiciones, en el orden en que aparecen tras cada función.
PATH = b"..\\..\\Drivers\\audio\\algorithmParaNameConstData.c"
MESSAGES = (PATH, b"algorType < MAX_ALGOR_NUM",
            b"algor < algorithmParaAlgorCun[algorType]",
            b"ParaNum <= GetPareNum(algorType, algor)")

# Entradas desviadas: (dirección, bytes originales). Las de GetParaMaxVal
# y del texto del valor empiezan con "push {r3-r7,lr}; mov rX,r1".
MAXVAL = {FX1: (0x16DBA, bytes.fromhex("f8b50c46")),
          FX2: (0x17036, bytes.fromhex("f8b50c46"))}
TEXT = {FX1: (0x17D80, bytes.fromhex("f8b50d46")),
        FX2: (0x180C8, bytes.fromhex("f8b50d46"))}
# Camino de los interruptores en el texto del valor: "movs r0,#0; uxtb
# r1,r4; b ..." (lista de textos 0, "Off"/"On", con el valor en r4).
TEXT_SWITCH = {FX1: (0x17FE4, bytes.fromhex("0020e1b2")),
               FX2: (0x1832A, bytes.fromhex("0020e1b2"))}
# Nombre del efecto, algoritmo < 86: "ldr r0,=tabla; ldr.w r0,[r0,r1,lsl
# #2]; pop {r4,pc}", con la tabla de la DTCM en el literal.
EFFECT_NAME = {FX1: (0x15C38, bytes.fromhex("154850f8210010bd"), 0x2000627C),
               FX2: (0x15CFA, bytes.fromhex("164850f8210010bd"), 0x20006AF0)}
# Tablas de punteros a los vínculos (SyncTab), en la DTCM.
SYNC_TABLES = {FX1: 0x200080D8, FX2: 0x200083B0}


# --- Ensamblador Thumb mínimo ---------------------------------------------

class Thumb:
    """Código Thumb en una dirección fija, con etiquetas y literales."""

    def __init__(self, at):
        self.at, self.code, self.labels = at, bytearray(), {}
        self.fixups, self.literals = [], []

    def pc(self):
        return self.at + len(self.code)

    def h(self, *halfwords):
        for v in halfwords:
            self.code += struct.pack("<H", v)

    def raw(self, data):
        self.code += data

    def label(self, name):
        self.labels[name] = self.pc()

    def cmp(self, reg, imm):
        if not 0 <= imm <= 255:
            raise AsmError(f"cmp fuera de rango: {imm}")
        self.h(0x2800 | reg << 8 | imm)

    def bcond(self, cond, label):
        self.fixups.append(("bcond", len(self.code), cond, label))
        self.h(0)

    def b(self, label):
        self.fixups.append(("b", len(self.code), 0, label))
        self.h(0)

    def b_w(self, target):
        self.code += ap._thumb_b_w(self.pc(), target)

    def ldr_r0(self, value):
        """ldr r0,=value (el literal va al final)."""
        self.fixups.append(("ldr", len(self.code), 0, value))
        self.h(0)

    def assemble(self):
        while len(self.code) % 4:
            self.h(0xBF00)                       # nop
        pool, values = self.pc(), []
        for kind, pos, cond, arg in self.fixups:
            at = self.at + pos
            if kind == "ldr":
                if arg not in values:
                    values.append(arg)
                lit = pool + 4 * values.index(arg)
                code = an._ldr_literal(at, lit)
            elif kind == "bcond":
                code = an._thumb_branch(cond, at, self.labels[arg])
            else:
                code = an._branch(at, self.labels[arg])
            self.code[pos:pos + 2] = code
        for v in values:
            self.code += struct.pack("<I", v)
        return bytes(self.code)


EQ, NE = an.EQ, an.NE
R0, R1, R2, R3 = 0, 1, 2, 3


# --- Espacio ----------------------------------------------------------------

def _blob1(fw):
    _, off, size = fwtool.sections(fw)[0]
    sec = fw[off:off + size]
    w2 = fwtool.u32(sec, 4)
    return sec[0x1C:0x1C + w2]


def caves(fw):
    """Tramos libres [inicio, fin) en la ITCM: los mensajes de aserción de
    algorithmParaNameConstData.c, cada uno hasta el siguiente múltiplo de
    4 (con relleno de ceros), unidos cuando son seguidos."""
    blob = _blob1(fw)
    spans = []
    for msg in MESSAGES:
        at = blob.find(msg + b"\0")
        while at >= 0:
            end = at + len(msg) + 1
            pad = -end % 4
            if blob[end:end + pad] == bytes(pad):
                spans.append([at, end + pad])
            at = blob.find(msg + b"\0", at + 1)
    spans.sort()
    merged = []
    for s, e in spans:
        if merged and merged[-1][1] == s:
            merged[-1][1] = e
        else:
            merged.append([s, e])
    return merged


class Space:
    """Reparte los tramos libres (direcciones de la ITCM)."""

    def __init__(self, regions):
        self.regions = sorted(([s, e] for s, e in regions),
                              key=lambda r: r[0])

    def alloc(self, size, align=1, best=True, near=None):
        """Dirección de size bytes; con best, en el tramo más chico que
        alcance (así quedan los grandes para las rutinas). near: (desde,
        hasta) en que tiene que quedar todo el bloque."""
        fits = []
        for r in self.regions:
            at = -(-r[0] // align) * align
            if near is not None:
                at = max(at, -(-near[0] // align) * align)
                if at + size > near[1]:
                    continue
            if at + size <= r[1]:
                fits.append((r[1] - r[0], at, r))
        if not fits:
            raise AsmError(f"no caben {size} bytes más en el espacio libre")
        _, at, r = min(fits, key=lambda f: f[0]) if best else fits[0]
        if at + size < r[1]:           # lo que sobra a cada lado queda libre
            self.regions.append([at + size, r[1]])
        r[1] = at
        return at

    def largest(self):
        return max(e - s for s, e in self.regions)


# --- Rutinas ----------------------------------------------------------------

def fx2_names_stub(at, pairs):
    """Caso FX2 de GetParaName (r1 = algoritmo, r2 = parámetro): para cada
    (algoritmo de FX2, de FX1) devuelve FX1_INDEX[fx1][r2]; si no, el
    camino original (0x17700)."""
    t = Thumb(at)
    for k, (a2, a1) in enumerate(pairs):
        t.cmp(R1, a2)
        if a1 == a2:
            t.bcond(EQ, "lookup")
        else:
            t.bcond(NE, f"n{k}")
            t.h(0x2100 | a1)                     # movs r1,#fx1
            t.b("lookup")
            t.label(f"n{k}")
    t.b_w(an.FX2_PATH)
    t.label("lookup")
    t.ldr_r0(an.FX1_INDEX)
    t.raw(bytes.fromhex("50f82100"))             # ldr.w r0,[r0,r1,lsl #2]
    t.raw(bytes.fromhex("50f82200"))             # ldr.w r0,[r0,r2,lsl #2]
    t.h(0x4770)                                  # bx lr
    return t.assemble()


def _switch_test(t, switches, hit):
    """r1 = algoritmo, r2 = parámetro: salta a hit si es un interruptor."""
    for k, (alg, params) in enumerate(sorted(switches.items())):
        t.cmp(R1, alg)
        t.bcond(NE, f"s{k}")
        for p in params:
            t.cmp(R2, p)
            t.bcond(EQ, hit)
        t.label(f"s{k}")


def maxval_stub(at, block, switches):
    """GetParaMaxVal: 1 para los interruptores; si no, la entrada
    original."""
    entry, original = MAXVAL[block]
    t = Thumb(at)
    _switch_test(t, switches, "one")
    t.raw(original)
    t.b_w(entry + 4)
    t.label("one")
    t.h(0x2001, 0x4770)                          # movs r0,#1 ; bx lr
    return t.assemble()


def text_stub(at, block, switches):
    """Texto del valor: "Off"/"On" para los interruptores (el camino de
    Fat y Air de Screamood, con el valor en r4); si no, la entrada
    original."""
    entry, original = TEXT[block]
    t = Thumb(at)
    _switch_test(t, switches, "sw")
    t.raw(original)
    t.b_w(entry + 4)
    t.label("sw")
    t.raw(original[:2])                          # push {r3-r7,lr}
    t.h(0x461C)                                  # mov r4,r3
    t.b_w(TEXT_SWITCH[block][0])
    return t.assemble()


def effect_name_stub(at, block, names):
    """Nombre del efecto, algoritmo < 86 (r1): el propio para los
    algoritmos de names ({algoritmo: dirección de la cadena}); si no, la
    tabla de la DTCM. Vuelve con pop {r4,pc}, como el original."""
    _, _, table = EFFECT_NAME[block]
    t = Thumb(at)
    algs = sorted(names)
    for k, alg in enumerate(algs):
        t.cmp(R1, alg)
        t.bcond(EQ, f"e{k}")
    t.ldr_r0(table)
    t.raw(bytes.fromhex("50f82100"))             # ldr.w r0,[r0,r1,lsl #2]
    t.h(0xBD10)                                  # pop {r4,pc}
    for k, alg in enumerate(algs):
        t.label(f"e{k}")
        t.ldr_r0(names[alg])
        t.h(0xBD10)
    return t.assemble()


# --- Instalación ------------------------------------------------------------

def _check_effects(fw, effects):
    for block, key in ((FX1, "fx1"), (FX2, "fx2")):
        algs = [getattr(e, key) for e in effects]
        if len(set(algs)) != len(algs):
            raise AsmError("dos efectos usan la misma ranura")
        for alg in algs:
            if not 0 <= alg < 86:
                raise AsmError(f"ranura {alg}: solo algoritmos < 86 (no "
                               "Sound Clone)")
    for e in effects:
        n = len(e.params)
        if not 1 <= n <= PARAM_MAX or len(e.defaults) != n:
            raise AsmError(f"{e.name}: 1 a {PARAM_MAX} parámetros y otros "
                           "tantos valores")
        an.check_name_list(e.params)
        ap._check_values(e.defaults)
        if any(not 0 <= p < n for p in e.switches):
            raise AsmError(f"{e.name}: interruptor fuera de rango")
        if not e.name or len(e.name) > 15 or not e.name.isascii() or \
                not e.name.isprintable():
            raise AsmError(f"nombre de efecto inválido: {e.name!r}")


def _dtcm(fw, addr):
    """(base, datos) de la región descomprimida de la DTCM con addr."""
    _, off, size = fwtool.sections(fw)[0]
    sec = fw[off:off + size]
    w2, w4 = fwtool.u32(sec, 4), fwtool.u32(sec, 12)
    blob1, blob2 = sec[0x1C:0x1C + w2], sec[0x1C + w2:0x1C + w2 + w4]
    for src, dst, n, fn in fwtool.find_region_table(blob1):
        if fn == fwtool.SCATTER_DECOMPRESS and dst <= addr < dst + n:
            data, _ = fwtool.armlink_decompress(blob2,
                                                src - fwtool.BLOB2_BASE, n)
            return dst, data
    raise AsmError(f"no se encontró la región de la DTCM de 0x{addr:X}")


def sync_links(fw, block, alg, n):
    """Los n bytes de vínculos (SyncTab) del algoritmo."""
    table = SYNC_TABLES[block]
    base, data = _dtcm(fw, table)
    ptr = fwtool.u32(data, table - base + 4 * alg)
    o = an.file_offset(fw, ptr)
    return fw[o:o + n]


def install(fw, effects):
    """Firmware nuevo con los efectos (lista de Effect) en sus ranuras."""
    problems = patch.check_firmware(fw)
    if problems:
        raise AsmError("firmware de entrada inválido: " + "; ".join(problems))
    _check_effects(fw, effects)
    for addr, original in [MAXVAL[b] for b in (FX1, FX2)] + \
            [TEXT[b] for b in (FX1, FX2)] + \
            [TEXT_SWITCH[b] for b in (FX1, FX2)] + \
            [EFFECT_NAME[b][:2] for b in (FX1, FX2)] + \
            [(an.FX2_BRANCH, an.FX2_BRANCH_ORIGINAL),
             (an.FX2_PATH, an.FX2_PATH_ORIGINAL)]:
        an._expect(fw, addr, original, f"el código en 0x{addr:X}")
    for block in (FX1, FX2):
        hook, _, table = EFFECT_NAME[block]
        lit = ((hook + 4) & ~3) + 4 * fw[an.file_offset(fw, hook)]
        if an._u32(fw, lit) != table:
            raise AsmError("la tabla de nombres de efectos no es la esperada")
    for e in effects:
        for block, alg in ((FX1, e.fx1), (FX2, e.fx2)):
            if any(sync_links(fw, block, alg, len(e.params))):
                raise AsmError(f"{e.name}: la ranura {alg} del bloque {block}"
                               " tiene parámetros vinculados")
    regions = caves(fw)
    space = Space(regions)
    writes = []

    def put(data, align=1):
        at = space.alloc(len(data), align)
        writes.append((at, data))
        return at

    # Rutinas primero (necesitan tramos largos y seguidos). Su tamaño no
    # depende de la dirección: se arman una vez para medir.
    switches = {FX1: {}, FX2: {}}
    for e in effects:
        if e.switches:
            switches[FX1][e.fx1] = tuple(e.switches)
            switches[FX2][e.fx2] = tuple(e.switches)
    pairs = [(e.fx2, e.fx1) for e in effects]
    # El beq del caso FX2 alcanza de -256 a +254 bytes.
    stubs = [(lambda at: fx2_names_stub(at, pairs), an.FX2_BRANCH, "beq",
              (an.FX2_BRANCH + 4 - 256, an.FX2_BRANCH + 4 + 254))]
    for block in (FX1, FX2):
        if switches[block]:
            stubs.append((lambda at, b=block: maxval_stub(at, b, switches[b]),
                          MAXVAL[block][0], "b.w", None))
            stubs.append((lambda at, b=block: text_stub(at, b, switches[b]),
                          TEXT[block][0], "b.w", None))
    # Los nombres de los efectos se conocen después: se reserva el lugar.
    name_stub_size = len(effect_name_stub(
        0, FX1, {e.fx1: k + 1 for k, e in enumerate(effects)}))
    stub_at = []
    for make, hook, kind, near in stubs:
        size = len(make(hook & ~3))
        at = space.alloc(size, 4, near=near)
        code = make(at)
        if len(code) != size:
            raise AsmError(f"la rutina de 0x{hook:X} cambió de tamaño")
        writes.append((at, code))
        stub_at.append((hook, kind, at))
    name_at = {b: space.alloc(name_stub_size, 4) for b in (FX1, FX2)}
    # Cadenas: nombres de parámetros (reutilizando los de FX1) y de los
    # efectos.
    known = ap._known_strings(fw)
    for e in effects:
        for p in e.params:
            if p not in known:
                known[p] = put(p.encode() + b"\0")
    effect_str = {e.name: put(e.name.encode() + b"\0") for e in effects}
    for block in (FX1, FX2):
        algs = {getattr(e, "fx1" if block == FX1 else "fx2"):
                effect_str[e.name] for e in effects}
        stub = effect_name_stub(name_at[block], block, algs)
        if len(stub) != name_stub_size:
            raise AsmError("la rutina del nombre del efecto cambió de tamaño")
        writes.append((name_at[block], stub))
    # Arreglos de nombres (FX1) y de valores por defecto (FX1 y FX2).
    out = bytearray(fw)
    for e in effects:
        n = len(e.params)
        array = put(struct.pack(f"<{n}I", *(known[p] for p in e.params)), 4)
        ap._put32(out, fw, an.FX1_INDEX + 4 * e.fx1, array)
        values = put(struct.pack(f"<{n}H", *e.defaults), 2)
        for block, alg in ((FX1, e.fx1), (FX2, e.fx2)):
            table = ap._u32(fw, ap.DEFAULTS + 4 * block)
            ap._put32(out, fw, table + 4 * alg, values)
            out[an.file_offset(fw, ap.COUNTS[block] + alg)] = n
    # Todo el espacio usado empieza en cero (sin restos de los mensajes).
    for s, e_ in regions:
        o = an.file_offset(fw, s)
        out[o:o + e_ - s] = bytes(e_ - s)
    spans = sorted((at, at + len(d)) for at, d in writes)
    if any(b0 < a1 for (_, a1), (b0, _) in zip(spans, spans[1:])):
        raise AsmError("dos escrituras se pisan")
    for at, data in writes:
        o = an.file_offset(fw, at)
        out[o:o + len(data)] = data
    # Desvíos.
    for hook, kind, at in stub_at:
        o = an.file_offset(fw, hook)
        if kind == "beq":
            out[o:o + 2] = an._thumb_branch(EQ, hook, at)
        else:
            out[o:o + 4] = ap._thumb_b_w(hook, at)
    for block in (FX1, FX2):
        hook = EFFECT_NAME[block][0]
        o = an.file_offset(fw, hook)
        out[o:o + 6] = ap._thumb_b_w(hook, name_at[block]) + \
            struct.pack("<H", 0xBF00)
    out[patch.CHECKSUM_OFFSET] = patch.checksum(out)
    return bytes(out)
