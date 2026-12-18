#!/usr/bin/env python3
"""Caracterización del Fuzz Factory con ngspice (fase B0 del plan B).

Corre el circuito con la tarjeta COMPLETA (modelos.lib) y guarda las
métricas que usan el diseño y las pruebas del modelo híbrido en
effects/fuzz-factory/spice/ref/caracterizacion.json:

  ac    : respuesta de pequeña señal (dB) de la guitarra a v(out), por
          Gate × Comp × Drive (Stab 0, Volume 1)
  notes : nota de 200 Hz en NOTE_AMPS (10 a 500 mV), por Gate × Comp × Drive:
          RMS, armónicos 1-8 (dB re 1 V) y asimetría (pares/impares)
  gate  : nota de 0.5 V que decae (τ = 0.2 s), por Gate × Comp: envolvente
          en bloques de 10 ms y momento de corte
  osc   : sin señal (pulso de 1 mV), por Stab × Gate × Comp × Drive
          (OSC_GRIDS):
          vpp, frecuencia, ciclo de trabajo y RMS
  volume: nota de 100 mV con las perillas a la mitad, por Volume
  osc_note: nota sostenida (OSC_NOTE_AMPS) con OSC_NOTE_N perillas que
          oscilan: energía no armónica, Vpp y frecuencia del residuo
  osc_decay: la nota de gate con esas perillas, con y sin Stab: energía
          no armónica por bloque (cuándo vuelve la oscilación)
  stab_notes: como notes, con Stab en STAB_NOTE_STABS, en STAB_NOTE_N
          combinaciones de la grilla
  osc_lock: enganche de la oscilación a la nota (el "sustain" del pedal):
          notas que decaen (LOCK_DECAYS) con LOCK_N perillas que oscilan,
          con y sin Stab; envolvente cada 10 ms y, cada 50 ms, energía no
          armónica, fundamental y frecuencia del residuo. Guarda las ondas
          a 44.1 kHz en LOCK_WAVES (no se versiona) para escucharlas
  lock_grid: como osc_lock, en la grilla LOCK_GRIDS (las que oscilan),
          solo con Stab y con el decaimiento lento, sin guardar ondas: de
          ahí sale la tabla del enganche
  osc_offgrid: como osc, en OSC_OFFGRID_N combinaciones aleatorias de las
          cuatro perillas (prueba la interpolación de las tablas)
  offgrid: como notes, en OFFGRID_N combinaciones aleatorias de Gate, Comp
          y Drive fuera de la grilla (semilla fija): prueba la
          interpolación del modelo híbrido entre puntos

Grillas: ac, notes y gate usan KNOB_GRIDS (Gate y Comp densas cerca de 0,
donde el circuito cambia bruscamente porque las resistencias son chicas;
Drive con GRID; Stab con STAB_GRID: cambia mucho la nota); osc usa OSC_GRIDS y volume, GRID. Tarda ~2 horas
(necesita ngspice).
Uso:
  fuzz_char.py                 todas las etapas
  fuzz_char.py gate notes      solo esas (actualiza el JSON existente)
"""

import cmath
import json
import math
import multiprocessing
import os
import random
import sys
import tempfile

import fuzz_factory_model as ffm
import fuzz_ref as fr

LIB = "modelos.lib"
FS = fr.FS
OS = 8
GRID = (0.0, 0.25, 0.5, 0.75, 1.0)
DENSE = (0.0, 0.02, 0.05, 0.1, 0.18, 0.3, 0.5, 0.75, 1.0)
STAB_GRID = (0.0, 1.0)   # Stab: nivel casi lineal (stab_notes)
KNOB_GRIDS = (DENSE, DENSE, GRID, STAB_GRID)   # Gate, Comp, Drive, Stab
# osc: Stab, Gate, Comp, Drive. La frecuencia cambia rápido con Stab y Comp
# cerca de 0 (en 0 no oscila) y con Drive cerca de 1.
OSC_GRIDS = ((0.02, 0.05, 0.1, 0.18, 0.3, 0.5, 0.75, 1.0), DENSE, DENSE,
             (0.0, 0.25, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0))
NOTE_F = 200.0                       # 100 ms = 20 periodos exactos
NOTE_AMPS = (0.01, 0.02, 0.04, 0.1, 0.2, 0.5)
NOTE_DUR, NOTE_FROM = 0.2, 0.1
GATE_DUR, GATE_BLOCK = 1.5, 0.01
GATE_THETA = 5.0                     # 1/τ de la nota que decae
OSC_DUR, OSC_FROM = 0.3, 0.1
OFFGRID_N = 20
OSC_OFFGRID_N = 40
OSC_NOTE_N = 40                      # combinaciones que oscilan (de "osc")
OSC_NOTE_AMPS = (0.0003, 0.001, 0.002, 0.003, 0.01, 0.03, 0.1, 0.3)
STAB_NOTE_N = 60                     # combinaciones de la grilla de notas
STAB_NOTE_STABS = (0.25, 0.5, 1.0)
OSC_NOTE_DUR, OSC_NOTE_FROM = 0.4, 0.2
OSC_NOTE_BLOCK = 0.05                # s, bloques de la nota que decae
OSC_NOTE_FS = FS * 8                 # osc_note y osc_decay: salida a 8x
LOCK_N = 96                          # combinaciones que oscilan (de "osc")
LOCK_DECAYS = ((5.0, 1.8), (1.5, 4.5))   # (1/τ, duración en s); 0.5 V
LOCK_AMP = 0.5
# lock_grid: Stab, Gate, Comp, Drive (subconjunto de OSC_GRIDS); solo con
# Stab y con el decaimiento lento; se saltean las que no oscilan
LOCK_GRIDS = ((0.02, 0.05, 0.1, 0.18, 0.3, 0.5, 0.75, 1.0),
              (0.1, 0.18, 0.3, 0.5, 0.75, 1.0), (0.05, 0.3, 1.0),
              (0.0, 0.25, 0.5, 0.7, 0.8, 0.9, 1.0))
LOCK_WAVES = os.path.join(os.path.dirname(__file__), "..", "work",
                          "fuzz-enganche", "ondas.npz")
OUT_PATH = os.path.join(ffm.SPICE_DIR, "ref", "caracterizacion.json")


def _k(stab=0.0, comp=0.5, gate=0.5, drive=0.5, vol=1.0):
    return {"stab_r": stab, "comp_r": comp, "gate_r": gate,
            "drive_x": drive, "vol_x": vol}


def _grid_knobs(stabs=None):
    """Gate × Comp × Drive de KNOB_GRIDS, para cada Stab de stabs (por
    defecto, todos los de la grilla)."""
    gates, comps, drives, all_stabs = KNOB_GRIDS
    return [_k(gate=g, comp=c, drive=d, stab=st)
            for st in (stabs or all_stabs) for g in gates for c in comps
            for d in drives]


# --- Métricas -------------------------------------------------------------

def harmonic_coefs(y, f0, fs, count=8):
    """Coeficientes complejos (amplitud y fase) de los armónicos 1..count,
    2/n·Σ y[k]·e^(−jωhk) (y con periodos enteros)."""
    n = len(y)
    res = []
    for h in range(1, count + 1):
        w = -2j * math.pi * h * f0 / fs
        res.append(2.0 * sum(v * cmath.exp(w * k) for k, v in enumerate(y)) / n)
    return res


def db(x, floor=1e-9):
    return 20.0 * math.log10(max(x, floor))


def rms(y):
    mean = sum(y) / len(y)
    return math.sqrt(sum((v - mean) ** 2 for v in y) / len(y))


def coef_metrics(coefs, rms_value):
    """Métricas de una nota a partir de sus armónicos complejos: RMS,
    armónicos en dB, pares/impares y fase de cada armónico relativa a la
    fundamental, φh − h·φ1 (no depende del desfase de la entrada; en los
    pares cambia en π si la salida se invierte: da la polaridad)."""
    h = [abs(c) for c in coefs]
    even = math.sqrt(sum(a * a for a in h[1::2]))
    odd = math.sqrt(sum(a * a for a in h[0::2]))
    p1 = cmath.phase(coefs[0])
    rel = [math.remainder(cmath.phase(c) - k * p1, 2.0 * math.pi)
           for k, c in enumerate(coefs, start=1)]
    return {"rms_db": db(rms_value), "harm_db": [db(a) for a in h],
            "even_odd_db": db(even) - db(odd), "rel_phase": rel}


def note_metrics(y):
    return coef_metrics(harmonic_coefs(y, NOTE_F, FS), rms(y))


def nonharmonic_db(y, f0, fs, guard=60.0, step=10.0):
    """Mayor componente no armónica (aliasing) en dB re la fundamental:
    espectro con ventana de Blackman-Harris de 4 términos (lóbulos
    laterales a −92 dB; con Blackman, a −58 dB, el piso sería el de la
    ventana), fuera de ±guard Hz de cada armónico, de 20 Hz a 20 kHz cada
    `step` Hz."""
    n = len(y)
    a = (0.35875, 0.48829, 0.14128, 0.01168)
    yw = [v * (a[0] - a[1] * math.cos(2 * math.pi * k / (n - 1)) +
               a[2] * math.cos(4 * math.pi * k / (n - 1)) -
               a[3] * math.cos(6 * math.pi * k / (n - 1)))
          for k, v in enumerate(y)]

    def mag(f):
        rot, z, acc = cmath.exp(-2j * math.pi * f / fs), 1.0 + 0j, 0j
        for v in yw:
            acc += v * z
            z *= rot
        return abs(acc)

    freqs = [20.0 + step * k for k in range(int((20000.0 - 20.0) / step))]
    worst = max(mag(f) for f in freqs
                if min(f % f0, f0 - f % f0) > guard)
    return db(worst) - db(mag(f0))


def envelope(y, block):
    n = round(block * FS)
    return [db(rms(y[k:k + n])) for k in range(0, len(y) - n + 1, n)]


def cut_time(env_db, drop_db=20.0):
    """Último bloque (s) con la envolvente a menos de drop_db del máximo."""
    top = max(env_db)
    last = max(k for k, v in enumerate(env_db) if v > top - drop_db)
    return (last + 1) * GATE_BLOCK


def duty(y):
    mean = sum(y) / len(y)
    return sum(v > mean for v in y) / len(y)


# --- Corridas ---------------------------------------------------------------

def _ac_chunk(cases):
    with tempfile.TemporaryDirectory() as workdir:
        return _ac_cases(workdir, cases)


def run_ac(workdir, stabs=None):
    """Respuesta de pequeña señal, un ngspice por núcleo (intercalado)."""
    cases = _grid_knobs(stabs)
    jobs = min(os.cpu_count() or 1, len(cases))
    with multiprocessing.Pool(jobs) as pool:
        parts = pool.map(_ac_chunk, [cases[k::jobs] for k in range(jobs)])
    out = [None] * len(cases)
    for k, part in enumerate(parts):
        out[k::jobs] = part
    return out


def _ac_cases(workdir, cases):
    body = ""
    for idx, k in enumerate(cases):
        body += fr.alter(k) + (f"ac dec 10 20 20k\nlet mag = vdb(out)\n"
                               f"wrdata ac{idx}.txt mag\ndestroy all\n")
    fr.run_ngspice(fr.header(LIB, "VG gtr 0 DC 0 AC 1") + body +
                   ".endc\n.end\n", workdir)
    res = []
    for idx, k in enumerate(cases):
        with open(os.path.join(workdir, f"ac{idx}.txt"), encoding="ascii") as f:
            rows = [line.split() for line in f if line.strip()]
        res.append({"knobs": k, "freq": [float(r[0]) for r in rows],
                    "db": [float(r[1]) for r in rows]})
    return res


def run_notes(workdir, stabs=None):
    return _note_cases(workdir, _grid_knobs(stabs))


def offgrid_knobs():
    rng = random.Random(7)
    out = []
    for _ in range(OFFGRID_N):
        g, c, d = (round(rng.uniform(0.0, 1.0), 3) for _ in range(3))
        out.append(_k(gate=g, comp=c, drive=d))
    return out


def _tran_chunk(job):
    source, cases, dur, out_fs = job
    with tempfile.TemporaryDirectory() as workdir:
        return fr.tran(LIB, workdir, source, cases, dur, OS, out_fs)


def _tran(source, cases, dur, out_fs=FS):
    """fuzz_ref.tran repartido en un ngspice por núcleo. Los casos se
    reparten intercalados (k, k + jobs, ...): los costosos (oscilación
    rápida) suelen ser vecinos y, en bloques seguidos, un proceso quedaría
    con casi todos."""
    jobs = min(os.cpu_count() or 1, len(cases))
    parts = [cases[k::jobs] for k in range(jobs)]
    with multiprocessing.Pool(jobs) as pool:
        waves = pool.map(_tran_chunk, [(source, part, dur, out_fs)
                                       for part in parts])
    out = [None] * len(cases)
    for k, part in enumerate(waves):
        out[k::jobs] = part
    return out


def _note_cases(workdir, knob_list):
    cases = [(k, {"amp": a}) for k in knob_list for a in NOTE_AMPS]
    source = f".param amp=0.1\nVG gtr 0 SIN(0 {{amp}} {NOTE_F!r})"
    waves = _tran(source, cases, NOTE_DUR)
    start, stop = round(NOTE_FROM * FS), round(NOTE_DUR * FS)
    return [dict(note_metrics(w[start:stop]), knobs=k, amp=e["amp"])
            for (k, e), w in zip(cases, waves)]


def run_offgrid(workdir):
    return _note_cases(workdir, offgrid_knobs())


def run_gate(workdir, stabs=None):
    cases = [(_k(gate=g, comp=c, stab=st), {}) for st in (stabs or STAB_GRID)
             for g in KNOB_GRIDS[0] for c in KNOB_GRIDS[1]]
    waves = _tran(f"VG gtr 0 SIN(0 0.5 {NOTE_F!r} 0 {GATE_THETA!r})",
                    cases, GATE_DUR)
    res = []
    for (k, _), w in zip(cases, waves):
        env = envelope(w, GATE_BLOCK)
        res.append({"knobs": k, "env_db": env, "cut_s": cut_time(env)})
    return res


def _osc_cases(workdir, knob_list):
    cases = [(k, {}) for k in knob_list]
    waves = _tran(f"VG gtr 0 {fr.OSC['pulse']}", cases,
                    OSC_DUR)
    start = round(OSC_FROM * FS)
    res = []
    for (k, _), w in zip(cases, waves):
        seg = w[start:]
        vpp, freq = ffm.osc_metrics(seg, FS)
        res.append({"knobs": k, "vpp": vpp, "freq": freq, "duty": duty(seg),
                    "rms_db": db(rms(seg))})
    return res


def run_osc(workdir):
    stabs, gates, comps, drives = OSC_GRIDS
    return _osc_cases(workdir, [_k(stab=s, gate=g, comp=c, drive=d)
                                for s in stabs for g in gates for c in comps
                                for d in drives])


def run_osc_offgrid(workdir):
    """Stab, Gate, Comp y Drive al azar (semilla fija), Stab > 0."""
    rng = random.Random(11)
    knobs = []
    for _ in range(OSC_OFFGRID_N):
        s, g, c, d = (round(rng.uniform(lo, 1.0), 3)
                      for lo in (0.05, 0.0, 0.0, 0.0))
        knobs.append(_k(stab=s, gate=g, comp=c, drive=d))
    return _osc_cases(workdir, knobs)


def residual_metrics(y, f0, fs):
    """Separa una nota (periodos enteros de f0) de lo que no es armónico,
    con FFT (los armónicos caen en bins exactos), hasta 20 kHz: (energía
    no armónica re total en dB, Vpp y frecuencia del residuo). y a fs alta
    (OSC_NOTE_FS): a 44.1 kHz el aliasing de ngspice parecería residuo.
    Necesita numpy (contenedor)."""
    import numpy as np
    period = fs / f0
    y = np.asarray(y[:round(int(len(y) / period + 1e-9) * period)],
                   dtype=float)
    n = len(y)
    spec = np.fft.rfft(y - y.mean())
    k = np.arange(len(spec))
    step = n * f0 / fs                       # bins por armónico
    band = (k > 0) & (k * fs / n <= 20000.0)
    harm = np.abs(k / step - np.round(k / step)) < 1e-6
    total = np.sum(np.abs(spec[band]) ** 2)
    res = np.where(band & ~harm, spec, 0.0)
    nh = np.sum(np.abs(res) ** 2)
    vpp, freq = ffm.osc_metrics(list(np.fft.irfft(res, n)), fs)
    return 10.0 * math.log10(max(nh, 1e-30) / max(total, 1e-30)), vpp, freq


def _osc_note_metrics(job):
    knobs, amp, w = job
    start = round(OSC_NOTE_FROM * OSC_NOTE_FS)
    nh, vpp, freq = residual_metrics(w[start:], NOTE_F, OSC_NOTE_FS)
    return {"knobs": knobs, "amp": amp, "rms_db": db(rms(w[start:])),
            "nonharm_db": nh, "res_vpp": vpp, "res_freq": freq}


def _decay_metrics(job):
    knobs, w = job
    n = round(OSC_NOTE_BLOCK * OSC_NOTE_FS)
    blocks = [residual_metrics(w[k:k + n], NOTE_F, OSC_NOTE_FS)[0]
              for k in range(0, len(w) - n + 1, n)]
    return {"knobs": knobs, "env_db": envelope(w[::OS], GATE_BLOCK),
            "nonharm_db": blocks}


def osc_note_knobs():
    """OSC_NOTE_N combinaciones de la grilla de osc que oscilan (semilla
    fija); necesita la etapa osc ya guardada."""
    with open(OUT_PATH, encoding="ascii") as f:
        osc = json.load(f)["osc"]
    on = [e["knobs"] for e in osc if e["freq"] and e["vpp"] >= 0.05]
    return random.Random(13).sample(on, OSC_NOTE_N)


def run_osc_note(workdir):
    """Nota sostenida de 200 Hz (OSC_NOTE_AMPS) con perillas que oscilan:
    ¿sobrevive la oscilación, cambia de frecuencia, se engancha?"""
    cases = [(k, {"amp": a}) for k in osc_note_knobs() for a in OSC_NOTE_AMPS]
    source = f".param amp=0.1\nVG gtr 0 SIN(0 {{amp}} {NOTE_F!r})"
    waves = _tran(source, cases, OSC_NOTE_DUR, OSC_NOTE_FS)
    with multiprocessing.Pool() as pool:
        return pool.map(_osc_note_metrics, [(k, e["amp"], w) for (k, e), w
                                            in zip(cases, waves)])


def run_osc_decay(workdir):
    """La nota que decae de la prueba de gating, con perillas que oscilan y
    con las mismas perillas y Stab en 0 (referencia sin oscilación): cuándo
    reaparece la oscilación al apagarse la nota."""
    knobs = osc_note_knobs()
    cases = [(k, {}) for k in knobs] + [(dict(k, stab_r=0.0), {})
                                        for k in knobs]
    waves = _tran(f"VG gtr 0 SIN(0 0.5 {NOTE_F!r} 0 {GATE_THETA!r})",
                  cases, GATE_DUR, OSC_NOTE_FS)
    with multiprocessing.Pool() as pool:
        return pool.map(_decay_metrics, [(k, w) for (k, _), w
                                         in zip(cases, waves)])


def lock_knobs():
    """LOCK_N combinaciones de la grilla de osc que oscilan (semilla fija,
    otra que la de osc_note)."""
    with open(OUT_PATH, encoding="ascii") as f:
        osc = json.load(f)["osc"]
    on = [e["knobs"] for e in osc if e["freq"] and e["vpp"] >= 0.05]
    return random.Random(19).sample(on, LOCK_N)


def _lock_metrics(job):
    """Envolvente (10 ms) y, por bloque de OSC_NOTE_BLOCK, energía no
    armónica re total, fundamental (dB) y frecuencia del residuo."""
    knobs, theta, w = job
    n = round(OSC_NOTE_BLOCK * OSC_NOTE_FS)
    blocks = [w[k:k + n] for k in range(0, len(w) - n + 1, n)]
    res = [residual_metrics(b, NOTE_F, OSC_NOTE_FS) for b in blocks]
    h1 = [db(abs(harmonic_coefs(b[::OS], NOTE_F, FS, 1)[0])) for b in blocks]
    return {"knobs": knobs, "theta": theta,
            "env_db": envelope(w[::OS], GATE_BLOCK),
            "nonharm_db": [r[0] for r in res], "h1_db": h1,
            "res_freq": [r[2] for r in res]}


def _lock_one(job):
    """Un caso de la nota que decae, en su propio ngspice: métricas de
    _lock_metrics y, si se pide, la onda a 44.1 kHz (float32). Las ondas a
    8x no vuelven al proceso principal: no se acumulan en memoria."""
    knobs, theta, dur, keep = job
    src = f"VG gtr 0 SIN(0 {LOCK_AMP!r} {NOTE_F!r} 0 {theta!r})"
    with tempfile.TemporaryDirectory() as workdir:
        w = fr.tran(LIB, workdir, src, [(knobs, {})], dur, OS,
                    OSC_NOTE_FS)[0]
    wave = None
    if keep:
        import numpy as np
        wave = np.asarray(w[::OS], dtype=np.float32)
    return _lock_metrics((knobs, theta, w)), wave


def _lock_cases(knobs, theta, dur, waves_44k=None, offset=0):
    """Métricas de _lock_metrics de la nota que decae con cada perilla:
    un caso por tarea, en una cola común para todos los núcleos (no hay
    tandas que esperen al caso más lento); si waves_44k es un dict, guarda
    ahí las ondas a 44.1 kHz."""
    keep = waves_44k is not None
    jobs = [(k, theta, dur, keep) for k in knobs]
    out = []
    with multiprocessing.Pool(os.cpu_count()) as pool:
        for i, (m, wave) in enumerate(pool.imap(_lock_one, jobs), start=1):
            out.append(m)
            if keep:
                waves_44k[f"t{theta:g}_{offset + i - 1}"] = wave
            if i % 24 == 0 or i == len(jobs):
                print(f"  θ={theta:g}: {i}/{len(jobs)}", flush=True)
    return out

def run_osc_lock(workdir):
    """Para cada decaimiento de LOCK_DECAYS, cada perilla de lock_knobs con
    su Stab y con Stab en 0 (la nota sola): ¿la salida se sostiene por
    encima de la nota sola con energía armónica (enganche) y cuándo se
    suelta?"""
    import numpy as np
    knobs = lock_knobs()
    out, waves_44k = [], {}
    for theta, dur in LOCK_DECAYS:
        out += _lock_cases(knobs, theta, dur, waves_44k)
        out += _lock_cases([dict(k, stab_r=0.0) for k in knobs], theta, dur,
                           waves_44k, len(knobs))
    os.makedirs(os.path.dirname(LOCK_WAVES), exist_ok=True)
    np.savez_compressed(LOCK_WAVES, **waves_44k)
    return out


def lock_grid_knobs():
    """Las perillas de LOCK_GRIDS que oscilan según la etapa osc."""
    with open(OUT_PATH, encoding="ascii") as f:
        osc = json.load(f)["osc"]
    names = ("stab_r", "gate_r", "comp_r", "drive_x")
    on = {tuple(e["knobs"][n] for n in names) for e in osc
          if e["freq"] and e["vpp"] >= 0.05}
    return [_k(stab=s, gate=g, comp=c, drive=d)
            for s in LOCK_GRIDS[0] for g in LOCK_GRIDS[1]
            for c in LOCK_GRIDS[2] for d in LOCK_GRIDS[3]
            if (s, g, c, d) in on]


def run_lock_grid(workdir):
    theta, dur = LOCK_DECAYS[-1]
    return _lock_cases(lock_grid_knobs(), theta, dur)

def run_stab_notes(workdir):
    """Las notas de "notes" con Stab > 0, en STAB_NOTE_N combinaciones de
    la grilla (semilla fija): cuánto cambia la nota con Stab (las tablas
    del núcleo se midieron con Stab en 0)."""
    keys = random.Random(17).sample(_grid_knobs((0.0,)), STAB_NOTE_N)
    knobs = [dict(k, stab_r=s) for k in keys for s in STAB_NOTE_STABS]
    return _note_cases(workdir, knobs)


def run_volume(workdir):
    cases = [(_k(vol=v), {}) for v in GRID]
    waves = _tran(f"VG gtr 0 SIN(0 0.1 {NOTE_F!r})", cases,
                    NOTE_DUR)
    start, stop = round(NOTE_FROM * FS), round(NOTE_DUR * FS)
    return [{"knobs": k, "rms_db": db(rms(w[start:stop]))}
            for (k, _), w in zip(cases, waves)]


STAGES = {"ac": run_ac, "volume": run_volume, "gate": run_gate,
          "notes": run_notes, "osc": run_osc, "offgrid": run_offgrid,
          "osc_offgrid": run_osc_offgrid, "osc_note": run_osc_note,
          "osc_decay": run_osc_decay, "stab_notes": run_stab_notes,
          "osc_lock": run_osc_lock, "lock_grid": run_lock_grid}


def main():
    names = sys.argv[1:] or list(STAGES)
    out = {}
    if sys.argv[1:] and os.path.exists(OUT_PATH):
        with open(OUT_PATH, encoding="ascii") as f:
            out = json.load(f)
    out.update({"fs": FS, "grid": GRID, "grids": KNOB_GRIDS,
                "osc_grids": OSC_GRIDS,
                "note_f": NOTE_F,
                "gate_block": GATE_BLOCK, "gate_theta": GATE_THETA,
                "lock_amp": LOCK_AMP, "lock_decays": LOCK_DECAYS,
                "lock_grids": LOCK_GRIDS})
    with tempfile.TemporaryDirectory() as workdir:
        for name in names:
            out[name] = STAGES[name](workdir)
            print(f"{name}: {len(out[name])} casos", flush=True)
    with open(OUT_PATH, "w", encoding="ascii") as f:
        json.dump(out, f, indent=1)
    print("escrito", os.path.relpath(OUT_PATH))


if __name__ == "__main__":
    main()
