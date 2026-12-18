#!/usr/bin/env python3
"""Calibra el transistor equivalente del Bazz Fuss contra el macromodelo del
MPSA13 (curvas de effects/bazz-fuss/spice/ref/caracterizacion.json) y escribe
effects/bazz-fuss/parametros.json.

  n_f       : fijo en 2 (dos uniones en serie; la hoja de datos da ~2.2
              entre 5 y 10 mA y el macromodelo 2.0 a 1 mA)
  is_f      : anclada al punto de operación de ngspice (V_B, I_C)
  beta_f    : I_C/I_B cerca del punto de operación
  n_r, is_r, beta_r : mínimos cuadrados sobre la curva de saturación
                      (V_C y V_B con I_B forzada y R1 = 10 k a 9 V)
  n_d, is_d : del modelo del 1N914 (spice/diodos.lib), sin ajuste

Con --device 2N3904 hace lo mismo para el 2N3904 (un solo transistor:
n_f = 1) desde ref/caracterizacion_2n3904.json (bazz_ref.py --device
2N3904) y escribe effects/bazz-fuss/parametros_2n3904.json.

Necesita numpy y scipy (correr dentro del contenedor dsp_ubuntu).
"""

import dataclasses
import json
import os
import re

import numpy as np
from scipy.optimize import least_squares

import bazz_fuss_model as bm

SPICE_DIR = os.path.join(bm.ROOT, "effects", "bazz-fuss", "spice")
CHAR_PATH = os.path.join(SPICE_DIR, "ref", "caracterizacion.json")
N_F = 2.0
# Por dispositivo: (n_f, caracterización, parámetros de salida).
DEVICES = {
    "MPSA13": (2.0, CHAR_PATH, bm.PARAMS_PATH),
    "2N3904": (1.0, os.path.join(SPICE_DIR, "ref",
                                 "caracterizacion_2n3904.json"),
               bm.device_params_path("2N3904")),
}
SAT_VC_MAX = 1.0        # puntos de la curva que ya están saturados


def diode_params():
    text = open(os.path.join(SPICE_DIR, "diodos.lib")).read()

    def val(name):
        m = re.search(rf"\b{name}=([0-9.eE+-]+)(n|p|u)?", text)
        scale = {"n": 1e-9, "p": 1e-12, "u": 1e-6, None: 1.0}[m.group(2)]
        return float(m.group(1)) * scale
    return {"n_d": val("N"), "is_d": val("IS")}


def forward_params(dev, op, n_f=N_F):
    """n_f fijo; is_f para que el punto de operación de ngspice cumpla
    I_C = is_f·(exp(V_B/(n_f·VT)) − 1), con I_C = I_R1 − I_D e I_D = I_B."""
    vbe, ic, ib = (np.array(dev[k]) for k in ("vbe", "ic", "ib"))
    k = np.argmin(abs(np.log(ic / op["i_r1"])))
    beta = float(ic[k] / ib[k])
    ic_op = op["i_r1"] * beta / (beta + 1.0)
    is_f = ic_op / np.expm1(op["vb"] / (n_f * bm.VT))
    return {"n_f": n_f, "is_f": float(is_f), "beta_f": beta}


def sat_point(d, ib, r1=10e3, vcc=9.0):
    """V_B, V_C del modelo con I_B forzada y R1 a Vcc (sin el diodo de
    realimentación, como en la prueba de ngspice)."""
    d = dataclasses.replace(d, is_d=0.0)
    vb, vc, _ = bm.solve(d, ib, vcc / r1, 0.0, 1.0 / r1, 1.0, 0.6)
    return vb, vc


def reverse_params(dev, partial):
    ib = np.array(dev["sat_ib"])
    vc_ref, vb_ref = np.array(dev["sat_vc"]), np.array(dev["sat_vb"])
    m = vc_ref < SAT_VC_MAX

    def make(p):
        return bm.Device(n_r=p[0], is_r=10 ** p[1], beta_r=10 ** p[2],
                         **partial)

    def resid(p):
        d = make(p)
        pts = [sat_point(d, i) for i in ib[m]]
        return np.concatenate([[vc for _, vc in pts] - vc_ref[m],
                               [vb for vb, _ in pts] - vb_ref[m]])

    fit = least_squares(resid, [1.0, -14.0, 0.0],
                        bounds=([0.8, -18, -2], [3.0, -10, 2]))
    d = make(fit.x)
    return {"n_r": d.n_r, "is_r": d.is_r, "beta_r": d.beta_r}, fit


def main():
    import sys
    name = sys.argv[2].upper() if len(sys.argv) == 3 and \
        sys.argv[1] == "--device" else "MPSA13"
    n_f, char_path, out_path = DEVICES[name]
    ch = json.load(open(char_path))
    params = forward_params(ch["device"], ch["op"], n_f)
    params.update(diode_params())
    rev, fit = reverse_params(ch["device"], params)
    params.update(rev)
    params["_origen"] = (f"tools/bazz_fit.py contra el modelo del {name} "
                         "(ngspice); no editar a mano")
    with open(out_path, "w") as f:
        json.dump(params, f, indent=1)
    print(json.dumps(params, indent=1))
    print("residuo máximo de saturación [V]:", float(abs(fit.fun).max()))


if __name__ == "__main__":
    main()
