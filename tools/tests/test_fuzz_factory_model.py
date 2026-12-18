"""Pruebas del modelo DK del Fuzz Factory (tools/fuzz_factory_model.py)
contra las referencias de ngspice (effects/fuzz-factory/spice/ref/, que
genera tools/fuzz_ref.py). No necesitan ngspice.

Nivel A: ngspice con modelos_em.lib (la misma física que el modelo de
Python) -> valida la implementación; tolerancias estrictas.
Nivel B: ngspice con modelos.lib (tarjetas completas) -> mide lo que se
pierde con la simplificación; tolerancias amplias.

Tardan ~40 s (el modelo es Python puro). Ejecutar desde la raíz del repo:
  python3 -B -m unittest tools.tests.test_fuzz_factory_model -v
"""

import json
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import fuzz_factory_model as ffm  # noqa: E402
import fuzz_ref as fr  # noqa: E402

EM_LIB = os.path.join(ffm.SPICE_DIR, "modelos_em.lib")
OSC_LIMIT = 1e-2          # V pico a pico: por encima, "oscila"

with open(fr.REF_PATH, encoding="ascii") as _f:
    REF = json.load(_f)


def _model(knobs, os_factor):
    return ffm.FuzzFactory(REF["fs"] * os_factor, knobs, models=EM_LIB)


def _pulse(t):
    """La fuente PULSE(0 1m 1m 10u 10u 100u 1) de los bancos de ngspice."""
    td, tr, pw, tf, amp = 1e-3, 10e-6, 100e-6, 10e-6, 1e-3
    t -= td
    if t < 0.0 or t > tr + pw + tf:
        return 0.0
    if t < tr:
        return amp * t / tr
    if t < tr + pw:
        return amp
    return amp * (1.0 - (t - tr - pw) / tf)


def _rms_rel(y, ref):
    err = math.sqrt(sum((a - b) ** 2 for a, b in zip(y, ref)) / len(ref))
    return err / (max(ref) - min(ref))


class ParserTest(unittest.TestCase):
    def test_spice_values(self):
        self.assertAlmostEqual(ffm.spice_value("5.1k"), 5100.0)
        self.assertAlmostEqual(ffm.spice_value("220m"), 0.22)
        self.assertAlmostEqual(ffm.spice_value("100p"), 1e-10)
        self.assertAlmostEqual(ffm.spice_value("1meg"), 1e6)
        self.assertAlmostEqual(ffm.spice_value("10uF"), 1e-5)
        self.assertAlmostEqual(
            ffm.spice_value("{max(10k*(1-drive_x), rmin)}",
                            {"drive_x": 1.0, "rmin": 1.0}), 1.0)

    def test_netlist_elements(self):
        params, elements = ffm.parse_netlist(ffm.NETLIST)
        kinds = [e[0] for e in elements]
        self.assertEqual(kinds.count("q"), 3)
        self.assertEqual(kinds.count("l"), 1)
        self.assertTrue(set(ffm.KNOBS).issubset(params))

    def test_em_library_matches_full(self):
        """modelos_em.lib = modelos.lib en todo lo que usa el modelo."""
        em = ffm.parse_models(EM_LIB)
        full = ffm.parse_models(ffm.MODELS)
        for name, (pol, p) in em.items():
            self.assertEqual(full[name][0], pol)
            for key, value in p.items():
                if key in ("mjc", "mje"):
                    self.assertEqual(value, 0.0)
                    continue
                self.assertIn(key, ffm.USED_MODEL_PARAMS)
                self.assertEqual(full[name][1][key], value, (name, key))


class DcTest(unittest.TestCase):
    def test_level_a_junctions_within_1mv(self):
        for case in REF["em"]["dc"]:
            jv = _model(case["knobs"], 8).junction_voltages()
            for q, ref in enumerate(case["junctions"]):
                for got, want in zip(jv[q], ref):
                    self.assertAlmostEqual(got, want, delta=1e-3,
                                           msg=(case["knobs"], q))


class NoteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = REF["note_cfg"]
        os_f = cfg["os"]
        fs = REF["fs"] * os_f
        cls.out = []
        for ref in REF["em"]["note"]:
            n = (len(ref["out"]) - 1) * os_f + 1
            vin = [ref["amp"] * math.sin(2 * math.pi * cfg["freq"] * k / fs)
                   for k in range(n)]
            cls.out.append(_model(cfg["knobs"], os_f).process(vin)[::os_f])

    def test_level_a_rms_below_0_2_percent(self):
        for y, ref in zip(self.out, REF["em"]["note"]):
            self.assertLess(_rms_rel(y, ref["out"]), 2e-3, ref["amp"])

    def test_level_b_rms_below_5_percent(self):
        for y, ref in zip(self.out, REF["full"]["note"]):
            self.assertLess(_rms_rel(y, ref["out"]), 5e-2, ref["amp"])


class OscillationTest(unittest.TestCase):
    """Casos marcados 'unit' en fuzz_ref.OSC, 200 ms a 8x."""

    @classmethod
    def setUpClass(cls):
        os_f = REF["osc_cfg"]["os"]
        fs = REF["fs"] * os_f
        start = round(REF["osc_cfg"]["from"] * REF["fs"])
        n = round(0.2 * fs)
        vin = [_pulse(k / fs) for k in range(n)]
        cls.res = []
        for idx, case in enumerate(REF["em"]["osc"]):
            if not case["unit"]:
                continue
            m = _model(case["knobs"], os_f)
            y = m.process(vin)[::os_f]
            cls.res.append((idx, ffm.osc_metrics(y[start:], REF["fs"]),
                            m.rescues))

    def _check(self, level, freq_tol):
        for idx, (vpp, freq), _ in self.res:
            ref = REF[level]["osc"][idx]
            self.assertEqual(vpp > OSC_LIMIT, ref["vpp"] > OSC_LIMIT, idx)
            if ref["freq"] is not None:
                self.assertAlmostEqual(freq / ref["freq"], 1.0,
                                       delta=freq_tol, msg=idx)

    def test_level_a_threshold_and_frequency_1_percent(self):
        self._check("em", 0.01)
        for idx, (vpp, _), _ in self.res:
            ref = REF["em"]["osc"][idx]["vpp"]
            if ref > OSC_LIMIT:
                self.assertAlmostEqual(vpp / ref, 1.0, delta=0.05, msg=idx)

    def test_level_b_threshold_and_frequency_5_percent(self):
        self._check("full", 0.05)

    def test_no_rescue_needed_at_8x(self):
        for idx, _, rescues in self.res:
            self.assertEqual(rescues, 0, idx)


class ExtremesTest(unittest.TestCase):
    def test_corners_stay_finite(self):
        """Stab, Comp, Gate y Drive en 0 y 1 (Volume 1), nota de 0.5 V."""
        fs = REF["fs"] * 8
        vin = [0.5 * math.sin(2 * math.pi * 196.0 * k / fs)
               for k in range(round(0.005 * fs))]
        for bits in range(16):
            knobs = {k: float(bits >> b & 1)
                     for b, k in enumerate(ffm.KNOBS[:4])}
            knobs["vol_x"] = 1.0
            y = _model(knobs, 8).process(vin)
            self.assertTrue(all(math.isfinite(v) and abs(v) < 9.0
                                for v in y), knobs)


if __name__ == "__main__":
    unittest.main()
