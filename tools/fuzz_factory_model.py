#!/usr/bin/env python3
"""Modelo de referencia del Fuzz Factory por el método DK (effects/fuzz-factory/).

Lee el MISMO netlist que ngspice (effects/fuzz-factory/spice/fuzz_factory.cir
y modelos.lib), así que el circuito tiene una sola fuente de verdad.

Método (Yeh; Holters y Zölzer): análisis nodal modificado con capacitores e
inductores discretizados por la regla trapezoidal (bilineal). Con estado x
(uno por capacitor/inductor), entradas u (batería y guitarra), tensiones de
las uniones v e intensidades de las uniones i(v):

    v[n] = D x[n-1] + E u[n] + F i(v[n])      <- Newton (M = 6 uniones)
    y[n] = Do x[n-1] + Eo u[n] + Fo i(v[n])
    x[n] = A x[n-1] + B u[n] + C i(v[n])

Transistores: Ebers-Moll de transporte (IS, BF, BR, con GMIN como ngspice)
más la recombinación de Gummel-Poon (ISE/NE, ISC/NC; ISE es lo que fija la
frecuencia de la oscilación); CJC y CJE como capacitores LINEALES. Lo demás de la tarjeta (VAF, RE, ISE,
TF, TR, ...) se ignora; ignored_parameters() lo lista. Todo en float64.

Uso:
  fuzz_factory_model.py              punto de operación con perillas a la mitad
"""

import math
import os
import random
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SPICE_DIR = os.path.join(HERE, "..", "effects", "fuzz-factory", "spice")
NETLIST = os.path.join(SPICE_DIR, "fuzz_factory.cir")
MODELS = os.path.join(SPICE_DIR, "modelos.lib")

VT = 1.380649e-23 * 300.15 / 1.602176634e-19   # kT/q a 27 °C (TNOM de ngspice)
GMIN = 1e-12                                     # S, como ngspice
GUITAR = ("vg", "gtr", "0")                      # fuente de la guitarra
KNOBS = ("stab_r", "comp_r", "gate_r", "drive_x", "vol_x")
USED_MODEL_PARAMS = ("is", "bf", "br", "ise", "ne", "isc", "nc", "cjc", "cje")

NEWTON_TOL = 1e-10      # V, paso máximo para dar por convergido
NEWTON_MAX_ITER = 100
NEWTON_STALL = 8        # iteraciones seguidas sin bajar el residuo
RESCUE_TRIES = 500      # arranques del rescate


# --- Lectura del netlist -------------------------------------------------

_SUFFIX = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3,
           "k": 1e3, "meg": 1e6, "g": 1e9, "t": 1e12}
_NUMBER = re.compile(
    r"(?<![\w.])(\d+\.?\d*|\.\d+)(e[+-]?\d+)?(meg|[fpnumkgt])?[a-z]*")


def spice_value(text, params=None):
    """Evalúa un valor o expresión de SPICE ({...}, sufijos k, u, meg...)."""
    expr = text.strip().strip("{}").lower()

    def number(match):
        value = float(match.group(1) + (match.group(2) or ""))
        return repr(value * _SUFFIX.get(match.group(3), 1.0))

    expr = _NUMBER.sub(number, expr)
    names = {"max": max, "min": min, "__builtins__": {}}
    names.update(params or {})
    return float(eval(expr, names))  # noqa: S307 (netlist propio)


def _logical_lines(path):
    """Líneas del archivo con las continuaciones '+' unidas, sin comentarios."""
    lines = []
    with open(path, encoding="ascii") as f:
        for raw in f:
            line = raw.split(";")[0].rstrip()
            if not line.strip() or line.lstrip().startswith("*"):
                continue
            if line.lstrip().startswith("+") and lines:
                lines[-1] += " " + line.lstrip()[1:]
            else:
                lines.append(line.strip())
    return [line.lower() for line in lines]


def parse_models(path):
    """Tarjetas .model: {nombre: (tipo, {parámetro: valor})}."""
    models = {}
    for line in _logical_lines(path):
        m = re.match(r"\.model\s+(\S+)\s+(npn|pnp)\s*\((.*)\)", line)
        if m:
            pairs = re.findall(r"(\w+)\s*=\s*(\S+)", m.group(3))
            models[m.group(1)] = (m.group(2),
                                  {k: spice_value(v) for k, v in pairs})
    return models


def parse_netlist(path):
    """Devuelve (parámetros por defecto, elementos). Cada elemento es
    (tipo, nombre, nodos, valor) con el valor como texto de SPICE."""
    params, elements = {}, []
    for line in _logical_lines(path):
        if line.startswith(".param"):
            for name, value in re.findall(r"(\w+)\s*=\s*(\S+)", line[6:]):
                params[name] = spice_value(value, params)
        elif line[0] in "rcl":
            name, a, b, value = line.split(None, 3)
            elements.append((line[0], name, (a, b), value))
        elif line[0] == "v":
            name, a, b, rest = line.split(None, 3)
            elements.append(("v", name, (a, b), rest.split()[-1]))
        elif line[0] == "q":
            name, c, b, e, model = line.split()[:5]
            elements.append(("q", name, (c, b, e), model))
    return params, elements


def ignored_parameters(models):
    """Parámetros de las tarjetas que el modelo de Python no usa."""
    return {name: sorted(k for k in p if k not in USED_MODEL_PARAMS)
            for name, (_, p) in models.items()}


# --- Álgebra lineal mínima (sin numpy) ------------------------------------

def mat_inv(a):
    """Inversa por Gauss-Jordan con pivoteo parcial."""
    n = len(a)
    m = [list(row) + [float(i == j) for j in range(n)]
         for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-300:
            raise ZeroDivisionError("matriz singular")
        m[col], m[piv] = m[piv], m[col]
        inv_p = 1.0 / m[col][col]
        m[col] = [v * inv_p for v in m[col]]
        for r in range(n):
            if r != col and m[r][col] != 0.0:
                f = m[r][col]
                m[r] = [vr - f * vc for vr, vc in zip(m[r], m[col])]
    return [row[n:] for row in m]


def mat_mul(a, b):
    bt = list(zip(*b))
    return [[sum(x * y for x, y in zip(row, col)) for col in bt] for row in a]


def mat_vec(a, v):
    return [sum(x * y for x, y in zip(row, v)) for row in a]


def solve(a, b):
    """Resuelve a·x = b (eliminación gaussiana con pivoteo; a pequeña)."""
    n = len(b)
    m = [list(row) + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[piv] = m[piv], m[col]
        p = m[col][col]
        for r in range(col + 1, n):
            f = m[r][col] / p
            if f != 0.0:
                row_r, row_c = m[r], m[col]
                for k in range(col, n + 1):
                    row_r[k] -= f * row_c[k]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = m[i][n] - sum(m[i][k] * x[k] for k in range(i + 1, n))
        x[i] = s / m[i][i]
    return x


# --- Transistor ------------------------------------------------------------

class Bjt:
    """Ebers-Moll de transporte más las corrientes de recombinación de
    Gummel-Poon (ISE/NE en base-emisor, ISC/NC en base-colector). Puertos:
    (b, e) y (b, c); las corrientes de puerto son las que van de la base al
    emisor y de la base al colector por dentro del dispositivo."""

    def __init__(self, polarity, mp):
        self.s = 1.0 if polarity == "npn" else -1.0
        self.is_, self.bf, self.br = mp["is"], mp["bf"], mp.get("br", 1.0)
        self.ise, self.ne = mp.get("ise", 0.0), mp.get("ne", 1.5)
        self.isc, self.nc = mp.get("isc", 0.0), mp.get("nc", 2.0)
        self.vcrit = VT * math.log(VT / (math.sqrt(2.0) * self.is_))

    @staticmethod
    def _diode(i_s, n, v):
        """(corriente, conductancia) de i_s·(e^(v/(n·VT)) − 1)."""
        if i_s == 0.0:
            return 0.0, 0.0
        e = math.exp(min(v / (n * VT), 80.0))
        return i_s * (e - 1.0), i_s * e / (n * VT)

    def currents(self, vbe, vbc):
        """(i_be, i_bc, jacobiano 2x2 respecto de (vbe, vbc))."""
        s = self.s
        i_f, gf = self._diode(self.is_, 1.0, s * vbe)
        i_r, gr = self._diode(self.is_, 1.0, s * vbc)
        i_f, gf = i_f + GMIN * s * vbe, gf + GMIN
        i_r, gr = i_r + GMIN * s * vbc, gr + GMIN
        i_en, gen = self._diode(self.ise, self.ne, s * vbe)
        i_cn, gcn = self._diode(self.isc, self.nc, s * vbc)
        ic = i_f - i_r * (1.0 + 1.0 / self.br) - i_cn
        ib = i_f / self.bf + i_en + i_r / self.br + i_cn
        jac = ((gf * (1.0 + 1.0 / self.bf) + gen, -gr),
               (-gf, gr * (1.0 + 1.0 / self.br) + gcn))
        return s * (ib + ic), -s * ic, jac

    def limit(self, v_new, v_old):
        """Limitación de paso de unión (pnjlim de SPICE)."""
        s = self.s
        vn, vo = s * v_new, s * v_old
        if vn > self.vcrit and abs(vn - vo) > 2.0 * VT:
            if vo > 0.0:
                arg = 1.0 + (vn - vo) / VT
                vn = vo + VT * math.log(arg) if arg > 0.0 else self.vcrit
            else:
                vn = VT * math.log(vn / VT)
        return s * vn


# --- Circuito --------------------------------------------------------------

class FuzzFactory:
    """Modelo DK del circuito. fs: frecuencia de muestreo INTERNA (ya
    sobremuestreada). knobs: valores para KNOBS (0..1); los que falten
    quedan con el valor por defecto del netlist."""

    def __init__(self, fs, knobs=None, netlist=NETLIST, models=MODELS,
                 output="out"):
        self.fs = float(fs)
        defaults, elements = parse_netlist(netlist)
        self.models = parse_models(models)
        params = dict(defaults)
        params.update(knobs or {})
        self.knobs = {k: params[k] for k in KNOBS}
        self._build(elements, params, output)
        self.iterations = []       # iteraciones de Newton por muestra
        self.rescues = 0           # muestras que necesitaron rescate
        self.dc()

    # Construcción de las matrices ------------------------------------
    def _build(self, elements, params, output):
        t = 1.0 / self.fs
        nodes, res, states, sources, self.bjts, ports = {}, [], [], [], [], []

        def node(name):
            if name == "0":
                return None
            return nodes.setdefault(name, len(nodes))

        for kind, _, pins, value in elements:
            if kind == "q":
                c, b, e = (node(p) for p in pins)
                pol, mp = self.models[value]
                self.bjts.append(Bjt(pol, mp))
                ports += [(b, e), (b, c)]
                for cap, pair in (("cjc", (b, c)), ("cje", (b, e))):
                    if mp.get(cap, 0.0) > 0.0:
                        states.append((pair, 2.0 * mp[cap] / t, 1.0))
                continue
            a, b = (node(p) for p in pins)
            if kind == "v":
                sources.append(((a, b), spice_value(value, params)))
                continue
            val = spice_value(value, params)
            if kind == "r":
                res.append(((a, b), 1.0 / val))
            elif kind == "c":
                states.append(((a, b), 2.0 * val / t, 1.0))
            else:
                states.append(((a, b), t / (2.0 * val), -1.0))
        sources.append(((node(GUITAR[1]), node(GUITAR[2])), 0.0))
        self.nodes = nodes
        self.u_const = [v for _, v in sources]
        self._matrices(nodes, res, states, sources, ports, node(output))

    def _matrices(self, nodes, res, states, sources, ports, out):
        nn, ns = len(nodes), len(sources)
        size = nn + ns
        s_mat = [[0.0] * size for _ in range(size)]

        def stamp(pair, g):
            a, b = pair
            for i, si in ((a, 1.0), (b, -1.0)):
                for j, sj in ((a, 1.0), (b, -1.0)):
                    if i is not None and j is not None:
                        s_mat[i][j] += si * sj * g

        for pair, g in res:
            stamp(pair, g)
        for pair, g, _ in states:
            stamp(pair, g)
        for k, ((a, b), _) in enumerate(sources):
            for i, sgn in ((a, 1.0), (b, -1.0)):
                if i is not None:
                    s_mat[i][nn + k] += sgn
                    s_mat[nn + k][i] += sgn
        p_inv = mat_inv(s_mat)

        def incidence(pair):
            v = [0.0] * size
            if pair[0] is not None:
                v[pair[0]] += 1.0
            if pair[1] is not None:
                v[pair[1]] -= 1.0
            return v

        # Columnas del lado derecho: estados (·z), fuentes, uniones (−).
        cols = [[z * x for x in incidence(p)] for p, _, z in states]
        cols += [[float(i == nn + k) for i in range(size)]
                 for k in range(ns)]
        cols += [[-x for x in incidence(p)] for p in ports]
        w = mat_mul(p_inv, [list(r) for r in zip(*cols)])
        nx, nu = len(states), ns

        def rows(pairs):
            return [mat_vec(list(zip(*w)), incidence(p)) for p in pairs]

        def split(r):
            return r[:nx], r[nx:nx + nu], r[nx + nu:]

        vx = [split(r) for r in rows([p for p, _, _ in states])]
        self.A = [[2.0 * g * vx[i][0][j] - (z if i == j else 0.0)
                   for j in range(nx)] for i, (_, g, z) in enumerate(states)]
        self.B = [[2.0 * g * v for v in vx[i][1]]
                  for i, (_, g, _) in enumerate(states)]
        self.C = [[2.0 * g * v for v in vx[i][2]]
                  for i, (_, g, _) in enumerate(states)]
        vp = [split(r) for r in rows(ports)]
        self.D, self.E, self.F = ([r[k] for r in vp] for k in range(3))
        self.Do, self.Eo, self.Fo = split(rows([(out, None)])[0])

    # Parte no lineal ----------------------------------------------------
    def _currents(self, v):
        """Corrientes de las 6 uniones y su jacobiano (diagonal por bloques)."""
        i, jac = [], []
        for k, q in enumerate(self.bjts):
            ibe, ibc, j = q.currents(v[2 * k], v[2 * k + 1])
            i += [ibe, ibc]
            jac.append(j)
        return i, jac

    def _residual(self, p, f_mat, v):
        """g(v) = p + F·i(v) − v, con i(v) y su jacobiano."""
        i, jac = self._currents(v)
        m = len(v)
        g = [p[r] + sum(f_mat[r][c] * i[c] for c in range(m)) - v[r]
             for r in range(m)]
        return g, i, jac

    @staticmethod
    def _jacobian(f_mat, jac):
        """dg/dv = F·di/dv − I (di/dv es diagonal por bloques de 2x2)."""
        m = len(f_mat)
        jm = [[-float(r == c) for c in range(m)] for r in range(m)]
        for r in range(m):
            for k, j in enumerate(jac):
                a, b = 2 * k, 2 * k + 1
                jm[r][a] += f_mat[r][a] * j[0][0] + f_mat[r][b] * j[1][0]
                jm[r][b] += f_mat[r][a] * j[0][1] + f_mat[r][b] * j[1][1]
        return jm

    def _newton(self, p, f_mat, v0):
        """Resuelve v = p + F·i(v) partiendo de v0. Devuelve (v, i, iters).

        Newton amortiguado: se recorre la dirección de Newton dv y, si el
        paso no reduce ‖g‖², se acorta a la mitad (hasta 1/1024). Cada
        candidato pasa por la limitación de unión (pnjlim). Sin esto, en
        el salto de una oscilación de relajación Newton entra en ciclo."""
        v = list(v0)
        g, i, jac = self._residual(p, f_mat, v)
        norm = sum(x * x for x in g)
        stalled = 0
        for it in range(1, NEWTON_MAX_ITER + 1):
            dv = solve(self._jacobian(f_mat, jac), [-x for x in g])
            alpha = 1.0
            while True:
                cand = [self.bjts[k // 2].limit(v[k] + alpha * dv[k], v[k])
                        for k in range(len(v))]
                g_c, i_c, jac_c = self._residual(p, f_mat, cand)
                norm_c = sum(x * x for x in g_c)
                if norm_c < norm or alpha < 1.0 / 1024:
                    break
                alpha *= 0.5
            step = max(abs(a - b) for a, b in zip(cand, v))
            stalled = stalled + 1 if norm_c >= norm else 0
            v, g, i, jac, norm = cand, g_c, i_c, jac_c, norm_c
            if step < NEWTON_TOL:
                return v, i, it
            if stalled > NEWTON_STALL:
                break
        raise ArithmeticError("Newton no convergió")

    def _solve(self, p, v0):
        """Newton desde la solución anterior y, si falla, rescate.

        En el salto de una oscilación de relajación, con poco
        sobremuestreo, la solución puede estar en otra rama: la curva de
        soluciones tiene forma de S (pliegue) y Newton se estanca en un
        mínimo local del residuo. El rescate prueba arranques
        pseudoaleatorios con semilla fija (determinista) y cuenta el
        evento en self.rescues; a 8x de sobremuestreo no hace falta."""
        try:
            return self._newton(p, self.F, v0)
        except ArithmeticError:
            pass
        self.rescues += 1
        rng = random.Random(len(self.iterations))
        vmax = max(abs(u) for u in self.u_const) + 1.0
        for _ in range(RESCUE_TRIES):
            start = [self.bjts[k // 2].s * rng.uniform(-vmax, 0.8)
                     for k in range(len(v0))]
            try:
                return self._newton(p, self.F, start)
            except ArithmeticError:
                continue
        raise ArithmeticError("sin solución tras el rescate")

    # Punto de operación -------------------------------------------------
    def dc(self):
        """Estado de equilibrio con la guitarra en 0 V (rampa de fuentes)."""
        n = len(self.A)
        ima = [[float(r == c) - self.A[r][c] for c in range(n)]
               for r in range(n)]
        inv = mat_inv(ima)
        d_inv = mat_mul(self.D, inv)
        f_dc = [[a + b for a, b in zip(r1, r2)]
                for r1, r2 in zip(mat_mul(d_inv, self.C), self.F)]
        e_dc = [[a + b for a, b in zip(r1, r2)]
                for r1, r2 in zip(mat_mul(d_inv, self.B), self.E)]
        v = [0.0] * len(self.F)
        for k in range(1, 21):
            u = [x * k / 20.0 for x in self.u_const]
            v, i, _ = self._newton(mat_vec(e_dc, u), f_dc, v)
        u = list(self.u_const)
        bu = mat_vec(self.B, u)
        ci = mat_vec(self.C, i)
        self.x = mat_vec(inv, [a + b for a, b in zip(bu, ci)])
        self.v = v
        return v

    # Simulación ---------------------------------------------------------
    def step(self, vin):
        """Avanza una muestra con la guitarra en vin; devuelve la salida."""
        u = self.u_const[:-1] + [vin]
        x = self.x
        p = [sum(a * b for a, b in zip(dr, x)) +
             sum(a * b for a, b in zip(er, u))
             for dr, er in zip(self.D, self.E)]
        self.v, i, it = self._solve(p, self.v)
        self.iterations.append(it)
        y = (sum(a * b for a, b in zip(self.Do, x)) +
             sum(a * b for a, b in zip(self.Eo, u)) +
             sum(a * b for a, b in zip(self.Fo, i)))
        self.x = [sum(a * b for a, b in zip(ar, x)) +
                  sum(a * b for a, b in zip(br, u)) +
                  sum(a * b for a, b in zip(cr, i))
                  for ar, br, cr in zip(self.A, self.B, self.C)]
        return y

    def process(self, vin):
        return [self.step(s) for s in vin]

    def junction_voltages(self):
        """{transistor k: (vbe, vbc)} del estado actual."""
        return {k: (self.v[2 * k], self.v[2 * k + 1])
                for k in range(len(self.bjts))}


# --- Medición de oscilaciones (compartida con fuzz_ref.py) ---------------

def osc_metrics(y, fs):
    """(vpp, frecuencia en Hz o None) de un tramo de señal. La frecuencia se
    estima con los cruces ascendentes por la media (interpolados)."""
    vpp = max(y) - min(y)
    mean = sum(y) / len(y)
    cross = [k + (mean - y[k]) / (y[k + 1] - y[k])
             for k in range(len(y) - 1) if y[k] < mean <= y[k + 1]]
    if vpp < 1e-2 or len(cross) < 3:
        return vpp, None
    return vpp, (len(cross) - 1) * fs / (cross[-1] - cross[0])


def main():
    m = FuzzFactory(44100 * 4)
    print("Uniones (vbe, vbc) con perillas a la mitad:")
    for k, (vbe, vbc) in m.junction_voltages().items():
        print(f"  Q{k + 1}: vbe = {vbe:+.6f} V   vbc = {vbc:+.6f} V")
    print("Ignorado de las tarjetas:", ignored_parameters(m.models))


if __name__ == "__main__":
    main()
