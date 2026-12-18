#!/usr/bin/env python3
"""Modelo de tiempo real del Bazz Fuss en float32 para el SHARC (fase 3).

Es la especificación del módulo ensamblado: cada operación de float se
redondea como el SHARC (sharc_float), en el orden en que la ejecutará el
ensamblador, así que el módulo en el simulador tiene que dar exactamente
estos valores.

Diferencias con el modelo float64 (bazz_fuss_model), todas medidas en
tools/bazz_rt_study.py y documentadas en effects/bazz-fuss/modelo.md:
- Sobremuestreo 16x con cuatro medias bandas en cascada (sharc_halfband).
- En lugar de Newton, una tabla g(u′, t) -> (i1, V_C) de 5 KB: Hermite en
  u′ = u − β·(t − t_op) con las derivadas exactas y lineal en t. El corte
  β deja quieta la franja empinada donde V_C cruza el recorte, así que dos
  puntos en t alcanzan. El reposo cae en un nodo. i1 = I_B − I_D es la
  corriente de C1.
- El estado de los capacitores se guarda como desviación respecto del
  reposo (d1, d2): en float32, h1 ≈ 3 no puede acumular incrementos de
  1e-7; una desviación cercana a cero sí.
- Las perillas llegan como enteros de 0 a 255: la ganancia sale de una
  tabla de 256 valores (sin exp2 en el módulo) y el volumen es lineal.
"""

import math
import struct

import bazz_fuss_model as bm
import sharc_halfband as hb
from sharc_sim import sharc_float as f32

FS = 44100
OS = 16
FSI = FS * OS
PARAM_MAX = 255
PARAM_NAMES = ("gain", "volume")     # perillas Gain y VOL del Sound Clone

STAGES = [hb.halfband_taps(115, 8.2), hb.halfband_taps(23, 7.86),
          hb.halfband_taps(15, 7.2), hb.halfband_taps(15, 7.86)]

# Tabla en escala logarítmica alrededor del reposo: con d = u′ − u_c,
# z = |d| + BIAS y las celdas salen de los bits de z en float32 (exponente y
# los 2 primeros bits de la mantisa: 4 celdas por octava). Celdas de 0.24 mV
# junto al reposo y de ~19 % de |d| lejos; cada lado (d < 0, d >= 0) tiene
# sus filas. |d| se recorta a D_MAX. Con A hasta 5, |d| llega a ~8 V
# (2N3904): D_MAX de 10 V; 4 celdas por octava para que entren las tablas
# de los interruptores; BIAS de ~1 mV por la rodilla del 2N3904 (n_f = 1).
CELL_SHIFT = 21                      # 23 − log2(celdas por octava)
BIAS = 2.0 ** -10                    # [V]
D_MAX = 10.0                         # [V]
NT = 2                               # puntos en t: t0 y t_op
T_STEP = 60e-6                       # [A]
T_REST_INDEX = 1

# Interruptores (parámetros 2 y 3 de Sound Clone 2, con máximo 1 en el ARM:
# llegan como 0 o 1): posición = R1 + 2·transistor, cada bit = (p != 0). Cada posición
# tiene su circuito y su tabla (con T_STEP a escala de su corriente de
# reposo); las 4 van en la SDRAM de la casilla como nodos (kconst y
# REC_WORDS por nodo) y la elegida se expande a la zona interna (kconst y
# filas): kconst al elegir y ROWS_PER_PAIR filas por par de cada bloque,
# con la salida en silencio; al terminar, estado en cero. La zona interna
# arranca vacía (posición −1): el primer bloque ya copia.
R1_OPTIONS = ((10e3, 60e-6), (100e3, 6e-6))     # (R1 [ohm], T_STEP [A])
TRANSISTORS = ("MPSA13", "2N3904")
POSITIONS = 4
ROWS_SHIFT = 1
ROWS_PER_PAIR = 1 << ROWS_SHIFT


def f32_bits(v):
    return struct.unpack("<I", struct.pack("<f", v))[0]


def bits_f32(b):
    return struct.unpack("<f", struct.pack("<I", b))[0]


def gain_table():
    """A·VOLTS_PER_UNIT para cada valor de la perilla (unidades -> V)."""
    return [f32(bm.VOLTS_PER_UNIT * bm.gain_from_knob(100.0 * p / PARAM_MAX))
            for p in range(PARAM_MAX + 1)]


def position(params):
    """Posición de los interruptores (0-3) a partir de las perillas."""
    bits = [1 if len(params) > i and params[i] else 0 for i in (2, 3)]
    return bits[0] + 2 * bits[1]


def variant_circuit(pos):
    """(circuito, T_STEP, transistor) de una posición."""
    r1, t_step = R1_OPTIONS[pos & 1]
    return bm.Circuit(r1=r1), t_step, TRANSISTORS[pos >> 1]


def variant_tables():
    """Las tablas de las 4 posiciones."""
    out = []
    for pos in range(POSITIONS):
        circuit, t_step, name = variant_circuit(pos)
        out.append(Table(circuit=circuit, t_step=t_step, device=bm.load_device(
            bm.device_params_path(name))))
    return out


def rest_t(m):
    """t en reposo (C2 cargado a −V_C, sin corriente)."""
    return m.ckt.vcc / m.ckt.r1 + m.k2 * m.g2 * m.vc


def shear(m, vb, vc):
    """β tal que V_C no cambia a lo largo de u = u′ + β·(t − t_op): la
    franja empinada de la transición queda quieta en (u′, t) y la
    interpolación en t es casi plana."""
    _, (d_ib, d_ic, d_id) = bm.currents(m.dev, vb, vc)
    j11 = d_ib[0] - d_id[0] + m.g1
    j21 = d_id[0] + d_ic[0]
    return j11 / (m.g1 * j21)


REC_WORDS = 9                        # nodo: Y de las 4 curvas, D y du


def cubic32(y0, d0, y1, d1, du):
    """(c3, c2, c1, c0) del Hermite cúbico en x ∈ [0, 1], en float32 y en
    el orden de expand_row de bz_core.inc."""
    m0, m1 = f32(du * d0), f32(du * d1)
    a = f32(y0 - y1)
    c3 = f32(f32(f32(a + a) + m0) + m1)
    b = f32(y1 - y0)
    c2 = f32(f32(f32(f32(b + b) + b) - f32(m0 + m0)) - m1)
    return c3, c2, m0, y0


def expand_rows(recs):
    """Filas (16 palabras) de un lado a partir de sus nodos: la fila k usa
    los nodos k y k + 1 y el du del nodo k."""
    rows = []
    for k in range(len(recs) - 1):
        (y0, d0, du), (y1, d1, _) = recs[k], recs[k + 1]
        rows.append([cubic32(y0[c], d0[c], y1[c], d1[c], du)
                     for c in range(4)])
    return rows


class Table:
    """Tabla del circuito en u′ = u − β·(t − t_op) (corte que deja quieta la
    franja empinada) y 2 puntos en t (t0, t_op). En cada nodo se resuelve el
    circuito: p = 2·i1/g1 y q = g2·(V_C − V_C,op) con sus derivadas. Se
    guardan los nodos (recs: valor y derivada en float32 de p(t0), p(t_op),
    q(t0) y q(t_op), y el ancho du de la celda que empieza en el nodo) y de
    ellos salen, por celda, los Hermite cúbicos en x como (c3, c2, c1, c0):
    16 palabras (expand_rows, lo mismo que hace el DSP al copiar). Celdas
    logarítmicas en d = u′ − u_c (ver CELL_SHIFT); al final de cada lado,
    una celda de relleno constante para |d| = D_MAX (nodo final repetido,
    du = 0)."""

    def __init__(self, fs=FSI, circuit=None, t_step=T_STEP, device=None,
                 bias=BIAS, d_max=D_MAX):
        self.circuit = circuit or bm.Circuit()
        self.t_step = t_step
        self.bias, self.d_max = bias, d_max
        self.device = device
        m = bm.BazzFuss(fs, device=device, circuit=self.circuit)
        self.g1, self.gc = m.g1, m.gc
        self.u_op, self.t_op = m.vb, rest_t(m)
        self.beta = shear(m, m.vb, m.vc)
        self.scale = (2.0 / m.g1, m.g2)
        self.vc_op = m.vc
        self.uc = f32(self.u_op)
        self.bb = f32_bits(bias)
        self.ncell = (f32_bits(f32(d_max + bias)) - self.bb) >> CELL_SHIFT
        self.zmax = bits_f32(self.bb + (self.ncell << CELL_SHIFT))
        zs = [bits_f32(self.bb + (k << CELL_SHIFT))
              for k in range(self.ncell + 1)]
        t0 = self.t_op - T_REST_INDEX * t_step
        self.sides, self.recs = {}, {}
        for sgn in (1, -1):
            us = [self.uc + sgn * (z - bias) for z in zs]
            nodes = [[self._node(m, uu + self.beta * (j - T_REST_INDEX) *
                                 t_step, t0 + j * t_step) for j in range(NT)]
                     for uu in us]
            recs = []
            for k, nd in enumerate(nodes):
                du = f32(us[k + 1] - us[k]) if k < self.ncell else 0.0
                recs.append(([f32(nd[j][g]) for g in (0, 2)
                              for j in range(NT)],
                             [f32(nd[j][g + 1]) for g in (0, 2)
                              for j in range(NT)], du))
            recs.append(recs[-1])
            self.recs[sgn] = recs
            self.sides[sgn] = expand_rows(recs)

    def _node(self, m, u, t):
        """(p, dp/du, q, dq/du) en (u, t), float64."""
        vb, vc, _ = bm.solve(m.dev, u * self.g1, t, self.g1, self.gc,
                             1.0, 1.2)
        (ib, _, i_d), (d_ib, d_ic, d_id) = bm.currents(m.dev, vb, vc)
        j11 = d_ib[0] - d_id[0] + self.g1
        j12 = d_ib[1] - d_id[1]
        j21 = d_id[0] + d_ic[0]
        j22 = d_id[1] + d_ic[1] + self.gc
        det = j11 * j22 - j12 * j21
        dvb, dvc = self.g1 * j22 / det, -self.g1 * j21 / det
        di1 = (d_ib[0] - d_id[0]) * dvb + j12 * dvc
        sp, sq = self.scale
        return (sp * (ib - i_d), sp * di1, sq * (vc - self.vc_op), sq * dvc)

    def cell(self, d):
        """(lado, k, x) de d con las operaciones del SHARC."""
        z = min(f32(abs(d) + self.bias), self.zmax)
        r = f32_bits(z) - self.bb
        x = f32(float(r & ((1 << CELL_SHIFT) - 1)) * 2.0 ** -CELL_SHIFT)
        return (-1 if d < 0.0 else 1), r >> CELL_SHIFT, x

    def lookup(self, d, w):
        """(p, q) en d y w ∈ [0, 1] (0: t0, 1: t_op): Horner en cada punto
        de t y lineal en t."""
        side, k, x = self.cell(d)
        v = []
        for c3, c2, c1, c0 in self.sides[side][k]:
            h = f32(f32(c3 * x) + c2)
            h = f32(f32(h * x) + c1)
            v.append(f32(f32(h * x) + c0))
        return [f32(v[0] + f32(w * f32(v[1] - v[0]))),
                f32(v[2] + f32(w * f32(v[3] - v[2])))]


def _rest_d(table):
    """d de reposo de la tabla (p = 0 con w = 1): bisección en float32,
    así el efecto arranca casi en silencio exacto."""
    lo, hi = -0.01, 0.01
    for _ in range(60):
        mid = f32(0.5 * (lo + hi))
        if table.lookup(mid, 1.0)[0] > 0.0:
            hi = mid
        else:
            lo = mid
    return lo


class SharcBazz:
    """El efecto completo: perillas, 16x, circuito por tabla, salida.

    Estado en forma de desviación del reposo, reducido a dos variables:
    e = d1 + i1p/g1 (C1) y s2 = g2·d2 + i2p (C2), con d1, d2 las
    desviaciones de los capacitores e i1p, i2p sus corrientes del paso
    anterior (compañeros trapezoidales). Entonces
      d = u′ − u_c = (A·Vi + cd − e) + k2·β·s2,   w = 1 − (k2/Δt)·s2,
      r = q + s2,   V_A = Rp·k2·r,   s2 ← k2·(g2·Rp − 1)·r − q,
      e ← e + p,
    con (p, q) de la tabla."""

    def __init__(self, table=None, tables=None, loaded=True):
        if tables is None:
            tables = [table] * POSITIONS if table else variant_tables()
        self.tables = tables
        self.gains = gain_table()
        self.vol_k = f32(bm.OUTPUT_TRIM / (PARAM_MAX * bm.VOLTS_PER_UNIT))
        self._consts = {}
        self.nrows = tables[0].ncell + 1
        if any(t.ncell != tables[0].ncell for t in tables):
            raise ValueError("las tablas de las posiciones difieren en tamaño")
        self.rows_left = 0
        self.pos = 0 if loaded else -1
        self._use(0)
        self.reset()

    def consts(self, pos):
        """(cd, kb, kw, cA, cB) de una posición."""
        t = self.tables[pos]
        if id(t) not in self._consts:
            m = bm.BazzFuss(FSI, device=t.device, circuit=t.circuit)
            rp = m.ckt.rp
            self._consts[id(t)] = (_rest_d(t), f32(t.beta * m.k2),
                                   f32(m.k2 / t.t_step), f32(rp * m.k2),
                                   f32(m.k2 * (m.g2 * rp - 1.0)))
        return self._consts[id(t)]

    def _use(self, pos):
        self.table = self.tables[pos]
        self.cd, self.kb, self.kw, self.ca, self.cb = self.consts(pos)

    def reset(self):
        self.e = self.s2 = 0.0
        self.cascade = hb.Cascade(STAGES)

    def step(self, vin):
        """Una muestra interna; vin = A·Vi [V]. Devuelve V_A [V]."""
        d = f32(f32(f32(vin + self.cd) - self.e) + f32(self.kb * self.s2))
        w = max(min(f32(1.0 - f32(self.kw * self.s2)), 1.0), 0.0)
        p, q = self.table.lookup(d, w)
        r = f32(q + self.s2)
        va = f32(self.ca * r)
        self.s2 = f32(f32(self.cb * r) - q)
        self.e = f32(self.e + p)
        return va

    def process(self, x, params):
        """x en unidades de la Ampero (un bloque, una muestra por par);
        params = (gain, volume[, R1, transistor]) de 0 a 255."""
        pos = position(params)
        if pos != self.pos:
            self.pos, self.rows_left = pos, 2 * self.nrows
        if self.rows_left:
            self.rows_left -= min(self.rows_left, ROWS_PER_PAIR * len(x))
            if not self.rows_left:
                self._use(pos)
                self.reset()
            return [0.0] * len(x)
        a = self.gains[params[0]]
        out_k = f32(float(params[1]) * self.vol_k)
        out = []
        for v in x:
            block = [self.step(f32(a * s)) for s in self.cascade.up(v)]
            out.append(f32(out_k * self.cascade.down(block)))
        return out


class ReferenceBazz:
    """El mismo efecto en float64 con Newton (para M9): mismos filtros y
    mismas perillas, sin tabla ni float32."""

    def __init__(self, circuit=None, device=None):
        self.circuit = bm.BazzFuss(FSI, device=device,
                                   circuit=circuit or bm.Circuit())
        self.cascade = hb.Cascade(STAGES, exact=True)

    def process(self, x, params):
        a = bm.VOLTS_PER_UNIT * bm.gain_from_knob(100.0 * params[0] /
                                                  PARAM_MAX)
        out_k = params[1] * bm.OUTPUT_TRIM / (PARAM_MAX * bm.VOLTS_PER_UNIT)
        return [out_k * self.cascade.down(
            [self.circuit.step(a * s) for s in self.cascade.up(v)])
            for v in x]


def cost_estimate():
    """Multiplicaciones y sumas de los filtros por muestra de 44.1 kHz."""
    pairs = [len(hb.halfband_phases(t, 1.0)[0]) for t in STAGES]
    up = sum((p + 1) * 2 ** k for k, p in enumerate(pairs))
    return {"pares por etapa": pairs, "mac subir": up, "mac bajar": up}


# --- Datos para el ensamblador (effects/bazz-fuss/bz_data.inc) ----------

ROW_WORDS = 16                       # 4 cúbicas (c3, c2, c1, c0)


def _f(v):
    return repr(float(v))


def _floats(label, values, per_line=4):
    lines = [f"{label}:"] if label else []
    for k in range(0, len(values), per_line):
        lines.append("        .float " +
                     ", ".join(_f(v) for v in values[k:k + per_line]))
    return lines


def _halfband_equates():
    eq = []
    for k, taps in enumerate(STAGES):
        c, _, lag = hb.halfband_phases(taps, 1.0)
        n = len(c)
        eq += [(f"HB{k}_N", n), (f"HB{k}_M", 2 * n), (f"HB{k}_LAG", lag),
               (f"HB{k}_BUF", 4 * n), (f"HB{k}_LA", lag + 1),
               (f"HB{k}_ABUF", 2 * (lag + 1))]
    return eq


KCONST = ("cd", "kb", "kw", "1", "0", "bias", "zmax", "bits(bias)",
          "máscara", "−CELL_SHIFT", "cA", "cB", "k_vol")


def kconst_words(fx, pos):
    """kconst de una posición, en el orden de KCONST (float o entero)."""
    t = fx.tables[pos]
    cd, kb, kw, ca, cb = fx.consts(pos)
    return ([cd, kb, kw, 1.0, 0.0, t.bias, t.zmax] +
            [t.bb, (1 << CELL_SHIFT) - 1, -CELL_SHIFT] + [ca, cb, fx.vol_k])


def _variant_lines(fx, pos):
    """Una posición en la SDRAM: kconst y los nodos de los dos lados (lado
    d >= 0 y lado d < 0; NROWS + 1 nodos cada uno, REC_WORDS palabras: Y y
    D de p(t0), p(t_op), q(t0), q(t_op) y du)."""
    w = kconst_words(fx, pos)
    out = [f"var{pos}:                           ; " + ", ".join(KCONST)]
    out += _floats(None, w[:7])
    out.append("        .word " + ", ".join(str(v) for v in w[7:10]))
    out += _floats(None, w[10:])
    t = fx.tables[pos]
    for side in (1, -1):
        for y, d, du in t.recs[side]:
            out.append("        .float " + ", ".join(_f(v) for v in
                                                     y + d + [du]))
    return out


def asm_data(fx):
    """Texto de bz_data.inc: tamaños (.equ); en TABLE_BASE, coeficientes de
    las medias bandas, ganancias, punteros a las posiciones y la zona de
    trabajo vacía (kconst, en el orden de KCONST, y las filas de la tabla:
    lado d >= 0 y lado d < 0); en SDRAM_BASE, las 4 posiciones como nodos
    (la imagen del módulo tiene que entrar en el lugar del original)."""
    eq = _halfband_equates() + [("ROW_WORDS", ROW_WORDS),
                                ("NROWS", fx.nrows),
                                ("CELL_SHIFT", CELL_SHIFT),
                                ("KWORDS", len(KCONST)),
                                ("REC_WORDS", REC_WORDS),
                                ("ROWS_SHIFT", ROWS_SHIFT),
                                ("ROWS_TOTAL", 2 * fx.nrows),
                                ("SIDE_WORDS", fx.nrows * ROW_WORDS)]
    out = ["; Generado por: python3 -B tools/bazz_sharc_model.py --data "
           "effects/bazz-fuss/bz_data.inc", "; No editar a mano.", ""]
    out += [f"        .equ {k}, {v}" for k, v in eq]
    out += ["", "        .data TABLE_BASE"]
    for k, taps in enumerate(STAGES):
        for name, gain in (("up", 2.0), ("dn", 1.0)):
            c, mid, _ = hb.halfband_phases(taps, gain)
            out += _floats(f"{name}{k}_c", c + [mid])
    out += _floats("gains", fx.gains)
    out.append("var_ptr:                        ; posición -> datos en SDRAM")
    out.append("        .word " + ", ".join(f"var{q}" for q in
                                            range(POSITIONS)))
    out += ["kconst: .zero KWORDS             ; zona de trabajo: " +
            ", ".join(KCONST),
            "rows_pos: .zero SIDE_WORDS       ; (c3, c2, c1, c0) de p(t0), "
            "p(t_op), q(t0), q(t_op)",
            "rows_neg: .zero SIDE_WORDS",
            "", "        .data SDRAM_BASE"]
    for pos in range(POSITIONS):
        out += _variant_lines(fx, pos)
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--data":
        with open(sys.argv[2], "w", encoding="utf-8") as fh:
            fh.write(asm_data(SharcBazz()))
    else:
        print(cost_estimate())
