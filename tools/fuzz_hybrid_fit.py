#!/usr/bin/env python3
"""Ajuste del modelo híbrido del Fuzz Factory (plan B, fase B1).

Lee ref/caracterizacion.json (fuzz_char.py, ngspice) y escribe
ref/hibrido.json con las tablas de fuzz_hybrid_model.py:

1. AC: por punto de Gate × Comp × Drive, dos pasa-altos y dos pasa-bajos
   de 1.er orden (fl1, fl2, fh1, fh2) y la ganancia A0 contra la respuesta
   de pequeña señal (con fp = FP_SMALL, el del nivel más bajo).
2. Notas: el núcleo (b0, Vp, Vn, fp, la sujeción r, τc, τd y los flancos
   ke, fe) de todos los puntos y niveles (NOTE_AMPS) a la vez, con
   fuzz_hybrid_batch (numpy): steady_note vectorizado y una estrategia
   evolutiva (CEM) contra RMS, armónicos, pares/impares y la polaridad
   (fase de H2 relativa a la fundamental; sin ella, puntos vecinos eligen
   formas de onda invertidas y la interpolación entre ellos falla); luego
   un refinamiento por coordenadas en el que cada punto queda atado al
   promedio de sus vecinos en la grilla (Gate, Comp, Drive, Stab, nivel),
   para que las tablas se puedan interpolar. En el nivel más bajo fp queda fijo en FP_SMALL y
   sin flancos: la pequeña señal (que usa ese nivel) depende solo del
   paso 1.
3. Gating: τr global del detector de nivel (τa = τr/ENV_RATIO) contra el
   momento de corte, con el modelo por muestra.
4. Oscilador de Stab: las tablas son las mediciones de ngspice (sin
   ajuste; ver fuzz_hybrid_model.interp_osc).

AC con Nelder-Mead (nelder_mead.py). Al final imprime cuántos casos
cumplen H1-H4 y H7 (con los evaluadores rápidos; las pruebas de
tests/test_fuzz_hybrid.py usan el modelo por muestra).
Necesita numpy: correr dentro del contenedor (distrobox enter dsp_ubuntu).
Uso:
  fuzz_hybrid_fit.py
"""

import json
import math
import multiprocessing
import os
import sys

import fuzz_char as fc
import fuzz_hybrid_model as fhm
import nelder_mead

CHAR_PATH = fc.OUT_PATH
ENV_RATIO = 10.0
# τr ≥ 20 ms: el detector de nivel tiene que ser suave frente al periodo de
# la nota; con τr de pocos ms el nivel oscila dentro de cada periodo y el
# modelo por muestra se aparta del de régimen permanente.
TAU_R_CANDIDATES = (0.02, 0.05, 0.1, 0.2, 0.5)
FP_SMALL = 19000.0
OSC_VPP_MIN = 0.05         # V: por debajo, ngspice no oscila
OSC_GATE_P = (4.0, 6.0)    # pendientes candidatas del apagado por la nota
LOCK_FREE_DB = -6.0        # enganche: no armónica sobre esto = oscilación
                           # libre (la suelta)
LOCK_STABS = (0.02, 0.05, 0.3, 0.5, 1.0)   # Stab de la tabla del enganche
LOCK_BITS = 4
LOCK_DROP_DB = 6.0         # enganche: la salida sigue a menos de esto del
                           # máximo justo antes de la suelta
AC_BAND = (50.0, 8000.0)
HARM_SIGNIFICANT = -40.0   # dB re 1 V (criterio de H2)
HARM_RANGE = 40.0          # dB bajo la fundamental: piso del ajuste
PHASE_WEIGHT = 20.0        # polaridad: invertirla cuesta 2·PHASE_WEIGHT
PHASE_RANGE = 30.0         # H2 cuenta para la fase si está a < 30 dB de H1
BOUNDS = {"fl1": (1.0, 3000.0), "fl2": (1.0, 3000.0),
          "fh1": (300.0, 20000.0), "fh2": (300.0, 20000.0),
          "vp": (0.02, 5.0), "vn": (0.02, 5.0),
          "fp": (300.0, 20000.0), "r": (1e-3, 2.0), "tc": (2e-5, 0.01),
          "td": (2e-4, 0.1), "fe": (500.0, 20000.0)}
RESTARTS = 2
KE_MAX = 2.0
RANDOM_STARTS = 1024       # muestreo aleatorio inicial por punto y nivel
CEM_POP, CEM_ELITE, CEM_ITERS = 32, 8, 60    # exploración (CEM)
REFINE_ITERS = 150         # refinamiento por coordenadas
SMOOTH_WEIGHT = 32.0       # atadura al promedio de los vecinos (crudo)


def _bounded(name, raw):
    """Mapa suave (sin mesetas) de un real a [lo, hi] en escala log."""
    lo, hi = BOUNDS[name]
    t = 0.5 * (1.0 + math.tanh(0.5 * raw))     # sigmoide sin desborde
    return lo * (hi / lo) ** t


def _raw(name, value):
    lo, hi = BOUNDS[name]
    t = math.log(value / lo) / math.log(hi / lo)
    return math.log(t / (1.0 - t))


def _minimize(cost, x0, step, max_eval):
    """Nelder-Mead con reinicios desde el mejor punto."""
    best = (x0, cost(x0), 0)
    for _ in range(RESTARTS):
        best = nelder_mead.minimize(cost, best[0], step, max_eval)
    return best


def _key(k):
    """Punto de las tablas: (Gate, Comp, Drive, Stab)."""
    return (k["gate_r"], k["comp_r"], k["drive_x"], k.get("stab_r", 0.0))


# --- 1. AC ------------------------------------------------------------------

def _ac_weights(freq):
    return [1.0 if AC_BAND[0] <= f <= AC_BAND[1] else 0.2 for f in freq]


def _ac_unpack(x):
    return {n: _bounded(n, v) for n, v in zip(fhm.AC_PARAMS[:4], x)}


def _lp1(f, fp):
    return 1.0 if fp is None else 1.0 / abs(1.0 + 1j * f / fp)


def ac_residual(p, freq, mag_db, fp=None):
    """(A0 en dB, residuos en dB) de pre·LP1(fp) contra la medición."""
    shape = [fhm._db(fhm.analog_shape(f, p) * _lp1(f, fp)) for f in freq]
    w = _ac_weights(freq)
    a0 = sum(wi * (m - s) for wi, m, s in zip(w, mag_db, shape)) / sum(w)
    return a0, [m - s - a0 for m, s in zip(mag_db, shape)]


def fit_ac(entry, fp=None):
    freq, mag = entry["freq"], entry["db"]
    w = _ac_weights(freq)

    def cost(x):
        _, res = ac_residual(_ac_unpack(x), freq, mag, fp)
        return sum(wi * r * r for wi, r in zip(w, res)) / sum(w)

    best = None
    for fl, fh in ((100.0, 5000.0), (300.0, 2000.0), (40.0, 10000.0)):
        x0 = [_raw("fl1", fl), _raw("fl2", fl / 4.0), _raw("fh1", fh),
              _raw("fh2", min(fh * 2.0, 15000.0))]
        res = _minimize(cost, x0, 0.5, 400)
        if best is None or res[1] < best[1]:
            best = res
    p = _ac_unpack(best[0])
    p["a0_db"] = ac_residual(p, freq, mag, fp)[0]
    return canon_ac(p)


def _fit_ac_small(entry):
    return fit_ac(entry, FP_SMALL)


def canon_ac(p):
    """Los dos polos de cada par son intercambiables: se ordenan (fl1 ≥ fl2,
    fh1 ≤ fh2) para que puntos vecinos no interpolen entre permutaciones."""
    p = dict(p)
    p["fl1"], p["fl2"] = max(p["fl1"], p["fl2"]), min(p["fl1"], p["fl2"])
    p["fh1"], p["fh2"] = min(p["fh1"], p["fh2"]), max(p["fh1"], p["fh2"])
    return p


# --- 2. Notas ---------------------------------------------------------------

def _a_min(ac):
    return min(fc.NOTE_AMPS) * fhm.analog_shape(fc.NOTE_F, ac)


def _batch_cfg():
    return {"bounds": BOUNDS, "b0_max": fhm.B0_MAX, "ke_max": KE_MAX,
            "harm_range": HARM_RANGE, "phase_range": PHASE_RANGE,
            "phase_weight": PHASE_WEIGHT, "fp_raw": _raw("fp", FP_SMALL),
            "random": RANDOM_STARTS, "pop": CEM_POP, "elite": CEM_ELITE,
            "iters": CEM_ITERS, "sigma0": 1.0, "sigma_min": 0.02,
            "refine": REFINE_ITERS, "step0": 0.3, "step_min": 0.005,
            "smooth_weight": SMOOTH_WEIGHT,
            "chunks": 4 * os.cpu_count(), "log": True}


def fit_cores(acs, char, pool):
    """Núcleo de todos los puntos y niveles a la vez (fuzz_hybrid_batch:
    numpy + CEM, con la atadura a los vecinos en la grilla). Devuelve
    {punto: [parámetros por nivel ascendente]}."""
    import fuzz_hybrid_batch as fb   # numpy: solo hace falta para ajustar
    grids, levels = char["grids"], sorted(fc.NOTE_AMPS)
    notes = [n for n in char["notes"] if _key(n["knobs"]) in acs]
    keys = [_key(n["knobs"]) for n in notes]
    index = [tuple(g.index(v) for g, v in zip(grids, k)) +
             (levels.index(n["amp"]),) for k, n in zip(keys, notes)]
    rows = [fb.note_job_row(acs[k], n, _a_min(acs[k]))
            for k, n in zip(keys, notes)]
    low = fb.np.array([i[-1] == 0 for i in index])
    raw = fb.fit_cores(fb.stack_rows(rows), low, fb.neighbors(index),
                       _batch_cfg(), pool)
    p = fb.unpack(raw, BOUNDS, fhm.B0_MAX, KE_MAX)
    out = {k: [None] * len(levels) for k in acs}
    for row, (k, i) in enumerate(zip(keys, index)):
        out[k][i[-1]] = {n: float(p[n][row]) for n in fhm.CORE_PARAMS}
    return out


# --- 3. Gating --------------------------------------------------------------

def gate_input():
    n = round(fc.GATE_DUR * fc.FS)
    return [0.5 * math.sin(2 * math.pi * fc.NOTE_F * k / fc.FS) *
            math.exp(-fc.GATE_THETA * k / fc.FS) for k in range(n)]


def gate_cut(params, knobs, os_factor=1):
    m = fhm.FuzzHybrid(fc.FS, knobs, params, os_factor)
    return fc.cut_time(fc.envelope(m.process(gate_input()), fc.GATE_BLOCK))


def _gate_job(job):
    params, knobs = job
    return gate_cut(params, knobs)


def fit_gate(params, cases, pool):
    """τr global (τa = τr/ENV_RATIO) que mejor reproduce los cortes."""
    jobs = [(dict(params, tau_r=t, tau_a=t / ENV_RATIO), c["knobs"])
            for t in TAU_R_CANDIDATES for c in cases]
    flat = pool.map(_gate_job, jobs)
    n = len(cases)
    results = [flat[k * n:(k + 1) * n] for k in range(len(TAU_R_CANDIDATES))]

    def err(cuts):
        return sum(((m - c["cut_s"]) / c["cut_s"]) ** 2
                   for m, c in zip(cuts, cases))

    k = min(range(len(results)), key=lambda i: err(results[i]))
    return TAU_R_CANDIDATES[k], results[k]


# --- 4. Oscilador ----------------------------------------------------------

def osc_tables(char):
    """Tablas del oscilador de Stab, tal como las mide ngspice ("osc"):
    log f, Vpp en dB y ciclo de trabajo sobre Stab × Gate × Comp × Drive;
    None donde no oscila (Vpp < OSC_VPP_MIN o sin frecuencia)."""
    grids = char["osc_grids"]
    cases = {tuple(e["knobs"][n] for n in ("stab_r", "gate_r", "comp_r",
                                           "drive_x")): e
             for e in char["osc"]}

    def cell(key, field):
        e = cases[key]
        if not e["freq"] or e["vpp"] < OSC_VPP_MIN:
            return None
        return {"log_f": math.log(e["freq"]), "vpp_db": fc.db(e["vpp"]),
                "duty": e["duty"]}[field]

    l0, p = fit_osc_gate(char)
    return dict({"grids": grids, "gate_l0": l0, "gate_p": p}, **{
        f: [[[[cell((s, g, c, d), f) for d in grids[3]] for c in grids[2]]
             for g in grids[1]] for s in grids[0]]
        for f in ("log_f", "vpp_db", "duty")})


def fit_osc_gate(char):
    """L0 y p globales de fuzz_hybrid_model.osc_gate contra osc_note: la
    oscilación que sobrevive a la nota (energía no armónica re la de la
    oscilación sin nota, en dB, con piso de −40 dB). El umbral real varía
    mucho entre perillas (0.3 a 13 mV); el corte es abrupto (p ≥ 4)."""
    names = ("stab_r", "gate_r", "comp_r", "drive_x")
    osc = {tuple(e["knobs"][n] for n in names): e for e in char["osc"]}
    pts = []
    for e in char["osc_note"]:
        o = osc[tuple(e["knobs"][n] for n in names)]
        pts.append((e["amp"], min(e["nonharm_db"] + e["rms_db"] -
                                  o["rms_db"], 0.0)))

    def err(l0, p):
        return sum((max(-10.0 * math.log10(1.0 + (a / l0) ** (2.0 * p)),
                        -40.0) - max(s, -40.0)) ** 2 for a, s in pts)

    cands = [(10.0 ** (x / 40.0) * 1e-3, p) for x in range(-40, 81)
             for p in OSC_GATE_P]
    return min(cands, key=lambda c: err(*c))


# --- Informe y salida -------------------------------------------------------

def lock_release(entry, amp, theta, drop=LOCK_DROP_DB):
    """Nivel de entrada (V pico) en que se suelta el enganche en un caso
    de lock_grid/osc_lock (con Stab), o None si no hubo: la suelta es el
    primer bloque con oscilación libre (no armónica > LOCK_FREE_DB)
    después de la nota, y hubo enganche si el bloque anterior seguía a
    menos de `drop` dB del máximo."""
    step = round(fc.OSC_NOTE_BLOCK / fc.GATE_BLOCK)
    e = entry["env_db"]
    env = [sum(e[k * step:(k + 1) * step]) / step
           for k in range(len(e) // step)]
    nh = entry["nonharm_db"]
    k_f = next((k for k in range(10, len(nh)) if nh[k] > LOCK_FREE_DB),
               len(nh))
    if env[k_f - 1] < max(env[:10]) - drop:
        return None
    return amp * math.exp(-theta * k_f * fc.OSC_NOTE_BLOCK)


def lock_table(char):
    """Tabla del enganche: l_rel de lock_release sobre LOCK_STABS × Gate ×
    Comp × Drive de LOCK_GRIDS (LOCK_HOLD, sin enganche, donde no se
    engancha o no oscila), cuantizada a LOCK_BITS en log entre el menor
    valor y LOCK_HOLD. 5 puntos de Stab y 4 bits dan lo mismo que la
    tabla completa contra ngspice (LockTest); sin 0.05 baja mucho. Stab
    1.0 sí lleva valores: ahí la nota pasa a la oscilación libre a nivel
    pleno y l_rel marca cuándo."""
    grids = char["lock_grids"]
    theta = char["lock_decays"][-1][0]
    names = ("stab_r", "gate_r", "comp_r", "drive_x")
    rel = {}
    for e in char["lock_grid"]:
        r = lock_release(e, char["lock_amp"], theta)
        rel[tuple(e["knobs"][n] for n in names)] = min(
            r if r is not None else fhm.LOCK_HOLD, fhm.LOCK_HOLD)
    cells = [[[[rel.get((s, g, c, d), fhm.LOCK_HOLD) for d in grids[3]]
               for c in grids[2]] for g in grids[1]] for s in LOCK_STABS]
    flat = [v for a in cells for b in a for c in b for v in c]
    lo, hi = math.log(min(flat)), math.log(fhm.LOCK_HOLD)
    top = (1 << LOCK_BITS) - 1
    q = [[[[round((math.log(v) - lo) / (hi - lo) * top) for v in c]
           for c in b] for b in a] for a in cells]
    return {"grids": [list(LOCK_STABS)] + [list(g) for g in grids[1:]],
            "log_lo": lo, "q": q, "bits": LOCK_BITS}

def _tables(grids, points, names, depth):
    """Tablas anidadas sobre las grillas (y por nivel si depth es mayor que
    la cantidad de grillas): tabla[i0][i1]...[nivel]."""
    def cell(key, name):
        v = points[tuple(key)]
        return [lv[name] for lv in v] if depth > len(grids) else v[name]

    def nest(prefix, name):
        if len(prefix) == len(grids):
            return cell(prefix, name)
        return [nest(prefix + [v], name) for v in grids[len(prefix)]]

    return {n: nest([], n) for n in names}


def steady_scores(params, char):
    """Casos de las notas que cumplen H1, H2 y H3 (régimen permanente)."""
    h1 = h2 = h3 = 0
    for n in char["notes"]:
        k = n["knobs"]
        p = fhm.point_params(params, _key(k), n["amp"])
        m = fhm.steady_note(p, n["amp"])
        h1 += abs(m["rms_db"] - n["rms_db"]) <= 1.0
        h2 += all(abs(hm - hr) <= 3.0
                  for hm, hr in zip(m["harm_db"], n["harm_db"])
                  if hr > HARM_SIGNIFICANT)
        h3 += abs(m["even_odd_db"] - n["even_odd_db"]) <= 3.0
    return h1, h2, h3


def small_signal_scores(params, char, os_factor=2):
    """Casos de AC que cumplen H7 con la respuesta digital del modelo."""
    ok = 0
    for e in char["ac"]:
        m = fhm.FuzzHybrid(char["fs"], e["knobs"], params, os_factor)
        ok += all(abs(m.small_signal_db(f) - ref) <= 1.5
                  for f, ref in zip(e["freq"], e["db"])
                  if AC_BAND[0] <= f <= AC_BAND[1])
    return ok


def gate_scores(cuts, cases):
    return sum(abs(m - c["cut_s"]) <= 0.2 * c["cut_s"]
               for m, c in zip(cuts, cases))


def report(params, char, cuts):
    n = len(char["notes"])
    h1, h2, h3 = steady_scores(params, char)
    print(f"H1 nivel ±1 dB:         {h1}/{n}")
    print(f"H2 armónicos ±3 dB:     {h2}/{n}")
    print(f"H3 pares/impares ±3 dB: {h3}/{n}")
    if "offgrid" in char:
        o1, o2, o3 = steady_scores(params, dict(char, notes=char["offgrid"]))
        print(f"fuera de grilla H1/H2/H3: {o1}/{o2}/{o3} de "
              f"{len(char['offgrid'])}")
    print(f"H4 corte ±20 %:         {gate_scores(cuts, char['gate'])}/"
          f"{len(cuts)}  (τr = {params['tau_r']} s)")
    print(f"H7 AC ±1.5 dB:          {small_signal_scores(params, char)}/"
          f"{len(char['ac'])}")


def update_lock():
    """Solo la tabla del enganche, sobre el hibrido.json existente (no
    reajusta el resto)."""
    with open(CHAR_PATH, encoding="ascii") as f:
        char = json.load(f)
    params = fhm.load_params()
    params["lock"] = lock_table(char)
    with open(fhm.PARAMS_PATH, "w", encoding="ascii") as f:
        json.dump(params, f, indent=1)
    top = (1 << LOCK_BITS) - 1
    flat = [v for a in params["lock"]["q"] for b in a for c in b for v in c]
    print(f"escrito {os.path.relpath(fhm.PARAMS_PATH)}: enganche en "
          f"{sum(v < top for v in flat)} de {len(flat)} puntos")


def main():
    if sys.argv[1:] == ["--solo-enganche"]:
        update_lock()
        return
    with open(CHAR_PATH, encoding="ascii") as f:
        char = json.load(f)
    grids = char["grids"]
    keys = [_key(e["knobs"]) for e in char["ac"]]
    with multiprocessing.Pool() as pool:
        acs = dict(zip(keys, pool.map(_fit_ac_small, char["ac"])))
        cores = fit_cores(acs, char, pool)
        vol_ref = char["volume"][-1]["rms_db"]
        params = {"grid": char["grid"], "grids": grids,
                  "levels": sorted(fc.NOTE_AMPS),
                  "ac": _tables(grids, acs, fhm.AC_PARAMS, len(grids)),
                  "core": _tables(grids, cores, fhm.CORE_PARAMS,
                                  len(grids) + 1),
                  "volume_db": [v["rms_db"] - vol_ref for v in char["volume"]],
                  "tau_a": 0.1 / ENV_RATIO, "tau_r": 0.1,
                  "osc": osc_tables(char), "lock": lock_table(char)}
        tau_r, cuts = fit_gate(params, char["gate"], pool)
    params.update(tau_r=tau_r, tau_a=tau_r / ENV_RATIO)
    with open(fhm.PARAMS_PATH, "w", encoding="ascii") as f:
        json.dump(params, f, indent=1)
    print("escrito", os.path.relpath(fhm.PARAMS_PATH))
    report(params, char, cuts)


if __name__ == "__main__":
    main()
