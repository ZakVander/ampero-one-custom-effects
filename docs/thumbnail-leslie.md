# Thumbnail brief: Leslie (rotary speaker)

Design brief for the thumbnail of the **Leslie** effect, a new effect of a
modified firmware for the Hotone Ampero One. It is self-contained: it can be
handed over as is. It follows `docs/thumbnails.md`, the brief of the other
custom effects.

## What has to be done

Design **one pedal thumbnail** (top view of a guitar pedal) for the Leslie
effect. The desktop editor (Ampero Editor) shows one thumbnail per effect in
the FX3 block effect list; it must look as if it came from the factory, next
to the stock thumbnails.

Stock thumbnails are provided with this text as a style reference (for
example Revolver, Twirl P, Dirty Octa, Squeezer, Screamood, Green Drive).
Their style must be imitated, none of them copied.

## Delivery format (mandatory)

- **PNG with a transparent background** (RGBA), **140 px wide** and
  **between 245 and 250 px tall** (like the stock ones), plus a double-size
  version (280 px wide) in case it needs touching up.
- File name, exactly: **`Leslie.png`** (the editor looks it up by the effect
  name).
- All the text on the pedal in **English**.

## Style of the stock thumbnails (what to imitate)

- Pedal seen from above, straight on, with no perspective or tilt, filling
  the whole canvas. Aluminum "stompbox" enclosure with rounded corners, a
  flat or metallic paint color, with a soft, subtle sheen (light shading at
  the edges, no extreme photorealism or heavy textures).
- Black **knobs** (chrome/silver on some models) with a white indicator
  line, pointing roughly at noon or slightly left; each one with its **name
  underneath** in small, clear lettering.
- A small **LED** above the footswitch or between the knobs.
- Round **metal footswitch** near the bottom edge, sometimes inside a dark
  area or plate.
- The **effect name** large in the center, in a typeface with character,
  sometimes on a plate or label, with a small **subtitle** with the effect
  type.
- Small "IN" text on the right and "OUT" on the left at the side edges (the
  jacks).
- Legible at a small size: few fine details, good contrast between text and
  paint.

## The effect

- **What it does:** a **rotary speaker** simulation. In the real thing, a
  cabinet (usually wooden) holds a spinning **horn** for the highs and a
  spinning **drum** for the lows; the sound swirls and moves from side to
  side. Slow, it gives a soft "chorale"; fast, a throbbing tremolo, and the
  change between the two speeds is gradual (the rotors speed up and slow
  down). Classic on organ, also used on guitar. It works in **stereo**.
- **Name on the pedal:** "Leslie" (that is the effect's name in the editor
  and on the pedal). "Leslie" is also the name of a real brand of rotary
  cabinets: **do not use its logo, its script lettering or the look of its
  real products**; design original graphics that evoke the idea of a
  rotating speaker.
- **Subtitle:** "Rotary Speaker" (or "Rotary").
- **Controls (9 knobs, no switches),** in this order:
  1. **Speed**: rotation speed (0 stopped, slow, fast).
  2. **Ramp**: how long the rotors take to speed up and slow down.
  3. **Balance**: drum (lows) to horn (highs).
  4. **Depth**: amount of swirl.
  5. **Drive**: overdrive of the cabinet's amplifier.
  6. **Level**: output level.
  7. **Width**: stereo width.
  8. **Mix**: dry to effect.
  9. **Tone**: darker or brighter horn.
- **Layout:** nine knobs do not fit at the normal size. Two options, the
  designer's choice:
  - all nine small knobs, 5 on top and 4 below (the editor's own panel uses
    that layout), with very short, legible labels; or
  - only the three main ones (**Speed**, **Depth**, **Mix**) as normal
    knobs, like other stock thumbnails that show fewer controls than the
    effect has.
- **Suggestion:**
  - Evoke a vintage rotary cabinet: warm **wood** or walnut brown paint (or
    cream with wood accents), a **louvered grille** (horizontal slats) and
    a small graphic of the **spinning horn** (a double horn on a pivot, with
    curved motion arrows or circles around it).
  - The LED could be amber, like an old amplifier pilot light.
  - It must be clearly different from **Revolver** (the stock FX3 rotary /
    univibe-style effect: black and gray, three knobs and a switch) and
    from the other stock thumbnails.

## Result

Made with Claude Design from this brief (2026-12-21): walnut body, the nine
knobs (5 on top and 4 below), "Leslie" on a cream plate, a louvered grille
with the spinning horn and an amber LED. In `effects/thumbnails/140px` and
`280px`. (A first placeholder, a simple SVG, was replaced.)

## Checklist

- [ ] One PNG with a transparent background, 140 px wide and 245–250 px tall
  (plus a 280 px wide version), named `Leslie.png`.
- [ ] Controls with the exact names above, in English.
- [ ] Style consistent with the stock reference thumbnails: top view, knobs,
  LED, footswitch, large name, IN/OUT on the sides.
- [ ] Original graphics: no logos, lettering or real graphics from Leslie,
  Hammond or other brands.
- [ ] Distinguishable from Revolver and the other stock thumbnails.
- [ ] Legible at a small size.
