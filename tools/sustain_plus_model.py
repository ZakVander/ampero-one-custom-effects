#!/usr/bin/env python3
"""Reference model of Sustain+: guitar feedback and sustainer (FX1).

It finds the note that is played and keeps up to six oscillators on its
harmonics, locked in phase to the guitar, before the amplifier:

- Mode I, Feedback: they grow slowly over the guitar, as in front of an
  amplifier. Low notes answer an octave or two higher.
- Mode II, Sustain: they come in at once and make up for what the string
  loses, so that the level stays.

Sources: the general loop (amplifier, string that lets some harmonics through,
pitch detection in the input) is that of patent US 7572972 (Softube, expired).
The pitch detection is the normalized square difference of McLeod and Wyvill
(2005). No code of other effects is used.

Blocks of N samples, as on the pedal. Knobs from 0 to 255, Mode 0 or 1.

Usage:
  sustain_plus_model.py check               measures it with a synthetic guitar
  sustain_plus_model.py demo FOLDER         WAV files to listen to
  sustain_plus_model.py run IN.wav OUT.wav [Knob=VALUE...]   0-100, as on the pedal
  sustain_plus_model.py data FILE           the constants of the DSP code
"""

import array
import math
import multiprocessing
import operator
import os
import random
import struct
import sys
import wave

FS = 44100.0
JOBS = int(os.environ.get("JOBS", os.cpu_count() or 1))
N = 64
PARAMS = ("Amount", "Mode", "Harmonic", "Attack", "Release", "Growl",
          "Wander", "Sens", "Track")
DEFAULTS = (180, 0, 64, 90, 140, 64, 50, 128, 180)
HARMONICS = 6

# --- Pitch detection
DEC = 4                                 # it works at 11025 Hz
WINDOW, LAG_MIN, LAG_MAX = 256, 8, 162  # 68 Hz to 1378 Hz
HOP = 4                                 # blocks: 5.8 ms
CLEAR = 0.86                            # clarity of a single note

# Chords have no clear pitch: after UNCLEAR blocks, the strongest partial of
# LONG samples taken at LISTEN (the pedal needs the blocks in between).
LISTEN, UNCLEAR, LONG = 92, 116, 1024   # 134 and 168 ms; at 11025 Hz: 93 ms
PARTIALS = [440 * 2 ** ((m - 69) / 12) for m in range(39, 80)]

# Weight of each harmonic at five positions of the knob.
SHAPES = ((1, 0, 0, 0, 0, 0), (1, .6, .3, .2, 0, 0), (0, 1, 0, .25, 0, 0),
          (0, 0, 1, 0, 0, .2), (0, 0, .5, 1, .7, .4))
LIFT = 213.7                            # Hz: mode I takes notes above this
MOST = 0.7                              # RMS of the effect: a full scale sine


def dot(a, b):
    return sum(map(operator.mul, a, b))


dot = getattr(math, "sumprod", dot)     # faster, from Python 3.12


def lowpass(f, q):
    """Biquad (b0, b1, b2, a1, a2)."""
    w = 2 * math.pi * f / FS
    al, c = math.sin(w) / (2 * q), math.cos(w)
    a0 = 1 + al
    return ((1 - c) / 2 / a0, (1 - c) / a0, (1 - c) / 2 / a0,
            -2 * c / a0, (1 - al) / a0)


ANTIALIAS = (lowpass(2000, 0.541), lowpass(2000, 1.307))


def db(v):
    return 20 * math.log10(max(v, 1e-9))


def cents(a, b):
    return 1200 * math.log2(a / b)


def near(a, b, limit):
    """Less than limit cents apart."""
    return max(a, b) < min(a, b) * 2 ** (limit / 1200)


def pitch(h):
    """(Hz, clarity) of the last WINDOW + LAG_MAX samples at FS / DEC."""
    x = h[-(WINDOW + LAG_MAX + 1):]
    a = x[:WINDOW]
    e0 = dot(a, a)
    if e0 < 1e-9:
        return 0.0, 0.0
    e, n = e0, []
    for lag in range(LAG_MAX + 1):
        r = dot(a, x[lag:lag + WINDOW])
        n.append(2 * r / (e0 + e))
        e += x[lag + WINDOW] ** 2 - x[lag] ** 2
    peaks, lag = [], 1
    while lag < LAG_MAX and n[lag] > 0:     # the peak at zero
        lag += 1
    for lag in range(max(lag, LAG_MIN), LAG_MAX):
        if n[lag] > 0 and n[lag - 1] < n[lag] >= n[lag + 1]:
            peaks.append(lag)
    if not peaks:
        return 0.0, 0.0

    def top(lag):
        l, m, r = n[lag - 1:lag + 2]
        d = l - 2 * m + r
        s = 0.5 * (l - r) / d if d else 0.0
        return lag + s, m - 0.25 * (l - r) * s

    tops = [top(p) for p in peaks]
    best = max(v for _, v in tops)
    at, clear = next(t for t in tops if t[1] >= 0.92 * best)
    # High notes: a later period gives the same with less error.
    period = at
    for t, v in tops:
        k = round(t / period)
        if k > 1 and abs(t / period - k) < 0.12 and v > 0.85 * best:
            period = t / k
    return FS / DEC / period, clear


def strongest(h):
    """Hz of the strongest partial between 80 and 780 Hz (a DFT at each
    semitone, with a Hann window). On the pedal, two per block."""
    n = len(h)
    x = [v * (0.5 - 0.5 * math.cos(2 * math.pi * i / n))
         for i, v in enumerate(h)]
    power = []
    for f in PARTIALS:
        c, a, b = 2 * math.cos(2 * math.pi * f * DEC / FS), 0.0, 0.0
        for v in x:
            a, b = v + c * a - b, a
        power.append(a * a + b * b - c * a * b)
    i = max(range(1, len(power) - 1), key=power.__getitem__)
    l, m, r = (math.log(max(v, 1e-30)) for v in power[i - 1:i + 2])
    d = l - 2 * m + r
    s = max(-0.5, min(0.5, 0.5 * (l - r) / d)) if d else 0.0
    return PARTIALS[i] * 2 ** (s / 12)


class Voice:
    """The oscillators of one note."""

    def __init__(self):
        self.osc = [(1.0, 0.0)] * HARMONICS
        self.w = [0.0] * HARMONICS          # weights, where they go and
        self.target_w = [0.0] * HARMONICS   # the turn per sample
        self.turns = [(1.0, 0.0)] * HARMONICS
        self.env = self.gain = self.pull = 0.0
        self.dc = [0.0, 0.0]


class SustainPlus:
    def __init__(self):
        self.lp = [[0.0, 0.0] for _ in ANTIALIAS]
        self.hist = [0.0] * LONG
        self.unclear = 0                    # blocks without a clear pitch
        self.energy = [0.0] * 10            # of the last blocks: 14.5 ms
        self.levels = [0.0] * 28            # 41 ms
        self.window = self.hist             # what pitch() is working on
        self.chord = None                   # and strongest()
        self.count = 0
        # The note, and the one before it while it fades out.
        self.voice, self.old = Voice(), Voice()
        self.on = False                     # there is a note
        self.f0, self.ref, self.age = 0.0, 0.0, 0
        self.grown = 0.0
        self.old_fade, self.clearing = 0.0, False
        self.fade = 0.0                     # factor per block when it ends
        self.duck, self.peak = False, 0.0
        self.muted = False                  # stopped, and no attack since
        self.other = (0.0, 0)               # another note, times seen
        self.since = 999                    # blocks since the last attack
        self.clear, self.lift = 0.0, 1
        self.seed, self.drift = 1, [0.0, 0.0]
        self.growl = None
        self.events = []                    # for the measurements

    # --- Once per block

    def _noise(self):
        s = self.seed                       # xorshift32
        s ^= s << 13 & 0xFFFFFFFF
        s ^= s >> 17
        s ^= s << 5 & 0xFFFFFFFF
        self.seed = s
        return (s - (s >> 31 << 32)) / 2 ** 31

    def _shape_for(self, g):
        """Growl: asymmetric soft clipping, with the level of a sine kept."""
        if g == self.growl:
            return
        self.growl = g
        self.drive, self.bias = 0.05 + 1.6 * g * g, 0.35 * g
        mean = [self._clip(self.drive * math.sin(k * math.pi / 32) + self.bias)
                for k in range(64)]
        m = sum(mean) / 64
        self.makeup = math.sqrt(0.5 / (sum((v - m) ** 2 for v in mean) / 64))

    @staticmethod
    def _clip(v):
        v = max(-1.0, min(1.0, v))
        return v - v * v * v / 3

    def _start(self, f, level, mode):
        # The new note comes in while the last one fades out. If one was still
        # fading, the weaker of the two makes room.
        if self.voice.gain >= self.old.gain:
            self.voice, self.old = self.old, self.voice
        self.clearing = True                # what is left of the weaker one
        self.old.pull = 0.0
        self.old_fade = math.exp(-N / FS / (0.02 if mode else 0.03))
        # With no attack it goes on as loud as the last one.
        if not self.on or self.since < 60:
            self.ref = level
        self.on, self.f0, self.age = True, f, 0
        self.grown, self.fade, self.other = 0.0, 0.0, (0.0, 0)
        self.duck, self.peak = False, level
        self.lift = 1
        if not mode:
            while f * self.lift < LIFT:
                self.lift *= 2
        self.events.append(("start", self.count, f))

    def _stop(self, seconds, why):
        self.on = False
        self.fade = math.exp(-N / FS / seconds)
        self.events.append((why, self.count, self.f0))

    def _follow(self, f, level, mode, track):
        """A new reading of the pitch."""
        if self.on and self.since >= 60:
            # With no attack, an octave of the note is still the note: it does
            # not jump there, but it follows its bends. Its third harmonic
            # says nothing.
            for k, limit in ((2, 100), (4, 100), (3, 35)):
                same = f / k if f > self.f0 else f * k
                if near(same, self.f0, limit):
                    if k == 3:
                        return
                    f = same
                    break
        if self.on and near(f, self.f0, 130):
            c = 0.5 if self.age < 40 else 0.6 * track
            self.f0 += c * (f - self.f0)
            self.other = (0.0, 0)
            if self.since >= 28:            # the same note, picked again
                self.duck = False
            return
        if not self.on and self.f0 and self.since < 28 and \
                near(f, self.f0, 60):
            return              # the samples may still be of the last note
        if self.on and self.since > 60 and level < 0.1 * self.peak:
            # The string is dying and its fundamental may go first: with no
            # attack, that is not another note.
            return
        seen, n = self.other
        n = n + 1 if seen and near(f, seen, 60) else 1
        self.other = (f, n)
        need = 2
        if self.on:
            attack = self.since < 60
            need = 3 if attack else 5
            if self.clear < 0.93 and not attack:    # several strings
                need *= 2
        if n >= need:
            self._start(f, level, mode)

    def _control(self, x, p):
        k = [v / 255 for v in p]
        amount, _, harmonic, attack, release, growl, wander, sens, track = k
        mode = p[1]
        self.count += 1
        self.since += 1
        self.age += 1
        self._shape_for(growl)

        self.energy = self.energy[1:] + [dot(x, x)]
        level = math.sqrt(sum(self.energy) / (10 * N))
        before = self.levels[0]             # 41 ms ago
        self.levels = self.levels[1:] + [level]
        start = 10 ** ((-28 - 30 * sens) / 20)
        end = start * 10 ** (-28 / 20)
        if level > 2.0 * min(self.levels) and level > start and \
                self.since > 40:
            self.since = self.unclear = 0
            # Perhaps another note: this one makes room before it is known.
            self.duck = self.on and self.age > 40
            self.muted = False

        if self.count % HOP == 0:
            self.window = self.hist
        if self.count % HOP == HOP - 1:     # on the pedal, in four parts
            f, self.clear = pitch(self.window)
            # The rest of a string being stopped is not another note.
            steady = level > 0.7 * before or not self.muted
            if self.clear > CLEAR:
                self.unclear = 0
                if self.since > 14 and level > (end if self.on else start) \
                        and (steady or self.on):
                    self._follow(f, level, mode, track)
            elif level > start and steady:
                self.unclear += HOP
                # Once after each attack.
                wanted = not self.on or self.age > self.since
                if not wanted or self.unclear < LISTEN:
                    self.chord = None
                elif self.chord is None:
                    self.chord = self.count, self.hist
                elif self.count - self.chord[0] >= UNCLEAR - LISTEN:
                    f = strongest(self.chord[1])
                    self.chord = None
                    if self.on and near(f, self.f0, 130):
                        self.age = 0        # the same note goes on
                    else:
                        self._start(f, level, mode)
            else:
                self.unclear = 0

        hold = mode and p[4] >= 250
        tail = 0.2 * 50 ** release
        if self.on:
            if level > self.ref or self.age < 50 and self.since < 110:
                self.ref = level
                self.peak = max(self.peak, level)
            elif mode and amount < 0.97:    # the note still fades, slower
                self.ref *= 10 ** (-3 * N / FS / (1.5 * 25 ** amount))
            if not hold:
                if self.since > 60 and level < 0.16 * before:
                    self._stop(0.03, "mute")
                    self.muted = True
                elif level < end:
                    # Slowly: the string can no longer be heard, but nobody
                    # stopped it, and the note goes on for a while.
                    # A palm mute falls at more than 60 dB/s from the start.
                    fall = db(self.ref) - db(level)
                    if level < 0.4 * before or fall > 60 * self.age * N / FS:
                        self._stop(0.03, "mute")
                        self.muted = True
                    else:
                        self._stop(tail, "end")

        time = 0.01 * 50 ** attack if mode else 0.1 * 40 ** attack
        v = self.voice
        if self.clearing:                   # in some 20 ms, without a click
            v.env, v.pull = 0.7 * v.env, 0.0
            if v.gain < 3e-4:
                v.env = v.gain = 0.0
                v.dc = [0.0, 0.0]
                self.clearing = False
        if self.clearing:
            pass
        elif self.on:
            self.grown = min(1.0, self.grown + N / FS / time)
            g = self.grown
            shape = g * g * (3 - 2 * g)
            if mode:
                lost = max(0.0, 1 - (level / self.ref) ** 2) ** 0.5
                target = self.ref * lost * min(1.0, 4 * amount)
            else:
                target = self.ref * 1.4 * amount
            # Never at once: 10 ms up and 30 ms down.
            target *= shape * 2 ** 0.5
            if self.duck and self.since < 100:
                target, down = 0.1 * target, 0.11       # 12 ms
            else:
                down = 0.047
            target = min(target, MOST)
            v.env += (0.135 if target > v.env else down) * (target - v.env)
        else:
            v.env *= self.fade
            if v.env < 1e-6:                # silence, not a tail of numbers
                v.env = 0.0                 # ever smaller for what follows

        # Drift of pitch and level, a slow random walk.
        for i in (0, 1):
            self.drift[i] += 0.006 * (self._noise() * 9 - self.drift[i])
        bend = 2 ** (6 * wander * self.drift[0] / 1200)
        swell = 10 ** (2.0 * wander * self.drift[1] / 20)

        at = harmonic * 4
        i = min(int(at), 3)
        part = at - i
        w = [(1 - part) * a + part * b for a, b in zip(SHAPES[i],
                                                       SHAPES[i + 1])]
        # Nothing above 5 kHz.
        base = self.f0 * self.lift * bend
        w = [v if (h + 1) * base < 5000 else 0.0 for h, v in enumerate(w)]
        size = math.sqrt(sum(v * v for v in w))
        w = [v / size for v in w] if size else [1.0] + [0.0] * 5
        self.old.env *= self.old_fade
        if self.clearing:
            return swell
        v.target_w = w
        turn = 2 * math.pi * base / FS
        v.turns = [(math.cos(turn * h), math.sin(turn * h))
                   for h in range(1, HARMONICS + 1)]
        # How much the guitar pulls their phase: only while it is clear.
        heard = self.on and self.clear > 0.8 and level > 2 * end
        pull = 0.25 * 2 * math.pi * self.f0 / FS * (
            1.0 if self.age < 40 else track)
        pull = pull / max(level, 1e-6) if heard else 0.0
        # Little by little, or it clicks; at once while it is silent.
        v.pull = pull if v.gain < 1e-3 else v.pull + 0.1 * (pull - v.pull)
        return swell

    # --- Once per sample

    def _add(self, voice, x, out, swell):
        """Adds a voice to out."""
        gain = voice.env * swell
        g, dg = voice.gain, (gain - voice.gain) / N
        voice.gain = gain
        w = voice.w
        dw = [(t - v) / N for t, v in zip(voice.target_w, w)]
        osc, turns, pull = voice.osc, voice.turns, voice.pull
        drive, bias, makeup = self.drive, self.bias, self.makeup
        dc_x, dc_y = voice.dc
        for n, v in enumerate(x):
            g += dg
            mix = 0.0
            for h in range(HARMONICS):
                (re, im), (c, s) = osc[h], turns[h]
                re, im = re * c - im * s + pull * v, re * s + im * c
                k = 1.5 - 0.5 * (re * re + im * im)
                osc[h] = re, im = re * k, im * k
                w[h] += dw[h]
                mix += w[h] * re
            q = makeup * self._clip(drive * mix + bias)
            dc_y = q - dc_x + 0.9985 * dc_y
            dc_x = q
            out[n] += g * dc_y
        voice.dc = [dc_x, dc_y]

    def block(self, x, p):
        if not math.isfinite(dot(x, x)):    # from a broken effect before it
            events = self.events
            self.__init__()
            self.events = events
            return [0.0] * len(x)
        swell = self._control(x, p)
        (s1, s2), (s3, s4) = self.lp
        (b0, b1, b2, a1, a2), (c0, c1, c2, d1, d2) = ANTIALIAS
        out, low = list(x), []
        for n, v in enumerate(x):
            y = b0 * v + s1
            s1, s2 = b1 * v - a1 * y + s2, b2 * v - a2 * y
            z = c0 * y + s3
            s3, s4 = c1 * y - d1 * z + s4, c2 * y - d2 * z
            if n % DEC == 0:
                low.append(z)
        self.lp = [[s1, s2], [s3, s4]]
        self.hist = self.hist[len(low):] + low
        self._add(self.voice, x, out, swell)
        if self.old.gain > 1e-5:
            self._add(self.old, x, out, swell)
        return out


def knobs(**values):
    """Knobs from 0 to 100, as on the pedal."""
    p = list(DEFAULTS)
    for name, v in values.items():
        i = [q.lower() for q in PARAMS].index(name.lower())
        p[i] = int(v) if i == 1 else int(v * 255 / 100)
    return p


def render(x, p, model=None):
    m, out = model or SustainPlus(), []
    for i in range(0, len(x) - N + 1, N):
        out += m.block(x[i:i + N], p(i / FS) if callable(p) else p)
    return out, m


# --- Synthetic guitar --------------------------------------------------------

def hz(midi):
    return 440 * 2 ** ((midi - 69) / 12)


def note(midi, seconds, level=0.25, bend=None, stop=None, stop_time=0.02,
         seed=1, palm=False, soft_start=False):
    """One string: harmonics with their own decay. bend(t): semitones.
    stop: second when the hand stops it."""
    rng = random.Random(seed * 1000 + midi)
    n, f = int(seconds * FS), hz(midi)
    out = [0.0] * n
    where = 0.13 + 0.05 * rng.random()
    t60 = max(1.5, 14 * (hz(40) / f) ** 0.6)
    if palm:
        t60 = 0.25
    turn = [2 ** (bend(i / FS) / 12) for i in range(n)] if bend else None
    for h in range(1, 25):
        if h * f > 9000:
            break
        a = level * math.sin(math.pi * h * where) / h ** 0.8
        d = 10 ** (-3 / FS / (t60 / (1 + 0.25 * (h - 1))))
        stretch = h * math.sqrt(1 + 5e-5 * h * h)
        ph, w = rng.random() * 0.3, 2 * math.pi * f * stretch / FS
        c = a
        if turn:
            for i in range(n):
                out[i] += c * math.sin(ph)
                ph += w * turn[i]
                c *= d
        else:                               # y[i] = k y[i-1] - d d y[i-2]
            k, dd = 2 * d * math.cos(w), d * d
            y1 = c / d * math.sin(ph - w)
            y2 = c / dd * math.sin(ph - 2 * w)
            for i in range(n):
                y1, y2 = k * y1 - dd * y2, y1
                out[i] += y1
    for i in range(n):
        t = i / FS
        g = min(1.0, t / (0.02 if soft_start else 0.002))
        if stop is not None and t > stop:
            g *= math.exp(-(t - stop) / stop_time)
        elif t > seconds - 0.005:
            g *= (seconds - t) / 0.005
        out[i] *= g
    if not soft_start:                      # the pick
        for i in range(int(0.004 * FS)):
            out[i] += level * 0.3 * rng.uniform(-1, 1) * (1 - i / 0.004 / FS)
    return out


def noise(n, level=10 ** (-72 / 20), seed=5):
    rng = random.Random(seed)
    return [rng.gauss(0, level) for _ in range(n)]


def place(seconds, parts):
    """parts: [(second, samples)], over the noise of the guitar."""
    out = noise(int(seconds * FS))
    for at, x in parts:
        i = int(at * FS)
        for k, v in enumerate(x[:len(out) - i]):
            out[i + k] += v
    return out


def amp(x, gain=25.0):
    """A simple distorted amplifier, only to listen."""
    out, hp, last, y1, y2, y3 = [], 0.0, 0.0, 0.0, 0.0, 0.0
    for v in x:
        hp = v - last + 0.985 * hp
        last = v
        q = math.tanh(gain * hp + 0.15) - 0.149
        y1 += 0.42 * (q - y1)
        y2 += 0.42 * (y1 - y2)
        y3 += 0.42 * (y2 - y3)
        out.append(0.35 * y3)
    return out


def read_wav(path):
    with wave.open(path) as f:
        c, b, rate, n = f.getparams()[:4]
        raw = f.readframes(n)
    if rate != FS or b not in (2, 3):
        sys.exit("error: the WAV must be 44100 Hz, 16 or 24 bits")
    v = [int.from_bytes(raw[i:i + b], "little", signed=True) / 2 ** (8 * b - 1)
         for i in range(0, len(raw), b)]
    return [sum(v[i:i + c]) / c for i in range(0, len(v), c)]


def write_wav(path, x):
    with wave.open(path, "wb") as f:
        f.setparams((1, 2, int(FS), 0, "NONE", ""))
        f.writeframes(array.array("h", (
            int(32767 * max(-1.0, min(1.0, v))) for v in x)).tobytes())


# --- Measurements ------------------------------------------------------------

def level_at(x, t, d=0.05):
    i, n = int(t * FS), int(d * FS)
    part = x[i:i + n]
    return db(math.sqrt(sum(v * v for v in part) / len(part)))


def seconds(event):
    return event[1] * N / FS


def _one_note(midi):
    """A note left to ring, and the same stopped with the hand at 2 s."""
    ring = place(5.5, [(0.3, note(midi, 5.0))])
    stop = place(3.5, [(0.3, note(midi, 3.0, stop=2.0))])
    row = dict(midi=midi)
    for mode in (0, 1):
        p = knobs(mode=mode, amount=100 if mode else 70, attack=0, wander=0,
                  release=30)
        out, m = render(ring, p)
        starts = [e for e in m.events if e[0] == "start"]
        row[f"starts{mode}"] = len(starts)
        row[f"late{mode}"] = 1000 * (seconds(starts[0]) - 0.3) if starts \
            else None
        row[f"cents{mode}"] = max((abs(cents(e[2], hz(midi)))
                                   for e in starts), default=None)
        row[f"end_cents{mode}"] = cents(m.f0, hz(midi)) if starts else None
        row[f"false{mode}"] = sum(e[0] == "mute" and seconds(e) < 5.2
                                  for e in m.events)
        row[f"fall{mode}"] = level_at(out, 4.8) - level_at(out, 0.6)
        row[f"dry{mode}"] = level_at(ring, 4.8) - level_at(ring, 0.6)
        out, m = render(stop, p)
        ends = [e for e in m.events if e[0] in ("mute", "end")
                and seconds(e) > 2.29]
        row[f"stop{mode}"] = 1000 * (seconds(ends[0]) - 2.3) if ends else None
        row[f"after{mode}"] = level_at(out, 2.55)
    return row


def scenes():
    """Phrases: {name: (function giving the guitar, [notes expected])}."""
    slide = lambda t: 0 if t < 0.8 else min(2.0, (t - 0.8) / 0.25 * 2)
    vib = lambda t: 0.35 * math.sin(2 * math.pi * 5.5 * t) if t > 0.7 else 0
    late = lambda t: 0 if t < 3.0 else min(2.0, (t - 3.0) / 0.3 * 2)
    scale = [57, 60, 62, 64, 67, 69]
    return {
        "bend": (lambda: place(4, [(0.2, note(67, 3.7, bend=slide))]), [67]),
        "late_bend": (lambda: place(6.5, [(0.2, note(64, 6.2, bend=late))]), [64]),
        "vibrato": (lambda: place(4, [(0.2, note(64, 3.7, bend=vib))]), [64]),
        "palm_mute": (lambda: place(3, [(0.2 + 0.25 * i, note(40 + (i % 4 == 3) * 3,
                                 0.24, palm=True, seed=i))
                                for i in range(10)]), None),
        "legato": (lambda: place(3.6, [(0.2 + 0.5 * i, note(
            m, 0.5, 0.25 * 0.9 ** i, soft_start=i > 0))
            for i, m in enumerate(scale)]), scale),
        "scale": (lambda: place(3.6, [(0.2 + 0.5 * i, note(m, 0.48, seed=i))
                              for i, m in enumerate(scale)]), scale),
        "power_chord": (lambda: place(4, [(0.2 + 0.004 * i, note(m, 3.6, 0.15))
                                  for i, m in enumerate((45, 52, 57))]), None),
        "chord": (lambda: place(4, [(0.2 + 0.01 * i, note(m, 3.6, 0.1))
                            for i, m in enumerate((45, 52, 57, 61, 64))]),
                  None),
    }


def _phrase(job):
    name, mode = job
    x, wanted = scenes()[name]
    p = knobs(mode=mode, amount=100 if mode else 70, attack=0, wander=0,
              track=100, release=20)
    _, m = render(x(), p)
    return (name, mode, [round(69 + 12 * math.log2(e[2] / 440), 1)
                         for e in m.events if e[0] == "start"], wanted,
            [(e[0], round(seconds(e), 2)) for e in m.events
             if e[0] != "start"], round(69 + 12 * math.log2(m.f0 / 440), 2)
            if m.f0 else None)


def check():
    with multiprocessing.Pool(JOBS) as pool:
        print("note | mode I: notes, ms, cents | false mutes | hand ms, dB after"
              " | mode II: the same, and dB lost in 4 s (guitar alone)")

        def cell(v, f=".0f"):
            return "--" if v is None else format(v, f)

        phrases = pool.map_async(_phrase, [(n, m) for n in scenes()
                                           for m in (0, 1)], 1)
        for r in pool.imap(_one_note, range(38, 89, 3)):
            print(f"{r['midi']} {hz(r['midi']):6.0f} Hz", end="")
            for m in "01":
                print(f" | {r['starts' + m]} {cell(r['late' + m]):>4}"
                      f" {cell(r['cents' + m], '.1f'):>5}"
                      f" {cell(r['end_cents' + m], '+.1f'):>5}"
                      f" | {r['false' + m]}"
                      f" | {cell(r['stop' + m]):>4} {r['after' + m]:5.0f}",
                      end="")
            print(f" | {r['fall1']:+.1f} ({r['dry1']:+.1f})")
        for r in phrases.get():
            print(*r, sep="  ")


# --- Constants of the DSP code (effects/sustain-plus/) -----------------------

def bits(v):
    return struct.unpack("<I", struct.pack("<f", v))[0]


def constants():
    """{name: value}: floats, as immediates of the code."""
    dt, lg = N / FS, math.log2(10)
    out = {f"NEAR_{c}": 2 ** (c / 1200) for c in (35, 60, 100, 130)}
    out |= {
        "INV255": 1 / 255, "INV_N": 1 / N, "INV_10N": 1 / (10 * N),
        "START_0": -28 * lg / 20, "START_1": -30 * lg / 20,
        "END": 10 ** (-28 / 20), "FAST": math.exp(-dt / 0.03),
        "OLD_II": math.exp(-dt / 0.02), "OLD_I": math.exp(-dt / 0.03),
        "TAIL_0": -dt * math.log2(math.e) / 0.2, "LOG50": math.log2(50),
        "HOLD_0": -3 * lg * dt / 1.5, "LOG25": math.log2(25),
        "PALM": 60 * dt / (20 / lg), "GROW_II": dt / 0.01,
        "GROW_I": dt / 0.1, "LOG40": math.log2(40), "BEND": 6 / 1200,
        "SWELL": 2 * lg / 20, "TURN": 2 * math.pi / FS,
        "PULL": 0.25 * 2 * math.pi / FS, "RATE": FS / DEC, "LIFT": LIFT,
        "CLEAR": CLEAR, "MOST": MOST,
        "WIN_C": math.cos(2 * math.pi / LONG),
        "WIN_S": math.sin(2 * math.pi / LONG), "SQRT2": 2 ** 0.5}
    return out


def data_text():
    out = ["; Generated by: python3 -B tools/sustain_plus_model.py data"
           " effects/sustain-plus/sustain_plus_data.inc",
           "; Do not edit by hand.", ""]
    out += [f"        .equ P_{n.upper()}, {i}" for i, n in enumerate(PARAMS)]
    out += [f"        .equ {n}, {v}" for n, v in (
        ("BLOCK", N), ("WINDOW", WINDOW), ("LAG_MIN", LAG_MIN),
        ("LAG_MAX", LAG_MAX), ("LONG", LONG), ("LISTEN", LISTEN),
        ("CHORD_WAIT", UNCLEAR - LISTEN), ("PARTIALS", len(PARTIALS)))]
    out += [f"        .equ K_{k}, 0x{bits(v):08X}    ; {v:.9g}"
            for k, v in constants().items()]
    out += ["", "        .data CONST_BASE"]
    for name, values in (
            ("t_sin", [math.sin(k * math.pi / 32) for k in range(64)]),
            ("t_shapes", [v for row in SHAPES for v in row]),
            ("t_partials", PARTIALS),
            ("t_turn", [2 * math.cos(2 * math.pi * f * DEC / FS)
                        for f in PARTIALS]),
            ("t_lp1", [ANTIALIAS[0][i] for i in (0, 3, 4)]),
            ("t_lp2", [ANTIALIAS[1][i] for i in (0, 3, 4)])):
        out.append(f"{name}:")
        out += ["        .float " + ", ".join(
            repr(struct.unpack("<f", struct.pack("<f", v))[0])
            for v in values[i:i + 6]) for i in range(0, len(values), 6)]
    return "\n".join(out) + "\n"


# --- Files to listen to ------------------------------------------------------

def sweep(t):
    return knobs(mode=1, amount=100, wander=10, attack=10,
                 harmonic=max(0, min(100, (t - 1.5) * 30)))


def _demo(job):
    folder, name, x, p = job
    out, _ = render(x, p)
    write_wav(os.path.join(folder, name + "_di.wav"), out)
    write_wav(os.path.join(folder, name + "_amp.wav"), amp(out))
    return name


def demo(folder):
    os.makedirs(folder, exist_ok=True)
    s = scenes()
    held = place(8, [(0.2, note(64, 7.5))])
    low = place(8, [(0.2, note(45, 7.5))])
    stopped = place(6, [(0.2, note(62, 5.5, stop=4.0))])
    solo = place(11, [(0.2, note(64, 1.4)), (1.6, note(67, 1.9, bend=lambda t:
                      0 if t < 0.3 else min(2, (t - 0.3) * 8))),
                      (3.5, note(69, 1.0)), (4.5, note(67, 1.0)),
                      (5.5, note(64, 5.2, bend=lambda t: 0.3 * math.sin(
                          2 * math.pi * 5.5 * t) if t > 1 else 0))])
    fb = knobs(mode=0, amount=75)
    su = knobs(mode=1, amount=100, harmonic=0, attack=10, wander=10)
    jobs = [("held", held, "dry", None), ("low", low, "dry", None),
            ("solo", solo, "dry", None),
            ("held", held, "feedback", fb), ("held", held, "sustain", su),
            ("held", held, "sustain_harmonic_sweep", sweep),
            ("low", low, "feedback", fb), ("low", low, "sustain", su),
            ("stopped", stopped, "feedback", fb),
            ("stopped", stopped, "sustain", su),
            ("solo", solo, "feedback", knobs(mode=0, amount=75, attack=20)),
            ("solo", solo, "sustain", su),
            ("palm_mute", s["palm_mute"][0](), "sustain", su),
            ("power_chord", s["power_chord"][0](), "feedback", fb),
            ("power_chord", s["power_chord"][0](), "sustain", su)]
    off = knobs(amount=0)
    with multiprocessing.Pool(JOBS) as pool:
        for name in pool.imap(_demo, [(folder, f"{a}_{c}", x, p or off)
                                      for a, x, c, p in jobs]):
            print(name)


def main():
    a = sys.argv[1:]
    if a == ["check"]:
        check()
    elif len(a) == 2 and a[0] == "demo":
        demo(a[1])
    elif len(a) == 2 and a[0] == "data":
        with open(a[1], "w", encoding="utf-8") as f:
            f.write(data_text())
    elif len(a) >= 3 and a[0] == "run":
        p = knobs(**{k: float(v) for k, v in (q.split("=") for q in a[3:])})
        write_wav(a[2], render(read_wav(a[1]), p)[0])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
