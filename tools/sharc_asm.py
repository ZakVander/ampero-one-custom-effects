#!/usr/bin/env python3
"""Ensamblador mínimo de SHARC (ADSP-214xx), capa 2: archivos fuente.

Sintaxis (una instrucción o directiva por línea):
  ; comentario   // comentario
  etiqueta:                 puede ir sola o delante de una instrucción
  .code DIR                 bloque de instrucciones de 48 bits en DIR
  .data DIR                 bloque de datos de 32 bits en DIR
  .equ NOMBRE, expr         constante
  .word expr, ...           datos enteros (o direcciones)
  .float 0.5, ...           datos en punto flotante (IEEE-754 simple)
  .zero N                   N palabras de datos en cero
  .raw 0x..., ...           palabras de 48 bits tal cual (en .code)
  .include "archivo"        ensambla otro archivo en este punto (ruta
                            relativa al archivo que lo incluye)

Las instrucciones usan la sintaxis de sharc_disasm.py (ver sharc_encode).
En los operandos se pueden usar símbolos, sumas y restas (estado+1) y
números con punto decimal (R1 = 0.5 se convierte en 0x3F000000).
Los símbolos no distinguen mayúsculas y no pueden ser palabras reservadas.

Uso:
  sharc_asm.py fuente.asm [--list]
  sharc_asm.py --roundtrip firmware.bin   (prueba del codificador)
"""

import argparse
import collections
import os
import re
import struct
import sys

import sharc_disasm as sd
import sharc_encode as enc
from sharc_encode import AsmError

Block = collections.namedtuple("Block", "kind addr words")  # code/data/zero
Program = collections.namedtuple("Program", "blocks symbols")
_Stmt = collections.namedtuple("_Stmt", "name line section addr op arg")

_KIND = {"inst": "code", "raw": "code", "word": "data", "float": "data",
         "zero": "zero"}
_SECTION = {"inst": "code", "raw": "code", "word": "data", "float": "data",
            "zero": "data"}

# --- Palabras reservadas y expresiones ---------------------------------------

_KEYWORDS = ("JUMP CALL RTS RTI DB LA CI LR ELSE IF DO UNTIL LCNTR MODIFY "
             "BITREV CJUMP RFRAME NOP IDLE EMUIDLE DM PM LW BIT BY").split()


def _reserved():
    texts = list(sd._ALU.values()) + list(sd._SHIFT.values())
    texts += [" ".join(p) for p in sd._MF.values()]
    texts += [t for t in (sd._mul(op, "", "", "") for op in range(256))
              if not t.startswith("?")]
    texts += sd.COND + sd.TERM + sd.STACK_OPS + list(sd.BOP.values())
    words = set(re.findall(r"[A-Z_][A-Z0-9_]*", " ".join(texts)))
    return words | set(_KEYWORDS) | set(sd._MR.values()) | set(enc._UREG)


RESERVED = _reserved()
_IDENT = re.compile(r"(?<![\w.])([A-Za-z_]\w*)(?![\w.])")
_FLOAT = re.compile(
    r"(?<![\w.])(\d+\.\d*(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+)(?![\w.])")
_N = r"(?:0[xX][0-9A-Fa-f]+|\d+)"
_CHAIN = re.compile(rf"(?<![\w.])({_N}(?:\s*[+-]\s*{_N})+)(?![\w.])")


def _is_register(word):
    return word in enc._UREG or re.fullmatch(r"[RF]\d+", word) is not None


def _with_sign(text, start):
    """Incluye un '-' previo como signo si no es una resta (no lo precede un
    dígito ni ')'): '(-16+2' y 'BY -2' sí; 'R2 - 3' no."""
    k = start
    while k > 0 and text[k - 1] == " ":
        k -= 1
    if k > 0 and text[k - 1] in "+-":
        j = k - 1
        while j > 0 and text[j - 1] == " ":
            j -= 1
        if j == 0 or not (text[j - 1].isdigit() or text[j - 1] == ")"):
            return k - 1, text[k - 1] == "-"
    return start, False


def _sub_floats(text):
    out, pos = [], 0
    for m in _FLOAT.finditer(text):
        start, neg = _with_sign(text, m.start())
        bits = struct.unpack("<I", struct.pack("<f", float(m[1])))[0]
        out += [text[pos:start], f"0x{bits ^ (neg << 31):08X}"]
        pos = m.end()
    return "".join(out) + text[pos:]


def _fold(text):
    """Calcula cadenas de sumas y restas de números ('16+2-1' -> '17')."""
    out, pos = [], 0
    for m in _CHAIN.finditer(text):
        start, neg = _with_sign(text, m.start())
        terms = [(-1 if s == "-" else 1) * int(n, 0)
                 for s, n in re.findall(rf"([+-]?)\s*({_N})", m[1])]
        terms[0] = -terms[0] if neg else terms[0]
        out += [text[pos:start], str(sum(terms))]
        pos = m.end()
    return "".join(out) + text[pos:]


# --- Ensamblador -------------------------------------------------------------

class _Source:
    def __init__(self, name):
        self.name, self.symbols, self.stmts = name, {}, []
        self.section = self.addr = None
        self.line = 0
        self.including = []     # archivos abiertos, para detectar ciclos

    def error(self, msg):
        return AsmError(f"{self.name}:{self.line}: {msg}")

    # Expresiones

    def resolve(self, text):
        """Reemplaza floats y símbolos por números y calcula sumas."""
        def sym(m):
            word = m[1].upper()
            if word in self.symbols:
                return str(self.symbols[word])
            if word not in RESERVED and not _is_register(word):
                raise self.error(f"símbolo no definido: {m[1]}")
            return m[1]
        return _fold(_IDENT.sub(sym, _sub_floats(text)))

    def eval(self, text):
        value = self.resolve(text.strip())
        if not re.fullmatch(rf"[+-]?{_N}", value):
            raise self.error(f"se esperaba un número: {text.strip()}")
        return int(value, 0)

    def define(self, name, value):
        key = name.upper()
        if key in RESERVED or _is_register(key):
            raise self.error(f"nombre reservado: {name}")
        if key in self.symbols:
            raise self.error(f"símbolo duplicado: {name}")
        self.symbols[key] = value

    # Primera pasada: direcciones y símbolos

    def emit(self, op, arg, size=1):
        if self.section is None:
            raise self.error("falta .code o .data antes de esta línea")
        if self.section != _SECTION[op]:
            raise self.error(f"no permitido en .{self.section}")
        self.stmts.append(_Stmt(self.name, self.line, self.section,
                                self.addr, op, arg))
        self.addr += size

    def directive(self, s):
        name, _, rest = s.partition(" ")
        name, rest = name.lower(), rest.strip()
        if name in (".code", ".data"):
            self.section, self.addr = name[1:], self.eval(rest)
        elif name == ".equ":
            sym, _, expr = rest.partition(",")
            self.define(sym.strip(), self.eval(expr))
        elif name in (".word", ".float", ".raw"):
            for item in rest.split(","):
                self.emit(name[1:], item.strip())
        elif name == ".include":
            self.include(rest)
        elif name == ".zero":
            n = self.eval(rest)
            if n <= 0:
                raise self.error(".zero necesita una cantidad positiva")
            self.emit("zero", n, n)
        else:
            raise self.error(f"directiva desconocida: {name}")

    def include(self, arg):
        m = re.fullmatch(r'"([^"]+)"', arg)
        if not m:
            raise self.error('.include necesita una ruta entre comillas')
        path = os.path.normpath(os.path.join(os.path.dirname(self.name),
                                             m[1]))
        if path in self.including or path == os.path.normpath(self.name):
            raise self.error(f"inclusión circular: {m[1]}")
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            raise self.error(f"no se puede leer {m[1]}: {e.strerror}") \
                from None
        outer = self.name, self.line
        self.including.append(os.path.normpath(self.name))
        self.name = path
        self.first_pass(text)
        self.including.pop()
        self.name, self.line = outer

    def first_pass(self, text):
        label_rx = re.compile(r"([A-Za-z_]\w*):(.*)")
        for self.line, raw in enumerate(text.splitlines(), 1):
            s = re.split(r";|//", raw, maxsplit=1)[0].strip()
            m = label_rx.fullmatch(s)
            if m:
                if self.section is None:
                    raise self.error("etiqueta antes de .code o .data")
                self.define(m[1], self.addr)
                s = m[2].strip()
            if s.startswith("."):
                self.directive(s)
            elif s:
                self.emit("inst", s)

    # Segunda pasada: codificación

    def words(self, st):
        if st.op == "inst":
            return [enc.encode(self.resolve(st.arg), st.addr)]
        if st.op == "raw":
            return [enc.num(self.resolve(st.arg), 0, (1 << 48) - 1)]
        if st.op == "word":
            return [enc.num(str(self.eval(st.arg)), -(1 << 31),
                            (1 << 32) - 1) & 0xFFFFFFFF]
        if st.op == "float":
            try:
                return [struct.unpack("<I", struct.pack("<f", float(st.arg)))
                        [0]]
            except (ValueError, OverflowError):
                raise self.error(f"float inválido: {st.arg}") from None
        return [0] * st.arg

    def second_pass(self):
        blocks = []
        for st in self.stmts:
            self.name, self.line = st.name, st.line
            try:
                words = self.words(st)
            except AsmError as e:
                raise e if str(e).startswith(self.name) else self.error(e)
            kind, last = _KIND[st.op], blocks[-1] if blocks else None
            if last and last.kind == kind and \
                    last.addr + len(last.words) == st.addr:
                last.words.extend(words)
            else:
                blocks.append(Block(kind, st.addr, words))
        return blocks


def _check_overlap(blocks, name):
    for space in (("code",), ("data", "zero")):
        spans = sorted((b.addr, b.addr + len(b.words)) for b in blocks
                       if b.kind in space)
        for (a0, a1), (b0, _) in zip(spans, spans[1:]):
            if b0 < a1:
                raise AsmError(f"{name}: bloques solapados en 0x{b0:X} "
                               f"(el anterior empieza en 0x{a0:X})")


def assemble(text, name="<fuente>"):
    """Program con los bloques (code/data/zero) y la tabla de símbolos."""
    src = _Source(name)
    src.first_pass(text)
    blocks = src.second_pass()
    _check_overlap(blocks, name)
    return Program(blocks, dict(src.symbols))


# --- Línea de comandos -------------------------------------------------------

def listing(prog):
    for b in prog.blocks:
        print(f"; {b.kind}: {len(b.words)} palabras en 0x{b.addr:X}")
        for pc, w in enumerate(b.words, b.addr):
            if b.kind == "code":
                print(f"{pc:06X}  {w:012X}  {sd.decode(w, pc)}")
            elif b.kind == "data":
                print(f"{pc:06X}  {w:08X}")


def _roundtrip_cli(path):
    with open(path, "rb") as f:
        total, unknown, exact, fails = enc.roundtrip(f.read())
    print(f"{total} palabras, {unknown} sin decodificar, {exact} idénticas, "
          f"{total - unknown - exact - len(fails)} equivalentes, "
          f"{len(fails)} fallos")
    for pc, w, text, why in fails[:40]:
        print(f"  {pc:06X} {w:012X}  {text}  ->  {why}")
    return 1 if fails else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("source", nargs="?")
    ap.add_argument("--list", action="store_true",
                    help="muestra cada palabra con su desensamblado")
    ap.add_argument("--roundtrip", metavar="FIRMWARE")
    a = ap.parse_args()
    if a.roundtrip:
        sys.exit(_roundtrip_cli(a.roundtrip))
    if not a.source:
        ap.error("falta el archivo fuente")
    with open(a.source, encoding="utf-8") as f:
        try:
            prog = assemble(f.read(), a.source)
        except AsmError as e:
            sys.exit(f"error: {e}")
    if a.list:
        listing(prog)
    for b in prog.blocks:
        print(f"{b.kind:5} 0x{b.addr:06X}  {len(b.words)} palabras")


if __name__ == "__main__":
    main()
