#!/usr/bin/env python3
"""Modelo de referencia float32 del Fuzz Factory para el SHARC (plan B, B2).

Reproduce el modelo híbrido (fuzz_hybrid_model.FuzzHybrid, float64) tal
como lo ejecutará el módulo ensamblado: cada operación de float se redondea
a float32 (sharc_sim.sharc_float) en el MISMO ORDEN que el ensamblador, así
que el módulo, en el simulador, tiene que dar exactamente estos valores
(B3). Cada línea de cómputo de este archivo es una instrucción del SHARC.

Diferencias con el modelo float64, todas para que quepa y corra en el
módulo (27 KB en total, código y tablas):
- Tablas compactas (COMPACT) de 8 bits por valor, cuatro por palabra, con
  escala y desplazamiento por campo; todo lo logarítmico se guarda en log2.
- fp, fe y ke no dependen del nivel (medido: casi no cambian el error).
- La normalización del nivel (1/(C·|pre(200 Hz)|)) se interpola de la tabla
  en vez de calcularse de las frecuencias.
- tanh y su integral (ADAA) salen de una tabla de tanh lineal por tramos y
  su integral exacta (cuadrática por tramos); en el cálculo por bloque, de
  exp2. log2, exp2, 1/x, 1/raíz(x) y tan son aproximaciones con
  polinomios y trucos de bits, sin RECIPS ni tablas del SHARC.
- Los filtros de entrada son cuatro secciones de 1.er orden en cascada (en
  float32 son más estables que un biquad con polos cerca de 1).
- Sobremuestreo 4x con semibandas polifásicas (las mismas que el modelo).

Contrato (el del gate, effects/gate-asimetrico/): process(buffer, params)
con el buffer en pares (x0, x1); lee x0 y escribe la salida en los dos.
params: 5 enteros de 0 a 255 en el orden de PARAM_NAMES; internamente
las perillas van en el orden (vol, drive, gate, comp, stab_r).
"""

import math
import struct

import fuzz_hybrid_model as fhm
from sharc_sim import sharc_float

f32 = sharc_float
MASK = 0xFFFFFFFF

FS = 44100
OS = 4
FSI = FS * OS
BLOCK = fhm.BLOCK
PARAM_MAX = 255
# Orden de params: el de las perillas de Sound Clone (Gain, VOL, Bass,
# Middle, Treble), donde se instala el efecto.
PARAM_NAMES = ("drive", "volume", "gate", "comp", "stab")

# Tablas compactas: subconjunto de las grillas del ajuste (hibrido.json).
COMPACT = {"gate": (0.0, 0.05, 0.1, 0.3, 0.5, 1.0),
           "comp": (0.0, 0.05, 0.1, 0.3, 0.5, 1.0),
           "drive": (0.0, 0.5, 1.0),
           "stab": (0.0, 1.0)}
KNOB_FIELDS = ("lfl1", "lfl2", "lfh1", "lfh2", "la0", "lnorm", "lfp", "lfe",
               "ke")
LEVEL_FIELDS = ("b0", "lvp", "lvn", "lr", "ltc", "ltd")
FF_BYTES = 48               # bytes por registro (los 45 campos + relleno)
LOCK_WORD = 11              # palabra del registro con la tabla del enganche
OSC_COMPACT = ((0.02, 0.1, 0.3, 0.75, 1.0), (0.0, 0.05, 0.18, 0.5, 1.0),
               (0.0, 0.05, 0.18, 0.5, 1.0), (0.0, 0.5, 0.7, 0.9, 1.0))
OSC_FIELDS = ("lvpp", "lf", "duty")
CLIP_H = 1.0 / 32.0         # paso de la tabla de tanh
CLIP_N = 192                # tramos: cubre x en [0, 6]
ADAA_EPS = 1e-3             # |du| relativo debajo del cual se usa el punto
                            # medio (en float32 la diferencia se cancela)
LOG2E = 1.0 / math.log(2.0)


def bits(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


def from_bits(b):
    return f32(struct.unpack("<f", struct.pack("<I", b & MASK))[0])


def _signed(v):
    v &= MASK
    return v - (1 << 32) if v & 0x80000000 else v


# --- Polinomios (ajustados en float64, guardados en float32) ---------------

def _lsq_poly(fn, lo, hi, degree, n=2000, fixed0=None):
    """Mínimos cuadrados de grado degree en [lo, hi]; con fixed0, el
    término constante queda fijo (y el polinomio se ajusta a fn − fixed0)."""
    xs = [lo + (hi - lo) * (k + 0.5) / n for k in range(n)]
    first = 0 if fixed0 is None else 1
    pw = list(range(first, degree + 1))
    a = [[sum(x ** (i + j) for x in xs) for j in pw] for i in pw]
    b = [sum((fn(x) - (fixed0 or 0.0)) * x ** i for x in xs) for i in pw]
    for c in range(len(pw)):                  # Gauss con pivote parcial
        p = max(range(c, len(pw)), key=lambda r: abs(a[r][c]))
        a[c], a[p], b[c], b[p] = a[p], a[c], b[p], b[c]
        for r in range(c + 1, len(pw)):
            m = a[r][c] / a[c][c]
            a[r] = [x - m * y for x, y in zip(a[r], a[c])]
            b[r] -= m * b[c]
    sol = [0.0] * len(pw)
    for r in reversed(range(len(pw))):
        sol[r] = (b[r] - sum(a[r][k] * sol[k]
                             for k in range(r + 1, len(pw)))) / a[r][r]
    coefs = ([] if fixed0 is None else [fixed0]) + sol
    return [f32(c) for c in coefs]


LOG2_C = _lsq_poly(lambda t: math.log2(1.0 + t) / t if t else LOG2E,
                   0.0, 1.0, 6)          # log2(1+t) = t·p(t)
EXP2_C = _lsq_poly(lambda f: 2.0 ** f, -0.5, 0.5, 6, fixed0=1.0)
TAN_C = [f32(c) for c in (1.0, 1.0 / 3.0, 2.0 / 15.0, 17.0 / 315.0,
                          62.0 / 2835.0)]   # tan(x) = x·p(x²)


def _horner(coefs, t):
    p = coefs[-1]
    for c in reversed(coefs[:-1]):
        p = f32(f32(p * t) + c)
    return p


# --- Funciones con operaciones del SHARC -----------------------------------

def log2f(x):
    """log2 de x > 0 normal: exponente + polinomio de la mantisa."""
    b = bits(x)
    e = f32(float(((b >> 23) & 0xFF) - 127))
    m = from_bits((b & 0x7FFFFF) | 0x3F800000)
    t = f32(m - 1.0)
    return f32(e + f32(t * _horner(LOG2_C, t)))


def _round_even(y):
    return int(round(y))            # FIX del SHARC (al par más cercano)


def exp2f(y):
    """2^y con y recortado a [−125, 126]: 2^n por suma al exponente."""
    y = min(max(y, -125.0), 126.0)
    n = _round_even(y)
    f = f32(y - f32(float(n)))
    p = _horner(EXP2_C, f)
    return from_bits(bits(p) + ((n << 23) & MASK))


def recipf(x):
    """1/x para x > 0: semilla con la constante mágica y 3 de Newton."""
    y = from_bits(0x7EF311C3 - bits(x))
    for _ in range(3):
        e = f32(x * y)
        e = f32(2.0 - e)
        y = f32(y * e)
    return y


def rsqrtf(x):
    """1/raíz(x) para x ≥ 1: semilla mágica y 3 de Newton."""
    y = from_bits(0x5F3759DF - (bits(x) >> 1))
    for _ in range(3):
        t = f32(y * y)
        t = f32(x * t)
        t = f32(0.5 * t)
        t = f32(1.5 - t)
        y = f32(y * t)
    return y


LOG2_PI_FSI = f32(math.log2(math.pi / FSI))


def first_order_a1(lf):
    """a1 = (k − 1)/(k + 1) de la sección bilineal en f = 2^lf, k = tan(πf/fs)."""
    x = exp2f(f32(lf + LOG2_PI_FSI))
    x = min(x, f32(0.4))
    x2 = f32(x * x)
    k = f32(x * _horner(TAN_C, x2))
    num = f32(k - 1.0)
    den = f32(k + 1.0)
    return f32(num * recipf(den))


def tanh_e(x):
    """(tanh(x), 1 − tanh²(x)) para x ≥ 0 con e = 2^(−2·log2e·x)."""
    e = exp2f(f32(f32(-2.0 * LOG2E) * x))
    d = f32(1.0 + e)
    inv = recipf(d)
    t = f32(f32(1.0 - e) * inv)
    s = f32(f32(4.0 * e) * f32(inv * inv))
    return t, s


def leak_coef(ltau):
    """1 − exp(−1/(τ·fs)) con τ = 2^ltau."""
    q = exp2f(f32(f32(-ltau) - f32(math.log2(FSI))))
    return f32(1.0 - exp2f(f32(f32(-LOG2E) * q)))


# --- Tabla del recorte (tanh lineal por tramos e integral exacta) ----------

def clip_table():
    """T[k] = tanh(k·h) y L[k] = ∫ de la interpolación lineal de T."""
    t = [f32(math.tanh(k * CLIP_H)) for k in range(CLIP_N + 1)]
    lint, acc = [0.0], 0.0
    for k in range(CLIP_N):
        acc += CLIP_H * 0.5 * (t[k] + t[k + 1])
        lint.append(f32(acc))
    return t, lint


CLIP_T, CLIP_L = clip_table()
CLIP_X = f32(CLIP_N * CLIP_H)
INV_H = f32(1.0 / CLIP_H)
HALF_H = f32(0.5 * CLIP_H)


def clip_norm(x):
    """(T(x), L(x)) de la tabla para x ≥ 0."""
    if x >= CLIP_X:
        return 1.0, f32(CLIP_L[-1] + f32(x - CLIP_X))
    y = f32(x * INV_H)
    k = int(y)                         # TRUNC
    d = f32(y - f32(float(k)))
    t0 = CLIP_T[k]
    dt = f32(CLIP_T[k + 1] - t0)
    t = f32(t0 + f32(d * dt))
    q = f32(f32(HALF_H * dt) * d)      # L = L[k] + d·(h·T[k] + d·h·dT/2)
    q = f32(q + f32(CLIP_H * t0))
    return t, f32(CLIP_L[k] + f32(d * q))


# --- Tablas empaquetadas ------------------------------------------------------

def _sub_index(grid, values):
    return [min(range(len(grid)), key=lambda i: abs(grid[i] - v))
            for v in values]


def _knob_fields(params, key, c_sine):
    """Campos que dependen solo de las perillas (float64)."""
    ac = fhm.interp_ac(params, key)
    core = [fhm.interp_core(params, key, lv) for lv in params["levels"]]
    mean = lambda n: sum(math.log2(c[n]) for c in core) / len(core)
    return {"lfl1": math.log2(ac["fl1"]), "lfl2": math.log2(ac["fl2"]),
            "lfh1": math.log2(ac["fh1"]), "lfh2": math.log2(ac["fh2"]),
            "la0": ac["a0_db"] / (20.0 * math.log10(2.0)),
            "lnorm": -math.log2(c_sine * fhm.analog_shape(fhm.NOTE_F, ac)),
            "lfp": mean("fp"), "lfe": mean("fe"),
            "ke": sum(c["ke"] for c in core) / len(core)}


def _level_fields(params, key, level):
    c = fhm.interp_core(params, key, level)
    return {"b0": c["b0"], "lvp": math.log2(c["vp"]),
            "lvn": math.log2(c["vn"]), "lr": math.log2(c["r"]),
            "ltc": math.log2(c["tc"]), "ltd": math.log2(c["td"])}


def _quantize(rows, names):
    """{campo: (desplazamiento, escala)} y filas de bytes: v ≈ d + e·q."""
    scale = {}
    for n in names:
        vals = [r[n] for r in rows]
        lo, hi = min(vals), max(vals)
        scale[n] = (f32(lo), f32((hi - lo) / 255.0 if hi > lo else 0.0))
    qrows = []
    for r in rows:
        qrows.append([0 if scale[n][1] == 0.0 else
                      max(0, min(255, round((r[n] - scale[n][0]) /
                                            scale[n][1]))) for n in names])
    return scale, qrows


def build_tables(params=None, fine=False):
    """Tablas del módulo desde hibrido.json: un registro de bytes por punto
    de las grillas compactas (gate, comp, drive, stab), con los campos
    KNOB_FIELDS y LEVEL_FIELDS por nivel. fine: con la grilla completa del
    ajuste (variante de prueba que ocupa dos ranuras)."""
    params = params or fhm.load_params()
    c_sine = fhm.sine_env(params["tau_r"] / params["tau_a"])
    grids = ([tuple(g) for g in params["grids"]] if fine else
             [COMPACT[n] for n in ("gate", "comp", "drive", "stab")])
    rows, keys = [], [(g, c, d, s) for g in grids[0] for c in grids[1]
                      for d in grids[2] for s in grids[3]]
    for key in keys:
        r = _knob_fields(params, key, c_sine)
        for i, lv in enumerate(params["levels"]):
            r.update({f"{n}{i}": v for n, v in
                      _level_fields(params, key, lv).items()})
        rows.append(r)
    names = list(KNOB_FIELDS) + [f"{n}{i}" for i in
                                 range(len(params["levels"]))
                                 for n in LEVEL_FIELDS]
    scale, qrows = _quantize(rows, names)
    lock = build_lock(params, qrows)
    return {"grids": grids, "names": names, "scale": scale, "rows": qrows,
            "lock": lock,
            "levels": [f32(math.log2(v)) for v in params["levels"]],
            "c_sine": f32(c_sine), "osc": build_osc(params),
            "vol_grid": params["grid"],
            "vol_gain": [f32(10.0 ** (g / 20.0))
                         for g in params["volume_db"]]}


def build_osc(params):
    """Oscilador: por punto de OSC_COMPACT, (log2 Vpp, log2 f, ciclo) en
    bytes; q = 0 en log2 Vpp marca "no oscila" (1..255 = valores)."""
    t = params["osc"]
    idx = [_sub_index(g, c) for g, c in zip(t["grids"], OSC_COMPACT)]
    cells = []
    for i0 in idx[0]:
        for i1 in idx[1]:
            for i2 in idx[2]:
                for i3 in idx[3]:
                    f = t["log_f"][i0][i1][i2][i3]
                    cells.append(None if f is None else {
                        "lvpp": t["vpp_db"][i0][i1][i2][i3] /
                        (20.0 * math.log10(2.0)),
                        "lf": f * LOG2E, "duty": t["duty"][i0][i1][i2][i3]})
    live = [c for c in cells if c]
    scale = {}
    for n in OSC_FIELDS:
        lo, hi = min(c[n] for c in live), max(c[n] for c in live)
        steps = 254.0 if n == "lvpp" else 255.0
        scale[n] = (f32(lo), f32((hi - lo) / steps))
    rows = []
    for c in cells:
        if c is None:
            rows.append([0, 0, 0])
            continue
        q = [round((c[n] - scale[n][0]) / scale[n][1]) for n in OSC_FIELDS]
        rows.append([q[0] + 1] + q[1:])
    return {"grids": [list(g) for g in OSC_COMPACT], "scale": scale,
            "rows": rows, "gate_l0": f32(t["gate_l0"]),
            "gate_p": t["gate_p"]}


# --- Semibandas polifásicas -------------------------------------------------

def halfband_phases(taps, gain):
    """(coeficientes de los pares simétricos, coeficiente central, retardo
    del central): y = Σ c[j]·(x[n−j] + x[n−M+1+j]) y gain·h[centro]."""
    n = len(taps)
    mid = (n - 1) // 2
    even = [taps[2 * j] * gain for j in range((n + 1) // 2)]
    m = len(even)
    return ([f32(v) for v in even[:m // 2]], f32(taps[mid] * gain),
            (mid - 1) // 2)


class HalfbandUp:
    """Interpolador por 2 (rellenar con ceros y filtrar, ganancia 2)."""

    def __init__(self, taps):
        self.c, self.mid, self.lag = halfband_phases(taps, 2.0)
        self.hist = [0.0] * (2 * len(self.c))

    def run(self, v):
        h = self.hist
        h.pop()
        h.insert(0, v)
        acc, last = 0.0, len(h) - 1
        for j, c in enumerate(self.c):
            p = f32(h[j] + h[last - j])
            acc = f32(acc + f32(c * p))
        return acc, f32(self.mid * h[self.lag])


class HalfbandDown:
    """Diezmador por 2: entra el par (a, b), a primero."""

    def __init__(self, taps):
        self.c, self.mid, self.lag = halfband_phases(taps, 1.0)
        self.hb = [0.0] * (2 * len(self.c))
        self.ha = [0.0] * (self.lag + 1)

    def run(self, a, b):
        self.ha.pop()
        self.ha.insert(0, a)
        self.hb.pop()
        self.hb.insert(0, b)
        h, acc, last = self.hb, 0.0, len(self.hb) - 1
        for j, c in enumerate(self.c):
            p = f32(h[j] + h[last - j])
            acc = f32(acc + f32(c * p))
        return f32(acc + f32(self.mid * self.ha[self.lag]))


# --- Constantes del motor -----------------------------------------------------

def engine_consts(t, params):
    """Constantes en float32 que el módulo lleva como datos."""
    fsi, levels = float(FSI), params["levels"]
    leak = lambda tau: f32(1.0 - math.exp(-1.0 / (tau * fsi)))
    return {"ka": leak(params["tau_a"]), "kr": leak(params["tau_r"]),
            "ks": leak(fhm.LEVEL_TAU),
            "dc_a": f32(math.exp(-2.0 * math.pi * fhm.DC_HZ / fsi)),
            "knob_a": f32(1.0 - math.exp(-BLOCK / (fhm.KNOB_TAU * FS))),
            "inv_csine": f32(1.0 / t["c_sine"]),
            "amin": f32(levels[0] / t["c_sine"]),
            "osc_inv_l0": f32(1.0 / t["osc"]["gate_l0"]),
            "osc_two_p": f32(2.0 * t["osc"]["gate_p"]),
            "osc_stab_inv": f32(1.0 / t["osc"]["grids"][0][0]),
            "lock_lo2": t["lock"]["lo2"], "lock_h2": t["lock"]["h2"],
            "lock_step2": t["lock"]["step2"],
            "lock_stab_inv": f32(1.0 / t["lock"]["grids"][0][0]),
            "fade_lo": f32(fhm.OSC_FADE[0]),
            "fade_k": f32(1.0 / (fhm.OSC_FADE[1] - fhm.OSC_FADE[0])),
            # constantes de las funciones (las mismas que usan arriba)
            "log2_pi_fsi": LOG2_PI_FSI, "m2log2e": f32(-2.0 * LOG2E),
            "mlog2e": f32(-LOG2E), "log2_fsi": f32(math.log2(FSI)),
            "clip_x": CLIP_X, "inv_h": INV_H, "half_h": HALF_H,
            "clip_h": f32(CLIP_H), "adaa_eps": f32(ADAA_EPS),
            "adaa_tiny": f32(1e-6), "inv_param": f32(1.0 / PARAM_MAX),
            "min_level": f32(2.0 ** -60), "min_ratio": f32(2.0 ** -40),
            "osc_dt0": f32(100.0 / FSI), "c_margin": f32(fhm.C_MARGIN)}


def bracket(grid, v):
    """(k, t) con v recortado a la grilla: k = último punto ≤ v (hasta
    n−2) y t = (v − g[k])·recipf(g[k+1] − g[k]) (el inverso del paso se
    calcula: no hay tablas de inversos)."""
    v = min(max(v, grid[0]), grid[-1])
    k = 0
    while k < len(grid) - 2 and v >= grid[k + 1]:
        k += 1
    return k, f32(f32(v - grid[k]) * recipf(f32(grid[k + 1] - grid[k])))


# --- Motor --------------------------------------------------------------------

def build_lock(params, qrows):
    """Tabla del enganche (hibrido.json, "lock"): sus valores de 4 bits,
    en el orden de _corners (Stab, Gate, Comp, Drive; Drive el menos
    significativo), van en el relleno de los registros de qrows (que se
    completan a FF_BYTES): el valor j en el registro j >> 2, palabra
    LOCK_WORD, bits 16 + 4·(j & 3). Así no ocupa memoria propia."""
    t = params["lock"]
    flat = [v for a in t["q"] for b in a for c in b for v in c]
    if len(flat) > 4 * len(qrows) or t["bits"] != 4:
        raise ValueError("la tabla del enganche no cabe en el relleno")
    for r in qrows:
        r.extend([0] * (FF_BYTES - len(r)))
    for j, q in enumerate(flat):
        r = qrows[j >> 2]
        r[46 + ((j & 3) >> 1)] |= q << (4 * (j & 1))
    hi = math.log2(fhm.LOCK_HOLD)
    lo = t["log_lo"] * LOG2E
    return {"grids": t["grids"], "lo2": f32(lo), "h2": f32(hi),
            "step2": f32((hi - lo) / ((1 << t["bits"]) - 1))}


class SharcFuzz:
    """El módulo en float32. process(xs, params) procesa una lista de
    muestras (los x0 del buffer) con los 5 parámetros de 0 a 255."""

    def __init__(self, tables=None, params=None, fine=False):
        params = params or fhm.load_params()
        self.t = tables or build_tables(params, fine)
        self.k = engine_consts(self.t, params)
        self.grids = [[f32(v) for v in g] for g in self.t["grids"]]
        self.ogrids = [[f32(v) for v in g] for g in self.t["osc"]["grids"]]
        self.vgrid = [f32(v) for v in self.t["vol_grid"]]
        self.words = [pack_row(r) for r in self.t["rows"]]
        self.owords = [pack_row(r)[0] for r in self.t["osc"]["rows"]]
        self.lgrids = [[f32(v) for v in g] for g in self.t["lock"]["grids"]]
        self.knobs = None
        self.reset()

    def reset(self):
        """Estado en cero (init y paso de apagado a encendido)."""
        inner = fhm.halfband_taps()
        outer = fhm.halfband_taps(fhm.OUTER_TAPS, fhm.OUTER_BETA)
        self.up = (HalfbandUp(outer), HalfbandUp(inner))
        self.down = (HalfbandDown(inner), HalfbandDown(outer))
        self.pre = [[0.0, 0.0] for _ in range(4)]      # (x1, y1)
        self.env = self.env_m = self.env_s = 0.0
        self.c = self.u1 = self.f1 = self.x1 = self.lp = self.hp = 0.0
        self.dc_x = self.dc_y = self.phase = 0.0
        self.count = 0

    def targets(self, params):
        """Perillas de 0 a 1 en el orden interno (vol, drive, gate_r,
        comp_r, stab_r). Gate, Comp y Stab invertidos: a la derecha, 0 Ω
        (como el pedal: spice/README.md, "Sentido de las perillas")."""
        ip = self.k["inv_param"]
        v = [f32(float(p) * ip) for p in params]
        for i in (2, 3, 4):
            v[i] = f32(1.0 - v[i])
        v[0], v[1] = v[1], v[0]
        return v

    def process(self, xs, params):
        return self.run(xs, self.targets(params))

    def run(self, xs, tgt):
        """Como process, con las perillas ya en 0..1 (vol, drive, gate,
        comp, stab_r)."""
        if self.knobs is None:
            self.knobs = list(tgt)
        out = []
        for x in xs:
            if self.count == 0:
                self._block(tgt)
                self.count = BLOCK
            self.count -= 1
            out.append(self._sample(x))
        return out

    def _sample(self, x):
        a, b = self.up[0].run(x)
        a1, a2 = self.up[1].run(a)
        b1, b2 = self.up[1].run(b)
        y = [self._core(v) for v in (a1, a2, b1, b2)]
        p = self.down[0].run(y[0], y[1])
        q = self.down[0].run(y[2], y[3])
        return f32(self.vol * self.down[1].run(p, q))

    # --- por bloque ---------------------------------------------------------

    def _smooth(self, tgt):
        a = self.k["knob_a"]
        for i, v in enumerate(tgt):
            d = f32(v - self.knobs[i])
            self.knobs[i] = f32(self.knobs[i] + f32(d * a))

    def _corners(self, grids, values):
        """[(peso, índice de registro)] de las 16 esquinas; el bit i de la
        esquina es el eje i y el eje 0 es el más significativo del índice."""
        br = [bracket(g, v) for g, v in zip(grids, values)]
        sizes = [len(g) for g in grids]
        out = []
        for corner in range(16):
            w, idx = None, 0
            for axis, (k, t) in enumerate(br):
                bit = (corner >> axis) & 1
                f = t if bit else f32(1.0 - t)
                w = f if w is None else f32(w * f)
                idx = idx * sizes[axis] + k + bit
            out.append((w, idx))
        return out

    def _fields(self, corners):
        """Valores de los 45 campos: Σ peso·q por campo (esquinas en orden)
        y luego d + e·Σ."""
        acc = [0.0] * (4 * len(self.words[0]))
        for wi in range(len(self.words[0])):
            for w, idx in corners:
                word = self.words[idx][wi]
                for b in range(4):
                    q = f32(float((word >> (8 * b)) & 0xFF))
                    acc[4 * wi + b] = f32(acc[4 * wi + b] + f32(w * q))
        out = {}
        for j, n in enumerate(self.t["names"]):
            d, e = self.t["scale"][n]
            out[n] = f32(d + f32(e * acc[j]))
        return out

    def _level(self, v):
        """Nivel de la nota (V de entrada equivalentes) y su log2."""
        level = f32(self.env_s * exp2f(v["lnorm"]))
        return level, log2f(max(level, self.k["min_level"]))

    def _level_fields(self, v, ll):
        """Campos por nivel interpolados en la grilla de niveles (log2)."""
        k, t = bracket(self.t["levels"], ll)
        return {n: f32(v[f"{n}{k}"] + f32(t * f32(
            v[f"{n}{k + 1}"] - v[f"{n}{k}"]))) for n in LEVEL_FIELDS}

    def _lock_rel(self, key):
        """log2(l_rel / LOCK_HOLD) ≤ 0 (fhm.interp_lock): Σ peso·valor de
        las 16 esquinas de la tabla del enganche (en el relleno de los
        registros) y desvanecido hacia Stab = 0."""
        k, acc = self.k, 0.0
        for w, j in self._corners(self.lgrids, key):
            word = self.words[j >> 2][LOCK_WORD]
            q = f32(float((word >> (16 + 4 * (j & 3))) & 0xF))
            acc = f32(acc + f32(w * q))
        rel = f32(f32(k["lock_lo2"] + f32(k["lock_step2"] * acc)) -
                  k["lock_h2"])
        rel = f32(rel * min(f32(key[0] * k["lock_stab_inv"]), 1.0))
        return min(rel, 0.0)

    def _lock_gain(self, ll, key):
        """log2 de fhm.lock_gain sin ramas: max(0, min(H − l, (H − R) +
        4·(l − R))) con H = log2 LOCK_HOLD, R = log2 l_rel, l = log2 nivel."""
        rel = self._lock_rel(key)
        a = f32(self.k["lock_h2"] - ll)
        b = f32(f32(-rel) + f32(4.0 * f32(f32(-a) - rel)))
        return max(min(a, b), 0.0)

    def _block(self, tgt):
        self._smooth(tgt)
        vol, drive, gate, comp, stab = self.knobs
        v = self._fields(self._corners(self.grids,
                                       (gate, comp, drive, stab)))
        level, ll = self._level(v)
        lg = self.lg = self._lock_gain(ll, (stab, gate, comp, drive))
        gain = exp2f(lg)
        self._set_filters(v)
        self._set_core(v, self._level_fields(v, f32(ll + lg)), gain)
        self._set_osc(f32(level * gain), (stab, gate, comp, drive))
        k, t = bracket(self.vgrid, vol)
        g = self.t["vol_gain"]
        self.vol = f32(g[k] + f32(t * f32(g[k + 1] - g[k])))

    def g_in_log2(self):
        """log2 de la ganancia del enganche del último bloque (pruebas)."""
        return self.lg

    def _set_filters(self, v):
        self.pre_a = [first_order_a1(v[n])
                      for n in ("lfl1", "lfl2", "lfh1", "lfh2")]
        self.lp_a1 = first_order_a1(v["lfp"])
        self.lp_b = f32(f32(1.0 + self.lp_a1) * 0.5)
        self.hp_a1 = first_order_a1(v["lfe"])
        self.hp_b = f32(f32(1.0 - self.hp_a1) * 0.5)
        self.ke = v["ke"]
        self.pre_b = [f32(f32(1.0 - a) * 0.5) for a in self.pre_a[:2]] + \
            [f32(f32(1.0 + a) * 0.5) for a in self.pre_a[2:]]

    def _set_core(self, v, lv, gain):
        """Núcleo con la nota vista con la ganancia del enganche (gain): la
        envolvente que lee y, en _core, la entrada (gs = g·gain)."""
        k = self.k
        self.vp, self.vn = exp2f(lv["lvp"]), exp2f(lv["lvn"])
        self.ivp, self.ivn = recipf(self.vp), recipf(self.vn)
        self.vp2, self.vn2 = f32(self.vp * self.vp), f32(self.vn * self.vn)
        b0 = lv["b0"]
        vb, ivb = (self.vp, self.ivp) if b0 >= 0.0 else (self.vn, self.ivn)
        lim = f32(fhm.B0_MAX * vb)
        b0 = min(max(b0, f32(-lim)), lim)
        t0, s0 = tanh_e(f32(abs(b0) * ivb))
        rest = f32(vb * t0)
        self.b0, self.rest = b0, (rest if b0 >= 0.0 else f32(-rest))
        self.g = f32(exp2f(v["la0"]) * recipf(s0))
        self.gs = f32(self.g * gain)
        a = f32(f32(self.env_s * k["inv_csine"]) * gain)
        amin = f32(k["amin"] * exp2f(f32(-v["lnorm"])))
        a = max(a, amin)
        self.theta = f32(b0 + f32(f32(exp2f(lv["lr"]) * self.g) * a))
        amp = f32(f32(self.env * k["inv_csine"]) * gain)
        top = f32(f32(k["c_margin"] * self.g) * amp)
        top = f32(f32(b0 + top) - self.theta)
        self.c = min(self.c, max(top, 0.0))     # fhm.Core.bound
        self.kc, self.kd = leak_coef(lv["ltc"]), leak_coef(lv["ltd"])
        self.f1 = self._integral(self.u1)[1]

    def _set_osc(self, level, key):
        k, o = self.k, self.t["osc"]
        ws = av = af = ad = 0.0
        for w, idx in self._corners(self.ogrids, key):
            word = self.owords[idx]
            q0 = word & 0xFF
            if q0:
                ws = f32(ws + w)
                av = f32(av + f32(w * f32(float(q0 - 1))))
                af = f32(af + f32(w * f32(float((word >> 8) & 0xFF))))
                ad = f32(ad + f32(w * f32(float((word >> 16) & 0xFF))))
        if ws == 0.0:
            self.vpp, self.dt, self.duty = 0.0, k["osc_dt0"], 0.5
        else:
            inv = recipf(ws)
            val = [f32(o["scale"][n][0] + f32(o["scale"][n][1] * f32(a * inv)))
                   for n, a in zip(OSC_FIELDS, (av, af, ad))]
            fade = f32(f32(ws - k["fade_lo"]) * k["fade_k"])
            fade = min(max(fade, 0.0), 1.0)
            fade = f32(fade * min(f32(key[0] * k["osc_stab_inv"]), 1.0))
            ratio = max(f32(level * k["osc_inv_l0"]), k["min_ratio"])
            q = exp2f(f32(k["osc_two_p"] * log2f(ratio)))
            gate = rsqrtf(f32(1.0 + q))
            self.vpp = f32(f32(fade * exp2f(val[0])) * gate)
            self.dt = min(exp2f(f32(val[1] - f32(math.log2(FSI)))),
                          f32(0.25))
            two = f32(2.0 * self.dt)
            self.duty = min(max(val[2], two), f32(1.0 - two))
        self.inv_dt = recipf(self.dt)
        self.one_m_dt = f32(1.0 - self.dt)

    # --- por muestra interna -------------------------------------------------

    def _integral(self, u):
        """(v, F(u)) con F = v²·L(|u|/v) del lado de u."""
        if u >= 0.0:
            v, iv, v2 = self.vp, self.ivp, self.vp2
        else:
            v, iv, v2 = self.vn, self.ivn, self.vn2
        return v, f32(v2 * clip_norm(f32(abs(u) * iv))[1])

    def _clip(self, u):
        if u >= 0.0:
            return f32(self.vp * clip_norm(f32(u * self.ivp))[0])
        return f32(-f32(self.vn * clip_norm(f32(f32(-u) * self.ivn))[0]))

    def _adaa(self, u):
        _, f = self._integral(u)
        du = f32(u - self.u1)
        thr = f32(f32(abs(u) * self.k["adaa_eps"]) + self.k["adaa_tiny"])
        if abs(du) > thr:
            w = f32(f32(f - self.f1) * recipf(abs(du)))
            if du < 0.0:
                w = f32(-w)
        else:
            w = self._clip(f32(f32(u + self.u1) * 0.5))
        self.u1, self.f1 = u, f
        return w

    def _blep(self, t):
        if t < self.dt:
            q = f32(t * self.inv_dt)
            r = f32(q + q)
            r = f32(r - f32(q * q))
            return f32(r - 1.0)
        if t > self.one_m_dt:
            q = f32(f32(t - 1.0) * self.inv_dt)
            r = f32(f32(q * q) + q)
            r = f32(r + q)
            return f32(r + 1.0)
        return 0.0

    def _osc(self):
        t = self.phase
        ph = f32(t + self.dt)
        if ph >= 1.0:
            ph = f32(ph - 1.0)
        self.phase = ph
        if self.vpp == 0.0:
            return 0.0
        d = self.duty
        t2 = f32(t - d)
        if t2 < 0.0:
            t2 = f32(t2 + 1.0)
        v = f32(self._blep(t) - self._blep(t2))
        v = f32(v * 0.5)
        v = f32(v + (1.0 if t < d else 0.0))
        v = f32(v - d)
        return f32(self.vpp * v)

    def _core(self, x):
        k, s = self.k, x
        for i, st in enumerate(self.pre):
            a, b = self.pre_a[i], self.pre_b[i]
            d = f32(s - st[0]) if i < 2 else f32(s + st[0])
            y = f32(f32(b * d) - f32(a * st[1]))
            st[0], st[1], s = s, y, y
        r = abs(s)
        lk = k["ka"] if r > self.env else k["kr"]
        self.env = f32(self.env + f32(lk * f32(r - self.env)))
        self.env_m = f32(self.env_m + f32(k["ks"] * f32(self.env - self.env_m)))
        self.env_s = f32(self.env_s + f32(k["ks"] * f32(self.env_m - self.env_s)))
        u = f32(f32(self.b0 - f32(self.gs * s)) - self.c)
        if u > self.theta:
            self.c = f32(self.c + f32(self.kc * f32(u - self.theta)))
        self.c = f32(self.c - f32(self.kd * self.c))
        w = f32(self._adaa(u) - self.rest)
        self.lp = f32(f32(self.lp_b * f32(w + self.x1)) -
                      f32(self.lp_a1 * self.lp))
        self.hp = f32(f32(self.hp_b * f32(w - self.x1)) -
                      f32(self.hp_a1 * self.hp))
        self.x1 = w
        nv = f32(-f32(self.lp + f32(self.ke * self.hp)))
        self.dc_y = f32(f32(nv - self.dc_x) + f32(k["dc_a"] * self.dc_y))
        self.dc_x = nv
        return f32(self.dc_y + self._osc())


def pack_row(row):
    """Bytes de un registro en palabras de 32 bits (byte 0 = bits 0-7),
    rellenando a múltiplo de 4."""
    row = list(row) + [0] * (-len(row) % 4)
    return [row[i] | row[i + 1] << 8 | row[i + 2] << 16 | row[i + 3] << 24
            for i in range(0, len(row), 4)]


# --- Fuente de datos para el ensamblador ----------------------------------------

def _floats(label, values, per_line=4):
    out = [f"{label}:"]
    for i in range(0, len(values), per_line):
        out.append("        .float " + ", ".join(repr(float(f32(v)))
                                                 for v in values[i:i + per_line]))
    return out


def _words(label, values, per_line=6):
    out = [f"{label}:"]
    for i in range(0, len(values), per_line):
        out.append("        .word " + ", ".join(f"0x{v:08X}"
                                                for v in values[i:i + per_line]))
    return out


def _equates(engine):
    """Tamaños e índices que usa el código (.equ)."""
    t, rw = engine.t, len(engine.words[0])
    eq = {"FF_RW": rw, "FF_BYTES": 4 * rw, "N_FIELDS": len(t["names"]),
          "FI_LEVEL0": len(KNOB_FIELDS), "LOCK_WORD": LOCK_WORD}
    eq.update({"FI_" + n.upper(): i for i, n in enumerate(KNOB_FIELDS)})
    for name, flt in (("UP1", engine.up[0]), ("UP2", engine.up[1])):
        eq.update({name + "_M": 2 * len(flt.c), name + "_N": len(flt.c),
                   name + "_LAG": flt.lag, name + "_BUF": 4 * len(flt.c)})
    for name, flt in (("DN1", engine.down[0]), ("DN2", engine.down[1])):
        eq.update({name + "_M": 2 * len(flt.c), name + "_N": len(flt.c),
                   name + "_LAG": flt.lag, name + "_LA": flt.lag + 1,
                   name + "_BUF": 4 * len(flt.c),
                   name + "_ABUF": 2 * (flt.lag + 1)})
    return [f"        .equ {k}, {v}" for k, v in eq.items()]


def _axes(engine):
    """Ejes para bracket: (grilla, n − 2, paso en el índice)."""
    def strides(sizes, unit):
        out = []
        for i in range(len(sizes)):
            out.append(unit * math.prod(sizes[i + 1:]))
        return out
    lines = []
    core = ("g_gate", "g_comp", "g_drive", "g_stab")
    osc = ("o_stab", "o_gate", "o_comp", "o_drive")
    lock = ("l_stab", "l_gate", "l_comp", "l_drive")
    for label, names, grids, unit in (
            ("ax_core", core, engine.grids, len(engine.words[0])),
            ("ax_osc", osc, engine.ogrids, 1),
            ("ax_lock", lock, engine.lgrids, 1)):
        st = strides([len(g) for g in grids], unit)
        lines.append(f"{label}:")
        for n, g, s in zip(names, grids, st):
            lines.append(f"        .word {n}, {len(g) - 2}, {s}")
    lines += ["ax_level:", f"        .word g_level, "
              f"{len(engine.t['levels']) - 2}, {len(LEVEL_FIELDS)}",
              "ax_vol:", f"        .word g_vol, {len(engine.vgrid) - 2}, 1"]
    return lines


def asm_data(engine):
    """Texto de ff_data.inc: tablas en SDRAM (TABLE_BASE) y constantes en
    la memoria interna (CONST_BASE)."""
    t, k = engine.t, engine.k
    lines = ["; Generado por tools/fuzz_sharc_model.py --data: no editar.",
             f"        .equ CLIP_N, {CLIP_N}"]
    lines += _equates(engine)
    lines += ["        .data TABLE_BASE"]
    lines += _words("ff_rows", [w for r in engine.words for w in r])
    lines += _words("ff_osc", engine.owords)
    lines += ["        .data CONST_BASE"]
    lines += _floats("ff_d", [t["scale"][n][0] for n in t["names"]])
    lines += _floats("ff_e", [t["scale"][n][1] for n in t["names"]])
    lines += _floats("osc_de", [v for n in OSC_FIELDS
                                for v in t["osc"]["scale"][n]])
    for names, grids in ((("g_gate", "g_comp", "g_drive", "g_stab"),
                          engine.grids),
                         (("o_stab", "o_gate", "o_comp", "o_drive"),
                          engine.ogrids),
                         (("l_stab", "l_gate", "l_comp", "l_drive"),
                          engine.lgrids)):
        for name, g in zip(names, grids):
            lines += _floats(name, g)
    lines += _floats("g_level", t["levels"])
    lines += _floats("g_vol", engine.vgrid)
    lines += _floats("vol_gain", t["vol_gain"])
    lines += _floats("clip_t", CLIP_T) + _floats("clip_l", CLIP_L)
    for name, flt in (("up1", engine.up[0]), ("up2", engine.up[1]),
                      ("dn1", engine.down[0]), ("dn2", engine.down[1])):
        lines += _floats(name + "_c", flt.c) + _floats(name + "_mid",
                                                       [flt.mid])
    lines += _axes(engine)
    lines += _floats("log2_c", LOG2_C) + _floats("exp2_c", EXP2_C)
    lines += _floats("tan_c", TAN_C)
    for name in sorted(k):
        lines += _floats("k_" + name, [k[name]])
    return "\n".join(lines) + "\n"


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--data", metavar="ARCHIVO",
                    help="escribe la fuente de datos del módulo")
    ap.add_argument("--fina", action="store_true",
                    help="con la grilla completa del ajuste (ff_data_fina.inc)")
    a = ap.parse_args()
    if a.data:
        with open(a.data, "w", encoding="utf-8") as f:
            f.write(asm_data(SharcFuzz(fine=a.fina)))


if __name__ == "__main__":
    main()
