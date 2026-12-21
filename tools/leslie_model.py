#!/usr/bin/env python3
"""Reference model of the Leslie (rotary speaker) of the FX3 block.

A simplified port of setBfree's b_whirl (whirl.c, GPLv2+; the JSFX "Dizzy"
is a port of it): the same horn and drum rotors, Doppler by the distance to
the microphone, the horn's radiation pattern as a 5-tap filter that changes
with the angle, six paths per rotor (direct sound and reflections) written
with a fractional delay into output buffers. What changes for the pedal:

- Made for a guitar that already has an amp and a cabinet: stopped, it
  sounds like the input. The crossover sums to the input (no b_whirl
  cabinet filters or horn leak), the reflections are softer and the drum's
  paths have the horn's delays (see CROSSOVER).
- Tables of WDS = 256 angles (b_whirl: 16384), read with interpolation.
- One Speed knob for both rotors (the drum turns at DRUM_RATIO of the horn)
  and one Ramp knob for the four acceleration times.
- Depth blends the radiation pattern and the distance tables with their
  mean (0 = no rotation heard), Balance horn/drum, Width (0 mono), Mix with
  the input, Tone (tilt of the horn), Drive (soft clipping before it all)
  and Level.

The DSP code (effects/leslie) follows this model; the tests compare them.

Usage:
  leslie_model.py demo OUT_FOLDER     WAV files to listen to
"""

import math
import struct
import sys
import wave

FS = 44100.0
N = 64                         # frames per block of the pedal
WDS = 256                      # angles of the tables
WBS = 512                      # samples of the output buffers
AIR = 340.0
HORN_RADIUS, DRUM_RADIUS, MIC_DIST = 19.2, 22.0, 42.0      # cm
DRUM_RATIO = 0.85              # drum speed / horn speed (b_whirl: 0.84-0.89)
# Rotation per second of the horn at the marks of Speed (0-255): stopped,
# the slow and the fast of b_whirl (40.32 and 423.36 rpm), and a bit more.
SPEED_MARKS = ((0, 0.0), (64, 40.32 / 60), (217, 423.36 / 60),
               (255, 520.0 / 60))
# Acceleration times (s) of b_whirl, at Ramp 128: horn up/down, drum up/down.
RAMPS = (0.161, 0.321, 4.127, 1.371)
PARAMS = ("Speed", "Ramp", "Balance", "Depth", "Drive", "Level", "Width",
          "Mix", "Tone")
DEFAULTS = (64, 128, 128, 153, 51, 128, 255, 255, 128)     # of 0-255


# --- Tables -----------------------------------------------------------------

# Radiation of the horn (b_whirl initTables): 5 partials, breakpoints in
# degrees from -180 to 180.
RADIATION = (
    (1.052, [(-166.4, .881), (-150.5, .881), (-135.3, .881), (-122.4, .792),
             (-106.5, .792), (-91.2, .836), (-75.8, .881), (-59.4, .851),
             (-44.7, .941), (-30.0, 1.298), (-14.7, 2.119), (0.0, 2.820),
             (15.6, 2.313), (30.0, 1.492), (44.7, .926), (60.0, .836),
             (74.7, .866), (90.6, .792), (100.0, .777), (105.0, .777),
             (120.0, .836), (135.3, .836), (150.0, .881), (164.5, .874),
             (180.0, 1.052)]),
    (-0.07, [(-150.0, 0.10), (-135.0, -0.10), (-122.2, 0.16), (-105.0, 0.15),
             (-91.2, 0.37), (-75.3, 0.32), (-60.1, 0.39), (-44.5, 0.70),
             (-30.0, 0.53), (-12.0, -0.40), (0.0, -0.81), (2.7, -0.77),
             (15.0, -0.52), (33.1, 0.38), (43.7, 0.68), (57.7, 0.49),
             (74.1, 0.19), (89.4, 0.33), (105.0, 0.03), (120.0, 0.12),
             (134.0, -0.13), (153.3, 0.08), (180.0, -0.07)]),
    (0.40, [(-165.0, 0.20), (-150.0, 0.48), (-135.0, 0.27), (-121.2, 0.22),
            (-89.2, 0.30), (-69.2, 0.22), (-58.0, 0.11), (-40.2, -0.43),
            (-29.0, -0.53), (-15.6, -0.43), (0.0, 0.00), (14.3, -0.44),
            (30.3, -0.60), (60.3, 0.11), (74.9, 0.32), (91.5, 0.23),
            (104.9, 0.32), (121.7, 0.19), (135.0, 0.27), (150.0, 0.45),
            (165.0, 0.20), (180.0, 0.40)]),
    (-0.08, [(-165.2, -0.19), (-150.0, 0.00), (-133.9, -0.20), (-120.0, -0.15),
             (-106.0, 0.09), (-89.3, -0.15), (-76.3, 0.00), (-60.3, 0.29),
             (-44.6, -0.02), (-15.6, -0.22), (0.0, 0.24), (14.5, 0.11),
             (30.1, -0.10), (44.6, 0.17), (60.4, 0.22), (75.9, 0.16),
             (90.4, -0.05), (104.9, 0.07), (122.8, -0.07), (136.2, -0.07),
             (150.0, 0.08), (165.0, -0.19), (180.0, -0.08)]),
    (0.13, [(-165.2, 0.00), (-150.0, 0.17), (-135.2, -0.20), (-120.5, 0.00),
            (-105.0, 0.00), (-90.0, 0.04), (-75.0, -0.09), (-60.3, -0.14),
            (-45.0, 0.16), (-15.6, 0.00), (0.0, 0.22), (15.6, -0.21),
            (30.1, -0.09), (45.0, 0.10), (60.3, -0.07), (74.8, -0.15),
            (90.4, -0.03), (104.9, -0.14), (120.5, 0.00), (135.2, -0.26),
            (150.0, 0.16), (165.0, -0.02), (180.0, 0.13)]),
)


def radiation_table():
    """[angle][partial], angle k = k/WDS of a turn from -180 degrees, as
    b_whirl (ipoldraw: linear between breakpoints), scaled so that the
    largest sum of absolute values is 1."""
    t = [[0.0] * 5 for _ in range(WDS)]
    for j, (start, points) in enumerate(RADIATION):
        pts = [(-180.0, start)] + points
        for k in range(WDS):
            deg = -180.0 + 360.0 * k / WDS
            for (d0, v0), (d1, v1) in zip(pts, pts[1:]):
                if d0 <= deg <= d1:
                    t[k][j] = v0 + (v1 - v0) * (deg - d0) / (d1 - d0)
                    break
    top = max(sum(abs(v) for v in row) for row in t)
    return [[v / top for v in row] for row in t]


def distance_table(radius):
    """Distance in samples from the rotor at angle k/WDS to the microphone."""
    r = radius * FS / 100 / AIR
    m = MIC_DIST * FS / 100 / AIR
    return [math.hypot(m - r * math.cos(2 * math.pi * k / WDS),
                       r * math.sin(2 * math.pi * k / WDS))
            for k in range(WDS)]


def speed_table():
    """Horn turns per sample for Speed 0-255: linear up to the slow mark,
    then exponential between the marks."""
    out = []
    for s in range(256):
        for (s0, v0), (s1, v1) in zip(SPEED_MARKS, SPEED_MARKS[1:]):
            if s0 <= s <= s1:
                k = (s - s0) / (s1 - s0)
                v = v0 + (v1 - v0) * k if v0 == 0 else v0 * (v1 / v0) ** k
                break
        out.append(v / FS)
    return out


def ramp_table():
    """Factor of the acceleration rates for Ramp 0-255: 4 times as fast at 0
    (0.04 s for the horn), 1 at 128, a sixth at 255."""
    return [2.0 ** (2 - r / 128 * 2) if r <= 128 else
            2.0 ** (-(r - 128) / 127 * math.log2(6)) for r in range(256)]


def biquad(kind, f, q, db):
    """b_whirl eqCompute: (a1, a2, b0, b1, b2), a0 = 1."""
    a = 10 ** (db / 40)
    w = 2 * math.pi * f / FS
    sn, cs = math.sin(w), math.cos(w)
    al, be = sn / (2 * q), math.sqrt(a) / q
    if kind == "lowpass":
        b = ((1 - cs) / 2, 1 - cs, (1 - cs) / 2)
        a0, a1, a2 = 1 + al, -2 * cs, 1 - al
    elif kind == "lowshelf":
        b = (a * ((a + 1) - (a - 1) * cs + be * sn),
             2 * a * ((a - 1) - (a + 1) * cs),
             a * ((a + 1) - (a - 1) * cs - be * sn))
        a0 = (a + 1) + (a - 1) * cs + be * sn
        a1 = -2 * ((a - 1) + (a + 1) * cs)
        a2 = (a + 1) + (a - 1) * cs - be * sn
    else:                                       # highshelf
        b = (a * ((a + 1) + (a - 1) * cs + be * sn),
             -2 * a * ((a - 1) + (a + 1) * cs),
             a * ((a + 1) + (a - 1) * cs - be * sn))
        a0 = (a + 1) - (a - 1) * cs + be * sn
        a1 = 2 * ((a - 1) - (a + 1) * cs)
        a2 = (a + 1) - (a - 1) * cs - be * sn
    return (a1 / a0, a2 / a0, b[0] / a0, b[1] / a0, b[2] / a0)


# For a guitar that already went through an amp and a cabinet, the stopped
# effect has to sound like the input (the user heard b_whirl's filters,
# made for an organ, as "the amp inside a box": +6 dB at 60 Hz, -13 dB at
# 800 Hz, -21 dB at 8 kHz). So the crossover sums to the input: the drum
# gets the low-pass and the horn the rest (no horn low-pass, no shelves),
# the reflections are softer (REFLECT, per stage; b_whirl: 1, 1, 1) and
# the drum's paths start where the horn's do (same delay when stopped).
CROSSOVER = biquad("lowpass", 800.0, 0.7071, 0.0)
REFLECT = (1.0, 0.25, 0.1)
OUT_TRIM = 0.75                # the stopped level near the input's
DRUM_GAIN = OUT_TRIM
HORN_GAIN = 10 ** (8 / 20) * OUT_TRIM   # its pattern averages about -8 dB
# b_whirl: spacing of the six paths and their phases (fractions of a turn).
HORN_SPACE = (12.0, 18.0, 53.0, 50.0, 106.0, 116.0)
PHASES = (0.0, 0.5, 2 / 6, 5 / 6, 1 / 6, 4 / 6)


# Constants of the DSP code, computed here (effects/leslie/leslie_data.inc).
TONE_POLE = math.exp(-2 * math.pi * 1500.0 / FS)    # tilt of the horn
KRAMP = tuple(N / (FS * t) for t in RAMPS)          # rate 1: N / (FS tau)
SNAP = 0.05 / (60 * FS)
DRIVE_K = 15 / 255 ** 2


def drive_table():
    """Gain after the soft clip for Drive 0-255: 2 / (1 + g)."""
    return [2 / (2 + DRIVE_K * d * d) for d in range(256)]


class Leslie:
    """Written as the DSP code does it (effects/leslie/leslie.asm): the same
    operations in the same order, so that the simulator matches it."""

    def __init__(self, params=DEFAULTS):
        self.rad = radiation_table()
        self.rmean = [sum(r[j] for r in self.rad) / WDS for j in range(5)]
        self.hn, self.dr = distance_table(HORN_RADIUS), \
            distance_table(DRUM_RADIUS)
        self.hmean, self.dmean = sum(self.hn) / WDS, sum(self.dr) / WDS
        self.speed, self.ramp, self.drive = speed_table(), ramp_table(), \
            drive_table()
        hr = HORN_RADIUS * FS / 100 / AIR
        self.hsp = [s * FS / 22100 + hr + 1 for s in HORN_SPACE]
        self.dsp = [s - (self.dmean - self.hmean) for s in self.hsp]
        self.depth = None
        self.reset()
        self.hinc = self.speed[params[0]]
        self.dinc = self.hinc * DRUM_RATIO

    def reset(self):
        """Signal state at zero (also when it is turned on again)."""
        self.buf = [[0.0] * WBS for _ in range(4)]   # HL, HR, DL, DR
        self.pos = 0
        self.hist = [[0.0] * 5 for _ in range(3)]    # x, dx0..dx3 per stage
        self.z = [0.0] * 4
        self.w = [0.0, 0.0]                          # crossover: w1, w2
        self.tone = 0.0
        self.hang = self.dang = 0.5                  # the horn faces the mic

    def blend(self, depth):
        """Tables of this Depth: each value moved towards the mean, with a
        last row equal to the first (no wrap in the interpolation)."""
        self.W = [[m + depth * (v - m) for v, m in zip(row, self.rmean)]
                  for row in self.rad]
        self.W.append(self.W[0])
        self.HD = [self.hmean + depth * (v - self.hmean) for v in self.hn]
        self.HD.append(self.HD[0])
        self.DD = [self.dmean + depth * (v - self.dmean) for v in self.dr]
        self.DD.append(self.DD[0])

    @staticmethod
    def biquad(c, w, x):
        a1, a2, b0, b1, b2 = c
        t = x - a1 * w[0] - a2 * w[1]             # b_whirl eq_iir
        y = b0 * t + b1 * w[0] + b2 * w[1]
        w[1], w[0] = w[0], t
        return y

    def rotor(self, inc, target, kup, kdown, rate):
        y = (kup if target > inc else kdown) * rate
        c = y - y * y * 0.5 + y * y * y * (1 / 6)    # 1 - exp(-y)
        inc = inc + c * (target - inc)
        return target if abs(target - inc) < SNAP else inc

    def place(self, a):
        """Angle (turns, below 2) -> position in the tables, below WDS."""
        h = a * WDS
        return h - WDS if h >= WDS else h

    def write(self, b, table, h, space, x):
        k = int(h)
        d = table[k] + (h - k) * (table[k + 1] - table[k])
        t = space + d + self.pos
        r = int(t)
        q = x * (t - r)
        buf = self.buf[b]
        buf[r & (WBS - 1)] += x - q
        buf[(r + 1) & (WBS - 1)] += q

    def horn(self, b, mirror, a, space, hist):
        h = self.place(a)
        g = (WDS - 1) - h if mirror else h
        if g < 0:
            g += WDS
        k = int(g)
        f = g - k
        lo, hi = self.W[k], self.W[k + 1]
        xa = 0.0
        for j in range(5):
            xa += (lo[j] + f * (hi[j] - lo[j])) * hist[j]
        self.write(b, self.HD, h, space, xa)

    def block(self, xs, p):
        """xs: N input samples; p: the 9 knobs (0-255). (left, right)."""
        if p[3] != self.depth:
            self.depth = p[3]
            self.blend(p[3] * (1 / 255))
        target, rate = self.speed[p[0]], self.ramp[p[1]]
        self.hinc = self.rotor(self.hinc, target, KRAMP[0], KRAMP[1], rate)
        self.dinc = self.rotor(self.dinc, target * DRUM_RATIO, KRAMP[2],
                               KRAMP[3], rate)
        g = 1 + DRIVE_K * p[4] * p[4]
        comp = self.drive[p[4]]
        level = p[5] * p[5] * (1 / 16384)
        width = p[6] * (1 / 255)
        mix = p[7] * (1 / 255)
        tone = (p[8] - 128) * (1 / 128)
        hg = min(1.0, p[2] * (1 / 128))
        dg = min(1.0, (255 - p[2]) * (1 / 127))
        wet = level * mix
        ca = wet * (1 + width) * 0.5
        cb = wet * (1 - width) * 0.5
        cd = level - wet                          # level * (1 - mix)
        out_l, out_r = [], []
        for dry in xs:
            u = max(-1.5, min(1.5, g * dry))
            x = (u - (4 / 27) * u * u * u) * comp
            lo = self.biquad(CROSSOVER, self.w, x)
            h = x - lo
            self.tone = h + TONE_POLE * (self.tone - h)
            h = h + tone * (h - self.tone)
            stage = h
            for s in range(3):
                hist = self.hist[s]
                hist[0] = stage * REFLECT[s]
                self.horn(0, s != 1, self.hang + PHASES[2 * s],
                          self.hsp[2 * s], hist)
                self.horn(1, s == 1, self.hang + PHASES[2 * s + 1],
                          self.hsp[2 * s + 1], hist)
                hist[4], hist[3], hist[2], hist[1] = hist[3], hist[2], \
                    hist[1], hist[0]
                if s < 2:
                    stage, self.z[s] = 0.4 * stage + 0.4 * self.z[s], stage
            stage = lo
            for s in range(3):
                v = stage * REFLECT[s]
                self.write(2, self.DD, self.place(self.dang + PHASES[2 * s]),
                           self.dsp[2 * s], v)
                self.write(3, self.DD, self.place(self.dang +
                                                  PHASES[2 * s + 1]),
                           self.dsp[2 * s + 1], v)
                if s < 2:
                    stage, self.z[2 + s] = 0.4 * stage + 0.4 * \
                        self.z[2 + s], stage
            i = self.pos
            hl = HORN_GAIN * self.buf[0][i]
            hr = HORN_GAIN * self.buf[1][i]
            dl = DRUM_GAIN * self.buf[2][i]
            dr = DRUM_GAIN * self.buf[3][i]
            for b in self.buf:
                b[i] = 0.0
            self.pos = (i + 1) & (WBS - 1)
            self.hang += self.hinc
            if self.hang >= 1.0:
                self.hang -= 1.0
            self.dang += self.dinc
            if self.dang >= 1.0:
                self.dang -= 1.0
            lw, rw = hg * hl + dg * dl, hg * hr + dg * dr
            out_l.append(ca * lw + cb * rw + cd * dry)
            out_r.append(cb * lw + ca * rw + cd * dry)
        return out_l, out_r


# --- Demo -------------------------------------------------------------------

def pluck_chords(seconds, seed=1):
    """Plucked-string chords (Karplus-Strong), to hear the rotation."""
    import random
    rnd = random.Random(seed)
    out = [0.0] * int(seconds * FS)
    chords = [(110.0, 164.8, 220.0, 277.2, 329.6),      # A
              (146.8, 220.0, 293.7, 370.0),             # D
              (98.0, 146.8, 196.0, 246.9, 293.7),       # G
              (82.4, 123.5, 164.8, 207.7, 246.9, 329.6)]  # E
    t, k = 0, 0
    while t < len(out):
        for n, f in enumerate(chords[k % 4]):
            p = int(FS / f)
            line = [rnd.uniform(-1, 1) for _ in range(p)]
            start = t + n * 400
            for i in range(int(2.0 * FS)):
                if start + i >= len(out):
                    break
                j = i % p
                v = line[j]
                line[j] = 0.996 * 0.5 * (v + line[(j + 1) % p])
                out[start + i] += 0.08 * v
        t += int(2.0 * FS)
        k += 1
    return out


def render(x, schedule):
    """schedule(block) -> 9 knobs. Returns (left, right)."""
    les, left, right = Leslie(), [], []
    for b in range(len(x) // N):
        l, r = les.block(x[b * N:(b + 1) * N], schedule(b))
        left += l
        right += r
    return left, right


def write_wav(path, left, right):
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(int(FS))
        w.writeframes(b"".join(
            struct.pack("<hh", int(max(-1, min(1, a)) * 32767),
                        int(max(-1, min(1, b)) * 32767))
            for a, b in zip(left, right)))


def demo(folder):
    import os
    os.makedirs(folder, exist_ok=True)
    x = pluck_chords(16)
    blocks_per_s = FS / N

    def speeds(b):                    # slow 4 s, fast 6 s, slow, stop
        t = b / blocks_per_s
        p = list(DEFAULTS)
        p[0] = 64 if t < 4 else 217 if t < 10 else 64 if t < 13 else 0
        return p
    write_wav(os.path.join(folder, "leslie_lento_rapido.wav"),
              *render(x, speeds))
    for name, knob, value in (("sin_drive", 4, 0), ("brillante", 8, 230),
                              ("mono", 6, 0)):
        def fixed(b, knob=knob, value=value):
            p = list(DEFAULTS)
            p[0] = 217
            p[knob] = value
            return p
        write_wav(os.path.join(folder, f"leslie_rapido_{name}.wav"),
                  *render(x[:int(6 * FS)], fixed))
    write_wav(os.path.join(folder, "seco.wav"), x, x)


# --- Data of the DSP code ---------------------------------------------------

def _floats(values, per_line=4):
    v = list(values)
    return "".join("        .float " + ", ".join(repr(float(x)) for x in
                                                 v[i:i + per_line]) + "\n"
                   for i in range(0, len(v), per_line))


def data_text():
    """effects/leslie/leslie_data.inc: the constants (internal memory, read
    every sample) and the tables (SDRAM, read per block or when Depth
    changes)."""
    les = Leslie()
    out = ["; Generated by: python3 -B tools/leslie_model.py data "
           "effects/leslie/leslie_data.inc",
           "; Do not edit by hand.", ""]
    for k, name in enumerate(PARAMS):
        out.append(f"        .equ P_{name.upper()}, {k}")
    out += [f"        .equ WDS, {WDS}", f"        .equ WDS1, {WDS + 1}",
            f"        .equ WBS, {WBS}", f"        .equ WBS_MASK, {WBS - 1}",
            f"        .equ WROWS, {5 * (WDS + 1)}", ""]
    consts = [
        ("c_rmean", les.rmean), ("c_hmean", [les.hmean]),
        ("c_dmean", [les.dmean]), ("c_hsp", les.hsp), ("c_dsp", les.dsp),
        ("c_phase", PHASES), ("c_xo", CROSSOVER),
        # Per stage: its reflection gain and the mirror of the left and right
        # horn paths (1.0 mirrored, as Leslie.block: left in 0 and 2).
        ("c_stage", [REFLECT[0], 1.0, 0.0, REFLECT[1], 0.0, 1.0,
                     REFLECT[2], 1.0, 0.0]),
        ("c_misc", [TONE_POLE, DRUM_GAIN, HORN_GAIN, DRIVE_K, 1 / 255, 1 / 128,
                    1 / 127, 1 / 16384, 4 / 27, 1.5, 0.4, 1 / 6, DRUM_RATIO,
                    float(WDS), float(WDS - 1), SNAP, 0.5, 1.0]),
        ("c_kramp", KRAMP)]
    out.append("        .data CONST_BASE")
    for name, values in consts:
        out.append(f"{name}:")
        out.append(_floats(values).rstrip("\n"))
    out += ["", "        .data TABLE_BASE", "t_rad:"]
    out.append(_floats([v for row in les.rad for v in row], 5).rstrip("\n"))
    for name, values in (("t_hn", les.hn), ("t_dr", les.dr),
                         ("t_speed", les.speed), ("t_ramp", les.ramp),
                         ("t_drive", les.drive)):
        out.append(f"{name}:")
        out.append(_floats(values).rstrip("\n"))
    return "\n".join(out) + "\n"


# Offsets in c_misc, for the DSP code.
MISC = ("TONE_POLE", "DRUM_GAIN", "HORN_GAIN", "DRIVE_K", "INV255", "INV128",
        "INV127", "INV16384", "K427", "CLIP", "POINT4", "SIXTH",
        "DRUM_RATIO", "FWDS", "FWDS1", "SNAP", "HALF", "ONE")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "demo":
        demo(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "data":
        text = data_text()
        text = text.replace("        .data CONST_BASE", "".join(
            f"        .equ M_{n}, {k}\n" for k, n in enumerate(MISC)) +
            "        .data CONST_BASE")
        with open(sys.argv[2], "w") as f:
            f.write(text)
    else:
        print(__doc__)
