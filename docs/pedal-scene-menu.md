# Study: the scene settings on the pedal's own screen

Asked by the user (2026-12-20): set up the scenes of the loaded patch from
the pedal, without the page: scenes in use, the audio of each one, times,
volumes, filters, balance, mono. Loading audio files stays on the page.
Entry point: a new icon on the GLOBAL screen. Read in the official V3.1
firmware (`fwtool.py extract`); nothing tried on the pedal yet.

## The screens of the firmware

- A table of 15 screens in the SDRAM, four arrays of 15 function pointers:
  update `0x80000014`, enter `0x80000060`, exit `0x8000009C`, event
  `0x800000D8`. The screen in use is `STATE + 0x538` (1 is the home screen).
- `FUN_0002b92c(n)` goes to screen `n`: `n < 15`, the four pointers of `n` not
  null; it calls the exit of the screen in use and the enter of `n`.
- **Slots 12 and 14 are empty** (four null pointers), and nothing calls
  `FUN_0002b92c` with 12 or 14: a screen of ours can go there.
- Each screen makes its window with `FUN_00011a64(widgets, count, handler,
  parent, ...)`. A widget is 28 bytes: create function, name, id (16 bits),
  x, y, width, height (16 bits each), ... The display is 800 x 480.

| Screen | Enter | Widgets | Handler |
|---|---|---|---|
| 1 home | `0x22F09` | `0x80000510`, 37 | `0x47DA1` |
| 3 SAVE | `0x28C81` | `0x800010B4`, 40 | `0x44A05` |
| 8 GLOBAL | `0x1A0BD` | `0x80001D3C`, 24 | `0x46FAD` |

## The GLOBAL screen (8)

- Ten buttons of 153 x 124, ids `0x802` to `0x80B`, in two rows of five
  (y 92 and 228; x 10, 167, 324, 480, 637). "< BACK" is `0x801`; `0x80C` and
  `0x80D` are the arrows below.
- On creation (message `0x1D`, at `0x470AC`) buttons `0x802`-`0x809` get an
  image from the 8 pointers at `0x20005CD0` (`0x20005CA4 + 0x2C`) and a text
  (`FUN_0001f110`, texts `0x95`-`0x98` and `0x9A`-`0x9D`). **`0x80A` and `0x80B`
  are hidden** (`FUN_0003378c`, at `0x47146` and `0x47154`): the two free
  places the user sees.
- A click (message `0x26`, `0x472D2`) goes through a table by id: every button
  from `0x802` to `0x80B` stores `id - 0x802` as the chosen item at
  `0x20005CA4`. Items 0-5 show their settings in the same screen; 6 and 7
  open other screens. Items 8 and 9 have no code: they are only hidden.
- The icons are 153 x 124 (two of 152), 16 bits per pixel, compressed: a
  header of 20 bytes (width, height, bytes per row, bits per pixel, data,
  0, decoder `0x80488A34`). The format of the data is still to be read.

## How it could be done

1. In the creation of GLOBAL, after it, show `0x80A` with an icon and the text
   "SCENES" instead of hiding it.
2. A click on `0x80A` calls `FUN_0002b92c(12)`.
3. Screen 12, in `scenes.bin`: its four functions in the table, and its own
   widgets, made with the firmware's create functions (buttons, texts, the
   row of three knobs below as in GLOBAL). It works on the loaded patch, and
   "< BACK" goes back to GLOBAL.
4. What it changes is stored as "Store in the pedal" (then "Guardar en la pedalera") does now
   (`config_t`, same code), so the page and the pedal agree.

Open questions: the format of the icons (or use one of the firmware's to
start); the touch and the encoder in a screen of ours; whether a factory
patch should show the icon disabled.

## Decided with the user (2026-12-20)

- Changes are stored with a STORE button (top right, lit when there is
  something to store). BACK with changes asks: STORE, DISCARD or CANCEL.
- The screens take the colours of the theme chosen on the pedal (GLOBAL,
  Display, COLOR), read when drawn (`FUN_0002b844`).
- "COPY FROM..." in each scene and "REMOVE ALL" in the list of scenes, both
  after a question, as on the page.
- In scene 0 the MENU/VALUE encoder does again what it does without scenes
  (version 31, ready in the code), delivered with these screens.
- A preview of each screen is drawn before flashing: `work/preview/screens.py`
  (not in the repository; it reads the icons, fonts and colours from the
  official firmware).

## How it is done (version 31)

Code: `arm/scenes/ui.c`, included at the end of `scenes.c`; the icon is
`arm/scenes/icon.h`, written by `make_icon.py` (RGB 565 in runs, as the
firmware's icons). Installed by `tools/arm_scenes.py`:

- `VECTORS`: the literal of GLOBAL's handler (`0x1A1A4`, was `0x46FAD`) goes to
  `scenes_global`, which sets up `0x80A` as the other icons (bitmap, text,
  skin `0x3A899` with `FUN_000062ec`) and turns its click into a request; the
  update of GLOBAL (`0x80000034`) goes to `scenes_global_update`, which opens
  screen 12 there, outside the handler. The four words of screen 12 (update,
  enter, exit, event), 0 in the firmware, go to `scenes_ui_*`.
- `SHOWN`: the two calls that hid `0x80A` (`0x47150` on opening, `0x1962E` in
  the update, when it writes its texts again) become `nop.w`. Showing it again
  after them is not enough: the update paints in between, and the first
  touch after coming back to GLOBAL went to a hidden button.
- Screen 12 is one emWin window that draws everything itself (`WM_PAINT`):
  `GUI_SetColor 0x13B26`, `GUI_FillRect 0x12648`, `GUI_FillRoundedRect
  0x126A0`, `GUI_SetFont 0x13B60`, `GUI_SetTextMode 0x13DBC`,
  `GUI_DispStringInRect 0x11F50` (alignment 14: centred both ways),
  `WM_InvalidateWindow 0x338D0`, `GUI_Exec 0x125B8`. Touches arrive as in GLOBAL
  (`FUN_0002dc60` keeps the state at `0x20013ECC`); the update compares it with
  the last one and acts on release over the same place.
- On leaving, `GUI_EndDialog` (`0x12594`) only marks the window; `GUI_Exec`
  right after removes it, or it would take the next screen's first touch.
- Not what they seemed: `0x33DB4` is `WM_SetFocus` and `0x33778` asks for the
  focus; `WM_ShowWindow` is `0x340FA`.
- STORE writes `config_t` as the page does, after the same tidying as
  `unpack_config` + `pack` (whole values, cutoffs), and reads it again as op 6;
  COPY FROM and REMOVE ALL do what `copy_effects` and `set_config(None)` do.

Tests: `PedalMenu` in `tools/tests/test_arm_scenes.py`, with the firmware's GUI
in the emulator (`Pedal.gui()`, three calls of `main()`): the same choices made
by touch and encoder and through the page give the same 2048 bytes; also COPY
FROM, REMOVE ALL, the questions and factory patches. `Pedal.png()` writes what
the LCD shows.


## The SEQUENCES tab (version 36)

`V_SEQUENCES` is the list of scenes with another meaning: the tabs are in
the header. A touch on a scene chooses the first of a new sequence, and the
next one the last; those that cannot be chosen are dim. Touching a sequence
chooses it, for **REMOVE** (one); **ALL** removes them all. Nothing is
stored until STORE, as in the rest of the screen. In the screen of a scene that
is in a sequence, AUDIO skips "none" and TIMES stops at 1; SCENE ON/OFF asks.

## The FS TARGET tab (version 40)

`V_PICK` lists the scenes with the blocks of FS4 and FS5: by name up to three,
"n blocks" for more, "ALL" for nine. A touch opens a scene (`V_TARGETS`), if it
is on, with nine blocks for each footswitch; a touch on a block chooses it or
takes it away, and BACK returns to the list. Nothing is stored until STORE.
