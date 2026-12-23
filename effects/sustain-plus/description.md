# Sustain+ (guitar feedback and sustainer)

An FX1 effect, in place of Fast Gate (FX1 10; FX2 and NR keep theirs). Build
option `--sustain-plus` (firmware and editor). It finds the note that is
played and keeps up to six oscillators on its harmonics, locked in phase to
the guitar, under the dry signal. **Status: works on the
pedal, still on trial. Twice, with an earlier build, the pedal went silent after
some minutes until a patch was loaded again. The cause was not found; since the
guards against broken samples, endless tails and too much level were added it
has not happened in more than 10 minutes of playing, in another patch.**

It is meant for single notes and has to go before any distortion or amp (a
fuzz fits in FX2). With chords it follows the strongest partial.

## Controls

| Control | What it does | Default |
|---|---|---|
| Amount | Level of the feedback (mode I), or how much of the note is held (mode II) | 70 |
| Mode | I: feedback that grows, as in front of an amp. II: sustain, at once, like a magnetic sustainer | I |
| Harmonic | 0 the same note, 25 the note with its first harmonics, 50 the octave, 75 octave and fifth, 100 higher harmonics; in between they blend | 25 |
| Attack | Time to come in: 0.1 to 4 s in mode I, 10 to 500 ms in mode II | 35 |
| Release | How long it lasts after the string dies out. Stopping the string with the hand cuts it, except at the top (from about 98) in mode II: there it holds until the next note | 55 |
| Growl | Asymmetric soft clipping of the oscillators | 25 |
| Wander | Slow random drift of pitch and level | 20 |
| Sens | How soft a note can be and still start it | 50 |
| Track | How closely it follows bends and vibrato | 70 |

In mode I the notes below about 214 Hz answer one or two octaves up.

## Files

- `tools/sustain_plus_model.py`: the reference model (class `SustainPlus`),
  its measurements (`check`), demo WAVs (`demo FOLDER`), a renderer (`run`)
  and the constants of the DSP code (`data`).
- `sustain_plus_fx1.asm` and `sustain_plus_data.inc` (generated): the module.
- `tools/sharc_fast.py`: simulator that translates the module to C, to run
  whole recordings and estimate the cycles.
- `tools/tests/test_sustain_plus_asm.py`: compares the module with the model.

## How it works

1. **Pitch.** Low-pass at 2 kHz, one of every four samples, and the normalized
   square difference of McLeod and Wyvill (2005): 256 samples against 163
   lags. The correlations are spread over four blocks of 64 samples, two lags
   per pass, so that each product costs one cycle.
2. **Chords** have no clear pitch: 134 ms after the attack, a DFT at 41
   semitones of the last 93 ms, two per block.
3. **The note.** Level, attacks and hysteresis decide when a note starts,
   goes on, or ends (a hand, or a string that dies out). Two voices cross-fade
   when it changes.
4. **The voice.** Six complex oscillators, pulled in phase by the guitar while
   its pitch is clear; their mix goes through Growl and a DC blocker.

## Cost

In the simulator, with the pipeline stalls of the manual: about 380 cycles per
sample on average and 640 in the worst block (some 5900 are free with a
typical chain, `effects/cpu-load/description.md`). Module: 1400 instructions;
data 2 (0xC0000) holds the constants, the state and 3072 samples.

With a 40 s guitar recording the module finds the same notes as the model, at
the same blocks. The dry signal has no latency; a note is recognized 30 to 53
ms after the attack.

## Sources

The general loop (an amplifier, a string that lets some harmonics through,
pitch detection of the input) is that of patent US 7572972 (Softube,
expired). No code of other effects is used.
