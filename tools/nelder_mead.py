#!/usr/bin/env python3
"""Minimizador de Nelder-Mead (símplex), en Python puro y sin dependencias.

Coeficientes estándar: reflexión 1, expansión 2, contracción 0.5,
encogimiento 0.5. Se detiene por número de evaluaciones o cuando el
símplex se aplana (diferencia de valores < ftol y tamaño < xtol).
"""


def minimize(fn, x0, step=0.1, max_eval=400, ftol=1e-9, xtol=1e-7):
    """Minimiza fn desde x0; step es el tamaño inicial del símplex (número
    o lista por coordenada). Devuelve (x, f, evaluaciones)."""
    n = len(x0)
    steps = step if isinstance(step, (list, tuple)) else [step] * n
    simplex = [list(x0)]
    for k in range(n):
        x = list(x0)
        x[k] += steps[k]
        simplex.append(x)
    values = [fn(x) for x in simplex]
    evals = n + 1
    while evals < max_eval:
        order = sorted(range(n + 1), key=values.__getitem__)
        simplex = [simplex[k] for k in order]
        values = [values[k] for k in order]
        if _converged(simplex, values, ftol, xtol):
            break
        centroid = [sum(x[k] for x in simplex[:-1]) / n for k in range(n)]
        point, value, used = _step(fn, simplex, values, centroid)
        evals += used
        if point is None:
            simplex, values, used = _shrink(fn, simplex, values)
            evals += used
        else:
            simplex[-1], values[-1] = point, value
    best = min(range(n + 1), key=values.__getitem__)
    return simplex[best], values[best], evals


def _along(centroid, worst, t):
    return [c + t * (c - w) for c, w in zip(centroid, worst)]


def _step(fn, simplex, values, centroid):
    """Reflexión, expansión o contracción; None si hay que encoger."""
    worst = simplex[-1]
    refl = _along(centroid, worst, 1.0)
    f_refl = fn(refl)
    if values[0] <= f_refl < values[-2]:
        return refl, f_refl, 1
    if f_refl < values[0]:
        exp = _along(centroid, worst, 2.0)
        f_exp = fn(exp)
        return (exp, f_exp, 2) if f_exp < f_refl else (refl, f_refl, 2)
    if f_refl < values[-1]:
        con = _along(centroid, worst, 0.5)        # contracción exterior
        f_con = fn(con)
        return (con, f_con, 2) if f_con <= f_refl else (None, None, 2)
    con = _along(centroid, worst, -0.5)           # contracción interior
    f_con = fn(con)
    return (con, f_con, 2) if f_con < values[-1] else (None, None, 2)


def _shrink(fn, simplex, values):
    best = simplex[0]
    new = [best] + [[b + 0.5 * (x - b) for b, x in zip(best, p)]
                    for p in simplex[1:]]
    return new, [values[0]] + [fn(x) for x in new[1:]], len(new) - 1


def _converged(simplex, values, ftol, xtol):
    size = max(abs(a - b) for p in simplex[1:] for a, b in zip(p, simplex[0]))
    return values[-1] - values[0] < ftol and size < xtol
