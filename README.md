# Ampero One Custom Effects

Tools, documentation and example effects for building custom firmware for
the **Hotone Ampero One** guitar multi-effects pedal: your own DSP effects
running next to the stock ones, with their names and knobs on the pedal's
display and in the Ampero Editor.

The repository contains everything needed to go from an idea to a sound on
the pedal: an assembler, simulator and patcher for the pedal's SHARC DSP,
patches for its ARM controller, a firmware builder that applies everything
to the official firmware, an adapter for the desktop editor, reference
models in Python and SPICE, and a test suite that checks every step bit for
bit before anything is flashed.

> **Disclaimer.** This is an independent project, not affiliated with or
> endorsed by Hotone; "Hotone" and "Ampero" are trademarks of their owners.
> This repository contains **no Hotone files**: the tools patch the official
> V3.1 firmware, which you must obtain from Hotone yourself. Flashing
> modified firmware can leave the pedal unusable and may void the warranty:
> do it at your own risk. The software is provided without warranty (see
> `LICENSE`).

## Contents

- [What the firmware adds](#what-the-firmware-adds)
- [How it works](#how-it-works)
- [Getting started](#getting-started)
- [Scene mode with audio](#scene-mode-with-audio)
- [Writing your own effect](#writing-your-own-effect)
- [Repository layout](#repository-layout)
- [Tests](#tests)
- [Documentation index](#documentation-index)
- [Status and known limitations](#status-and-known-limitations)
- [Contributing](#contributing)

## What the firmware adds

All modifications were tested on the pedal, on top of the official V3.1
firmware. Each custom effect takes the slot of a stock effect in both FX1
and FX2; every other stock effect, including Screamood and the five Sound
Clone slots, is left as shipped.

| Effect | What it does | Replaces | Build option | Documentation |
|---|---|---|---|---|
| **Asym Gate** | Asymmetric noise gate: separate thresholds for the positive and negative half of the wave, with an *Octave up* switch (full-wave rectification) and an *Aggressive* switch | Custom Gate | default | `effects/asym-gate/description.md` |
| **Wave Shaper** | Waveshaping distortion: a degree-4 curve through 5 adjustable points, plus Gain and a pre-filter | Behemoth M | default | `effects/wave-shaper/description.md` |
| **Bazz Fuss** | Circuit model of the classic single-transistor DIY fuzz, with switches for the collector resistor and the transistor (MPSA13 / 2N3904) | Smart Gate | `--bazz` | `effects/bazz-fuss/model.md` |
| **Fuzz Factory** | Five-knob germanium fuzz with gating, compression and self-oscillation (hybrid model fitted to a SPICE simulation) | Basshammer 1 | `--fuzz` | `effects/fuzz-factory/description.md` |
| **Tone Bender** | Circuit model of the three-knob Tone Bender MK III germanium fuzz | Basshammer 2 | `--tone-bender` | `effects/tone-bender-4x/model.md` |
| **Leslie** | Rotary speaker in the stereo FX3 block (horn and drum, speed ramps for the expression pedal or scenes), made for a guitar that already has an amp: stopped, it sounds like the input | Dirty Octa (FX3) | `--leslie` | `effects/leslie/description.md` |
| **Sustain+** | Guitar feedback and sustainer for single notes: it finds the note and keeps it sounding on the harmonic you choose. On trial on the pedal | Fast Gate (FX1 only) | `--sustain-plus` | `effects/sustain-plus/description.md` |
| Pedal (whammy) | The internal expression pedal reports changes of 4 counts instead of 16 and confirms them 4 times faster: Classic PS (the whammy-type effect) moves more smoothly and with less latency, without jitter when the pedal is still | — | default | `docs/arm-analysis.md`, `docs/pedal-confirm-counter.md` |
| Scene mode | Up to 16 scenes per patch, each with its own effect settings and an audio file that plays along, changed with the CTRL footswitch and without a computer ([more](#scene-mode-with-audio)) | — | `--scenes` | `docs/scenes.md` |

**The noise gates are still available.** Asym Gate and Bazz Fuss replace
Custom Gate and Smart Gate only in the FX1 and FX2 blocks. The NR (noise
reduction) block is not touched: Custom Gate and Smart Gate are still there,
with their stock names and behavior, on the pedal and in the editor.

The heavier effects (Bazz Fuss, Fuzz Factory, Tone Bender) cost about
1800-2000 DSP cycles per sample each. With a typical chain (amp, cabinet,
reverb) about 5900 cycles per sample are free, so two of them plus other
demanding effects can overload the pedal; the editor help text warns about
this.

The latest tested build and its fingerprint (SHA-256 and checksum) are in
`firmware/LATEST_VERSION.md`; a test checks that it stays up to date.

## How it works

The Ampero One has two processors, and the official firmware file
(`Ampero One_firmware_V3.1.bin`) carries code for both:

| Section | Contents |
|---|---|
| 1. ARM | Application for an NXP i.MX RT (Cortex-M7): user interface, presets, pedal reading, parameter tables, communication with the DSP and the editor |
| 2. SHARC | Code for an Analog Devices SHARC DSP: a base program plus a library of one module per effect and per chain block (346 modules) |
| 3. Models | Amplifier and cabinet data |
| 4. Presets | Factory presets and settings |

The file's integrity check is just an 8-bit sum stored at byte `0x0E`; the
SHARC library has its own 32-bit sum, which the DSP checks at boot. The
bootloader is not part of the file, so the pedal can always be reflashed
with the official firmware (see `docs/recovery.md`). The full format is in
`docs/firmware-format.md`.

A custom effect touches three places:

1. **SHARC module.** Each effect is an Analog Devices `.ldr` boot image
   linked for the memory windows of its chain block (FX1 or FX2). The
   project's assembler (`tools/sharc_asm.py`) builds the module from source
   and `tools/sharc_patch.py` writes it into the library. The custom modules
   are larger than the stock ones they replace, so `sharc_patch.relocate`
   puts them in the space freed by the Sound Clone modules (the five Sound
   Clone modules of each block are byte-identical, so slots 2-5 can share
   the bytes of slot 1 and keep working exactly the same). Both sums are
   recomputed.
2. **ARM tables.** `tools/arm_slots.py` patches the effect name, the number
   of parameters, their names, default values and ranges (including on/off
   switches), so that the display shows the new effect. Where the tables
   are compressed, small Thumb routines divert the lookup instead. Every
   patch first checks that the bytes it changes are the V3.1 ones, and the
   Ghidra emulation scripts verify that nothing else changes.
3. **Ampero Editor.** The desktop editor reads effect names, knobs, help
   text and images from XML files in its installation folder.
   `tools/editor_xml.py` generates modified copies of those files.

The research behind all this, including how the module contract, buffer
layout and parameter scaling were found and confirmed on the device, is
documented in `docs/custom-effects.md`.

## Getting started

### Requirements

- **Python 3.9 or newer** (standard library only, nothing to install with
  pip) for building the firmware, the editor files and running most tests.
- Optional: **numpy** and **ngspice** to regenerate the circuit references
  and fits; **Ghidra** to run the ARM emulation scripts; **GNU Octave** for
  the original prototypes (`.m` files).
- The official **Ampero One firmware V3.1** from Hotone. The SHA-256 of the
  expected file is listed in `firmware/LATEST_VERSION.md`.
- For flashing: the **Ampero Editor** on a **real Windows PC**; from Wine or
  from a virtual machine with USB redirection it hangs (see
  `docs/recovery.md`). On Linux, `tools/flash.py` flashes without the editor
  window ([how](#install-it)). The macOS version of the editor has not been
  tested.

### Build the firmware, step by step

No programming knowledge is needed; it takes a few minutes.

1. **Install Python** 3.9 or newer from <https://www.python.org/downloads/>.
   On Windows, tick *Add python.exe to PATH* in the installer.
2. **Download this repository**: on GitHub, *Code* > *Download ZIP*, and
   unzip it (or `git clone` it).
3. **Get the official firmware** `Ampero One_firmware_V3.1.bin` from
   Hotone's Ampero One download page. Only V3.1 is supported. Copy it
   into the repository folder (the one with this README).
4. **Open a terminal in that folder**: on Windows, open the folder in
   Explorer, type `cmd` in the address bar and press Enter; on macOS or
   Linux, open a terminal and `cd` into it.
5. **Run the build** (all the effects, without the scene mode):

   Windows:
   ```bat
   py -B tools\build_firmware.py "Ampero One_firmware_V3.1.bin" -o work\patched\ampero_cfw.bin --bazz --fuzz --tone-bender --leslie
   ```
   macOS / Linux:
   ```bash
   python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
       -o work/patched/ampero_cfw.bin --bazz --fuzz --tone-bender --leslie
   ```

   The script first checks that the input is exactly the official V3.1
   file (by its SHA-256) and stops with a clear message if it is not. The
   result is `work/patched/ampero_cfw.bin`.
6. **Optional: check the result.** Its SHA-256 must be the *Firmware
   SHA-256 without `--scenes`* in `firmware/LATEST_VERSION.md`:
   `certutil -hashfile work\patched\ampero_cfw.bin SHA256` on Windows,
   `sha256sum work/patched/ampero_cfw.bin` on Linux,
   `shasum -a 256 work/patched/ampero_cfw.bin` on macOS.

Without options you get the pedal change, the Asym Gate and the Wave
Shaper; `--bazz`, `--fuzz` and `--tone-bender` add the other three effects
of FX1 and FX2, and `--leslie` the Leslie in FX3. `--sustain-plus` adds
Sustain+ in FX1; it has not been tested on the pedal yet.
`--no-pedal`, `--no-gate` and `--no-wave-shaper` leave out the default
modifications. `python3 -B tools/build_firmware.py -h` lists the rest,
including experimental pedal variants. The combination tested on the pedal
is the one above plus the [scene mode](#scene-mode-with-audio)
(`--scenes`).

### Adapt the Ampero Editor (optional)

The pedal works without this step, but the Ampero Editor keeps showing the
original effects in the replaced slots. The script that adapts it runs
anywhere. The editor exists for Windows and macOS, but these steps were
tested only with the Windows version: you paste the script's output into
the editor on the Windows PC.

The editor's files belong to Hotone and are not included: the script
reads them from the ZIP you download from Hotone (Ampero Editor V1.6.0).
Nothing else is needed.

1. **Copy the editor ZIP** (`Ampero Editor Setup V1.6.0 for Windows....zip`)
   into the repository folder, next to the firmware.
2. **Generate the two folders**, with the same effect options as the
   firmware:

   Windows:
   ```bat
   py -B tools\editor_xml.py "Ampero Editor Setup V1.6.0 for Windows.zip" --bazz --fuzz --tone-bender --leslie
   ```
   macOS / Linux:
   ```bash
   python3 -B tools/editor_xml.py "Ampero Editor Setup V1.6.0 for Windows.zip" \
       --bazz --fuzz --tone-bender --leslie
   ```
   Use the exact name of your ZIP (Hotone adds a number to it; typing the
   start and pressing Tab completes it). The result is in `work/editor`:
   the folders `File` and `Image`.
3. **Paste them** into the editor's `Resource\Ampero` folder on the
   Windows PC, replacing the files (back up `File\algorithm.xml` and
   `File\description_en.xml` first). To find the editor's folder,
   right-click its shortcut > *Open file location*; `Resource` is inside.
   Reinstalling the editor undoes the change.

The script also accepts the installer `.exe` or the `Resource\Ampero`
folder of an installed editor instead of the ZIP. It checks that the files
are the V1.6.0 originals and stops with a clear message otherwise. On
macOS (untested), if the installed editor has a `Resource/Ampero` folder,
you can pass that folder to the script; whether the macOS editor accepts
the generated files has not been verified.

### Flash and recover

1. **Back up your user presets**: any firmware update erases them.
2. Open the Ampero Editor on a real Windows PC, press **Update**, choose
   `ampero_cfw.bin` and wait. On Linux, use `tools/flash.py` instead
   ([how](#install-it)).
3. If anything goes wrong, enter update mode: hold footswitch **2**,
   footswitch **CTRL** and the **MENU/VALUE** knob, connect power and then
   USB, and flash the official firmware again from the editor.

Details, USB identifiers and what was tested: `docs/recovery.md`.

## Scene mode with audio

A **scene** is another version of the same patch, and it can start an **audio
file stored in the pedal**, such as a backing track, while you play live. The
computer is only needed to set it up.

> **Stable so far, still being tested.** The current version is 39, used on one
> pedal only. Some early
> test versions hung the pedal, several times on pressing SAVE, and needed a
> power cycle; nothing already saved was lost in those hangs. That has not happened since version 25. An early version did
> lose patches, which had to be put back from a backup: **always keep one**.
> What is still open is in `docs/pending.md`.

**In this section:** [What a scene has](#what-a-scene-has) ·
[Install it](#install-it) ·
[First scene, step by step](#first-scene-step-by-step) ·
[On the pedal](#on-the-pedal) · [Sequences](#sequences) · [What SAVE stores](#what-save-stores) ·
[The page](#the-page) · [Audio files](#audio-files) ·
[What removes scenes](#what-removes-scenes) · [Save a copy](#save-a-copy) ·
[Without the page](#without-the-page) · [Problems](#problems)

### What a scene has

Scene 0 is the patch as always, without audio. Each of your 99 patches can have
up to **16 more scenes**; factory patches cannot have any (copy them to one of
yours first). Patches without scenes work as before.

| Each scene has its own | The patch has, for all its scenes |
|---|---|
| Blocks on and off, effects and knob values | General volume |
| Order of the blocks in the chain | Balance between left and right |
| Expression pedal: what it moves, its ranges, and whether it is on | High-pass and low-pass filter, added to those of each scene |
| The three quick parameters of the home screen | Mono |
| Patch Volume, if the patch has it as INDIVIDUAL | Patch Volume INDIVIDUAL, or GLOBAL: that of scene 0 for all |
| Audio file, how many times it sounds, volume, mono, high-pass and low-pass filter | |

Scenes are **independent**: what you save in one, also in scene 0, does not
change the others. A new scene starts as a copy of the patch. The filters, the
balance and the mono only change the audio file, never the guitar.

With the Patch Volume in **GLOBAL** (GLOBAL > Scenes, button `>`, or the page),
changing it in any scene changes it for all of them, and SAVE in any of them
stores it. The scenes keep their own volumes for when you go back to
**INDIVIDUAL**.

### Install it

The page that sets up the scenes is **for Linux only**. You need:

- Python 3.10 or newer, with nothing to install with pip, and the ALSA library
  (`libasound.so.2`), which most desktop distributions have.
- `ffmpeg` with `libopus`, to convert the audio files.
- The official firmware V3.1, as for the [normal build](#build-the-firmware-step-by-step).

1. **Back up your patches** with the Ampero Editor.
2. **Build the firmware**, with one more option than in the normal build:
   ```bash
   python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
       -o work/patched/ampero_scenes.bin --bazz --fuzz --tone-bender --leslie --scenes
   ```
   Its SHA-256 must be the *Firmware SHA-256* in
   `firmware/LATEST_VERSION.md`: it is the build tested on the pedal.
3. **Put the pedal in update mode**: unplug it, hold footswitches **2** and
   **CTRL** and the **MENU/VALUE** knob, connect the power and then the USB.
4. **Install it** from the Ampero Editor (see
   [Flash and recover](#flash-and-recover)) or from Linux, with the editor and
   the page closed:
   ```bash
   python3 tools/flash.py check      # only checks that the pedal replies
   python3 tools/flash.py install work/patched/ampero_scenes.bin
   ```
   It needs the Ampero Editor installed in Wine, or its `.exe` with
   `--editor`: it reads from it the key that the pedal asks for. If it is cut
   halfway, the pedal stays in update mode: run it again.
5. **Turn the pedal off and on.**

**To update** from an earlier version of the scene mode, first
[save a copy](#save-a-copy) with the page you have, and then follow the same
steps. The page and the firmware have to be of the same version. Afterwards,
press "Recover the missing audio files" if the update has erased any file.

**To go back**, install the official firmware, or a build without `--scenes`.

### First scene, step by step

1. On the pedal, load one of your patches. Connect the USB and run:
   ```bash
   python3 tools/scenes.py gui
   ```
   A page opens in the browser. Leave the terminal open while you use it.
2. Under "Audio files", choose a file and press **"Load"**.
3. In the row of scene 1, tick **"Use"** and choose the file in **"Audio"**.
4. Press **"Store in the pedal"**.
5. On the pedal, press **CTRL**: the screen shows `E1` and the audio starts.
6. Change the effects as you like, on the pedal or in the Ampero Editor, and
   press **SAVE**. They are now those of scene 1.
7. Press CTRL again to go back to scene 0. Save a copy when you finish.

### On the pedal

In the patches that have scenes:

| Control | What it does |
|---|---|
| **CTRL** | As soon as it is pressed: next scene in use and, after the last one, scene 0. Every CTRL does this: it never turns an effect on or off by itself. An effect the scene does not turn on or off stays as it was in scene 0. Changing scene stops the audio and starts that of the new one |
| **CTRL held** | The same as one press: with scenes it does not tap the tempo. In patches without scenes, it does as always |
| **MENU/VALUE**, turned on the home screen | Volume of the audio of the scene. In scene 0 it does what it does without scenes; the general volume is set on the page or in GLOBAL → Scenes |
| **MENU/VALUE**, pressed on the home screen | Mutes the audio of **all** the scenes, also from scene 0 before going in, or brings it back. It goes on in silence, so it does not lose its place. Changing scene keeps the mute; loading a patch removes it. While muted, sequences do not change scene by themselves |

The screen shows, before the name of the patch, `E` and the number of the scene
(`E0`, `E1`...), `M` instead of `E` if it is muted, or `ERR` if the last SAVE
could not be done.

When the audio has sounded the chosen number of times, only the guitar is left.
There is no gap between one time and the next, so a loop must be cut exactly.

### Sequences

A **sequence** is two or more scenes in a row that follow one another by
themselves: when the audio of one has played all its times, the pedal goes to
the next without a gap in the audio, and it stays in the last one until you press CTRL. A patch can have
up to 8, and scenes on their own between them.

- They are made in the **SEQUENCES** tab of GLOBAL → Scenes (touch the first
  scene and then the last one) or in the **Sequences** tab of the page, and
  kept when you press STORE.
- All their scenes are on and have audio. You can change that audio, but not
  take it away, until you shorten or remove the sequence. Turning one of its
  scenes off removes the sequence, after a question.
- **CTRL in the middle** goes to the next scene and leaves the rest to you:
  nothing changes by itself until you go into the first scene of a sequence,
  be it another one or the same again.
- A sequence waits while the SAVE screen is open, and stops at an audio file
  that is damaged or missing.

### External footswitches 4 and 5

In each scene, and in the patch as scene 0, each of the two external
footswitches can turn on and off the blocks you choose, from none to all nine.
They are chosen in the **FS TARGET** tab of GLOBAL → Scenes (touch the scene,
and then the blocks of FS4 and FS5) or in the **FS target** tab of the page, and
kept with STORE.

- Each press changes each block by itself: one that is on goes off, and one that
  is off goes on.
- In a patch with scenes only this counts: the function that FS4 and FS5 have in
  the settings of the pedal is ignored, and with no block chosen they do
  nothing. In a patch without scenes they work as always.
- What a press changes is not stored: coming back to a scene, its blocks are as
  saved. **COPY FROM...** also copies the blocks of the footswitches.

### Settings on the pedal

**GLOBAL → Scenes** (the ninth icon) opens the scene settings of the loaded
patch, with or without scenes. Everything the page sets, except uploading audio:

- **List of scenes:** touch a scene to edit it. Below, the settings for all of
  them: volume, balance and mono, and with `>` the HPF and LPF. **REMOVE ALL**
  removes the scenes of the patch, after a question.
- **A scene:** audio, times and volume; with `>`, mono, HPF and LPF. **SCENE
  ON/OFF** turns it on or off. **COPY FROM...** gives it the effects saved in
  another scene, or those of the patch (E0); its audio does not change.
  **TEST** goes to that scene, as "Test" on the page; it works only with
  everything stored and the scene on.
- To change a value, touch its box below and turn **MENU/VALUE**, or slide a
  finger sideways on the box (right is up); pressing MENU/VALUE goes to the
  next box. The boxes are bars that fill as the parameters of the effects on
  the home screen. A high-pass filter turns on when turned up from OFF, a
  low-pass one when turned down.
- Nothing is written until **STORE** (lit when there are changes). **< BACK**
  with changes asks whether to store them.
  Volume, balance, mono and filters are heard while they change, before
  STORE; leaving without storing puts back what was sounding. Audio, times
  and effects change with STORE.
- The footswitches work as on the home screen. CTRL changes the scene, and
  the screen of a scene follows it.

**GLOBAL → Monitor** (the tenth icon) turns the pedal's outputs off for the
guitar: with **Monitor OFF** the effects chain still goes to the computer over
USB (to record or monitor it in REAPER, for example), but the outputs only
play what comes back from the computer, the audio of the scenes and the drum
machine. It fades in and out without a click, and it is ON again every time
the pedal is turned on. The page has the same switch, **MONITOR**, at the top.

The screens take the colours of the theme chosen in GLOBAL → Display. Factory
patches cannot have scenes: save the patch in a user slot first.

### What SAVE stores

- **In a scene, in the same position:** that scene. The patch does not change.
- **In scene 0:** the patch, as always. The other scenes stay as they were.
- **In another position:** the patch is copied with all its scenes, and it goes
  to scene 0.
- Any SAVE also stores the volumes of the audio of all the scenes.
- The name of the patch can only be changed from scene 0.

**What you do not save in a scene is lost when you leave it.**

`ERR` means that the differences between the scenes and the patch do not fit,
and that nothing was stored. Each patch has room for 11 scenes with everything
different, and for 16 in normal use. Make some scenes more alike, or use fewer.

### The page

It always shows the patch that is loaded on the pedal and follows its changes.
If you change patch with something not saved on the page, it asks whether to
keep it. The Ampero Editor can be open at the same time.

| On the page | What it is |
|---|---|
| General volume of the audio | Volume of the audio in all the scenes |
| Balance of the audio, "Centre" | Balance, and back to the centre. To one side, it lowers the other until it is silent |
| Audio filters of all the scenes | High-pass (HPF) and low-pass (LPF) for all the scenes |
| Mono in all the scenes | Joins both sides of the audio before the balance |
| Use | Turns on the scene |
| Audio | The file, or "(no audio)" for a scene with only effects |
| Times | Times it sounds, from 0 (silent) to 32 |
| Mono, Volume, Audio filters | Those of that scene |
| Effects saved with SAVE | What the scene has different from the patch |
| Test | Goes to that scene, or starts its audio again |
| Copy from | Replaces the effects of the scene with those saved in another one. The audio and its settings stay |
| **Store in the pedal** | Stores the changes of the page. It does not store the effects: that is SAVE |
| Remove the scenes of this patch | Removes them all. The patch and the audio files stay |
| Colours | Colours of the page: those of the editor or of the themes of the pedal |

- **Volumes:** 70 in the scene and 70 in general play the file as it is stored;
  100 and 100 are 12 dB louder.
- **Filters:** from 20 to 20000 Hz, 12 dB per octave, as the Low Cut and Hi Cut
  of the CAB. HPF removes what is below the frequency, and LPF what is above.
- The filters and the mono change **when an audio starts**: press "Test" to
  hear them.
- **With a single cable,** or with the balance to one side, a stereo file loses
  what is on the other side. Turn on the mono to keep it all.

### Audio files

- **Any format that `ffmpeg` reads**, up to **2 minutes** each and 64 files. You
  can load several at once.
- **WAV or FLAC is better than MP3**, if you have the choice: every file is
  converted to Opus, so an MP3 is compressed twice. It takes the same space in
  the pedal. For loops, a WAV also keeps the exact cut.
- They are converted to Opus and brought to a similar loudness (-23 LUFS), so
  that they sound alike.
- **"Store in mono"** takes less space. It is for the stored file; the
  "Mono" of the scenes can be turned on and off at any time.
- **Quality:** normally 40 kbit/s in stereo and 24 in mono. 16
  distorts. More takes more space.
- **Room:** about 9 minutes in stereo or 15 in mono in all, with the normal
  quality.

Not all the space is equally safe. The first part to be filled, about 4 and a
half minutes in mono, is not erased by anything known; the rest is lost with a
firmware update or a factory reset. The column **"Erased by"** tells it for
each file: "never", "update" or "factory reset". An erased file is silent, and you can get it back from a copy.

### What removes scenes

- **Importing patches** from the editor, also your own backup: `.prst` files
  have no scenes, so each imported patch loses the ones of its position. The
  audio files stay.
- **Saving another patch over one with scenes.** The pedal asks first
  ("ERASE ITS SCENES?"): OK again to accept, any other button to cancel. **The
  editor does not ask.**

### Save a copy

A `.scenes` file has your 99 patches, their scenes and the audio files. It
does not have the global settings of the pedal. Copies saved by earlier
versions (`.escenas`) can still be restored.

| On the page | In the terminal | What it does |
|---|---|---|
| Save a copy | `scenes.py backup FILE` | Saves everything |
| Restore everything | `scenes.py restore FILE` | Replaces all the patches and scenes with those of the copy. Before, it saves what there is in `work/scenes-copies/` |
| Recover the missing audio files | `scenes.py restore FILE --audio` | Only writes the audio files that have been erased |

Save your changes with SAVE first, and do not touch the pedal or turn it off
during a restore. If it is cut, do it again. If the editor was open, close it
and open it again. Save your patches with the editor too: the copy has been
tried on one pedal only.

### Without the page

```bash
python3 tools/scenes.py status                       # scenes, files and faults
python3 tools/scenes.py add song.wav [--mono] [--kbps 32]
python3 tools/scenes.py gui --no-browser             # does not open the browser
```

### Problems

| What happens | What to do |
|---|---|
| `pedal not found` | Check the USB cable, and that the pedal is on and not in update mode |
| "The pedal does not reply with the scene mode (version N)" | The firmware has no scene mode, or is not of the version of the page: build and install it again |
| "The program ffmpeg is missing" | Install `ffmpeg` |
| CTRL does not change scene | The patch has no scene in use: tick "Use" and press "Store in the pedal" |
| A scene is silent | Look at "Times" (0 is silent), both volumes, the mute (`M`), and whether the file has been erased |
| The editor shows an asterisk with nothing changed | It is normal in patches with scenes |
| The pedal does not react (the page shows a red notice) | Turn it off and on. What was saved stays. If you can, report it with the log of that day |

The page writes all that is done in `work/scenes-log/`, one file per day, which
helps to find out what happened.

The scene mode uses free space of the pedal's memory. Its code takes the place
of a sound that comes with the firmware, and part of the audio files the place
of the other five; as far as we could find, nothing plays them. It includes the
Opus decoder (libopus, BSD licence: `arm/scenes/opus-COPYING.txt`). How it
works, and its history: `docs/scenes.md`.

## Writing your own effect

The existing effects follow the same workflow, and each step has tests:

1. **Prototype** the idea (for example in Octave or Python).
2. **Reference model** in Python, in float32 with the exact order of
   operations the DSP will use (`tools/gate_model.py` is the simplest
   example; `tools/wave_shaper_model.py` the next one). Analog circuit
   models (`tools/bazz_fuss_model.py`, `tools/tb_model.py`) are validated
   against ngspice first and then turned into a real-time float32 model.
3. **SHARC module** in assembly, using the same contract as the stock
   modules: two entry points (`init`, `process`), parameters as integers
   0-255, a buffer of `(x0, x1)` float pairs where `x0` is what you hear,
   and write the result to both positions. `effects/passthrough/`,
   `effects/gain/` and `effects/asym-gate/` are good starting points;
   `effects/common/` has shared filters.
4. **Bit-exact check** in the simulator (`tools/sharc_sim.py`): the module
   must produce exactly the same output as the model, including irregular
   block sizes, parameter changes and turning on and off. The tests also
   check that only scratch registers are used and estimate the cycle cost.
5. **Integration**: add the effect to `tools/arm_slots.py`,
   `tools/build_firmware.py` and `tools/editor_xml.py`, with its slot,
   parameter names, defaults and help text. `docs/slots.md` explains how
   the slots were chosen and what the ARM patch does.
6. **Test on the pedal** with a backup of your presets and the recovery
   procedure at hand. `effects/cpu-load/` is a module for measuring how many
   cycles are left in your chain.

Budget per FX block: about 5400 48-bit instructions of code, `0x1000` words
of internal data, `0x20000` words of SDRAM, and in practice up to ~2000
cycles per sample if the effect should coexist with a normal chain.

## Repository layout

```
docs/                 research notes and design documents (see the index below)
effects/              SHARC modules, one folder per effect
  common/             shared assembly (filters, half-band stages)
  asym-gate/    Asym Gate
  wave-shaper/        Wave Shaper
  bazz-fuss/          Bazz Fuss (+ spice/ reference)
  fuzz-factory/       Fuzz Factory (+ spice/ reference)
  tone-bender-4x/     Tone Bender installed by the firmware
  tone-bender/        8x reference implementation (+ spice/ reference)
  leslie/             Leslie (rotary speaker, FX3)
  sustain-plus/       Sustain+ (feedback and sustainer, FX1)
  passthrough/, gain/, pair-probe/, cpu-load/   test modules
  thumbnails/         effect thumbnails for the editor (140 and 280 px)
arm/scenes/           scene mode: C and assembly source, and its binary
firmware/             LATEST_VERSION.md (fingerprint of the tested build);
                      original/ holds the official binaries locally, unversioned
tools/                Python tools (see tools/README.md)
  ghidra/             Ghidra scripts for the ARM analysis and emulation
  tests/              unittest suite
```

Main tools:

| Tool | Purpose |
|---|---|
| `build_firmware.py` | Builds the complete firmware from the official one |
| `editor_xml.py` | Generates the modified Ampero Editor files |
| `editor_installer.py` | Reads the original editor files from the Hotone ZIP or installer |
| `fwtool.py` | Firmware header, checksum and ARM extraction |
| `sharc_disasm.py` | SHARC disassembler (48-bit ISA and VISA) |
| `sharc_encode.py`, `sharc_asm.py` | SHARC instruction encoder and two-pass assembler |
| `sharc_ldr.py` | Builds `.ldr` module images |
| `sharc_patch.py` | Writes modules into the firmware's SHARC library |
| `sharc_sim.py` | Simulator for the SHARC subset the modules use |
| `arm_slots.py`, `arm_names.py`, `arm_params.py`, `arm_pedal.py` | ARM patches |
| `arm_scenes.py` | Installs the scene mode, and rebuilds its binary from the source |
| `scenes.py` | Page to set up the scenes and load the audio files (Linux) |
| `flash.py` | Installs a firmware from Linux, without the editor |
| `*_model.py` | Reference models of each effect |

## Tests

```bash
python3 -B -m unittest discover -s tools/tests -v
```

Run from the repository root. The suite needs only the Python standard
library: the circuit tests compare against reference data stored in the
repository (`effects/*/spice/ref/`), so numpy and ngspice are only needed to
regenerate that data.

Tests that need Hotone files are skipped when the files are not found:

- the official firmware, from the `AMPERO_FW` environment variable (default
  `~/Documents/Ampero One_firmware_V3.1.bin`);
- the Ampero Editor V1.6.0, from `AMPERO_EDITOR`: the ZIP downloaded from
  Hotone, the installer or a `Resource/Ampero` folder (default: the
  `Ampero Editor Setup*` file in the repository root).

## Documentation index

| Document | Topic |
|---|---|
| `docs/firmware-format.md` | Official firmware format, checksum and editor validation |
| `docs/arm-analysis.md` | ARM section: memory map, boot, effect tables, expression pedal |
| `docs/custom-effects.md` | SHARC library, module format and contract, assembler, first tests on the pedal |
| `docs/slots.md` | Which stock slots the custom effects use and how the ARM patch works |
| `docs/sound-clone.md` | Study of the Sound Clone slots |
| `docs/pedal-confirm-counter.md` | Expression pedal hysteresis and the adopted fix |
| `docs/pedal-lpf.md` | Experimental low-pass filter for the expression pedal |
| `docs/recovery.md` | Update mode, recovery and where flashing works |
| `docs/thumbnails.md` | Design brief for the editor thumbnails |
| `docs/scenes.md` | Scene mode with audio: design, formats and tests |
| `docs/update-protocol.md` | Firmware update over USB |
| `docs/pending.md` | Pending work before recommending the scene mode |
| `docs/git-workflow.md` | Branches and Git conventions |
| `tools/README.md` | Tools, reference models and Ghidra scripts |
| `firmware/LATEST_VERSION.md` | Latest tested build and its fingerprint |

## Status and known limitations

- Only firmware **V3.1** is supported: every patch checks the exact bytes
  it changes and refuses anything else.
- The pedal's display shows all custom parameters on a 0-100 scale;
  frequency or custom-range formats would need new ARM code.
- The Fuzz Factory does not yet reproduce the demos' behavior of a sustained
  note with the oscillation following its pitch; see
  `effects/fuzz-factory/description.md` and `effects/fuzz-factory/NOTES.md`.
- The low-pass filter for the expression pedal (`--pedal-lpf`) is still
  experimental (`docs/pedal-lpf.md`).
- The scene mode is stable so far but still being tested, on one pedal only.
  Some early test versions hung the pedal; that has not happened since
  version 25 (`docs/pending.md`).

## Contributing

- `main`: stable releases (tested on the pedal).
- `develop`: integration.
- `feature/*`: work in progress; branch from `develop` and merge back into
  it.

Never commit Hotone files (firmware binaries, editor resources): they are
listed in `.gitignore`. See `docs/git-workflow.md` for the conventions.

## License

MIT, see `LICENSE`. `arm/scenes/scenes.bin` includes libopus (BSD, see
`arm/scenes/opus-COPYING.txt`). Third-party circuit models referenced by the SPICE
benches keep their own terms; the restricted ones are not included (see
`effects/*/spice/README.md`).
