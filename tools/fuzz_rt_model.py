#!/usr/bin/env python3
"""Variante "de tiempo real" del modelo del Fuzz Factory (Fase 1 del paso 3).

Misma física y mismas matrices que fuzz_factory_model.FuzzFactory (que se
usa para construirlas en float64 y para el punto de operación), pero con
las restricciones del SHARC:

- float32 en TODAS las operaciones (sharc_float tras cada suma, producto y
  división, en el orden fijo del código). exp y la división todavía son
  exactas y redondeadas (las aproximaciones baratas son de la Fase 3).
- Newton con TOPE FIJO de iteraciones, sin búsqueda en línea ni rescate;
  si no converge, se acepta el último valor (y se cuenta en cap_hits).
- Predictor del arranque de Newton: "hold" (v[n−1]) o "linear"
  (2·v[n−1] − v[n−2]).
- En lugar de pnjlim (necesita un logaritmo), el avance de una unión en
  directa por encima de vcrit se limita a dv_max voltios por iteración.
- La batería es constante: su aporte se pliega en vectores constantes.
"""

import math

import fuzz_factory_model as ffm
from sharc_sim import sharc_float as f32

EXP_MAX = 80.0


def _dot(row, vec):
    """Producto punto en float32, sumando de izquierda a derecha."""
    acc = 0.0
    for a, b in zip(row, vec):
        acc = f32(acc + f32(a * b))
    return acc


def _solve32(a, b):
    """Gauss con pivoteo parcial en float32 (a pequeña, se modifica)."""
    n = len(b)
    m = [row + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[piv] = m[piv], m[col]
        inv = f32(1.0 / m[col][col])
        for r in range(col + 1, n):
            f = f32(m[r][col] * inv)
            if f != 0.0:
                row_r, row_c = m[r], m[col]
                for k in range(col + 1, n + 1):
                    row_r[k] = f32(row_r[k] - f32(f * row_c[k]))
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = m[i][n]
        for k in range(i + 1, n):
            s = f32(s - f32(m[i][k] * x[k]))
        x[i] = f32(s / m[i][i])
    return x


class Bjt32:
    """Ebers-Moll + recombinación (como ffm.Bjt) en float32."""

    def __init__(self, q):
        self.s = q.s
        self.is_, self.bf, self.br = f32(q.is_), f32(q.bf), f32(q.br)
        self.ise, self.ne, self.isc, self.nc = (f32(q.ise), f32(q.ne),
                                                f32(q.isc), f32(q.nc))
        self.inv_bf = f32(1.0 / q.bf)
        self.inv_br = f32(1.0 / q.br)
        self.k_r = f32(1.0 + 1.0 / q.br)
        self.k_f = f32(1.0 + 1.0 / q.bf)
        self.vcrit = f32(q.vcrit)

    @staticmethod
    def _diode(i_s, inv_nvt, v):
        if i_s == 0.0:
            return 0.0, 0.0
        e = f32(math.exp(min(f32(v * inv_nvt), EXP_MAX)))
        return f32(i_s * f32(e - 1.0)), f32(f32(i_s * e) * inv_nvt)

    def currents(self, vbe, vbc, inv_vt):
        s = self.s
        ve, vc = f32(s * vbe), f32(s * vbc)
        i_f, gf = self._diode(self.is_, inv_vt, ve)
        i_r, gr = self._diode(self.is_, inv_vt, vc)
        i_f, gf = f32(i_f + f32(ffm.GMIN * ve)), f32(gf + ffm.GMIN)
        i_r, gr = f32(i_r + f32(ffm.GMIN * vc)), f32(gr + ffm.GMIN)
        i_en, gen = self._diode(self.ise, f32(inv_vt / self.ne), ve)
        i_cn, gcn = self._diode(self.isc, f32(inv_vt / self.nc), vc)
        ic = f32(f32(i_f - f32(i_r * self.k_r)) - i_cn)
        ib = f32(f32(f32(f32(i_f * self.inv_bf) + i_en)
                     + f32(i_r * self.inv_br)) + i_cn)
        jac = ((f32(f32(gf * self.k_f) + gen), -gr),
               (-gf, f32(f32(gr * self.k_r) + gcn)))
        return f32(s * f32(ib + ic)), f32(-s * ic), jac


class FuzzRT:
    """El modelo en float32 con tope de iteraciones. fs y knobs como en
    ffm.FuzzFactory."""

    def __init__(self, fs, knobs=None, max_iter=4, predictor="hold",
                 dv_max=0.1, tol=1e-5, models=ffm.MODELS, limiter="fwd",
                 step_max=0.5):
        ref = ffm.FuzzFactory(fs, knobs, models=models)
        self.max_iter, self.predictor = max_iter, predictor
        self.dv_max, self.tol = f32(dv_max), f32(tol)
        self.limiter, self.step_max = limiter, f32(step_max)
        self._ref_bjts = ref.bjts
        self.inv_vt = f32(1.0 / ffm.VT)
        self.bjts = [Bjt32(q) for q in ref.bjts]
        bat = ref.u_const[:-1]

        def fold(mat):
            """(constante de la batería, columna de la guitarra)."""
            const = [f32(sum(r[k] * bat[k] for k in range(len(bat))))
                     for r in mat]
            return const, [f32(r[-1]) for r in mat]

        def m32(mat):
            return [[f32(v) for v in r] for r in mat]

        self.A, self.C, self.D, self.F = (m32(ref.A), m32(ref.C),
                                          m32(ref.D), m32(ref.F))
        self.b_c, self.b_g = fold(ref.B)
        self.e_c, self.e_g = fold(ref.E)
        eo_c, eo_g = fold([ref.Eo])
        self.eo_c, self.eo_g = eo_c[0], eo_g[0]
        self.Do, self.Fo = [f32(v) for v in ref.Do], [f32(v) for v in ref.Fo]
        self.x = [f32(v) for v in ref.x]
        self.v = [f32(v) for v in ref.v]
        self.v_prev = list(self.v)
        self.iterations, self.cap_hits = [], 0

    # Newton --------------------------------------------------------------
    def _currents(self, v):
        i, jac = [], []
        for k, q in enumerate(self.bjts):
            ibe, ibc, j = q.currents(v[2 * k], v[2 * k + 1], self.inv_vt)
            i += [ibe, ibc]
            jac.append(j)
        return i, jac

    def _jacobian(self, jac):
        f, m = self.F, len(self.F)
        jm = [[-1.0 if r == c else 0.0 for c in range(m)] for r in range(m)]
        for r in range(m):
            for k, j in enumerate(jac):
                a, b = 2 * k, 2 * k + 1
                jm[r][a] = f32(jm[r][a] + f32(f32(f[r][a] * j[0][0])
                                              + f32(f[r][b] * j[1][0])))
                jm[r][b] = f32(jm[r][b] + f32(f32(f[r][a] * j[0][1])
                                              + f32(f[r][b] * j[1][1])))
        return jm

    def _limit(self, k, v_new, v_old):
        """Avance en directa limitado a dv_max por encima de vcrit."""
        q = self.bjts[k // 2]
        fn, fo = f32(q.s * v_new), f32(q.s * v_old)
        if fn > q.vcrit and f32(fn - fo) > self.dv_max:
            fn = f32(fo + self.dv_max)
        return f32(q.s * fn)

    def _apply(self, v, dv):
        """Aplica el paso de Newton con el limitador elegido:
        fwd    : avance en directa limitado a dv_max (sobre vcrit)
        global : además, el paso entero se escala si max|dv| > step_max
        pnjlim : el de SPICE (con logaritmo), como referencia"""
        if self.limiter == "pnjlim":
            return [f32(self._ref_bjts[k // 2].limit(v[k] + dv[k], v[k]))
                    for k in range(len(v))]
        if self.limiter == "global":
            big = max(abs(d) for d in dv)
            if big > self.step_max:
                scale = f32(self.step_max / big)
                dv = [f32(d * scale) for d in dv]
        return [self._limit(k, f32(v[k] + dv[k]), v[k])
                for k in range(len(v))]

    def _start(self):
        if self.predictor == "linear":
            return [f32(f32(2.0 * a) - b) for a, b in zip(self.v, self.v_prev)]
        return list(self.v)

    def _newton(self, p):
        v = self._start()
        for it in range(1, self.max_iter + 1):
            i, jac = self._currents(v)
            g = [f32(f32(p[r] + _dot(self.F[r], i)) - v[r])
                 for r in range(len(v))]
            dv = _solve32(self._jacobian(jac), [-x for x in g])
            new = self._apply(v, dv)
            step = max(abs(f32(a - b)) for a, b in zip(new, v))
            v = new
            if step < self.tol:
                return v, it, True
        return v, self.max_iter, False

    # Paso ------------------------------------------------------------------
    def step(self, vin):
        vin = f32(vin)
        x = self.x
        p = [f32(f32(_dot(self.D[r], x) + self.e_c[r])
                 + f32(self.e_g[r] * vin)) for r in range(len(self.D))]
        v, it, ok = self._newton(p)
        self.iterations.append(it)
        self.cap_hits += not ok
        i, _ = self._currents(v)           # corrientes en la v final
        y = f32(f32(f32(_dot(self.Do, x) + self.eo_c)
                    + f32(self.eo_g * vin)) + _dot(self.Fo, i))
        self.x = [f32(f32(f32(_dot(self.A[r], x) + self.b_c[r])
                          + f32(self.b_g[r] * vin)) + _dot(self.C[r], i))
                  for r in range(len(x))]
        self.v_prev, self.v = self.v, v
        return y

    def process(self, vin):
        return [self.step(s) for s in vin]
