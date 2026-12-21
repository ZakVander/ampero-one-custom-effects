# Leslie (rotary speaker)

A rotary speaker for the stereo FX3 block, in place of Dirty Octa (FX3 28).
Build option `--leslie` (firmware and editor). A horn for the highs and a
drum for the lows spin: the sound swirls (Doppler and the horn's radiation
pattern) and moves from side to side (two microphones, x0 left and x1
right).

It is a simplified port of setBfree's rotary speaker (b_whirl, GPLv2+; the
JSFX "Dizzy" is a port of it), **made for a guitar that already went
through an amp and a cabinet**: stopped, it sounds like the input. b_whirl
models the whole cabinet for an organ, and on the pedal it sounded like
"the amp inside a box" (stopped: +6 dB at 60 Hz, −13 dB at 800 Hz, −21 dB
at 8 kHz; Dizzy does the same). Here the crossover sums to the input
(drum: low-pass 800 Hz; horn: the rest, no cabinet filters), the
reflections are softer and the drum's paths have the horn's delays; stopped
it stays within a few dB from 60 Hz to 12 kHz.

## Controls

| Control | What it does | Default |
|---|---|---|
| Speed | Rotation: 0 stopped, about 25 slow (40 rpm, chorale), about 85 fast (423 rpm, tremolo), 100 a bit faster | 25 |
| Ramp | Time to speed up and slow down: left almost instant, middle like a real cabinet (horn 0.16/0.32 s, drum 4.1/1.4 s), right very slow | 50 |
| Balance | Drum (left) to horn (right); both at full in the middle | 50 |
| Depth | Amount of swirl (blends the pattern and the distances with their mean) | 60 |
| Drive | Soft clipping before it all, like the cabinet's amplifier | 20 |
| Level | Output level | 50 |
| Width | Stereo width (0 = mono) | 100 |
| Mix | Dry to effect | 100 |
| Tone | Tilt of the horn: darker or brighter | 50 |

Speed is meant for the expression pedal or for scenes: a parameter change
never restarts the effect, so the rotors ramp from one speed to the other.

## Files

- `tools/leslie_model.py`: the reference model (class `Leslie`), the demo
  WAVs (`demo FOLDER`) and the data of the DSP code (`data`).
- `leslie_fx3.asm` and `leslie_data.inc` (generated): the SHARC module. It
  follows the model's order of operations; `tools/tests/test_leslie_asm.py`
  compares them in the simulator (difference about 1e-5) and checks the
  stopped response. About 1220 instructions per sample; a change of Depth
  rebuilds the tables in that block (about 52,000 instructions once).
- Memory: code at 0xB1570, constants, state, the tables of the current
  Depth and four 512-sample output buffers in data 2 (0xC5000), the
  constant tables in SDRAM (0x886000).

## Firmware

- SHARC: the module (16,844 bytes) does not fit in Dirty Octa's place
  (9,748) and FX3 has no Sound Clones: `sharc_patch.relocate` puts it in
  the space freed in FX2 (`hosts={"FX3": "FX2"}`); only its table entry
  says where it is.
- ARM (`arm_slots.Fx3Effect`): parameter count 3 → 9, names (FX3 case of
  GetParaName at 0x17718), default values, effect name (FX3 case at
  0x15DB4). GetParaMaxVal already gives 100 for the nine and there are no
  links (checked by emulating the pedal's functions).
- Editor (`editor_xml.py --leslie`): nine 52 px knobs, laid out like Dual
  Eko, the help text and the thumbnail (`effects/thumbnails/`, made with
  Claude Design from `docs/thumbnail-leslie.md`).
