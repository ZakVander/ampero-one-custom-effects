# Effect thumbnails for the Ampero Editor (Hotone Ampero One custom firmware)

Design brief used to produce the thumbnails in `effects/thumbnails/`.

## What has to be done

Design **6 pedal thumbnails** (top view of a guitar pedal) for the new
effects of a modified firmware for the Hotone Ampero One. The desktop editor
(Ampero Editor) shows one thumbnail per effect in the FX block effect list;
the thumbnails of the new effects must look as if they came from the
factory.

Stock thumbnails are provided with this text as a style reference (for
example Bend Fuzz, Face Fuzz, Screamood, Squeezer, Custom Gate, Green
Drive). Their style must be imitated, none of them copied.

## Delivery format (mandatory)

- **PNG with a transparent background** (RGBA), **140 px wide** and
  **between 245 and 250 px tall** (like the stock ones). In addition to the
  thumbnails at that size, a double-size version (280 px wide) should be
  delivered in case they need touching up.
- The editor looks the image up by the **exact effect name**: the files
  must be named exactly:
  - `Asym Gate.png`
  - `Wave Shaper.png`
  - `Bazz Fuss.png`
  - `Fuzz Factory.png`
  - `Tone Bender.png`
  - `Tone Bender 4x.png`
- A single image per effect (the same one is copied to the editor's FX1 and
  FX2 folders).

## Style of the stock thumbnails (what to imitate)

- Pedal seen from above, straight on, with no perspective or tilt, filling
  the whole canvas. Aluminum "stompbox" enclosure with rounded corners, a
  flat or metallic paint color, with a soft, subtle sheen (light shading at
  the edges, no extreme photorealism or heavy textures).
- Black **knobs** (chrome/silver on some models) with a white indicator
  line, all pointing roughly at noon or slightly left; each one with its
  **name underneath** in small, clear, legible lettering.
- Small metal **toggle switches** with their name underneath, like Fat and
  Air on Screamood.
- A small **LED** (red, yellow or green) above the footswitch or between
  the knobs.
- Round **metal footswitch** near the bottom edge; on some pedals it sits
  inside a dark area (like Bend Fuzz's black triangle or Custom Gate's gray
  plate).
- The **effect name** large in the center, in a typeface with character
  (heavy italic, comic style, heavy sans serif, etc.), sometimes on a plate
  or label, and sometimes a small **subtitle** with the effect type
  ("Overdrive", "Compressor", "Noise Gate").
- Small "IN" text on the right and "OUT" on the left at the side edges (the
  jacks), as in the references.
- All the text on the pedal in **English**.
- The stock effects that imitate well-known pedals use **similar names and
  their own design** (Bend Fuzz, Face Fuzz): they evoke the type of pedal
  (shape, color, layout) **without copying logos, brand typefaces or the
  real graphics** of any manufacturer. Do the same here: the names are the
  ones given, but the graphics must be original.
- Each pedal must be distinguishable at a glance from the others and from
  the stock ones: its own color and a layout suited to its number of
  controls.
- It must read well at a small size: few fine details, good contrast between
  text and paint.

## The effects

For each one: what it does, what it is based on, the exact controls (with
the name as printed on the pedal) and a design suggestion. The color and
shape suggestions are guidelines: they can be changed if the result is
better, as long as the pedals stay different from each other.

### 1. Asym Gate

- **What it does:** an **asymmetric** noise gate, an original effect that
  does not imitate any pedal. Each half of the wave (positive and negative)
  has its own threshold, and everything between the two thresholds is
  removed. More than a regular gate, it is meant for sputtery, rectified and
  octave-up sounds.
- **Controls (3 knobs + 2 switches):**
  - Knobs: **Upper** (threshold of the positive half), **Lower** (threshold
    of the negative half), **Pre-LP** (low-pass filter before the
    thresholds).
  - Switches: **Octave up** (inverts the negative half: octave up),
    **Aggressive** (lets what exceeds the threshold through at full level,
    harsher).
- **Layout:** like Screamood: 3 knobs in a row at the top and the 2
  switches below.
- **Suggestion:** subtitle "Asymmetric Gate" or "Noise Gate". The asymmetry
  can show up in the graphics (for example, a detail split into two
  different halves, or a wave clipped at the top and bottom at different
  heights). Suggested color: graphite gray or dark petrol blue, with details
  in a bright color.

### 2. Wave Shaper

- **What it does:** **waveshaping** distortion, an original effect. Each
  sample of the signal goes through a smooth curve (a degree-4 polynomial)
  defined by five points: the output for inputs −1, −0.5, 0, +0.5 and +1. By
  default the curve is a straight line and the sound does not change; moving
  the points gives saturation, folding and asymmetric distortion.
- **Controls (7 knobs):** **Tap -1**, **Tap -0.5**, **Tap 0**,
  **Tap +0.5**, **Tap +1** (the output of each of the five curve points),
  **Gain** (input gain) and **Pre-LP** (low-pass filter before the curve).
- **Layout:** like Squeezer (7 knobs): 4 knobs at the top and 3 below; in
  the editor they go in that order (Tap -1, Tap -0.5, Tap 0, Tap +0.5 on
  top; Tap +1, Gain, Pre-LP below).
- **Suggestion:** a "lab" or synthesizer look: a small drawing of an
  S-shaped transfer curve or a deformed wave. Subtitle "Waveshaper".
  Suggested color: metallic violet or dark purple.

### 3. Bazz Fuss

- **What it does:** single-transistor fuzz, a model of Home Brew
  Electronics' **Bazz Fuss** circuit (a very well-known DIY pedal: one
  transistor with a diode from collector to base). Harsh, saturated fuzz
  sound.
- **Controls (2 knobs + 2 switches):**
  - Knobs: **Gain** (input gain), **Volume** (output level).
  - Switches: **R1** (collector resistor: 10k or 100k, changes the character
    of the fuzz) and **Transistor** (chooses the transistor: MPSA13
    Darlington or 2N3904).
- **Layout:** 2 knobs at the top and the 2 switches below (like Screamood,
  but with two knobs).
- **Suggestion:** a simple, rugged homemade pedal (DIY aesthetic). Subtitle
  "Fuzz". Suggested color: orange or mustard yellow.

### 4. Fuzz Factory

- **What it does:** **five-knob** germanium fuzz with gating, compression
  and **self-oscillation** (squeals and tones that fire off on their own),
  in the style of the classic five-knob fuzz of the 90s. Hybrid model fitted
  to a circuit simulation.
- **Controls (5 knobs):** **Drive** (amount of fuzz), **Volume** (level),
  **Gate** (cuts the tail and the squeals), **Comp** (softer, compressed
  fuzz) and **Stab** (stability: to the right the fuzz is stable; toward the
  left it squeals and oscillates).
- **Layout:** 5 knobs: 3 on top and 2 below, or all 5 in a wide row if they
  fit.
- **Suggestion:** "boutique" pedal aesthetic with hand-drawn graphics
  (factory, gears, sparks or a wave going out of control), but original.
  Subtitle "Germanium Fuzz". Suggested color: petrol green or copper.

### 5. Tone Bender

- **What it does:** circuit model of the **three-knob** germanium fuzz of
  the **Tone Bender MK III** type (Sola Sound, 60s): a Darlington first
  stage feeding a leaky germanium transistor, with a tone control that goes
  from bass to treble. Warm, thick, vintage fuzz.
- **Controls (3 knobs):** **Tone** (bass on the left to treble on the
  right), **Volume** (output level; silent at 0) and **Fuzz** (amount of
  fuzz).
- **Layout:** 3 knobs in a row (like Green Drive).
- **Suggestion:** 60s British aesthetic: hammered gray, gold or silver
  paint, "chicken head" or Bakelite knobs and retro lettering. Subtitle
  "MK III Fuzz" or "Germanium Fuzz". Without copying the original pedal's
  graphics.

### 6. Tone Bender 4x

- **What it does:** the **lightweight version** of the Tone Bender: the
  same circuit and the same knobs, computed with 4x oversampling and tables
  instead of 8x, with 40 % less processor use. It sounds practically the
  same. It exists so it can be used in long effect chains and compared with
  the original.
- **Controls (3 knobs):** **Tone**, **Volume**, **Fuzz** (same as the Tone
  Bender).
- **Layout:** same as the Tone Bender.
- **Suggestion:** the same design as the Tone Bender (it should be clear it
  is the same family) with one clear difference: another paint color (for
  example, if the Tone Bender is hammered gray, this one in black or dark
  blue) and a visible "4x" or "Lite" badge next to the name.

## Controls summary

| File | Knobs | Switches |
|---|---|---|
| `Asym Gate.png` | Upper, Lower, Pre-LP | Octave up, Aggressive |
| `Wave Shaper.png` | Tap -1, Tap -0.5, Tap 0, Tap +0.5, Tap +1, Gain, Pre-LP | – |
| `Bazz Fuss.png` | Gain, Volume | R1, Transistor |
| `Fuzz Factory.png` | Drive, Volume, Gate, Comp, Stab | – |
| `Tone Bender.png` | Tone, Volume, Fuzz | – |
| `Tone Bender 4x.png` | Tone, Volume, Fuzz | – |

## Checklist

- [ ] 6 PNGs with a transparent background, 140 px wide and 245–250 px tall
  (plus a 280 px wide version).
- [ ] Exact file names (with capitals and spaces).
- [ ] Controls with the exact names from the table, in English.
- [ ] Style consistent with the stock reference thumbnails: top view, knobs,
  LED, footswitch, large name, IN/OUT on the sides.
- [ ] Original graphics: no logos or real graphics from other brands.
- [ ] Each pedal is distinguishable from the others and from the stock ones.
- [ ] Legible at a small size.
