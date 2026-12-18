#!/usr/bin/env python3
"""Estudio de tiempo real del Tone Bender MK III (exploratorio).

  alias : aliasing tras bajar a 44.1 kHz según el sobremuestreo, contra
          la referencia a 32x (misma medida que el Bazz Fuss)
  notas : lo mismo con notas pulsadas (8x y 16x)
  semibanda : energía inarmónica a 8x con las medias bandas del módulo
          (tb_sharc_model.STAGES), contra Kaiser a 8x y a 32x
  semibanda4 : lo mismo con la etapa 1 en 2 iteraciones: 8x (3 medias
          bandas, Q3 con Q3_ITERS) contra 4x (las 2 primeras, Q3 con
          TB_ITERS4, por defecto 2), y Kaiser a 32x con Newton completo

Usa tb_model (float64) con filtros de Kaiser polifásicos para subir y
bajar (los de bazz_rt_study). Casos en paralelo.

Necesita numpy y scipy (contenedor dsp_ubuntu). Uso:
  tb_rt_study.py alias
"""

import multiprocessing
import os
import sys

import numpy as np

import bazz_rt_study as br
import sharc_halfband as hb
import tb_model as tm
import tb_sharc_model as sm

FS = br.FS
OS_REF = 32


def run(x_os, os_, rf, tn):
    m = tm.ToneBender(FS * os_, rf, tn, 1.0)
    return np.array([m.step(v) for v in x_os])


def _decimated(f0, amp, os_, rf, tn, dur=0.15):
    x = amp * np.sin(2 * np.pi * f0 * np.arange(int(dur * FS)) / FS)
    h = br.resampling_filter(os_)
    return br.downsample(run(br.upsample(x, os_, h), os_, rf, tn), os_, h)


def case_alias(args):
    f0, amp, rf, tn, os_ = args
    tail = int(0.1 * FS)
    y = _decimated(f0, amp, os_, rf, tn)[-tail:]
    ref = _decimated(f0, amp, OS_REF, rf, tn)[-tail:]
    e_h, e_nh = br.split_error_db(y, ref, f0)
    return args, e_h, e_nh, br.alias_db(ref, f0)


def study_alias():
    cases = [(f0, a, rf, tn, os_) for f0 in (1000.0, 2500.0)
             for a in (0.03, 0.3) for rf in (0.0, 1.0) for tn in (0.0, 0.5)
             for os_ in (4, 8, 16)]
    with multiprocessing.Pool(os.cpu_count()) as pool:
        res = pool.map(case_alias, cases)
    print("f0     amp   rf  tn   OS  err.arm  aliasing  inarm.circuito (dB)")
    for (f0, a, rf, tn, os_), e_h, e_nh, own in res:
        print(f"{f0:6g} {a:5.2f} {rf:3g} {tn:4g} {os_:3d} {e_h:8.1f} "
              f"{e_nh:9.1f} {own:9.1f}")


def case_alias_pluck(args):
    f0, rf, tn, os_ = args
    x = br.pluck(f0, 0.4, peak=0.5, seed=int(f0))
    tail = int(0.2 * FS)

    def go(o):
        h = br.resampling_filter(o)
        return br.downsample(run(br.upsample(x, o, h), o, rf, tn), o, h)
    y, ref = go(os_)[-tail:], go(OS_REF)[-tail:]
    f = br.pluck_f0(f0)
    return args, br.split_error_db(y, ref, f)[1], br.alias_db(ref, f)


def _halfband(x, rf, tn):
    """8x con la cascada de medias bandas del módulo (float64)."""
    m = tm.ToneBender(FS * OS_HB, rf, tn, 1.0, iters=2)
    cas = hb.Cascade(sm.STAGES, exact=True)
    return np.array([cas.down([m.step(u) for u in cas.up(v)]) for v in x])


def _kaiser(x, os_, rf, tn, iters):
    h = br.resampling_filter(os_)
    m = tm.ToneBender(FS * os_, rf, tn, 1.0, iters=iters)
    return br.downsample(np.array([m.step(v) for v in
                                   br.upsample(x, os_, h)]), os_, h)


OS_HB = 2 ** len(sm.STAGES)


def case_halfband(args):
    """Energía inarmónica de cada salida por separado (no depende del
    retardo de los filtros, que con más etapas es fraccionario): medias
    bandas a 8x, Kaiser a 8x (ambos con 2 iteraciones) y Kaiser a 32x con
    Newton completo."""
    kind, f0, amp, rf, tn = args
    if kind == "seno":
        x = amp * np.sin(2 * np.pi * f0 * np.arange(int(0.15 * FS)) / FS)
        tail, f = int(0.1 * FS), f0
    else:
        x = br.pluck(f0, 0.4, peak=0.5, seed=int(f0))
        tail, f = int(0.2 * FS), br.pluck_f0(f0)
    ys = (_halfband(x, rf, tn), _kaiser(x, OS_HB, rf, tn, 2),
          _kaiser(x, OS_REF, rf, tn, None))
    return args, [br.alias_db(y[-tail:], f) for y in ys]


def study_halfband():
    cases = [("seno", f0, a, rf, tn) for f0 in (1000.0, 2500.0)
             for a in (0.03, 0.3) for rf in (0.0, 1.0) for tn in (0.0, 0.5)]
    cases += [("nota", f, 0.0, rf, tn) for f in (82.4, 196.0, 329.6, 659.3)
              for rf in (0.0, 1.0) for tn in (0.0, 0.5)]
    with multiprocessing.Pool(os.cpu_count()) as pool:
        res = pool.map(case_halfband, cases)
    print("caso    f0     amp  rf  tn  inarmónico: semibanda 8x  Kaiser 8x  "
          "Kaiser 32x (dB)")
    for (kind, f0, a, rf, tn), (h, k, r) in res:
        print(f"{kind:5s} {f0:7.1f} {a:5.2f} {rf:3g} {tn:4g} {h:13.1f} "
              f"{k:10.1f} {r:11.1f}")


ITERS4 = int(os.environ.get("TB_ITERS4", "2"))   # iteraciones de Q3 a 4x


def _halfband_rt(x, rf, tn, stages, iters):
    """Con las medias bandas `stages` (2**len de sobremuestreo), 2
    iteraciones en la etapa 1 e `iters` en Q3."""
    m = tm.ToneBender(FS * 2 ** len(stages), rf, tn, 1.0, iters=iters)
    m.iters1 = 2
    cas = hb.Cascade(stages, exact=True)
    return np.array([cas.down([m.step(u) for u in cas.up(v)]) for v in x])


def case_halfband4(args):
    kind, f0, amp, rf, tn = args
    if kind == "seno":
        x = amp * np.sin(2 * np.pi * f0 * np.arange(int(0.15 * FS)) / FS)
        tail, f = int(0.1 * FS), f0
    else:
        x = br.pluck(f0, 0.4, peak=0.5, seed=int(f0))
        tail, f = int(0.2 * FS), br.pluck_f0(f0)
    ys = (_halfband_rt(x, rf, tn, sm.STAGES, sm.Q3_ITERS),
          _halfband_rt(x, rf, tn, sm.STAGES[:2], ITERS4),
          _kaiser(x, OS_REF, rf, tn, None))
    lvl = [10 * np.log10(np.mean(y[-tail:] ** 2)) for y in ys]
    return args, [br.alias_db(y[-tail:], f) for y in ys], \
        lvl[1] - lvl[0]


def study_halfband4():
    cases = [("seno", f0, a, rf, tn) for f0 in (1000.0, 2500.0)
             for a in (0.03, 0.3) for rf in (0.0, 1.0) for tn in (0.0, 0.5)]
    cases += [("nota", f, 0.0, rf, tn) for f in (82.4, 196.0, 329.6, 659.3)
              for rf in (0.0, 1.0) for tn in (0.0, 0.5)]
    with multiprocessing.Pool(os.cpu_count()) as pool:
        res = pool.map(case_halfband4, cases)
    print("caso    f0     amp  rf  tn  inarmónico: 8x    4x  Kaiser 32x (dB)"
          "  nivel 4x-8x")
    for (kind, f0, a, rf, tn), (h8, h4, r), dl in res:
        print(f"{kind:5s} {f0:7.1f} {a:5.2f} {rf:3g} {tn:4g} {h8:13.1f} "
              f"{h4:6.1f} {r:11.1f} {dl:+10.2f}")


def study_alias_pluck():
    cases = [(f, rf, tn, o) for f in (82.4, 196.0, 329.6, 659.3)
             for rf in (0.0, 1.0) for tn in (0.0, 0.5) for o in (8, 16)]
    with multiprocessing.Pool(os.cpu_count()) as pool:
        res = pool.map(case_alias_pluck, cases)
    print("nota    rf  tn  aliasing 8x  16x   inarm.circuito (dB)")
    for k in range(0, len(res), 2):
        (f, rf, tn, _), a8, own = res[k]
        a16 = res[k + 1][1]
        print(f"{f:6.1f} {rf:3g} {tn:4g}   {a8:7.1f} {a16:7.1f}   {own:7.1f}")


if __name__ == "__main__":
    sys.setrecursionlimit(10000)
    {"alias": study_alias, "notas": study_alias_pluck,
     "semibanda": study_halfband,
     "semibanda4": study_halfband4}[sys.argv[1]]()
