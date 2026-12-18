"""Tests of the Fuzz Factory hybrid model (tools/fuzz_hybrid_model.py,
plan B, phase B1) against the ngspice characterization
(effects/fuzz-factory/spice/ref/characterization.json) and the tables
fitted by tools/fuzz_hybrid_fit.py (ref/hybrid.json). They do not need
ngspice.

The tests against ngspice follow the agreed H1-H9 plan. H1-H4 and H7 do
NOT yet meet the goal in every case: those tests set floors with the
current result to catch regressions, on the grid and in knob combinations
off the grid (what matters with continuous knobs). H10 (cost) comes later.

They take ~1 minute. Run from the repository root:
  python3 -B -m unittest tools.tests.test_fuzz_hybrid -v
"""

import itertools
import json
import math
import multiprocessing
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import fuzz_char as fc  # noqa: E402
import fuzz_factory_model as ffm  # noqa: E402
import fuzz_hybrid_fit as fit  # noqa: E402
import fuzz_hybrid_model as fhm  # noqa: E402
import fuzz_lock_report as flr  # noqa: E402

FS = fc.FS
with open(fc.OUT_PATH, encoding="ascii") as _f:
    CHAR = json.load(_f)
PARAMS = fhm.load_params()
CENTER = {"gate_r": 0.5, "comp_r": 0.5, "drive_x": 0.5}


def _knobs(key, vol=1.0):
    return {"gate_r": key[0], "comp_r": key[1], "drive_x": key[2],
            "vol_x": vol}


def _note(amp, dur, f=fc.NOTE_F):
    return [amp * math.sin(2 * math.pi * f * k / FS)
            for k in range(round(dur * FS))]


def _max_step(y):
    return max(abs(b - a) for a, b in zip(y, y[1:]))


class StructureTest(unittest.TestCase):

    def test_silence_stays_zero_when_knobs_jump(self):
        m = fhm.FuzzHybrid(FS, _knobs((0.0, 0.0, 0.0)), PARAMS)
        y = m.process([0.0] * 2000)
        m.set_knobs(_knobs((1.0, 1.0, 1.0)), smooth=False)
        y += m.process([0.0] * 2000)
        self.assertEqual(max(abs(v) for v in y), 0.0)

    def test_corners_stay_finite_with_1v(self):
        for key in itertools.product((0.0, 1.0), repeat=4):
            m = fhm.FuzzHybrid(FS, _knobs(key[:3], key[3]), PARAMS)
            y = m.process(_note(1.0, 0.05))
            self.assertTrue(all(math.isfinite(v) and abs(v) < 10.0
                                for v in y), key)

    def test_level_detector_reads_the_note_amplitude(self):
        for amp in (0.01, 0.1, 0.5):
            m = fhm.FuzzHybrid(FS, CENTER, PARAMS)
            m.process(_note(amp, 0.2))
            self.assertAlmostEqual(m.level() / amp, 1.0, delta=0.02)


class SteadyConsistencyTest(unittest.TestCase):
    """The per-sample model reproduces the steady-state one it was fitted
    with (the envelope and the per-block recomputations do not alter it)."""

    KEYS = [(0.5, 0.5, 0.5), (1.0, 1.0, 0.0), (0.5, 0.5, 1.0),
            (0.0, 0.5, 0.5), (0.25, 0.75, 0.25)]

    def test_dynamic_matches_steady(self):
        for key, amp in itertools.product(self.KEYS, (0.01, 0.1, 0.5)):
            m = fhm.FuzzHybrid(FS, _knobs(key), PARAMS)
            y = m.process(_note(amp, 0.2))
            dyn = fc.note_metrics(y[round(0.1 * FS):])
            st = fhm.steady_note(fhm.point_params(PARAMS, key + (0.0,), amp),
                                 amp)
            harm = st["harm_db"]
            self.assertAlmostEqual(dyn["rms_db"], st["rms_db"], delta=0.5)
            for hd, hs in zip(dyn["harm_db"], harm):
                if hs > harm[0] - 30.0:
                    self.assertAlmostEqual(hd, hs, delta=1.0,
                                           msg=f"{key} {amp}")


class NgspiceTest(unittest.TestCase):

    def test_h1_h3_notes_floor(self):
        """Floors with the current result (goal: every case)."""
        h1, h2, h3 = fit.steady_scores(PARAMS, CHAR)
        self.assertGreaterEqual(h1, 3900)       # of 4860 (3944 when fitted)
        self.assertGreaterEqual(h2, 3400)       # 3442
        self.assertGreaterEqual(h3, 4330)       # 4370

    def test_h1_h3_offgrid_floor(self):
        """Random knobs between the grid points."""
        h1, h2, h3 = fit.steady_scores(PARAMS,
                                       dict(CHAR, notes=CHAR["offgrid"]))
        self.assertGreaterEqual(h1, 83)         # of 120 (85 when fitted)
        self.assertGreaterEqual(h2, 18)         # 20
        self.assertGreaterEqual(h3, 76)         # 78

    def test_h1_h3_center(self):
        """Knobs at noon: 100, 200 and 500 mV (H2 at 200 mV fails by
        0.1 dB since the fit with Stab)."""
        center = [n for n in CHAR["notes"]
                  if fit._key(n["knobs"]) == (0.5, 0.5, 0.5, 0.0) and
                  n["amp"] >= 0.1]
        self.assertEqual(fit.steady_scores(PARAMS, dict(CHAR, notes=center)),
                         (3, 2, 3))

    def test_polarity_matches_ngspice(self):
        """The phase of H2 relative to the fundamental (polarity) matches
        ngspice in the strong notes with significant H2 (73 % when fitted;
        goal: all of them)."""
        ok = total = 0
        for n in CHAR["notes"]:
            k = n["knobs"]
            if n["amp"] < 0.5 or n["harm_db"][1] < n["harm_db"][0] - 20.0:
                continue
            m = fhm.steady_note(fhm.point_params(PARAMS, fit._key(k),
                                                 n["amp"]), n["amp"])
            d = math.remainder(m["rel_phase"][1] - n["rel_phase"][1],
                               2.0 * math.pi)
            ok += abs(d) < math.pi / 2.0
            total += 1
        self.assertGreaterEqual(ok, 0.7 * total)

    def test_h4_gate_cut(self):
        cuts = [fit.gate_cut(PARAMS, c["knobs"]) for c in CHAR["gate"]]
        self.assertGreaterEqual(fit.gate_scores(cuts, CHAR["gate"]), 115)
        # of 162 (119 when fitted)

    def test_h7_small_signal(self):
        self.assertGreaterEqual(fit.small_signal_scores(PARAMS, CHAR), 640)
        # of 810 (648 when fitted)


class KnobTest(unittest.TestCase):
    """H9: moving the knobs during a note does not produce jumps larger
    than the note's own with the final fit."""

    def test_h9_no_clicks(self):
        target = _knobs((1.0, 1.0, 1.0), 0.5)
        ref = fhm.FuzzHybrid(FS, target, PARAMS).process(_note(0.1, 0.3))
        limit = 1.1 * _max_step(ref[round(0.1 * FS):])
        for smooth in (True, False):
            m = fhm.FuzzHybrid(FS, CENTER, PARAMS)
            x = _note(0.1, 0.3)
            m.process(x[:len(x) // 2])
            m.set_knobs(target, smooth)
            y = m.process(x[len(x) // 2:])
            self.assertLessEqual(_max_step(y), limit, smooth)


class AliasingTest(unittest.TestCase):
    """H8: with ADAA and 8x oversampling, every non-harmonic component
    stays below −60 dB re the fundamental (0.5 V note at 2.5 kHz, the worst
    case measured; with 4x the worst is at −59 dB). Comp fully clockwise
    needs a long note: the clamp charge takes a while to settle."""

    def test_h8_nonharmonic_below_60db(self):
        for knobs, dur in (({}, 0.4), ({"drive_x": 1.0}, 0.4),
                           ({"comp_r": 0.0}, 1.5)):
            m = fhm.FuzzHybrid(FS, knobs, PARAMS, 8, adaa=True)
            y = m.process(_note(0.5, dur, 2500.0))[-4410:]
            self.assertLess(fc.nonharmonic_db(y, 2500.0, FS), -60.0, knobs)


OSC_NAMES = ("stab_r", "gate_r", "comp_r", "drive_x")


def _osc_ref(e):
    """(oscillates, vpp, frequency) of an ngspice case."""
    on = bool(e["freq"]) and e["vpp"] >= 0.05
    return on, e["vpp"], e["freq"]


def _osc_model(knobs):
    """(oscillates, vpp, frequency) of the oscillator, measured as in
    ngspice (fuzz_char.run_osc: from OSC_FROM to OSC_DUR, mean crossings)."""
    vpp, freq, duty = fhm.interp_osc(PARAMS, *(knobs[n] for n in OSC_NAMES))
    if vpp < 0.05:
        return False, vpp, None
    osc = fhm.Oscillator(FS)
    osc.set(vpp, freq, duty)
    y = [osc.run() for _ in range(round(fc.OSC_DUR * FS))]
    vpp, freq = ffm.osc_metrics(y[round(fc.OSC_FROM * FS):], FS)
    return bool(freq), vpp, freq


def _osc_scores(cases):
    """(H5: map, H6 frequency ±5 %, H6 amplitude ±2 dB, cases that
    oscillate in ngspice)."""
    h5 = hf = ha = n = 0
    for e in cases:
        ref, mod = _osc_ref(e), _osc_model(e["knobs"])
        h5 += ref[0] == mod[0]
        if ref[0]:
            n += 1
            if mod[0]:
                hf += abs(mod[2] / ref[2] - 1.0) <= 0.05
                ha += abs(fc.db(mod[1]) - fc.db(ref[1])) <= 2.0
    return h5, hf, ha, n


class OscillatorTest(unittest.TestCase):
    """Stab oscillator without signal (H5, H6) against the ngspice
    oscillation. On the grid the tables are the measurements; off the grid
    (osc_offgrid) the interpolation does not reach the goal: the floors are
    the current result (16/30 in frequency; interpolating the measurements
    directly gives 17/30: the grid lacks low Gate points)."""

    def test_h5_h6_grid(self):
        cases = CHAR["osc"][::7]
        h5, hf, ha, n = _osc_scores(cases)
        self.assertGreaterEqual(h5, 0.98 * len(cases))
        self.assertGreaterEqual(hf, 0.95 * n)
        self.assertGreaterEqual(ha, 0.95 * n)

    def test_h5_h6_offgrid_floor(self):
        h5, hf, ha, n = _osc_scores(CHAR["osc_offgrid"])
        self.assertGreaterEqual(h5, 39)         # de 40 (meta: 36)
        self.assertGreaterEqual(hf, OFFGRID_FREQ_FLOOR)   # de 30
        self.assertGreaterEqual(ha, 28)         # interpolating ngspice: 29

    def test_stab_zero_is_silent(self):
        knobs = {"stab_r": 0.0, "gate_r": 0.6, "comp_r": 0.4,
                 "drive_x": 1.0}
        y = fhm.FuzzHybrid(FS, knobs, PARAMS).process([0.0] * 4000)
        self.assertEqual(max(abs(v) for v in y), 0.0)

    def test_turning_stab_has_no_clicks(self):
        """When turning Stab from 0 to 0.5 the oscillation goes through the
        intermediate values (higher pitched): its jumps do not exceed those
        of the oscillation fixed at those values."""
        knobs = {"stab_r": 0.5, "gate_r": 0.6, "comp_r": 0.4,
                 "drive_x": 0.3}
        limit = 1.1 * max(
            _max_step(fhm.FuzzHybrid(FS, dict(knobs, stab_r=v), PARAMS)
                      .process([0.0] * 4000)[2000:])
            for v in (0.02, 0.05, 0.1, 0.2, 0.3, 0.5))
        m = fhm.FuzzHybrid(FS, dict(knobs, stab_r=0.0), PARAMS)
        m.process([0.0] * 2000)
        m.set_knobs({"stab_r": 0.5})
        self.assertLessEqual(_max_step(m.process([0.0] * 8000)), limit)

    def test_oscillator_aliasing_below_60db(self):
        """Low Stab: the highest-pitched oscillation (~3.5 kHz, pulses)."""
        knobs = {"stab_r": 0.05, "gate_r": 0.6, "comp_r": 0.4,
                 "drive_x": 0.3}
        f0 = fhm.interp_osc(PARAMS, *(knobs[n] for n in OSC_NAMES))[1]
        m = fhm.FuzzHybrid(FS, knobs, PARAMS, 8, adaa=True)
        y = m.process([0.0] * 6000)[-4410:]
        self.assertLess(fc.nonharmonic_db(y, f0, FS), -60.0)

    def test_corners_with_stab_stay_finite(self):
        for key in itertools.product((0.0, 1.0), repeat=4):
            knobs = dict(zip(OSC_NAMES, key))
            y = fhm.FuzzHybrid(FS, knobs, PARAMS).process(_note(1.0, 0.05))
            self.assertTrue(all(math.isfinite(v) and abs(v) < 10.0
                                for v in y), key)


OFFGRID_FREQ_FLOOR = 16


class LevelSweepTest(unittest.TestCase):
    """Between the measured levels the interpolation is smooth: raising
    the input by 2.5 dB does not change the output by more than 4 dB
    (outside the settings with heavy gating, where the circuit does have
    an abrupt threshold).

    Floor with the current result (goal: 4 dB everywhere): with Gate 0.5,
    Comp 1.0 and Drive 0 the fitted 20 mV point is 2 dB above ngspice
    (3.4 against 1.35 dB; it already counts in the H1 floor) and the step
    from 9.5 to 12.7 mV rises 4.12 dB. Fixing it requires refitting the
    tables, which the SHARC module also uses."""

    LIMITS = {(0.5, 0.5, 0.5): 4.0, (1.0, 1.0, 0.5): 4.0,
              (0.5, 1.0, 0.0): 4.2}     # 4.12 dB

    def test_sweep_has_no_jumps(self):
        amps = [0.003 * 10 ** (k / 8) for k in range(21)]
        for key, limit in self.LIMITS.items():
            rms = []
            for amp in amps:
                y = fhm.FuzzHybrid(FS, _knobs(key), PARAMS, 1).process(
                    _note(amp, 0.15))
                rms.append(fc.note_metrics(
                    y[round(0.075 * FS):round(0.075 * FS) + 3305])["rms_db"])
            self.assertLessEqual(_max_step(rms), limit, key)


def _lock_run(job):
    """A decaying note (like osc_lock) with the table's lock: per 50 ms
    block, (mean envelope in dB, lock gain, Vpp of the free
    oscillator)."""
    knobs, theta, dur = job
    m = fhm.FuzzHybrid(FS, knobs, PARAMS)
    nb, step = round(fc.OSC_NOTE_BLOCK * FS), round(fc.GATE_BLOCK * FS)
    out, k = [], 0
    for _ in range(round(dur / fc.OSC_NOTE_BLOCK)):
        xs = [CHAR["lock_amp"] * math.exp(-theta * (k + i) / FS) *
              math.sin(2 * math.pi * fc.NOTE_F * (k + i) / FS)
              for i in range(nb)]
        k += nb
        y = m.process(xs)
        env = [fc.db(fc.rms(y[i:i + step])) for i in range(0, nb, step)]
        out.append((sum(env) / len(env), m.g_in, m.osc.vpp))
    return out


class LockTest(unittest.TestCase):
    """Locking of the oscillation to the note (the "sustain"): lock_gain
    and the table against ngspice (osc_lock, random knobs not used for the
    table, which comes from lock_grid)."""

    def test_gain_is_continuous_and_neutral(self):
        lock = (0.03, 0.002)
        self.assertEqual(fhm.lock_gain(0.1, lock), 1.0)
        self.assertEqual(fhm.lock_gain(0.0, lock), 1.0)
        self.assertEqual(fhm.lock_gain(0.001, None), 1.0)
        self.assertAlmostEqual(fhm.lock_gain(0.002, lock), 15.0)
        self.assertAlmostEqual(fhm.lock_gain(0.002 * (1 - 1e-9), lock),
                               15.0, places=5)
        self.assertEqual(fhm.lock_gain(0.01, (0.03, 0.03)), 1.0)

    def test_stab_zero_has_no_lock(self):
        lock = fhm.interp_lock(PARAMS, 0.0, 0.75, 0.5, 0.8)
        self.assertEqual(lock[1], fhm.LOCK_HOLD)
        x = [0.5 * math.exp(-5.0 * k / FS) * math.sin(2 * math.pi * 200 * k
             / FS) for k in range(8000)]
        knobs = _knobs((0.75, 0.5, 0.8))
        self.assertEqual(fhm.FuzzHybrid(FS, knobs, PARAMS).process(x),
                         fhm.FuzzHybrid(FS, knobs, PARAMS, lock=None)
                         .process(x))

    def test_locked_spans_match_ngspice(self):
        """In the ngspice lock stretches (τ = 0.67 s) the model is locked,
        without free oscillation and with the level within ±3 dB. Floor
        with the current result."""
        theta, dur = CHAR["lock_decays"][-1]
        cases = []
        for a, b in flr.pairs(CHAR):
            s = flr.case_summary(CHAR, a, b)
            first, count = flr.longest_lock(s["classes"])
            if a["theta"] == theta and count >= 2:
                cases.append((a, first, count))
        with multiprocessing.Pool() as pool:
            runs = pool.map(_lock_run, [(a["knobs"], theta, dur)
                                        for a, _, _ in cases])
        step = round(fc.OSC_NOTE_BLOCK / fc.GATE_BLOCK)
        ok = total = 0
        for (a, first, count), run in zip(cases, runs):
            for k in range(first, first + count):
                ref = sum(a["env_db"][k * step:(k + 1) * step]) / step
                level, g, vpp = run[k]
                ok += g > 1.0 and vpp < 0.01 and abs(level - ref) < 3.0
                total += 1
        self.assertGreaterEqual(ok, LOCK_FLOOR * total, f"{ok}/{total}")


LOCK_FLOOR = 0.77      # 482/614 (79 %) with the reduced table


if __name__ == "__main__":
    unittest.main()
