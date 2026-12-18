#!/usr/bin/env python3
"""Tone Bender MK III a 4x: el circuito reducido del módulo SHARC liviano
(effects/tone-bender-4x/), en float32 con el MISMO ORDEN DE OPERACIONES
que el ensamblador (o en float64 con exact=True).

Es el circuito de tb_sharc_model (variante 8x) con tres cambios que lo
abaratan sin cambiar su respuesta (effects/tone-bender-4x/modelo.md):
- 4x (las dos primeras medias bandas del Bazz) con Q3 resuelto de verdad
  (sin iteraciones de Newton desde el paso anterior): la base de Q3 no ve
  la corriente exponencial de la unión B-C (sí su fuga constante), así
  que b3 depende solo de (vth, rth) y sale de una tabla por perilla de
  Fuzz (512 puntos, Hermite); el colector, dado b3, es cerrado en activa
  y en saturación son dos pasos de Newton sobre el exceso de corriente
  B-C con la inversa w = W(X) tabulada.
- El lazo del emisor de la etapa 1 en forma cerrada (Lambert W: serie o
  tabla).
- La saturación de la etapa 1 se decide después de resolver el paso sin
  saturar (a 4x, decidir con la corriente anterior desestabiliza).

Las tablas de la base se rearman al mover Fuzz por continuación (cada
punto, tres pasos de Newton desde el anterior), de a un paso cada
BUILD_EVERY muestras (unos 280 ms, sin callar); al encender el efecto, de
a BUILD_FAST pasos por muestra con la salida en silencio (unos 35 ms).

Con --data genera effects/tone-bender-4x/tb4_data.inc.
"""

import math
import struct

import fuzz_sharc_model as fm
import tb_model as tm
import tb_sharc_model as sm
from sharc_sim import sharc_float as f32

FS = sm.FS
OS = 4
FSI = FS * OS
# Medias bandas: la primera más corta que la del 8x (79 coeficientes en
# lugar de 115): plana hasta 19 kHz y −78 dB de rechazo para todo lo que
# viene de entradas de hasta 19 kHz; la segunda, la del 8x.
STAGES = [sm.hb.halfband_taps(79, 7.6), sm.STAGES[1]]
PARAM_MAX = sm.PARAM_MAX
P_TONE, P_VOLUME, P_FUZZ = sm.P_TONE, sm.P_VOLUME, sm.P_FUZZ
TONE_WORDS, TONE_SEGMENTS = sm.TONE_WORDS, sm.TONE_SEGMENTS
LOG2E, LN2 = sm.LOG2E, sm.LN2

# Tablas de la base de Q3 (uniformes en vth).
NB = 512
VTH_LO, VTH_HI = -12.0, 12.0
BUILD_ITERS = 3          # Newton por punto (desde el punto anterior)
BUILD_FIRST = 12         # el primer punto, desde V_START
V_START = -0.3
BUILD_FAST = 4           # pasos por muestra mientras la salida calla
BUILD_STEPS = 2 * (BUILD_FIRST + (NB - 1) * BUILD_ITERS)  # pasos totales
BUILD_EVERY = 4          # con la salida activa, un paso cada 4 muestras
DV_MAX = 0.05            # tope del paso de Newton del armado
# Colector.
WTHR, WSAT = -0.2, 0.15  # umbral de saturación y w inicial
COL_ITERS = 1
X_MIN = 1e-30
# Tablas en u' = e + m − 1 (bits del float): nodos cada 1/SUB de octava.
SUB = 2
# 2^f en f ∈ [−0.5, 0.5]: grado 4 (error relativo 7e-6; el 8x usa 5).
EXP2_C = fm._lsq_poly(lambda f: 2.0 ** f, -0.5, 0.5, 4, fixed0=1.0)
W_LO, W_HI = -34.0, 4.0
W0_LO, W0_HI = -6.0, 14.0
W0_SERIES = 1.0 / 64.0   # debajo, Lambert W por serie


def _bits(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


def _ubits(x):
    """u' = e + m − 1 de un float32 positivo (exacto en float64)."""
    return _bits(x) / 8388608.0 - 127.0


def _from_u(u):
    e = math.floor(u)
    return 2.0 ** e * (1.0 + (u - e))


# --- Funciones exactas (float64) para armar tablas y constantes ----------

LEAK = tm.IS / tm.BR + tm.ISC3
_ND, _NF, _NE = tm.ND * tm.VT, tm.NF * tm.VT, tm.NE * tm.VT
_NR, _NC = tm.NR * tm.VT, tm.NC * tm.VT


def _bisect(f, lo, hi, n=80):
    for _ in range(n):
        m = 0.5 * (lo + hi)
        if f(m) > 0:
            hi = m
        else:
            lo = m
    return 0.5 * (lo + hi)


def h_bc(w):
    """Exceso de corriente B-C de Q3 saturado (X) en función de w = c3 − b3
    y su derivada."""
    er, erc = math.exp(w / _NR), math.exp(w / _NC)
    k = tm.IS * (1.0 - w / tm.VAF) + tm.IS / tm.BR
    return er * k + tm.ISC3 * erc, \
        er / _NR * k - er * tm.IS / tm.VAF + tm.ISC3 * erc / _NC


def w_of_x(x):
    """Inversa de h_bc."""
    return _bisect(lambda w: h_bc(w)[0] - x, -3.0, 0.8)


def lambert_w0(y):
    w = math.log1p(y)
    for _ in range(60):
        ew = math.exp(w)
        w -= (w * ew - y) / (ew * (1.0 + w))
    return w


def bit_table(f, dfdx, lo, hi):
    """Filas (f, df/du' a la izquierda, df/du' a la derecha) en u' de lo a
    hi cada 1/SUB (dX/du' = 2^e a la derecha de un nodo de octava y
    2^(e−1) a su izquierda)."""
    rows = []
    n = int(round((hi - lo) * SUB)) + 1
    for k in range(n):
        u = lo + k / SUB
        x = _from_u(u)
        e = math.floor(u + 1e-12)
        d_r = dfdx(x) * 2.0 ** e
        d_l = dfdx(x) * 2.0 ** (e - 1) if abs(u - e) < 1e-12 else d_r
        rows.append((f(x), d_l, d_r))
    return rows


def coef_table(rows, deriv):
    """Coeficientes por intervalo de la cúbica de Hermite de bit_table:
    (c0, c1, c2, c3) del valor en s ∈ [0, 1) y, con deriv, (d0, d1, d2)
    de la derivada respecto de u' (por SUB: dX/du' se aplica aparte)."""
    h, out = 1.0 / SUB, []
    for k in range(len(rows) - 1):
        v0, _, d0 = rows[k]
        v1, d1, _ = rows[k + 1]
        e0, e1 = h * d0, h * d1
        a = v1 - v0
        c2 = 3.0 * a - 2.0 * e0 - e1
        c3 = e0 + e1 - 2.0 * a
        row = (v0, e0, c2, c3)
        if deriv:
            row += (SUB * e0, 2.0 * SUB * c2, 3.0 * SUB * c3)
        out.append(row)
    return out


def _t_top(n):
    """Tope de t (un poco menos que n): int(t) ≤ n − 1."""
    return n * (1.0 - 2.0 ** -20)


class Consts4(sm.Consts):
    """Constantes de la variante 8x a 4x más las del circuito reducido."""

    def __init__(self):
        super().__init__(fs=FSI)
        self.kap = 1.0 / _NF                  # κ = 1/(NF·VT)
        self.ikap = _NF
        self.kr7p = self.kap * self.r7p       # κ·rs de los dos lazos
        self.krss = self.kap * self.rss
        self.c_i = -tm.ISD + self.a_f + self.a_e + LEAK
        self.leak = LEAK
        self.vth_lo = VTH_LO
        self.hb = (VTH_HI - VTH_LO) / (NB - 1)
        self.ihb = (NB - 1) / (VTH_HI - VTH_LO)
        self.dv_max = DV_MAX
        self.v_start = V_START
        self.wthr, self.wsat, self.x_min = WTHR, WSAT, X_MIN
        self.w0_series = W0_SERIES
        self.c_w4 = 8.0 / 3.0
        self.c_w3 = 1.5
        self.three = 3.0
        self.zero = 0.0
        # t = bits·bka − kb (u' en pasos de 1/SUB) y la base t = vth·ihb − kb_b
        self.bka = SUB / 8388608.0
        self.kb_w = (127.0 + W_LO) * SUB
        self.kb_w0 = (127.0 + W0_LO) * SUB
        self.tm_w = _t_top(round((W_HI - W_LO) * SUB))
        self.tm_w0 = _t_top(round((W0_HI - W0_LO) * SUB))
        self.kb_b = VTH_LO * self.ihb
        self.tm_b = _t_top(NB - 1)
        self.q_nom = self._q_rest()
        self.w_rows = bit_table(w_of_x, lambda x: 1.0 / h_bc(w_of_x(x))[1],
                                W_LO, W_HI)
        self.w0_rows = bit_table(
            lambert_w0, lambda y: (lambda w: w / (y * (1.0 + w)))(
                lambert_w0(y)), W0_LO, W0_HI)
        self.w_tab = coef_table(self.w_rows, True)
        self.w0_tab = coef_table(self.w0_rows, False)

    def _q_rest(self):
        """Resistencia de salida de la etapa 1 en reposo."""
        ie, m = self.ieo, self.mo
        xg = ie * self.inf
        s = xg * self.r7p + 1.0
        mv = m * self.VAF
        dd = s * mv
        nn = xg * self.ab * mv + ie * s
        return dd / (self.A0 * dd + nn)


class Tables4(sm.Tables):
    """Perillas: fuzz_t con (rf3, gs, 1/(q_nom + rf3)) por valor."""

    def __init__(self, consts):
        super().__init__(consts)
        self.fuzz = [(rf3, gs, 1.0 / (consts.q_nom + rf3))
                     for rf3, gs in self.fuzz]


_CONSTS = None


def consts4():
    global _CONSTS
    if _CONSTS is None:
        _CONSTS = Consts4()
        _CONSTS.tables = Tables4(_CONSTS)
    return _CONSTS


class SharcToneBender4:
    """El circuito reducido a 4x en float32 (o float64 con exact=True)."""

    def __init__(self, exact=False):
        self.k = k = consts4()
        self.exact = exact
        self.r = r = (lambda x: x) if exact else f32
        self.c = {n: r(v) for n, v in vars(k).items()
                  if isinstance(v, float)}
        t = k.tables
        self.t_fuzz = [tuple(r(v) for v in row) for row in t.fuzz]
        self.t_tone = [[r(v) for v in row] for row in t.tone]
        self.t_vol = [r(v) for v in t.volume]
        self.w_tab = [tuple(r(v) for v in row) for row in k.w_tab]
        self.w0_tab = [tuple(r(v) for v in row) for row in k.w0_tab]
        self.tab_n = [(0.0, 0.0)] * NB
        self.tab_s = [(0.0, 0.0)] * NB
        self.fuzz = None
        self.valid = False
        self.reset()

    # --- estado ----------------------------------------------------------
    def reset(self):
        """Reposo de la señal; las tablas se rearman (salida en silencio)."""
        c = self.c
        self.dh1 = self.dh4 = self.dh7 = self.dh2 = 0.0
        self.dh3 = self.dh5 = 0.0
        self.dc12 = self.de2 = self.die = self.ibr = 0.0
        self.v1, self.vb, self.u = c["vo"], c["b3o"], c["uo"]
        self.cascade = sm.hb.Cascade(STAGES, exact=self.exact)
        self.valid = False
        self.bk = self.bi = self.bd = 0
        self.bv = c["v_start"]

    def set_params(self, params):
        """Perillas del bloque (0-255, P_*). Devuelve la ganancia de
        salida. Si Fuzz cambió, el armado de las tablas vuelve a empezar."""
        r = self.r
        p = params[P_FUZZ]
        self.rf3, self.gs, self.irn = self.t_fuzz[p]
        if p != self.fuzz:
            self.fuzz = p
            self.bk = self.bi = 0
        x = r(float(params[P_TONE]) * sm.TONE_SCALE)
        i = min(int(x), TONE_SEGMENTS - 1)
        fr = r(x - float(i))
        lo, hi = self.t_tone[i], self.t_tone[i + 1]
        self.tw = [r(a + r(fr * r(b - a))) for a, b in zip(lo, hi)]
        self.ia = self.recip(self.tw[0])
        return self.t_vol[params[P_VOLUME]]

    def process(self, x, params):
        """x en unidades de la Ampero (un bloque); params = (tone, volume,
        fuzz) de 0 a 255 (P_*)."""
        r = self.r
        out_k = self.set_params(params)
        out = []
        for v in x:
            up = self.cascade.up(v)
            if not self.valid:
                for _ in range(BUILD_FAST):
                    self.build_point()
                block = [0.0] * len(up)
            else:
                self.bd -= 1
                if self.bd <= 0:
                    self.bd = BUILD_EVERY
                    self.build_point()
                block = [self.step(s) for s in up]
            y = self.cascade.down(block)
            out.append(r(out_k * y) if self.valid else 0.0)
            if self.bk >= 2 * NB:
                self.valid = True
        return out

    # --- funciones -------------------------------------------------------
    def exp2(self, y):
        """2^y con y recortado (como la del 8x, con EXP2_C de grado 4)."""
        y = min(max(y, sm.EXP_MIN2), sm.EXP_MAX2)
        if self.exact:
            return 2.0 ** y
        n = fm._round_even(y)
        f = f32(y - f32(float(n)))
        p = fm._horner(EXP2_C, f)
        return fm.from_bits(fm.bits(p) + ((n << 23) & fm.MASK))

    def recip(self, x):
        return 1.0 / x if self.exact else fm.recipf(x)

    def pow2_neg_e(self, x):
        """2^−e con e el exponente de x (dX/du' = 2^e)."""
        if self.exact:
            return 2.0 ** -math.floor(_ubits(x))
        return fm.from_bits((254 - (_bits(x) >> 23)) << 23)

    def coef_lookup(self, tab, kb, tm, x, deriv):
        """Tabla por intervalos en u' (bits de x): valor y, con deriv, la
        derivada respecto de x."""
        r, c = self.r, self.c
        b = float(_bits(x)) if self.exact else f32(float(_bits(x)))
        t = min(max(r(r(b * c["bka"]) - c[kb]), 0.0), c[tm])
        k = int(t)
        s = r(t - float(k))
        row = tab[k]
        v = r(row[0] + r(s * r(row[1] + r(s * r(row[2] + r(s * row[3]))))))
        if not deriv:
            return v
        d = r(row[4] + r(s * r(row[5] + r(s * row[6]))))
        return v, r(d * self.pow2_neg_e(x))

    def w_lookup(self, x):
        """w = W(X) y dw/dX."""
        return self.coef_lookup(self.w_tab, "kb_w", "tm_w", x, True)

    # --- tablas de la base -----------------------------------------------
    def base_current(self, v):
        """Corriente que sale de b3 (Q3 activo) y su derivada."""
        r, c = self.r, self.c
        ed = self.exp2(r(v * c["k_d"]))
        ef = self.exp2(r(v * c["k_f"]))
        ee = self.exp2(r(v * c["k_e"]))
        i = r(r(r(r(c["isd"] * ed) - r(c["a_f"] * ef)) -
                r(c["a_e"] * ee)) + c["c_i"])
        di = r(r(r(c["d_d"] * ed) + r(c["d_f"] * ef)) + r(c["d_e"] * ee))
        return i, di

    def build_point(self):
        """Un paso de Newton del punto en armado de las tablas de la base
        (tab_n y luego tab_s). Cada punto parte del anterior y toma
        BUILD_ITERS pasos (BUILD_FIRST desde V_START en el primero de cada
        tabla); bi cuenta los que faltan (0: el punto aún no empezó)."""
        if self.bk >= 2 * NB:
            return
        r, c = self.r, self.c
        k = self.bk % NB
        if self.bk < NB:
            tab, rth = self.tab_n, r(c["q_nom"] + self.rf3)
        else:
            tab, rth = self.tab_s, self.rf3
        x = r(c["vth_lo"] + r(float(k) * c["hb"]))
        if self.bi == 0:
            if k == 0:
                self.bv, self.bi = c["v_start"], BUILD_FIRST
            else:
                self.bi = BUILD_ITERS
        v = self.bv
        i, di = self.base_current(v)
        g = r(r(rth * di) + 1.0)
        f = r(r(v - x) + r(rth * i))
        d = self.recip(g)
        dv = min(max(r(f * d), -c["dv_max"]), c["dv_max"])
        self.bv = v = r(v - dv)
        self.bi -= 1
        if self.bi == 0:
            tab[k] = (v, r(d * c["hb"]))
            self.bk += 1

    def base_lookup(self, tab, x, deriv=True):
        """b3 de la tabla (nodos (v, hb·dv/dvth), Hermite) y dv/dvth."""
        r, c = self.r, self.c
        t = min(max(r(r(x * c["ihb"]) - c["kb_b"]), 0.0), c["tm_b"])
        k = int(t)
        s = r(t - float(k))
        (v0, e0), (v1, e1) = tab[k], tab[k + 1]
        three = c["three"]
        a = r(v1 - v0)
        c2 = r(r(r(a * three) - r(e0 + e0)) - e1)
        c3 = r(r(e0 + e1) - r(a + a))
        v = r(v0 + r(s * r(e0 + r(s * r(c2 + r(s * c3))))))
        if not deriv:
            return v
        dv = r(e0 + r(s * r(r(c2 + c2) + r(s * r(c3 * three)))))
        return v, r(dv * c["ihb"])

    # --- Q3 --------------------------------------------------------------
    def collector(self, v, c0):
        """c3 dado b3: cerrado en activa; saturado, Newton en el exceso
        B-C X con w = W(X)."""
        r, c = self.r, self.c
        a, ia = self.tw[0], self.ia
        f = r(c["IS"] * self.exp2(r(v * c["k_f"])))
        s = r(r(c0 - v) + r(a * c["leak"]))
        af = r(a * f)
        wa = r(r(s + af) * self.recip(r(r(af * c["iVAF"]) + 1.0)))
        if wa < c["wthr"]:
            return r(v + wa)
        wc = min(wa, c["wsat"])
        fv = r(f * c["iVAF"])
        x = r(r(f - r(fv * wc)) - r(r(wc - s) * ia))
        x = max(x, c["x_min"])
        kd = r(fv + ia)
        for _ in range(COL_ITERS):
            w, dw = self.w_lookup(x)
            res = r(r(r(x - f) + r(fv * w)) + r(r(w - s) * ia))
            den = r(r(dw * kd) + 1.0)
            xn = max(r(x - r(res * self.recip(den))), c["x_min"])
            dx, x = r(xn - x), xn
        return r(v + r(w + r(dw * dx)))     # w final lineal

    def solve_q3(self, vth, dq, sat):
        """b3: tabla tab_n con la corrección de q, o tab_s saturado. El
        colector (c3) se resuelve una vez, después de decidir la
        saturación de la etapa 1."""
        r = self.r
        if sat:
            v = self.base_lookup(self.tab_s, vth, False)
        else:
            v0, dv = self.base_lookup(self.tab_n, vth)
            v = r(v0 - r(r(dq * r(r(vth - v0) * self.irn)) * dv))
        self.vb = v

    def q3_c0(self):
        r, t = self.r, self.tw
        return r(r(r(self.dh3 * t[1]) + t[3]) + r(self.dh5 * t[2]))

    # --- lazo del emisor -------------------------------------------------
    def lambert(self, y):
        r, c = self.r, self.c
        if y < c["w0_series"]:
            p = r(c["c_w3"] - r(y * c["c_w4"]))
            p = r(1.0 - r(y * p))
            p = r(1.0 - r(y * p))
            return r(y * p)
        return self.coef_lookup(self.w0_tab, "kb_w0", "tm_w0", y, False)

    def loop1(self, vx, ism, kr):
        """z = rs·ism·e^(κ(vx − z)) en forma cerrada (kr = κ·rs)."""
        r, c = self.r, self.c
        y = r(r(ism * kr) * self.exp2(r(vx * c["k_be1"])))
        return r(self.lambert(y) * c["ikap"])

    # --- paso ------------------------------------------------------------
    def step(self, x):
        """Una muestra interna; x en unidades de la Ampero. Devuelve w [V]
        (sin el volumen)."""
        r, c = self.r, self.c
        vin = r(x * c["kv"])
        dbeta = r(r(vin * c["kvin"]) + r(r(self.dh1 + self.dh4) * c["kh"]))
        db1p = r(r(c["ab"] * self.dc12) + dbeta)
        m = r(r(r(self.de2 - self.dc12) * c["iVAF"]) + c["mo"])
        ism = r(m * c["IS2"])
        vx = r(r(r(self.dh7 * c["r7p"]) - db1p) + c["vxo"])
        die_p = self.die
        z = self.loop1(vx, ism, c["kr7p"])
        v1 = r(vx - z)
        ie = r(z * c["g7p"])
        die = r(ie - c["ieo"])
        xg = r(ie * c["inf"])
        s = r(r(xg * c["r7p"]) + 1.0)
        mv = r(m * c["VAF"])
        dd = r(s * mv)
        nn = r(r(r(xg * c["ab"]) * mv) + r(ie * s))
        q = r(dd * self.recip(r(r(c["A0"] * dd) + nn)))
        de2 = r(r(self.dh7 - die) * c["r7p"])
        dir3 = max(r(-c["ir3o"]), r(-r(db1p * c["iR3"])))
        acc = r(r(r(die + dir3) + r(c["G4"] * dbeta)) -
                r(self.dh4 + r(c["A0"] * self.dc12)))
        dp = r(r(q * acc) + self.dc12)
        lim_p = r(r(r(self.dh7 - die_p) * c["r7p"]) + c["ksat"])
        h2 = r(self.dh2 * c["iG2"])
        # Sin saturar: Q3 con el Thevenin de la etapa 1.
        vth = r(r(dp - h2) + c["b3o"])
        rth = r(q + self.rf3)
        self.solve_q3(vth, r(q - c["q_nom"]), False)
        dvb = r(vth - self.vb)
        # dc12 = dp − q·dvb/rth ≤ lim_p, sin dividir (rth > 0)
        if r(r(dp - lim_p) * rth) <= r(q * dvb):
            ibr = r(dvb * self.recip(rth))
            dc12 = r(dp - r(q * ibr))
            dc12 = min(dc12, r(de2 + c["ksat"]))
            db1 = r(r(c["ab"] * dc12) + dbeta)
        else:
            # Etapa 1 saturada: c12 en el tope y el lazo con la base.
            dc12 = lim_p
            vth = r(r(dc12 - h2) + c["b3o"])
            self.solve_q3(vth, 0.0, True)
            ibr = r(r(vth - self.vb) * self.gs)
            db10 = r(r(c["ab"] * dc12) + dbeta)
            dir3 = max(r(-c["ir3o"]), r(-r(db10 * c["iR3"])))
            dct = r(r(r(dc12 * c["iR5G4"]) - r(c["G4"] * db10)) +
                    r(self.dh4 + ibr))
            vx = r(r(r(self.dh7 * c["r7p"]) - db10) + c["vxo"])
            vx = r(vx - r(r(r(dir3 - dct) - c["ieo"]) * c["kh"]))
            z = self.loop1(vx, ism, c["krss"])
            v1 = r(vx - z)
            ie = r(z * c["grss"])
            die = r(ie - c["ieo"])
            de2 = r(r(self.dh7 - die) * c["r7p"])
            db1 = r(r(r(r(die + dir3) - dct) * c["kh"]) + db10)
        # c3 dado b3 y la red del colector (Tone) con u = c3.
        self.u = self.collector(self.vb, self.q3_c0())
        t = self.tw
        du = r(self.u - c["uo"])
        dh3, dh5 = self.dh3, self.dh5
        self.dh3 = r(r(r(du * t[4]) + r(dh3 * t[5])) + r(dh5 * t[6]))
        self.dh5 = r(r(r(du * t[7]) + r(dh3 * t[8])) + r(dh5 * t[9]))
        w = r(r(r(du * t[10]) + r(dh3 * t[11])) + r(dh5 * t[12]))
        # Historias de la etapa 1.
        self.dh1 = r(r(r(db1 - vin) * c["G1x2"]) - self.dh1)
        self.dh4 = r(r(r(db1 - dc12) * c["G4x2"]) - self.dh4)
        self.dh7 = r(r(de2 * c["G7x2"]) - self.dh7)
        self.dh2 = r(r(ibr + ibr) + self.dh2)
        self.dc12, self.de2, self.die, self.ibr, self.v1 = (dc12, de2, die,
                                                            ibr, v1)
        return w


# --- Datos para el ensamblador (effects/tone-bender-4x/tb4_data.inc) -----

# Constantes en el orden de kconst (DM(K_nombre,I1), I1 = kconst + KBIAS):
# las primeras 64 se pueden leer en paralelo con un cómputo.
KCONST = (
    "kv", "kvin", "kh", "ab", "iVAF", "mo", "IS2", "r7p", "vxo", "k_be1",
    "inf", "g7p", "VAF", "A0", "ieo", "iR3", "-ir3o", "G4", "ksat", "iG2",
    "b3o", "rss", "grss", "iR5G4", "uo", "G1x2", "G4x2", "G7x2", "q_nom",
    "kr7p", "krss", "ikap", "one", "two", "three", "IS", "k_f", "leak",
    "wthr", "kb_w0", "x_min", "zero", "bka", "kb_w", "tm_w", "w0_series",
    "c_w3", "c_w4", "ihb", "hb", "tm_w0", "exp_max", "kb_b", "tm_b",
    # armado de las tablas de la base
    "k_d", "k_e", "isd", "a_f", "a_e", "c_i", "d_d", "d_f", "d_e",
    "dv_max",
    # solo en lecturas sueltas (fuera de −32..31)
    "exp_min", "wsat", "vth_lo", "v_start", "vo")
KBIAS = 32


def kconst_values(fx):
    c = dict(fx.c)
    c["-ir3o"] = -c["ir3o"]
    c["exp_min"], c["exp_max"] = sm.EXP_MIN2, sm.EXP_MAX2
    c["one"], c["two"] = 1.0, 2.0
    return [c[n] for n in KCONST]


def asm_data(fx=None):
    """Texto de tb4_data.inc (como tb_sharc_model.asm_data, con las tablas
    W y W0 en la memoria interna y fuzz_t de tres palabras)."""
    fx = fx or SharcToneBender4()
    eq = []
    for k, taps in enumerate(STAGES):
        c, _, lag = sm.hb.halfband_phases(taps, 1.0)
        n = len(c)
        eq += [(f"HB{k}_N", n), (f"HB{k}_M", 2 * n), (f"HB{k}_LAG", lag),
               (f"HB{k}_BUF", 4 * n), (f"HB{k}_LA", lag + 1),
               (f"HB{k}_ABUF", 2 * (lag + 1))]
    eq += [("P_TONE", P_TONE), ("P_VOLUME", P_VOLUME), ("P_FUZZ", P_FUZZ)]
    eq += [("TONE_WORDS", TONE_WORDS), ("TONE_SEGMENTS", TONE_SEGMENTS),
           ("KWORDS", len(KCONST)), ("KBIAS", KBIAS), ("NB", NB), ("NB2", 2 * NB),
           ("U1_SLIDE", 128), ("U1_LEN", 128 + 13), ("D1_SLIDE", 128),
           ("D1_LEN", 128 + 26),
           ("W_STRIDE", len(fx.w_tab[0])), ("W0_STRIDE", len(fx.w0_tab[0])),
           ("BUILD_ITERS", BUILD_ITERS), ("BUILD_FIRST", BUILD_FIRST),
           ("BUILD_FAST", BUILD_FAST), ("BUILD_EVERY", BUILD_EVERY), ("COL_ITERS", COL_ITERS),
           ("W_N", len(fx.w_tab)), ("W0_N", len(fx.w0_tab))]
    eq += [(sm._name(n), i - KBIAS) for i, n in enumerate(KCONST)]
    out = ["; Generado por: python3 -B tools/tb4_sharc_model.py --data "
           "effects/tone-bender-4x/tb4_data.inc", "; No editar a mano.", ""]
    out += [f"        .equ {k}, {v}" for k, v in eq]
    out += ["", "        .data DATA_TABLES"]
    for k, taps in enumerate(STAGES):
        for name, gain in (("up", 2.0), ("dn", 1.0)):
            c, mid, _ = sm.hb.halfband_phases(taps, gain)
            out += sm._floats(f"{name}{k}_c", c + [mid])
    out += sm._floats("exp2_c", EXP2_C)
    out += sm._floats("kconst", kconst_values(fx))
    out += sm._floats("w_t", [v for row in fx.w_tab for v in row], 7)
    out += sm._floats("w0_t", [v for row in fx.w0_tab for v in row], 4)
    out += sm._floats("tone_scale", [sm.TONE_SCALE])
    out += ["", "        .data TABLE_BASE"]
    out += sm._floats("fuzz_t", [v for row in fx.t_fuzz for v in row], 3)
    out += sm._floats("vol_t", fx.t_vol)
    out.append("tone_t:")
    for row in fx.t_tone:
        out += sm._floats(None, row, per_line=TONE_WORDS)
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--data":
        with open(sys.argv[2], "w", encoding="utf-8") as fh:
            fh.write(asm_data())
    else:
        print(__doc__)
