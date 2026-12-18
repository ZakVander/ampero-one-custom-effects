#!/usr/bin/env python3
"""Modelo híbrido del Fuzz Factory (plan B, fase B1), en float64.

No resuelve el circuito: lo imita con bloques simples cuyos parámetros salen
de la caracterización en ngspice (fuzz_char.py) y los ajusta
fuzz_hybrid_fit.py. Por muestra, a la tasa interna fs·os:

    s   = pre(x)                          dos pasa-altos (fl1, fl2) y dos
                                          pasa-bajos (fh1, fh2) de 1.er
                                          orden
    env += ka·(|s| − env) si |s| > env, si no kr·(|s| − env)
    u   = b0 − G·s − c                    c: carga del acople de 100 nF
    c  += kc·(u − θ) si u > θ;  c −= kd·c sujeción de la base de Q2: el
                                          capacitor se carga mientras la
                                          unión conduce (τc) y se descarga
                                          más lento (τd)
    w   = clip(u) − clip(b0)              Vp·tanh(u/Vp) si u ≥ 0,
                                          si no Vn·tanh(u/Vn); sin el punto
                                          de reposo, el silencio da 0 con
                                          cualquier perilla
    y   = vol · (dc(−lp1(w) − ke·hp1(w)) + osc)
                                          pasa-bajos (fp), flancos (ke, fe),
                                          bloqueo de continua (DC_HZ) y el
                                          oscilador de Stab (Oscillator)

G = A0 / clip'(b0): así la ganancia de pequeña señal es la del circuito
(respuesta AC de ngspice, A0 = ganancia de la banda pasante). Con b0 muy
adentro de la saturación (hasta B0_MAX·V) el núcleo tiene un umbral: casi
no pasa la pequeña señal y una nota fuerte satura (Comp a la derecha).
El umbral de la sujeción es θ = b0 + r·G·max(a, a_min), con a la amplitud
de la nota en s: así la sujeción escala con la nota (el pulso se angosta
cuando la nota crece, como en el circuito) y no actúa por debajo de a_min
(la pequeña señal sigue siendo lineal). El núcleo opera sobre −s y la
salida se invierte: la sujeción carga con los picos negativos de s, el lado
que da la polaridad de ngspice (el reflejado da los mismos armónicos con la
fase de H2 invertida); fijar el lado evita soluciones gemelas en la tabla.

El oscilador de Stab es aparte (sin señal el circuito oscila según las
perillas): un pulso de banda limitada (polyBLEP) a la tasa interna, con
frecuencia, ciclo de trabajo y Vpp de tablas sobre Stab × Gate × Comp ×
Drive (la oscilación de ngspice, "osc"). Por ahora se suma a la salida sin
interactuar con la nota.

Tablas (ref/hibrido.json), con una grilla por perilla ("grids"):
  AC_PARAMS   sobre Gate × Comp × Drive
  CORE_PARAMS sobre Gate × Comp × Drive × nivel
El nivel es la amplitud equivalente de una nota de NOTE_F a la entrada,
level = env / (C·|pre(NOTE_F)|), con C el valor fijo de la envolvente para
una senoide de amplitud 1 (steady_env); se interpola en escala logarítmica
y se recorta a los niveles medidos.

Los parámetros del núcleo se recalculan cada BLOCK muestras (a fs); las
perillas se suavizan por bloques (KNOB_TAU). El sobremuestreo usa semibandas
FIR de fase lineal. Stab no se modela todavía (el oscilador va después):
equivale a Stab = 0.
"""

import bisect
import json
import math
import os

import fuzz_char as fc
import fuzz_factory_model as ffm

PARAMS_PATH = os.path.join(ffm.SPICE_DIR, "ref", "hibrido.json")
AC_PARAMS = ("fl1", "fl2", "fh1", "fh2", "a0_db")
CORE_PARAMS = ("b0", "vp", "vn", "fp", "r", "tc", "td", "ke", "fe")
LOG_PARAMS = ("fl1", "fl2", "fh1", "fh2", "vp", "vn", "fp", "r", "tc", "td",
              "fe")
NOTE_F = 200.0             # Hz, la nota de la caracterización
DC_HZ = 5.0
BLOCK = 32                 # muestras (a fs) entre recálculos de parámetros
KNOB_TAU = 0.02            # s, suavizado de las perillas
LEVEL_TAU = 0.005          # s, dos polos: suavizado del nivel que leen los
                           # parámetros:
                           # quita la ondulación de la envolvente (2·f0)
                           # antes de muestrearla por bloque (si no, se
                           # pliega y modula la nota)
C_MARGIN = 1.05           # margen de la cota de la sujeción (Core.bound)
B0_MAX = 10.0              # |b0/V| máximo (umbral de Comp a la derecha)
OSC_FADE = (0.4, 0.5)      # oscilación: fracción de esquinas oscilantes de
                           # la celda en la que pasa de 0 a amplitud plena
LOCK_P = 4.0               # enganche: caída de la ganancia bajo l_rel
LOCK_HOLD = 0.03           # V, nivel de entrada con el que el núcleo ve la
                           # nota enganchada (fuzz saturado; 20-50 mV dan
                           # lo mismo contra ngspice)
HALFBAND_TAPS = 47         # etapas internas del sobremuestreo (Blackman)
OUTER_TAPS = 111           # etapa junto a fs (Kaiser): pasa hasta 20 kHz y
OUTER_BETA = 7.86          # rechaza ~80 dB desde fs − 20 kHz (H8)


# --- Bloques ----------------------------------------------------------------

def clip(u, vp, vn):
    return vp * math.tanh(u / vp) if u >= 0.0 else vn * math.tanh(u / vn)


def _logcosh(x):
    x = abs(x)
    return x + math.log1p(math.exp(-2.0 * x)) - math.log(2.0)


def clip_integral(u, vp, vn):
    """Antiderivada de clip (0 en u = 0): V²·ln cosh(u/V) de cada lado."""
    v = vp if u >= 0.0 else vn
    return v * v * _logcosh(u / v)


def clip_slope(u, vp, vn):
    t = math.tanh(u / (vp if u >= 0.0 else vn))
    return 1.0 - t * t


def first_order(kind, fc, fs):
    """Sección de 1.er orden bilineal precompensada: (b0, b1, a1)."""
    k = math.tan(math.pi * min(fc, 0.45 * fs) / fs)
    a1 = (k - 1.0) / (k + 1.0)
    if kind == "lp":
        return k / (1.0 + k), k / (1.0 + k), a1
    return 1.0 / (1.0 + k), -1.0 / (1.0 + k), a1


def pair_coefs(kind, f1, f2, fs):
    """Biquad (b0, b1, b2, a1, a2) = producto de dos secciones de 1.er
    orden del mismo tipo ("lp" o "hp"), en f1 y f2."""
    b0, b1, a1 = first_order(kind, f1, fs)
    c0, c1, d1 = first_order(kind, f2, fs)
    return (b0 * c0, b0 * c1 + b1 * c0, b1 * c1, a1 + d1, a1 * d1)


def _z(f, fs):
    return complex(math.cos(2 * math.pi * f / fs), -math.sin(2 * math.pi * f / fs))


def biquad_mag(c, f, fs):
    z = _z(f, fs)
    return abs((c[0] + c[1] * z + c[2] * z * z) / (1.0 + c[3] * z + c[4] * z * z))


def lp1_coefs(fc, fs):
    """Pasa-bajos de 1.er orden bilineal (precompensado): (b, a1)."""
    b0, _, a1 = first_order("lp", fc, fs)
    return b0, a1


def analog_shape(f, p):
    """|pre(f)| analógico (ganancia 1 en la banda pasante); p con fl1, fl2,
    fh1 y fh2."""
    s = 1j * f
    h = (s / (s + p["fl1"])) * (s / (s + p["fl2"]))
    return abs(h / ((1.0 + s / p["fh1"]) * (1.0 + s / p["fh2"])))


class Biquad:
    """Biquad en forma directa II transpuesta."""

    def __init__(self):
        self.c = (1.0, 0.0, 0.0, 0.0, 0.0)
        self.s1 = self.s2 = 0.0

    def run(self, x):
        b0, b1, b2, a1, a2 = self.c
        y = b0 * x + self.s1
        self.s1 = b1 * x - a1 * y + self.s2
        self.s2 = b2 * x - a2 * y
        return y


def _bessel_i0(x):
    term = total = 1.0
    for k in range(1, 40):
        term *= (x / (2.0 * k)) ** 2
        total += term
    return total


def halfband_taps(n=HALFBAND_TAPS, beta=None):
    """Semibanda de fase lineal (sinc con ventana de Blackman, o de Kaiser
    con ese beta), suma 1."""
    mid = (n - 1) // 2
    h = []
    for k in range(n):
        t = k - mid
        sinc = 0.5 if t == 0 else math.sin(math.pi * t / 2) / (math.pi * t)
        if beta is None:
            win = (0.42 - 0.5 * math.cos(2 * math.pi * k / (n - 1)) +
                   0.08 * math.cos(4 * math.pi * k / (n - 1)))
        else:
            win = _bessel_i0(beta * math.sqrt(1.0 - (t / mid) ** 2)) / \
                _bessel_i0(beta)
        h.append(sinc * win)
    total = sum(h)
    return [v / total for v in h]


class Fir:
    def __init__(self, taps):
        self.taps, self.buf = taps, [0.0] * len(taps)

    def run(self, x):
        self.buf.pop()
        self.buf.insert(0, x)
        return sum(a * b for a, b in zip(self.taps, self.buf))


def steady_env(r, ratio):
    """Valor fijo de la envolvente para una forma r periódica: el que anula
    el avance medio, con ataque ratio veces más rápido que la descarga."""
    r = sorted(r)
    prefix = [0.0]
    for v in r:
        prefix.append(prefix[-1] + v)
    n, lo, hi = len(r), 0.0, r[-1]
    for _ in range(40):
        e = 0.5 * (lo + hi)
        k = bisect.bisect_right(r, e)          # r[:k] <= e < r[k:]
        push = (ratio * (prefix[n] - prefix[k] - e * (n - k)) +
                prefix[k] - e * k)
        lo, hi = (e, hi) if push > 0.0 else (lo, e)
    return 0.5 * (lo + hi)


def sine_env(ratio, n=1024):
    """C: valor fijo de la envolvente para |sin| de amplitud 1."""
    return steady_env([abs(math.sin(2 * math.pi * k / n)) for k in range(n)],
                      ratio)


class Core:
    """Núcleo por muestra (a la tasa interna fs): sujeción, recorte y
    filtros de salida. Lo usan FuzzHybrid y steady_note (una sola
    implementación)."""

    def __init__(self, fs, adaa=False):
        self.fs, self.adaa = fs, adaa
        self.c = self.x1 = self.lp = self.hp = 0.0
        self.u1, self.f1 = 0.0, 0.0

    def set(self, p, g, a):
        """p: parámetros del núcleo; g: G; a: amplitud de la nota en s."""
        fs = self.fs
        self.g, self.b0, self.vp, self.vn = g, p["b0"], p["vp"], p["vn"]
        self.rest = clip(p["b0"], p["vp"], p["vn"])
        self.theta = p["b0"] + p["r"] * g * max(a, p["a_min"])
        self.kc = 1.0 - math.exp(-1.0 / (p["tc"] * fs))
        self.kd = 1.0 - math.exp(-1.0 / (p["td"] * fs))
        self.lp_b, self.lp_a1 = lp1_coefs(p["fp"], fs)
        hb, _, self.hp_a1 = first_order("hp", p["fe"], fs)
        self.hp_b, self.ke = hb, p["ke"]
        self.f1 = clip_integral(self.u1, self.vp, self.vn)

    def bound(self, amp):
        """Acota la carga a la que sostiene la señal con los parámetros
        actuales: c ≤ b0 + C_MARGIN·G·amp − θ (amp: amplitud de s). Sin
        esto, al empezar una nota el nivel medido va atrasado, G (la del
        nivel bajo) es mucho mayor, la sujeción se sobrecarga y la salida
        queda en silencio hasta que se descarga (0.1 a 0.3 s). En régimen
        permanente no actúa (c ≈ b0 + G·amp − θ)."""
        top = self.b0 + C_MARGIN * self.g * amp - self.theta
        self.c = min(self.c, max(top, 0.0))

    def _clip(self, u):
        """clip(u), o con ADAA de 1.er orden: el promedio de clip entre la
        muestra anterior y esta, (F(u) − F(u1)) / (u − u1)."""
        if not self.adaa:
            return clip(u, self.vp, self.vn)
        f = clip_integral(u, self.vp, self.vn)
        du = u - self.u1
        if abs(du) > 1e-6 * (1.0 + abs(u)):
            w = (f - self.f1) / du
        else:
            w = clip(0.5 * (u + self.u1), self.vp, self.vn)
        self.u1, self.f1 = u, f
        return w

    def run(self, s):
        """La sujeción carga con los picos negativos de s: el núcleo opera
        sobre −s y la salida se invierte de vuelta (y = −núcleo(−s)). Ese
        lado es el que da la polaridad de ngspice (fase de H2 ≈ 180° en
        señal fuerte); el otro da la forma de onda en espejo."""
        u = self.b0 - self.g * s - self.c
        if u > self.theta:
            self.c += self.kc * (u - self.theta)
        self.c -= self.kd * self.c
        w = self._clip(u) - self.rest
        self.lp = self.lp_b * (w + self.x1) - self.lp_a1 * self.lp
        self.hp = self.hp_b * (w - self.x1) - self.hp_a1 * self.hp
        self.x1 = w
        return -(self.lp + self.ke * self.hp)


# --- Tablas -----------------------------------------------------------------

def load_params(path=PARAMS_PATH):
    with open(path, encoding="ascii") as f:
        return json.load(f)


def _bracket(grid, v):
    v = min(max(v, grid[0]), grid[-1])
    k = min(max(i for i, g in enumerate(grid) if g <= v), len(grid) - 2)
    return k, (v - grid[k]) / (grid[k + 1] - grid[k])


def _interp(table, idx, log):
    """Interpolación multilineal de una tabla anidada; idx = [(k, t)]."""
    acc = 0.0
    for corner in range(1 << len(idx)):
        w, cell = 1.0, table
        for axis, (k, t) in enumerate(idx):
            bit = (corner >> axis) & 1
            w *= t if bit else 1.0 - t
            cell = cell[k + bit]
        if w:
            acc += w * (math.log(cell) if log else cell)
    return math.exp(acc) if log else acc


def interp_ac(params, key):
    """key = (Gate, Comp, Drive, Stab), como las grillas de las tablas."""
    idx = [_bracket(g, v) for g, v in zip(params["grids"], key)]
    return {n: _interp(params["ac"][n], idx, n in LOG_PARAMS)
            for n in AC_PARAMS}


def interp_core(params, key, level):
    """Parámetros del núcleo; el nivel se interpola en escala logarítmica."""
    levels = [math.log(v) for v in params["levels"]]
    idx = [_bracket(g, v) for g, v in zip(params["grids"], key)]
    idx.append(_bracket(levels, math.log(max(level, 1e-12))))
    out = {n: _interp(params["core"][n], idx, n in LOG_PARAMS)
           for n in CORE_PARAMS}
    v = out["vp"] if out["b0"] >= 0.0 else out["vn"]
    out["b0"] = max(min(out["b0"], B0_MAX * v), -B0_MAX * v)
    return out


def point_params(params, key, level):
    """AC + núcleo del nivel + a_min: todo lo que usa steady_note; key =
    (Gate, Comp, Drive, Stab)."""
    p = dict(interp_ac(params, key), **interp_core(params, key, level))
    p["a_min"] = params["levels"][0] * analog_shape(NOTE_F, p)
    return p


def small_gain(p):
    """G = A0 / clip'(b0)."""
    return 10.0 ** (p["a0_db"] / 20.0) / clip_slope(p["b0"], p["vp"], p["vn"])


def volume_gain(params, vol):
    """Volume: interpolación lineal en amplitud de la tabla medida."""
    grid, gains = params["grid"], [10.0 ** (g / 20.0)
                                   for g in params["volume_db"]]
    k, t = _bracket(grid, vol)
    return gains[k] + t * (gains[k + 1] - gains[k])


def _blep(t, dt):
    """Corrección polyBLEP de un escalón unitario (fase t en [0, 1))."""
    if t < dt:
        t /= dt
        return t + t - t * t - 1.0
    if t > 1.0 - dt:
        t = (t - 1.0) / dt
        return t * t + t + t + 1.0
    return 0.0


class Oscillator:
    """Pulso sin continua de banda limitada (polyBLEP): Vpp, frecuencia y
    ciclo de trabajo (fracción del periodo en el nivel alto)."""

    def __init__(self, fs):
        self.fs, self.phase = fs, 0.0
        self.set(0.0, 100.0, 0.5)

    def set(self, vpp, freq, duty):
        self.vpp, self.dt = vpp, min(freq / self.fs, 0.25)
        self.duty = min(max(duty, 2.0 * self.dt), 1.0 - 2.0 * self.dt)

    def run(self):
        t, dt, d = self.phase, self.dt, self.duty
        self.phase = (t + dt) % 1.0
        if self.vpp == 0.0:
            return 0.0
        v = (1.0 if t < d else 0.0) + 0.5 * (_blep(t, dt) -
                                             _blep((t - d) % 1.0, dt))
        return self.vpp * (v - d)


def interp_osc(params, stab, gate, comp, drive):
    """(Vpp, frecuencia, ciclo de trabajo) del oscilador: interpolación
    entre las esquinas de la celda que oscilan (log f, Vpp en dB); la
    amplitud pasa de 0 a plena según la fracción de esquinas que oscilan
    (OSC_FADE) y baja linealmente a 0 entre el primer Stab de la grilla y
    Stab = 0 (que nunca oscila)."""
    t = params["osc"]
    idx = [_bracket(g, v) for g, v in zip(t["grids"],
                                          (stab, gate, comp, drive))]
    acc = [0.0, 0.0, 0.0, 0.0]          # peso, log f, dB, ciclo
    for corner in range(16):
        w, key = 1.0, []
        for axis, (k, frac) in enumerate(idx):
            bit = (corner >> axis) & 1
            w *= frac if bit else 1.0 - frac
            key.append(k + bit)
        f = t["log_f"][key[0]][key[1]][key[2]][key[3]]
        if w and f is not None:
            cell = (f, t["vpp_db"][key[0]][key[1]][key[2]][key[3]],
                    t["duty"][key[0]][key[1]][key[2]][key[3]])
            acc = [acc[0] + w] + [a + w * c for a, c in zip(acc[1:], cell)]
    if acc[0] == 0.0:
        return 0.0, 100.0, 0.5
    lo, hi = OSC_FADE
    fade = min(max((acc[0] - lo) / (hi - lo), 0.0), 1.0)
    fade *= min(stab / t["grids"][0][0], 1.0)
    return (fade * 10.0 ** (acc[2] / acc[0] / 20.0), math.exp(acc[1] / acc[0]),
            acc[3] / acc[0])


def interp_lock(params, stab, gate, comp, drive):
    """(l_hold, l_rel) del enganche (lock_gain) o None si la tabla no
    está. La tabla guarda log(l_rel) cuantizado a `bits` entre log_lo y
    log(LOCK_HOLD) (el tope = sin enganche, ganancia 1); se interpola en
    log sobre Stab × Gate × Comp × Drive. Entre el primer Stab de la tabla
    y Stab = 0 (que nunca oscila) va en log hasta LOCK_HOLD, como la
    amplitud del oscilador."""
    t = params.get("lock")
    if t is None:
        return None
    hi = math.log(LOCK_HOLD)
    step = (hi - t["log_lo"]) / ((1 << t["bits"]) - 1)
    sg = t["grids"][0]
    idx = [_bracket(g, v) for g, v in zip(t["grids"],
                                          (stab, gate, comp, drive))]
    acc = _interp(t["q"], idx, False)
    rel = t["log_lo"] + step * acc - hi            # log(l_rel / LOCK_HOLD)
    if stab < sg[0]:
        rel *= max(stab, 0.0) / sg[0]
    return LOCK_HOLD, LOCK_HOLD * math.exp(min(rel, 0.0))

def osc_gate(params, level):
    """La nota apaga la oscilación (ngspice: osc_note): ganancia
    1/sqrt(1 + (level/L0)^(2p)) con L0 y p globales."""
    t = params["osc"]
    return 1.0 / math.sqrt(1.0 + (level / t["gate_l0"]) ** (2.0 * t["gate_p"]))


def lock_gain(level, lock):
    """Ganancia de entrada al núcleo con la oscilación enganchada a la nota
    (ngspice: osc_lock): entre l_rel y l_hold el núcleo ve la nota como si
    tuviera l_hold (la sostiene al nivel del fuzz); bajo l_rel la ganancia
    cae con LOCK_P y la oscilación se suelta. lock = (l_hold, l_rel) o
    None (sin enganche)."""
    if lock is None or level >= lock[0]:
        return 1.0
    l_hold, l_rel = lock
    if level >= l_rel:
        return l_hold / level
    return max(1.0, l_hold / l_rel * (level / l_rel) ** LOCK_P)


# --- Modelo por muestra -----------------------------------------------------

DEFAULT_KNOBS = {"gate_r": 0.5, "comp_r": 0.5, "drive_x": 0.5, "vol_x": 1.0,
                 "stab_r": 0.0}
KNOB_NAMES = tuple(DEFAULT_KNOBS)


class FuzzHybrid:
    """Modelo híbrido por muestra; knobs como en fuzz_factory.cir (0..1)."""

    def __init__(self, fs, knobs=None, params=None, os_factor=2, adaa=False,
                 lock="tabla"):
        """lock: "tabla" (interp_lock), None (sin enganche) o un par
        (l_hold, l_rel) fijo (pruebas)."""
        self.params = params or load_params()
        self.lock_mode, self.lock, self.g_in = lock, None, 1.0
        self.fs, self.os = fs, os_factor
        fsi = fs * os_factor
        self.pre = (Biquad(), Biquad())
        self.dc_a = math.exp(-2.0 * math.pi * DC_HZ / fsi)
        self.dc_x = self.dc_y = self.env = self.env_m = self.env_s = 0.0
        self.ks = 1.0 - math.exp(-1.0 / (LEVEL_TAU * fs * os_factor))
        self.core = Core(fsi, adaa)
        self.osc = Oscillator(fsi)
        tau_a, tau_r = self.params["tau_a"], self.params["tau_r"]
        self.ka = 1.0 - math.exp(-1.0 / (tau_a * fsi))
        self.kr = 1.0 - math.exp(-1.0 / (tau_r * fsi))
        self.c_sine = sine_env(tau_r / tau_a)
        stages = int(round(math.log2(os_factor)))
        # la etapa junto a fs (la primera al subir, la última al bajar)
        # necesita la transición angosta; las internas, no
        inner = halfband_taps()
        outer = halfband_taps(OUTER_TAPS, OUTER_BETA)
        self.ups = [Fir(outer if k == 0 else inner) for k in range(stages)]
        self.downs = [Fir(outer if k == stages - 1 else inner)
                      for k in range(stages)]
        self.knob_a = 1.0 - math.exp(-BLOCK / (KNOB_TAU * fs))
        self.knobs = dict(DEFAULT_KNOBS, **(knobs or {}))
        self.target = dict(self.knobs)
        self.count = 0
        self._update_knobs()

    def set_knobs(self, knobs, smooth=True):
        self.target.update(knobs)
        if not smooth:
            self.knobs = dict(self.target)
            self._update_knobs()

    def small_signal_db(self, f):
        """Respuesta de pequeña señal (dB) en f: A0·pre·salida·vol, con los
        parámetros actuales (el nivel más bajo si no hay señal)."""
        fsi = self.fs * self.os
        h = (10.0 ** (self.p["a0_db"] / 20.0) * self.vol *
             biquad_mag(self.pre[0].c, f, fsi) *
             biquad_mag(self.pre[1].c, f, fsi) * out_mag(self.p, fsi, f))
        return _db(h)

    def level(self):
        return self.env_s / (self.c_sine * self.norm)

    def _update_knobs(self):
        k, fsi = self.knobs, self.fs * self.os
        self.ac = interp_ac(self.params, self._key())
        self.norm = analog_shape(NOTE_F, self.ac)
        self.vol = volume_gain(self.params, k["vol_x"])
        self.pre[0].c = pair_coefs("hp", self.ac["fl1"], self.ac["fl2"], fsi)
        self.pre[1].c = pair_coefs("lp", self.ac["fh1"], self.ac["fh2"], fsi)
        self.osc_base = interp_osc(self.params, k["stab_r"], k["gate_r"],
                                   k["comp_r"], k["drive_x"])
        self.lock = (interp_lock(self.params, k["stab_r"], k["gate_r"],
                                 k["comp_r"], k["drive_x"])
                     if self.lock_mode == "tabla" else self.lock_mode)
        self._update_core()

    def _key(self):
        k = self.knobs
        return (k["gate_r"], k["comp_r"], k["drive_x"], k["stab_r"])

    def _update_core(self):
        g = self.g_in = lock_gain(self.level(), self.lock)
        level = g * self.level()
        self.p = dict(self.ac, **interp_core(self.params, self._key(), level))
        self.p["a_min"] = self.params["levels"][0] * self.norm
        self.core.set(self.p, small_gain(self.p),
                      g * self.env_s / self.c_sine)
        self.core.bound(g * self.env / self.c_sine)
        vpp, freq, duty = self.osc_base
        self.osc.set(vpp * osc_gate(self.params, level), freq, duty)

    def _block(self):
        moved = False
        for name in KNOB_NAMES:
            d = self.target[name] - self.knobs[name]
            moved = moved or d != 0.0
            self.knobs[name] = (self.target[name] if abs(d) < 1e-6 else
                                self.knobs[name] + d * self.knob_a)
        if moved:
            self._update_knobs()
        else:
            self._update_core()

    def _core(self, x):
        s = self.pre[1].run(self.pre[0].run(x))
        r = abs(s)
        self.env += (self.ka if r > self.env else self.kr) * (r - self.env)
        self.env_m += self.ks * (self.env - self.env_m)
        self.env_s += self.ks * (self.env_m - self.env_s)
        v = self.core.run(self.g_in * s)
        self.dc_y = v - self.dc_x + self.dc_a * self.dc_y
        self.dc_x = v
        return self.dc_y + self.osc.run()

    def step(self, x):
        if self.count % BLOCK == 0:
            self._block()
        self.count += 1
        xs = [x]
        for f in self.ups:
            xs = [y for v in xs for y in (2.0 * f.run(v), 2.0 * f.run(0.0))]
        ys = [self._core(v) for v in xs]
        for f in self.downs:
            ys = [f.run(v) for v in ys][1::2]
        return self.vol * ys[0]

    def process(self, xs):
        return [self.step(x) for x in xs]


# --- Nota en régimen permanente (para el ajuste) ----------------------------

_TABLES = {}


def _tables(n, count):
    if (n, count) not in _TABLES:
        _TABLES[(n, count)] = [
            ([math.cos(2 * math.pi * h * k / n) for k in range(n)],
             [math.sin(2 * math.pi * h * k / n) for k in range(n)])
            for h in range(1, count + 1)]
    return _TABLES[(n, count)]


STEADY_N = 441            # puntos por periodo: 88.2 kHz con NOTE_F = 200
STEADY_AITKEN = 4         # iteraciones de Aitken sobre la carga c
STEADY_SETTLE = 2         # periodos extra antes del que se mide


def steady_note(p, amp, f0=NOTE_F, n=STEADY_N, aitken=STEADY_AITKEN,
                count=8):
    """Una nota senoidal con los parámetros p fijos (p = AC + núcleo del
    nivel de la nota + a_min), por el mismo Core que el modelo por muestra,
    en régimen permanente: la carga c al final de cada periodo converge a
    un punto fijo, que se acelera con Aitken (partiendo del equilibrio con
    sujeción ideal, pico en θ); luego STEADY_SETTLE periodos y se mide el
    siguiente (sin el bloqueo de continua). Devuelve las métricas de
    fuzz_char.coef_metrics (las mismas que mide la caracterización)."""
    a = amp * analog_shape(f0, p)
    core = Core(n * f0)
    core.set(p, small_gain(p), a)
    tab = _tables(n, count)
    wave = [a * v for v in tab[0][1]]

    def period(c):
        core.c = c
        for v in wave:
            core.run(v)
        return core.c

    c = max(0.0, core.g * a + core.b0 - core.theta)
    for _ in range(aitken):
        c1 = period(c)
        c2 = period(c1)
        den = c2 - 2.0 * c1 + c
        c = c - (c1 - c) ** 2 / den if abs(den) > 1e-12 * (1.0 + abs(c)) else c2
        c = max(c, 0.0)
    core.c = c
    for _ in range(STEADY_SETTLE):
        for v in wave:
            core.run(v)
    w = [core.run(v) for v in wave]
    mean = sum(w) / n
    rms = math.sqrt(sum((x - mean) ** 2 for x in w) / n)
    coefs = [2.0 / n * complex(sum(x * c for x, c in zip(w, cs)),
                               -sum(x * s for x, s in zip(w, sn)))
             for cs, sn in tab]
    return fc.coef_metrics(coefs, rms)


def out_mag(p, fs, f):
    """|lp1(fp) + ke·hp1(fe)| digital en f (la etapa de salida)."""
    z = _z(f, fs)
    lb, la = lp1_coefs(p["fp"], fs)
    hb, _, ha = first_order("hp", p["fe"], fs)
    return abs(lb * (1.0 + z) / (1.0 + la * z) +
               p["ke"] * hb * (1.0 - z) / (1.0 + ha * z))


def _db(x, floor=1e-9):
    return 20.0 * math.log10(max(x, floor))
