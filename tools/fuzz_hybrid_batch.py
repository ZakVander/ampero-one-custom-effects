"""Ajuste vectorizado (numpy) del núcleo del modelo híbrido.

steady_batch es fuzz_hybrid_model.steady_note para B juegos de parámetros a
la vez (el tiempo sigue siendo secuencial; numpy reparte entre filas). Sin
ADAA, igual que steady_note; los filtros de salida no corren durante las
iteraciones de Aitken (su estado se olvida en los periodos de asentamiento).

fit_cores ajusta todos los puntos × niveles a la vez, en dos etapas:
1. exploración: muestreo aleatorio y una estrategia evolutiva (CEM: por
   trabajo, media y dispersión en el espacio crudo; la media pasa al
   promedio de la élite de cada población);
2. refinamiento: búsqueda por coordenadas con la atadura
   smooth_weight·|x − ancla|², ancla = promedio de los mejores de los
   vecinos en la grilla (perillas y nivel): así las tablas
   quedan suaves y se pueden interpolar.
El costo de las notas es el de la caracterización: RMS, armónicos con piso
relativo, pares/impares y la fase de H2 (polaridad).

Necesita numpy (en el contenedor dsp_ubuntu).
"""

import numpy as np

import fuzz_hybrid_model as fhm

N_RAW = 9
RAW_SLOTS = {"vp": 1, "vn": 2, "fp": 3, "r": 4, "tc": 5, "td": 6, "fe": 8}


# --- Evaluador --------------------------------------------------------------

def _clip(u, vp, vn):
    return np.where(u >= 0.0, vp * np.tanh(u / vp), vn * np.tanh(u / vn))


def _first_order(kind, fc, fs):
    k = np.tan(np.pi * np.minimum(fc, 0.45 * fs) / fs)
    a1 = (k - 1.0) / (k + 1.0)
    return (k / (1.0 + k) if kind == "lp" else 1.0 / (1.0 + k)), a1


def _db(x):
    return 20.0 * np.log10(np.maximum(x, 1e-9))


def steady_batch(p, a, a0, a_min, f0=fhm.NOTE_F, n=fhm.STEADY_N,
                 aitken=fhm.STEADY_AITKEN, count=8):
    """p: dict de arreglos (B,) con b0, vp, vn, fp, r, tc, td, ke, fe;
    a: amplitud en s; a0: ganancia de pequeña señal (lineal). Devuelve
    rms_db (B,), harm_db (B, count), even_odd_db (B,) y fase de H2
    relativa a la fundamental (B,)."""
    fs = n * f0
    b0, vp, vn = p["b0"], p["vp"], p["vn"]
    t = np.tanh(b0 / np.where(b0 >= 0.0, vp, vn))
    g = a0 / (1.0 - t * t)
    rest = _clip(b0, vp, vn)
    theta = b0 + p["r"] * g * np.maximum(a, a_min)
    kc = 1.0 - np.exp(-1.0 / (p["tc"] * fs))
    kd = 1.0 - np.exp(-1.0 / (p["td"] * fs))
    lp_b, lp_a1 = _first_order("lp", p["fp"], fs)
    hp_b, hp_a1 = _first_order("hp", p["fe"], fs)
    sines = np.sin(2.0 * np.pi * np.arange(n) / n)
    gs = [-g * a * v for v in sines]         # G·(−s): ver Core.run

    def charge(c, u):
        c = np.where(u > theta, c + kc * (u - theta), c)
        return c - kd * c

    def period(c):
        for v in gs:
            c = charge(c, v + b0 - c)
        return c

    c = np.maximum(0.0, g * a + b0 - theta)
    for _ in range(aitken):
        c1 = period(c)
        c2 = period(c1)
        den = c2 - 2.0 * c1 + c
        ok = np.abs(den) > 1e-12 * (1.0 + np.abs(c))
        c = np.where(ok, c - (c1 - c) ** 2 / np.where(ok, den, 1.0), c2)
        c = np.maximum(c, 0.0)
    lp = hp = x1 = np.zeros_like(c)
    w_out = np.empty((len(c), n))
    for rep in range(fhm.STEADY_SETTLE + 1):
        for k, v in enumerate(gs):
            u = v + b0 - c
            c = charge(c, u)
            w = _clip(u, vp, vn) - rest
            lp = lp_b * (w + x1) - lp_a1 * lp
            hp = hp_b * (w - x1) - hp_a1 * hp
            x1 = w
            if rep == fhm.STEADY_SETTLE:
                w_out[:, k] = -(lp + p["ke"] * hp)
    return _metrics(w_out, n, count)


def _metrics(w, n, count):
    w = w - w.mean(axis=1, keepdims=True)
    rms = np.sqrt((w * w).mean(axis=1))
    k = np.arange(n)
    h = np.arange(1, count + 1)
    tab = np.exp(-2j * np.pi * np.outer(k, h) / n)
    coefs = 2.0 / n * (w @ tab)
    mag = np.abs(coefs)
    even = np.sqrt((mag[:, 1::2] ** 2).sum(axis=1))
    odd = np.sqrt((mag[:, 0::2] ** 2).sum(axis=1))
    ph = np.angle(coefs)
    rel2 = np.remainder(ph[:, 1] - 2.0 * ph[:, 0] + np.pi, 2 * np.pi) - np.pi
    return _db(rms), _db(mag), _db(even) - _db(odd), rel2


# --- Costo ------------------------------------------------------------------

def unpack(x, bounds, b0_max, ke_max):
    """Parámetros del núcleo (dict de arreglos) desde x crudo (B, 9)."""
    p = {}
    for name, slot in RAW_SLOTS.items():
        lo, hi = bounds[name]
        t = 0.5 * (1.0 + np.tanh(0.5 * x[:, slot]))
        p[name] = lo * (hi / lo) ** t
    b0n = b0_max * np.tanh(x[:, 0])
    p["b0"] = b0n * np.where(b0n >= 0.0, p["vp"], p["vn"])
    p["ke"] = ke_max * np.tanh(x[:, 7])
    return p


def note_cost(x, job, cfg):
    """Error de fuzz_hybrid_fit.note_error, vectorizado. job: dict de
    arreglos por fila (a, a0, a_min y la referencia)."""
    p = unpack(x, cfg["bounds"], cfg["b0_max"], cfg["ke_max"])
    rms, harm, eo, ph2 = steady_batch(p, job["a"], job["a0"], job["a_min"])
    ref = job["harm"]
    floor = ref[:, :1] - cfg["harm_range"]
    err = ((rms - job["rms"]) ** 2 + (eo - job["eo"]) ** 2 +
           ((np.maximum(harm, floor) - np.maximum(ref, floor)) ** 2)
           .sum(axis=1))
    strong = np.minimum(harm[:, 1], ref[:, 1]) > ref[:, 0] - cfg["phase_range"]
    err += np.where(strong, cfg["phase_weight"] *
                    (1.0 - np.cos(ph2 - job["ph2"])), 0.0)
    return np.nan_to_num(err, nan=1e9, posinf=1e9)


def _cost_chunk(args):
    return note_cost(*args)


def _parallel_cost(pool, x, job, cfg, chunks):
    parts = np.array_split(np.arange(len(x)), chunks)
    res = pool.map(_cost_chunk, [(x[i], {k: v[i] for k, v in job.items()},
                                  cfg) for i in parts if len(i)])
    return np.concatenate(res)


# --- Optimizador ------------------------------------------------------------

START_BATCH = 128      # arranques aleatorios evaluados a la vez (memoria)

def _canon(x, low, fp_raw):
    x = x.copy()
    x[low, ..., 3] = fp_raw
    x[low, ..., 7] = 0.0
    return x


def _anchors(best, near):
    """Promedio de los mejores del trabajo y de sus vecinos."""
    return np.stack([best[idx].mean(axis=0) for idx in near])


def _evaluate(x, job, low, cfg, pool):
    """Costo de una población x (J, M, 9) por trabajo."""
    jn, m = x.shape[:2]
    rep = {k: np.repeat(v, m, axis=0) for k, v in job.items()}
    return _parallel_cost(pool, x.reshape(-1, N_RAW), rep, cfg,
                          cfg["chunks"]).reshape(jn, m)


def _explore(job, low, cfg, pool, rng):
    """Muestreo aleatorio y CEM (sin atadura): el mejor por trabajo."""
    jn, r = len(low), cfg["random"]
    x = rng.uniform(-4.0, 4.0, (jn, r, N_RAW))
    x[..., 0] = rng.uniform(-2.0, 2.0, (jn, r))
    x = _canon(x, low, cfg["fp_raw"])
    cost = np.concatenate([_evaluate(x[:, k:k + START_BATCH], job, low, cfg,
                                     pool)
                           for k in range(0, r, START_BATCH)], axis=1)
    best = x[np.arange(jn), cost.argmin(axis=1)]
    mean, sigma = best.copy(), np.full((jn, N_RAW), cfg["sigma0"])
    pop, elite = cfg["pop"], cfg["elite"]
    for _ in range(cfg["iters"]):
        x = mean[:, None, :] + sigma[:, None, :] * rng.standard_normal(
            (jn, pop + 1, N_RAW))
        x[:, 0] = best
        x = _canon(x, low, cfg["fp_raw"])
        order = np.argsort(_evaluate(x, job, low, cfg, pool), axis=1)
        best = x[np.arange(jn), order[:, 0]]
        el = np.take_along_axis(x, order[:, :elite, None], axis=1)
        mean = el.mean(axis=1)
        sigma = np.maximum(0.5 * sigma + 0.5 * el.std(axis=1),
                           cfg["sigma_min"])
    return best


def _refine(best, job, low, near, cfg, pool):
    """Búsqueda por coordenadas (±paso en cada eje; el paso se reduce a la
    mitad si nada mejora), con la atadura a los vecinos creciendo hasta
    smooth_weight en la primera mitad."""
    jn, steps = len(low), cfg["refine"]
    step = np.full(jn, cfg["step0"])
    dirs = np.concatenate([np.zeros((1, N_RAW)), np.eye(N_RAW),
                           -np.eye(N_RAW)])
    for it in range(steps):
        weight = cfg["smooth_weight"] * min(2.0 * it / steps, 1.0)
        anchor = _anchors(best, near)
        x = best[:, None, :] + step[:, None, None] * dirs[None]
        x = _canon(x, low, cfg["fp_raw"])
        cost = _evaluate(x, job, low, cfg, pool) + weight * (
            (x - anchor[:, None, :]) ** 2).sum(axis=2)
        k = cost.argmin(axis=1)
        best = x[np.arange(jn), k]
        step = np.where(k == 0, np.maximum(0.5 * step, cfg["step_min"]),
                        step)
        if cfg.get("log") and (it + 1) % 20 == 0:
            print(f"  refinamiento {it + 1}: costo mediano "
                  f"{np.median(cost[np.arange(jn), k]):.2f}", flush=True)
    return best


def fit_cores(job, low, near, cfg, pool, seed=1):
    """job: dict de arreglos (J,) / (J, 8); low: (J,) bool (nivel más
    bajo); near: lista de índices vecinos por trabajo (incluido él mismo).
    Devuelve los vectores crudos (J, 9)."""
    best = _explore(job, low, cfg, pool, np.random.default_rng(seed))
    return _refine(best, job, low, near, cfg, pool)


def neighbors(index):
    """index: lista de tuplas de índices de grilla (perillas y nivel);
    vecinos a un paso en un solo eje, más él mismo."""
    pos = {v: k for k, v in enumerate(index)}
    out = []
    for idx in index:
        near = [pos[idx]]
        for axis in range(len(idx)):
            for step in (-1, 1):
                j = list(idx)
                j[axis] += step
                if tuple(j) in pos:
                    near.append(pos[tuple(j)])
        out.append(np.array(near))
    return out


def note_job_row(ac, note, a_min):
    """Fila de job para una nota: lo que note_cost necesita."""
    return {"a": note["amp"] * fhm.analog_shape(fhm.NOTE_F, ac),
            "a0": 10.0 ** (ac["a0_db"] / 20.0), "a_min": a_min,
            "rms": note["rms_db"], "eo": note["even_odd_db"],
            "harm": note["harm_db"], "ph2": note["rel_phase"][1]}


def stack_rows(rows):
    return {k: np.array([r[k] for r in rows], dtype=float) for k in rows[0]}
