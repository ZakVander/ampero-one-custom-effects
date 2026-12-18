"""Pruebas de los módulos de effects/. Las que generan el firmware necesitan
el firmware (AMPERO_FW); las del gate contra el modelo, no.

Ejecutar desde la raíz del repo:
  python3 -B -m unittest discover -s tools/tests -v
"""

import math
import os
import random
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))

import gate_model as gm  # noqa: E402
import wave_shaper_model as ws  # noqa: E402
import sharc_asm as asm  # noqa: E402
import sharc_disasm as sd  # noqa: E402
import sharc_patch as patch  # noqa: E402
import sharc_sim as sim  # noqa: E402

FW = os.environ.get("AMPERO_FW", os.path.expanduser(
    "~/Documentos/Ampero One_firmware_V3.1.bin"))
PASSTHROUGH = os.path.join(ROOT, "effects", "passthrough", "passthrough.asm")
GAIN = os.path.join(ROOT, "effects", "gain", "gain.asm")
PAIR_PROBE = os.path.join(ROOT, "effects", "pair-probe", "pair_probe.asm")
GATE_DIR = os.path.join(ROOT, "effects", "gate-asimetrico")
GATE_FX1 = os.path.join(GATE_DIR, "gate_fx1.asm")
GATE_FX2 = os.path.join(GATE_DIR, "gate_fx2.asm")
WS_DIR = os.path.join(ROOT, "effects", "wave-shaper")
WS_FX1 = os.path.join(WS_DIR, "ws_fx1.asm")
WS_FX2 = os.path.join(WS_DIR, "ws_fx2.asm")
CPU_LOAD = os.path.join(ROOT, "effects", "cpu-load", "carga.asm")
BUF, PARAMS, FLAG = 0xD0000, 0xD1000, 0xD2000
CORE_RETURN = 0x8E454  # salida de una función de 48 bits del programa base
# Registros que una función puede pisar sin guardarlos (ABI de C del SHARC);
# I6 e I7 solo cambian en la salida, que se compara con la del programa base.
SCRATCH = {"R0", "R1", "R2", "R4", "R8", "R12", "I4", "I12", "I6", "I7"}


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _core_return(fw):
    core = sd.core_image(fw)
    for tag, cnt, addr, pos, _ in sd.ldr_blocks(core, 0, len(core)):
        if tag == 5 and addr <= CORE_RETURN < addr + cnt:
            p = pos + 6 * (CORE_RETURN - addr)
            return [int.from_bytes(core[p + 6 * k:p + 6 * k + 6], "little")
                    for k in range(4)]
    return []


def _written_registers(text):
    """Registros que escribe una instrucción desensamblada."""
    regs = set()
    for part in text.replace("IF ", ",").split(","):
        lhs = part.split("=")[0].strip() if "=" in part else ""
        lhs = lhs.split()[-1] if lhs else ""
        if lhs[:1] in "RFIM" and lhs[1:].isdigit():
            regs.add("R" + lhs[1:] if lhs[0] == "F" else lhs)
        if part.strip().startswith("MODIFY("):
            regs.add(part.strip()[7:].split(",")[0])
    return regs


class ModuleChecks:
    """Pruebas comunes a todos los módulos (se mezcla con TestCase)."""

    PATH, EXITS = None, ()
    SLOT, ALG, PTRS = "FX1", 33, 0xB2000     # casilla, algoritmo, punteros

    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.src = _read(cls.PATH)
        cls.prog = asm.assemble(cls.src, cls.PATH)

    def _code(self):
        return self.prog.blocks[0]

    def test_returns_like_the_core(self):
        ret, code = _core_return(self.fw), self._code()
        self.assertEqual(len(ret), 4)
        for name in self.EXITS:
            k = self.prog.symbols[name] - code.addr
            self.assertEqual(code.words[k:k + 4], ret, name)

    def test_only_scratch_registers(self):
        code = self._code()
        for k, w in enumerate(code.words):
            text = sd.decode(w, code.addr + k)
            self.assertLessEqual(_written_registers(text), SCRATCH, text)

    def test_entry_points(self):
        data = self.prog.blocks[1]
        self.assertEqual(data.addr, self.PTRS)
        self.assertEqual(data.words[:2], [self.prog.symbols["INIT"],
                                          self.prog.symbols["PROCESS"]])

    def test_builds_a_valid_firmware(self):
        new, used, size = patch.build(self.fw, self.SLOT, self.ALG,
                                      self.src, self.PATH)
        self.assertEqual(patch.check_firmware(new), [])
        self.assertLess(used, size)


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class Passthrough(ModuleChecks, unittest.TestCase):
    PATH, EXITS = PASSTHROUGH, ("INIT", "PROCESS")


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class Gain(ModuleChecks, unittest.TestCase):
    PATH, EXITS = GAIN, ("INIT", "DONE")

    def test_written_registers_parser(self):
        self.assertEqual(_written_registers("F1 = F1 * F0"), {"R1"})
        self.assertEqual(_written_registers("MODIFY(I4,2)"), {"I4"})
        self.assertEqual(_written_registers("DM(I4,M5) = R1"), set())
        self.assertEqual(_written_registers("R2 = R2 + R1, R5 = DM(I3,M6)"),
                         {"R2", "R5"})



@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class PairProbe(ModuleChecks, unittest.TestCase):
    PATH, EXITS = PAIR_PROBE, ("INIT", "DONE")

    def test_has_the_four_variants(self):
        for name in ("BOTH_X0", "BOTH_X1", "ONLY_POS0", "ONLY_POS1"):
            self.assertIn(name, self.prog.symbols)



@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class GateFx1(ModuleChecks, unittest.TestCase):
    PATH, EXITS = GATE_FX1, ("INIT_DONE", "DONE")


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class GateFx2(ModuleChecks, unittest.TestCase):
    PATH, EXITS = GATE_FX2, ("INIT_DONE", "DONE")
    SLOT, ALG, PTRS = "FX2", 4, 0xB4000

    def test_both_slots_in_one_firmware(self):
        fx1, _, _ = patch.build(self.fw, "FX1", 33, _read(GATE_FX1),
                                GATE_FX1)
        both, _, _ = patch.build(fx1, "FX2", 4, self.src, self.PATH)
        self.assertEqual(patch.check_firmware(both), [])
        old, new = sd.module_table(self.fw), sd.module_table(both)
        changed = [(t, n) for t, tab in enumerate(old)
                   for n, (o, sz) in enumerate(tab)
                   if both[o:o + sz] != self.fw[o:o + sz]
                   or new[t][n] != (o, sz)]
        self.assertEqual(changed, [(0, 33), (1, 4)])


class GateRunner:
    """El módulo del gate en el simulador, llamado como el programa base."""

    def __init__(self, path):
        self.prog = asm.assemble(_read(path), path)
        self.m = sim.Machine(self.prog)
        self.m.call(self.prog.symbols["INIT"], r4=PARAMS)

    def process(self, buf, params, enabled):
        for k, p in enumerate(params):
            self.m.write(PARAMS + k, p)
        self.m.write(FLAG, int(enabled))
        self.m.write_floats(BUF, buf)
        self.m.call(self.prog.symbols["PROCESS"], r4=BUF, r8=len(buf),
                    r12=PARAMS, stack_args=[0, FLAG, 0, 0])
        return self.m.read_floats(BUF, len(buf))


def _signal(n, seed):
    """Nota de guitarra sintética: armónicos con ataque y ruido."""
    rnd = random.Random(seed)
    f = rnd.choice((82.4, 110.0, 196.0, 440.0))
    return [gm.f32(0.6 * math.exp(-k / 3000) * (
        math.sin(2 * math.pi * f * k / gm.SAMPLE_RATE)
        + 0.3 * math.sin(2 * math.pi * 3 * f * k / gm.SAMPLE_RATE))
        + rnd.uniform(-0.01, 0.01)) for k in range(n)]


def _pairs(x0):
    return [v for x in x0 for v in (x, gm.f32(-x))]   # x1 distinto de x0


class GateVsModel(unittest.TestCase):
    """El módulo ensamblado tiene que dar exactamente lo mismo que el
    modelo de referencia (mismo orden de operaciones en float32)."""

    PATH = GATE_FX1

    def _compare(self, blocks):
        """blocks: lista de (x0, params, encendido); el estado persiste."""
        dsp, model = GateRunner(self.PATH), gm.Gate()
        for k, (x0, params, on) in enumerate(blocks):
            buf = _pairs(x0)
            self.assertEqual(dsp.process(buf, params, on),
                             model.process(buf, params, on), f"bloque {k}")

    def test_all_switch_combinations(self):
        x = _signal(256, 1)
        for fat in (0, 1):
            for air in (0, 1):
                for gain, tone, vol in ((0, 0, 255), (90, 40, 128),
                                        (200, 255, 0)):
                    with self.subTest(fat=fat, air=air, gain=gain):
                        p = [gain, tone, vol, fat, air]
                        self._compare([(x[:128], p, True),
                                       (x[128:], p, True)])

    def test_parameter_changes_between_blocks(self):
        x = _signal(320, 2)
        params = [[30, 60, 255, 0, 0], [120, 10, 64, 1, 0],
                  [0, 0, 255, 1, 1], [255, 255, 17, 0, 1]]
        self._compare([(x[80 * k:80 * (k + 1)], p, True)
                       for k, p in enumerate(params)])

    def test_enable_transitions_and_irregular_blocks(self):
        x, p = _signal(300, 3), [60, 60, 200, 1, 0]
        self._compare([(x[:1], p, True), (x[1:64], p, True),
                       (x[64:100], p, False), (x[100:101], p, False),
                       (x[101:250], p, True), ([], p, True),
                       (x[250:], p, True)])

    def test_zero_thresholds_and_edges(self):
        x = [gm.f32(v) for v in (0.0, 0.5, -0.5, 1.0, -1.0, 0.25, -0.25,
                                  1e-3, -1e-3, 0.0)] * 4
        for p in ([0, 0, 255, 0, 0], [0, 0, 255, 1, 1],
                  [128, 128, 255, 0, 1], [128, 128, 255, 1, 0]):
            with self.subTest(params=p):
                self._compare([(x, p, True)])

    def test_split_edges(self):
        # Por la cadena completa lp nunca vale justo el umbral: se ejecuta
        # solo el tramo de separación, con lp y las constantes a mano.
        dsp = GateRunner(self.PATH)
        s = dsp.prog.symbols
        th1, th2 = gm.f32(0.5), gm.f32(0.25)
        values = [th1, -th2, gm.f32(0.75), gm.f32(-0.75), 0.0,
                  gm.f32(0.1), gm.f32(-0.1), 1.0, -1.0]
        for octave in (False, True):
            for aggressive in (False, True):
                consts = {"TH1": th1, "NTH2": -th2,
                          "SUB1": 0.0 if aggressive else th1,
                          "SUB2": 0.0 if aggressive else th2,
                          "SIGN": -1.0 if octave else 1.0}
                for name, v in consts.items():
                    dsp.m.write_floats(s[name], [v])
                for x in values:
                    dsp.m.reg["R0"] = sim.float_to_bits(x)
                    dsp.m.run(s["SPLIT"], s["DC_BLOCK"])
                    self.assertEqual(
                        dsp.m._get("F1"),
                        gm.split_combine(x, th1, th2, octave, aggressive),
                        (x, octave, aggressive))

    def test_disabled_leaves_buffer(self):
        dsp = GateRunner(self.PATH)
        buf = _pairs(_signal(32, 4))
        self.assertEqual(dsp.process(buf, [9, 9, 9, 1, 1], False), buf)


class GateVsModelFx2(GateVsModel):
    PATH = GATE_FX2


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class WaveShaperFx1(ModuleChecks, unittest.TestCase):
    PATH, EXITS = WS_FX1, ("INIT_DONE", "DONE")
    SLOT, ALG = "FX1", 90


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class WaveShaperFx2(ModuleChecks, unittest.TestCase):
    PATH, EXITS = WS_FX2, ("INIT_DONE", "DONE")
    SLOT, ALG, PTRS = "FX2", 90, 0xB4000


class WaveShaperVsModel(unittest.TestCase):
    """El módulo del wave shaper contra su modelo, bit a bit."""

    PATH = WS_FX1

    def _compare(self, blocks):
        dsp, model = GateRunner(self.PATH), ws.WaveShaper()
        for k, (x0, params, on) in enumerate(blocks):
            buf = _pairs(x0)
            self.assertEqual(dsp.process(buf, params, on),
                             model.process(buf, params, on), f"bloque {k}")

    def test_block_constants(self):
        # Taps, coeficientes y ganancia que calcula el módulo, para valores
        # extremos y al azar.
        dsp = GateRunner(self.PATH)
        s = dsp.prog.symbols
        rnd = random.Random(5)
        cases = [[0] * 7, [255] * 7, [1, 126, 127, 128, 254, 1, 0],
                 [ws.to_device(v) for v in ws.DEFAULTS]]
        cases += [[rnd.randrange(256) for _ in range(7)] for _ in range(40)]
        for params in cases:
            dsp.process(_pairs([0.0]), params, True)
            taps = [ws.tap(params[k]) for k in ws.TAPS]
            self.assertEqual(dsp.m.read_floats(s["TAP0"], 5), taps, params)
            self.assertEqual(dsp.m.read_floats(s["C0"], 5),
                             list(ws.coefficients(taps)), params)
            self.assertEqual(dsp.m.read_floats(s["GAIN"], 1),
                             [ws.gain(params[ws.GAIN])], params)
            self.assertEqual(dsp.m.read_floats(s["OUT_GAIN"], 1),
                             [ws.comp_table()[params[ws.GAIN]]], params)

    def test_knob_combinations(self):
        x = _signal(256, 6)
        rnd = random.Random(7)
        cases = [[ws.to_device(v) for v in ws.DEFAULTS],
                 [ws.to_device(v) for v in (40, 10, 50, 90, 60, 0, 100)],
                 [0, 255, 0, 255, 0, 255, 0], [255] * 7]
        cases += [[rnd.randrange(256) for _ in range(7)] for _ in range(6)]
        for params in cases:
            with self.subTest(params=params):
                self._compare([(x[:128], params, True),
                               (x[128:], params, True)])

    def test_parameter_changes_between_blocks(self):
        x = _signal(320, 8)
        params = [[0, 63, 127, 191, 255, 0, 255],
                  [255, 0, 127, 0, 255, 255, 64],
                  [100, 120, 140, 160, 180, 30, 200],
                  [7, 250, 3, 240, 9, 128, 0]]
        self._compare([(x[80 * k:80 * (k + 1)], p, True)
                       for k, p in enumerate(params)])

    def test_enable_transitions_and_irregular_blocks(self):
        x, p = _signal(300, 9), [30, 90, 160, 200, 240, 100, 180]
        self._compare([(x[:1], p, True), (x[1:64], p, True),
                       (x[64:100], p, False), (x[100:101], p, False),
                       (x[101:250], p, True), ([], p, True),
                       (x[250:], p, True)])

    def test_clipping_edges(self):
        # Entradas grandes con la ganancia al máximo: el polinomio sale de
        # [-1, 1] y se recorta; también valores justo en ±1.
        x = [gm.f32(v) for v in (1.0, -1.0, 0.9, -0.9, 0.5, -0.5, 0.0,
                                  0.25, -0.25, 1.0)] * 6
        for p in ([255, 0, 255, 0, 255, 255, 255],
                  [0, 255, 0, 255, 0, 255, 255],
                  [255] * 7, [0] * 7):
            with self.subTest(params=p):
                self._compare([(x, p, True)])

    def test_disabled_leaves_buffer(self):
        dsp = GateRunner(self.PATH)
        buf = _pairs(_signal(32, 10))
        self.assertEqual(dsp.process(buf, [9] * 7, False), buf)


class WaveShaperVsModelFx2(WaveShaperVsModel):
    PATH = WS_FX2


@unittest.skipUnless(os.path.exists(FW), "firmware no disponible")
class CpuLoadModule(ModuleChecks, unittest.TestCase):
    PATH, EXITS = CPU_LOAD, ("INIT", "DONE")
    SLOT, ALG = "FX1", 89                     # Sound Clone 4


class CpuLoadCycles(unittest.TestCase):
    """El módulo de carga gasta exactamente 4·K instrucciones por muestra
    (más 3 del lazo de muestras y 26 fijas) y no toca el audio."""

    ARMED = 255                                # Treble en 100

    @classmethod
    def setUpClass(cls):
        cls.prog = asm.assemble(_read(CPU_LOAD), CPU_LOAD)

    def _run(self, params, n, enabled=1):
        m = sim.Machine(self.prog)
        for k, p in enumerate(params):
            m.write(PARAMS + k, p)
        m.write(FLAG, enabled)
        buf = [gm.f32(0.01 * k - 0.3) for k in range(n)]
        m.write_floats(BUF, buf)
        m.steps = 0
        m.call(self.prog.symbols["PROCESS"], r4=BUF, r8=n, r12=PARAMS,
               stack_args=[0, FLAG, 0, 0], max_steps=10 ** 8)
        self.assertEqual(m.read_floats(BUF, n), buf)
        return m.steps

    def test_instructions_per_sample(self):
        for gain, vol in ((0, 1), (1, 0), (3, 7), (40, 200), (255, 255)):
            k = 10 * gain + vol
            for n in (1, 2, 15, 64):
                pairs = (n + 1) // 2
                self.assertEqual(self._run([gain, vol, 0, 0, self.ARMED], n),
                                 26 + pairs * (4 * k + 3), (gain, vol, n))

    def test_idle_cases(self):
        """K = 0, Treble distinto de 100, apagado o bloque vacío: no
        quema ciclos (y K = 0 no llega a un LCNTR = 0)."""
        self.assertEqual(self._run([0, 0, 0, 0, self.ARMED], 64), 24)
        self.assertEqual(self._run([255, 255, 0, 0, 254], 64), 17)
        self.assertEqual(self._run([255, 255, 0, 0, self.ARMED], 64, 0), 13)
        self.assertEqual(self._run([255, 255, 0, 0, self.ARMED], 0), 9)


if __name__ == "__main__":
    unittest.main()
