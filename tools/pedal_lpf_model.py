#!/usr/bin/env python3
"""Modelo de referencia del filtro del pedal interno (canal 1 del ADC).

Reemplaza la histéresis original (zona muerta de 16 cuentas + contador de
confirmación de 256 llamadas) de FUN_00002754 por:

1. Pasa-bajos: polos reales en cascada, en punto fijo. Por defecto, dos
   secciones de segundo orden en cascada (cuarto orden, -3 dB en ~3.5 Hz):
   la primera con a = 1/128 (~8 Hz) y la segunda con a = 1/256 (~4 Hz).
   Cada polo es una etapa

     A (etapas pares):   acc += (entrada - acc) >> k
     B (etapas impares): acc -= (acc - entrada) >> k

   con entrada = x·2^F + BIAS en la primera y la etapa anterior en las
   demás; y = acc_última >> F.

2. Zona muerta de D cuentas SIN contador (deadband): la salida retenida
   solo cambia cuando y se aleja D cuentas o más, y entonces salta a y.
   Con el pedal quieto, el ruido lento que pasa el filtro (probablemente
   aliasing de interferencias cerca de múltiplos de 10 kHz) no mueve
   Position, si su valor pico a pico es menor que D. Al barrer, avanza de a
   D cuentas sin congelarse.

Historia (docs/pedal-lpf.md): solo pasa-bajos de 2.º orden a 10 Hz y a
2 Hz: oscilaba. 2.º orden a 4 Hz + D = 4: no oscila. 2.º orden a 2 Hz +
D = 2: oscila.

- x: promedio de 32 lecturas del ADC (12 bits, 0..4095) que ya calcula
  FUN_00002754.
- La rutina corre a FS_HZ: PIT canal 0 con LDVAL = reloj·100/1e6 (100 µs)
  dispara la cadena ADC_ETC -> DMA, y la interrupción del DMA
  (FUN_0000a96c) llama a FUN_00002754 (FUN_0001acd8, análisis estático).
- Estado: acc1 y acc2 en las casillas de 32 bits que usaban el contador
  del canal 1 (0x20004C40, r3) y su último valor crudo (0x20004C4C, r2);
  acc3 y acc4 en la ITCM, junto al código (arm_pedal.STATE). El valor
  retenido es la salida que guarda el firmware (0x20004C7E), ya con el
  recorte "< 3 -> 0" de 0x4616.
- ">>" es desplazamiento aritmético (redondea hacia -inf). Una etapa A
  llega exacta bajando y se detiene hasta 2^k - 1 unidades por debajo
  subiendo; una B, al revés. Con A y B alternadas, la última etapa termina
  en x·2^F + BIAS ± sum(2^k - 1), y con esa suma <= BIAS < 2^F - suma, y
  es x exacta en ambos sentidos, también 0 y 4095. BIAS = media cuenta.

El modelo sigue instrucción por instrucción el código Thumb de
arm_pedal (lowpass_code, stages_code, deadband_code), con aritmética de 32
bits.

Uso:
  pedal_lpf_model.py [--filtro N]            respuesta en frecuencia
  pedal_lpf_model.py --vectores V [--zona D] [--filtro N]
                                             vectores "x acc1..accN ret"
                                             para tools/ghidra/EmuPedal.java
  pedal_lpf_model.py --comparar V SALIDA [--zona D] [--filtro N]
                                             compara la emulación con step
"""

import argparse
import cmath
import math
import random
import sys

FS_HZ = 10_000          # frecuencia de FUN_00002754
# Filtros disponibles: nombre -> k de cada etapa (a = 2^-k). Dos etapas =
# una sección de 2.º orden; cuatro = dos secciones en cascada.
FILTERS = {
    "2o-8hz": (7, 7),
    "2o-4hz": (8, 8),           # probado: con D = 4 no oscila
    "2o-2hz": (9, 9),           # probado: con D = 2 oscila
    "4o-3.5hz": (7, 7, 8, 8),   # lineal: no oscila; exponencial: un poco
    "4o-3hz": (7, 8, 8, 8),     # primera sección con polos ~8 y ~4 Hz
}
FILTER = "4o-3.5hz"
STAGES = FILTERS[FILTER]
K_RANGE = range(1, 12)
F = 12                  # bits fraccionarios del acumulador
BIAS = 1 << (F - 1)     # media cuenta: (x·16 + 8) << 8
X_MAX = 4095
DEADBAND = 3            # D por defecto
DEADBAND_MAX = 128      # 2·D - 2 tiene que entrar en un imm8 de cmp.w


def stall(ks):
    """Error máximo en reposo de la última etapa: suma de 2^k - 1."""
    return sum((1 << k) - 1 for k in ks)


def wrap32(v):
    """Entero con signo de 32 bits (lo que deja add.w/sub.w en un
    registro)."""
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def lowpass(accs, x, ks=STAGES):
    """Pasa-bajos. accs = (acc1, ..., accN). Devuelve (accs nuevos, y)."""
    inp = wrap32(((x << (F - 8)) + (BIAS >> 8)) << 8)   # lsl.w; adds; lsls
    out = []
    for i, (acc, k) in enumerate(zip(accs, ks)):
        if i % 2 == 0:
            acc = wrap32(acc + (wrap32(inp - acc) >> k))  # subs; add.w asr
        else:
            acc = wrap32(acc - (wrap32(acc - inp) >> k))  # subs; sub.w asr
        out.append(acc)
        inp = acc
    return tuple(out), inp >> F                         # asrs #12


def deadband(y, held, d=DEADBAND):
    """Zona muerta: el retenido si |y - retenido| < d, y si no.
    Comparación sin signo de (y - retenido) + (d - 1) con 2·d - 2."""
    u = wrap32(y - held + (d - 1)) & 0xFFFFFFFF   # sub.w; add.w
    return y if u > 2 * d - 2 else held           # cmp.w; bhi; ldrh.w


def firmware_output(out):
    """Lo que hace el firmware después (0x4616): valores < 3 valen 0."""
    return 0 if out < 3 else out


def initial(ks=STAGES):
    """Estado al encender: acumuladores y retenido en 0."""
    return (0,) * (len(ks) + 1)


def step(state, x, d=DEADBAND, ks=STAGES):
    """Una llamada de FUN_00002754 para el canal 1.
    state = (acc1, ..., accN, retenido). Devuelve (state nuevo, r1 en
    0x4616); el retenido nuevo es firmware_output(r1)."""
    accs, y = lowpass(state[:-1], x, ks)
    out = deadband(y, state[-1], d)
    return (*accs, firmware_output(out)), out


def run(xs, state=None, d=DEADBAND, ks=STAGES):
    """Filtra una secuencia; devuelve (estado final, valores guardados)."""
    state = initial(ks) if state is None else state
    outs = []
    for x in xs:
        state, _ = step(state, x, d, ks)
        outs.append(state[-1])
    return state, outs


def run_lowpass(xs, accs=None, ks=STAGES):
    """Solo el pasa-bajos; devuelve (acumuladores finales, salidas y)."""
    accs = (0,) * len(ks) if accs is None else accs
    outs = []
    for x in xs:
        accs, y = lowpass(accs, x, ks)
        outs.append(y)
    return accs, outs


def response(f_hz, ks=STAGES, fs=FS_HZ):
    """Respuesta compleja de los polos en cascada."""
    z = cmath.exp(2j * math.pi * f_hz / fs)
    h = 1
    for k in ks:
        a = 2.0 ** -k
        h *= a / (1 - (1 - a) / z)
    return h


def response_db(f_hz, ks=STAGES, fs=FS_HZ):
    return 20 * math.log10(abs(response(f_hz, ks, fs)))


def group_delay_ms(f_hz, ks=STAGES, fs=FS_HZ, df=1e-3):
    def phase(f):
        return cmath.phase(response(f, ks, fs))
    return -(phase(f_hz + df) - phase(f_hz - df)) / (4 * math.pi * df) * 1e3


def cutoff(ks=STAGES, fs=FS_HZ):
    """Frecuencia de -3 dB, por bisección."""
    lo, hi = 0.0, fs / 2
    for _ in range(200):
        f = (lo + hi) / 2
        if response_db(f, ks, fs) > -3.0103:
            lo = f
        else:
            hi = f
    return (lo + hi) / 2


def vectors(d=DEADBAND, ks=STAGES, seed=1):
    """Entradas (x, acc1..accN, retenido) de un paso: escalones entre los
    topes, saltos al azar, una rampa, ruido alrededor de un punto fijo,
    estados extremos y los bordes de la zona muerta."""
    rng = random.Random(seed)
    n = len(ks)
    xs = ([X_MAX] * 600 + [0] * 600
          + [rng.randrange(X_MAX + 1) for _ in range(600)]
          + [X_MAX * i // 600 for i in range(600)]
          + [2048 + rng.randrange(-6, 7) for _ in range(600)])
    out, state = [], initial(ks)
    for x in xs:
        out.append((x, *state))
        state, _ = step(state, x, d, ks)
    top = (X_MAX << F) + BIAS
    for x in (0, 1, 2047, X_MAX):
        for acc in (0, 1, top // 2, top):
            for held in (0, 3, 2047, X_MAX):
                for j in range(n):
                    accs = [acc] * n
                    accs[j] = 0
                    out.append((x, *accs, held))
                out.append((x, *([acc] * n), held))
    for held in (3, 100, 2048, X_MAX):
        for y in range(max(0, held - d - 2), min(X_MAX, held + d + 2) + 1):
            acc = (y << F) + BIAS
            out.append((y, *([acc] * n), held))
    return out


def _compare(vs, res, d, ks):
    bad = 0
    n = len(ks)
    for v, r in zip(vs, res):
        x, state = v[0], v[1:]
        new, out = step(state, x, d, ks)
        if tuple(r) != (out, *new[:n]):
            bad += 1
            if bad <= 5:
                print(f"distinto: x={x} estado={state} emulado={r} "
                      f"modelo={(out, *new[:n])}")
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--vectores", metavar="V")
    ap.add_argument("--comparar", nargs=2, metavar=("V", "SALIDA"))
    ap.add_argument("--zona", type=int, default=DEADBAND, metavar="D")
    ap.add_argument("--filtro", choices=sorted(FILTERS), default=FILTER)
    a = ap.parse_args()
    ks = FILTERS[a.filtro]
    if a.vectores:
        with open(a.vectores, "w", encoding="utf-8") as f:
            f.writelines(" ".join(map(str, v)) + "\n"
                         for v in vectors(a.zona, ks))
    elif a.comparar:
        with open(a.comparar[0], encoding="utf-8") as f:
            vs = [tuple(map(int, l.split())) for l in f if l.strip()]
        with open(a.comparar[1], encoding="utf-8") as f:
            lines = [l.split() for l in f if l.strip()]
        print("\n".join(" ".join(l[1:]) for l in lines if l[0] == "#"))
        res = [tuple(map(int, l)) for l in lines if l[0] != "#"]
        if len(res) != len(vs):
            sys.exit(f"error: {len(res)} resultados para {len(vs)} vectores")
        bad = _compare(vs, res, a.zona, ks)
        print(f"{len(vs)} vectores, {bad} diferencias")
        sys.exit(1 if bad else 0)
    else:
        fc = cutoff(ks)
        print(f"{a.filtro}: k = {ks}, fc = {fc:.2f} Hz, zona muerta "
              f"{a.zona} cuentas")
        for f in (1, fc, 50, 60):
            print(f"  {f:6.2f} Hz: {response_db(f, ks):7.2f} dB, retardo "
                  f"de grupo {group_delay_ms(f, ks):6.1f} ms")


if __name__ == "__main__":
    main()
