# Thumbnail brief: Sustain+ (guitar feedback and sustainer)

Design brief for the thumbnail of the **Sustain+** effect, a new effect of a
modified firmware for the Hotone Ampero One. It is self-contained: it can be
handed over as is. It follows `docs/thumbnails.md`, the brief of the other
custom effects.

## What has to be done

Design **one pedal thumbnail** (top view of a guitar pedal) for the Sustain+
effect. The desktop editor (Ampero Editor) shows one thumbnail per effect in
the FX1 block effect list; it must look like one more of the same family.

Thumbnails to attach with this text, as a style reference: `Leslie.png` (the
closest one: nine controls and a graphic panel, although its knobs are
placed differently), `Wave Shaper.png` and
`Asym Gate.png`, from `effects/thumbnails/280px`. Their style must be
imitated, none of them copied.

## Delivery format (mandatory)

- **PNG with a transparent background** (RGBA), in two sizes with the same
  drawing: **280 x 498 px** and **140 x 249 px**.
- File name, exactly: **`Sustain+.png`**, with the plus sign (the editor looks
  it up by the effect name).
- All the text on the pedal in **English**.

## Style (what to imitate)

- Pedal seen from above, straight on, with no perspective or tilt, filling
  the whole canvas. Metal "stompbox" enclosure with rounded corners, with a
  soft sheen and light shading at the edges, no extreme photorealism.
- Black round **knobs** with a white indicator line, each one with its **name
  underneath** in small, clear, condensed white lettering.
- A small **LED** above a round **metal footswitch**, near the bottom edge.
- The **effect name** large, in a typeface with character, with a small
  **subtitle**.
- The two **jacks** showing at the side edges, about the middle, with a small
  vertical "IN" on the right and "OUT" on the left.
- Legible at 140 px wide: few fine details, good contrast.

## The effect

- **What it does:** it makes a guitar note **last and sing**. It listens to
  the note, finds its pitch and keeps it sounding. It has two modes:
  - **I, Feedback:** the note slowly blooms into feedback, like a guitarist
    standing in front of a loud amplifier.
  - **II, Sustain:** the note is held at once and does not fade, like a
    magnetic sustainer built into the guitar.
- The player also chooses **which harmonic sings**: the same note, its octave,
  the fifth above, or higher ones.
- **Character:** a single note that grows instead of dying; warm, expressive,
  a little wild. For solos and long melodies, not for noise.
- **Name on the pedal:** "Sustain+". The **"+"** is part of the name and must
  be clearly readable; it may be the accent (another color, or glowing).
- **Subtitle:** "Feedback & Sustain".
- **Controls (8 knobs and 1 two-position switch),** in this order:
  1. **Amount**: how much effect.
  2. **Mode**: a small **switch** with the positions **I** and **II**, not a
     knob.
  3. **Harmonic**: which harmonic sings.
  4. **Attack**: how long it takes to come in.
  5. **Release**: how long it lasts after the string dies out.
  6. **Growl**: from clean to rough.
  7. **Wander**: slow drift of pitch and level.
  8. **Sens**: sensitivity.
  9. **Track**: how closely it follows bends.
- **Layout:** the same as the effect's panel in the editor, symmetrical, with
  the **Mode switch in the center** and four small knobs on each side of it:

  | Left | | Center | Right | |
  |---|---|---|---|---|
  | Amount | Harmonic | **Mode** | Attack | Release |
  | Growl | Wander | **I / II** | Sens | Track |

  The switch is vertical, about as tall as the space between the two rows of
  knobs, centered between them, with "I" at the top, "II" at the bottom and
  "Mode" underneath. The knobs are the same size, aligned in two rows and four
  columns, each one with its name.

## Suggested look

- **Color:** deep crimson or oxblood red, darker towards the bottom, with cream
  lettering and an amber or orange glow. The other custom effects already use
  teal (Asym Gate), yellow (Bazz Fuss), copper (Fuzz Factory), wood brown
  (Leslie), navy blue (Tone Bender) and purple (Wave Shaper).
- **Graphic panel** (between the name and the footswitch, on a dark
  background): **one string vibrating as a standing wave**. It starts small on
  the left and **grows** towards the right, the opposite of a note that fades,
  with one or two fainter harmonics (twice and three times as many humps)
  inside the same shape. The line glows, from amber to white.
- Alternative, if the wave is not clear at 140 px: a loop, with an arrow that
  goes from the string to a speaker and back (feedback).
- **LED:** amber or red.
- **Avoid:** a single sine or an S curve on a grid (that is the Wave Shaper),
  waves cut by a line (Asym Gate), a decaying wave (the opposite of the idea),
  flames and skulls.

## Do not use

- Logos, names or product looks of real brands of sustainers, feedback pedals
  or plug-ins. In particular, no "Sustainiac" or "EBow".
- The look of the stock pedal **Blue Sustainer**, which appears in the same
  list.

## Prompt to paste

> Design a guitar pedal thumbnail, seen from above, straight on, in the same
> style as the attached reference images (same enclosure shape, knobs, jacks,
> footswitch and light), but with its own look. Transparent background, 280 x
> 498 px, and the same drawing at 140 x 249 px. The pedal is called
> "Sustain+", subtitle "Feedback & Sustain": it makes a guitar note grow into
> singing feedback, or holds it for as long as you like. Deep crimson body,
> darker towards the bottom, cream lettering, and the "+" as a glowing amber
> accent. The controls go at the top, in a symmetrical layout: a vertical
> two-position switch in the center, marked I (up) and II (down), with its name
> "Mode" underneath, and four small equal knobs on each side, in two rows. Top
> row, from left to right: Amount, Harmonic, (switch), Attack, Release. Bottom
> row: Growl, Wander, (switch), Sens, Track. Each knob has its name underneath.
> Below the controls, the name, large. Under it, a dark panel with one glowing string that vibrates as a
> standing wave and grows from left to right, with one or two fainter
> harmonics inside. At the bottom, an amber LED and a metal footswitch. "OUT"
> on the left edge and "IN" on the right. It must be easy to read at 140 px
> wide. Original graphics only, with no real brands.

## Result

Made with Claude Design from this brief (2026-12-23): crimson above and black
below, the switch in the center, a glowing "+", and the string that grows from
left to right. Instead of the subtitle it names the two modes, "I. Feedback"
and "II. Sustain". In `effects/thumbnails/140px` and `280px`.

## Checklist

- [ ] Two PNG files with a transparent background, 280 x 498 and 140 x 249 px,
  named `Sustain+.png`.
- [ ] Nine controls with the exact names above; Mode is a switch (I / II).
- [ ] Symmetrical: the switch in the center, four knobs on each side, in the
  order of the table.
- [ ] The name reads "Sustain+", with the plus sign clearly visible.
- [ ] Same family as the reference thumbnails: top view, knobs, jacks, LED,
  footswitch.
- [ ] Different at a glance from the other custom effects and from Blue
  Sustainer.
- [ ] Original graphics, no real brands.
- [ ] Legible at 140 px wide.
