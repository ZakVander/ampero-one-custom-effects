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
- [Scene mode with audio (experimental)](#scene-mode-with-audio-experimental)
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
| Pedal (whammy) | The internal expression pedal reports changes of 4 counts instead of 16 and confirms them 4 times faster: Classic PS (the whammy-type effect) moves more smoothly and with less latency, without jitter when the pedal is still | — | default | `docs/arm-analysis.md`, `docs/pedal-confirm-counter.md` |
| Scene mode (experimental) | Up to 16 scenes per patch, each with its own effect settings and an audio file that plays along, changed with the CTRL footswitch and without a computer ([more](#scene-mode-with-audio-experimental)) | — | `--scenes` | `docs/scenes.md` |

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
- For flashing: the **Ampero Editor**. Flashing was tested from a **real
  Windows PC**; from Wine or from a virtual machine with USB redirection it
  hangs (see `docs/recovery.md`). The macOS version of the editor has not
  been tested.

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
5. **Run the build** (all five effects):

   Windows:
   ```bat
   py -B tools\build_firmware.py "Ampero One_firmware_V3.1.bin" -o work\patched\ampero_cfw.bin --bazz --fuzz --tone-bender
   ```
   macOS / Linux:
   ```bash
   python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
       -o work/patched/ampero_cfw.bin --bazz --fuzz --tone-bender
   ```

   The script first checks that the input is exactly the official V3.1
   file (by its SHA-256) and stops with a clear message if it is not. The
   result is `work/patched/ampero_cfw.bin`.
6. **Optional: check the result.** Its SHA-256 must be the *Firmware
   SHA-256* in `firmware/LATEST_VERSION.md`:
   `certutil -hashfile work\patched\ampero_cfw.bin SHA256` on Windows,
   `sha256sum work/patched/ampero_cfw.bin` on Linux,
   `shasum -a 256 work/patched/ampero_cfw.bin` on macOS.

Without options you get the pedal change, the Asym Gate and the Wave
Shaper; `--bazz`, `--fuzz` and `--tone-bender` add the other three effects.
`--no-pedal`, `--no-gate` and `--no-wave-shaper` leave out the default
modifications. `python3 -B tools/build_firmware.py -h` lists the rest,
including experimental pedal variants. Only the combination above (all
five effects) is the one tested on the pedal, alone or with the
experimental [scene mode](#scene-mode-with-audio-experimental)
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
   py -B tools\editor_xml.py "Ampero Editor Setup V1.6.0 for Windows.zip" --bazz --fuzz --tone-bender
   ```
   macOS / Linux:
   ```bash
   python3 -B tools/editor_xml.py "Ampero Editor Setup V1.6.0 for Windows.zip" \
       --bazz --fuzz --tone-bender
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
   `ampero_cfw.bin` and wait.
3. If anything goes wrong, enter update mode: hold footswitch **2**,
   footswitch **CTRL** and the **MENU/VALUE** knob, connect power and then
   USB, and flash the official firmware again from the editor.

Details, USB identifiers and what was tested: `docs/recovery.md`.

## Scene mode with audio (experimental)

A **scene** is another version of the same patch: which blocks are on, and
the effects and knob values of each one. It can also start an **audio file
stored in the pedal**, such as a backing track, while you play live.

- Scene 0 is the patch as always. Up to **16 more scenes** per patch, each
  independent of the others.
- **CTRL** goes to the next scene in use and, after the last one, back to 0.
  In the patches that have scenes, every CTRL does this.
- Each scene chooses its audio file, its volume, mono or stereo, and **how
  many times it sounds** (0 to 32) before only the guitar is left. Changing
  scene stops it.
- Each scene can have a **high-pass and a low-pass filter** for its audio, from
  20 to 20000 Hz (12 dB per octave, as the Low Cut and Hi Cut of the CAB).
  Each patch can have two more for the audio of all its scenes, a switch to make
  it all **mono**, and a **balance** between left and right. The guitar does not change.
- In those patches, the encoder on the home screen changes the volume of the
  audio, and the screen shows the scene (`E1`, `E2`...) before the name.
- Everything is stored in the pedal: the computer is only needed to set it
  up. Patches without scenes work as before.

> **Not ready for everyone yet.** The pedal hung in some of the test versions,
> several times on pressing SAVE, and needed a power cycle; nothing already
> saved was lost. The cause of that one was fixed in version 25 and it has not
> been seen since, but it needs more days of use: do not rely on it on stage
> yet. It has been tried on one pedal only. What is left to do is in
> `docs/pending.md`.

### Install it

The page that sets up the scenes and the installer below are **for Linux
only**. They need Python 3.10 or newer, and `ffmpeg` with `libopus` to
convert the audio files.

1. **Back up your patches** with the Ampero Editor.
2. **Build the firmware** as [above](#build-the-firmware-step-by-step), with
   one more option:
   ```bash
   python3 -B tools/build_firmware.py "Ampero One_firmware_V3.1.bin" \
       -o work/patched/ampero_scenes.bin --bazz --fuzz --tone-bender --scenes
   ```
   `firmware/LATEST_VERSION.md` has the fingerprint of the build without
   scenes: this one is different.
3. **Install it** from the Ampero Editor (see
   [Flash and recover](#flash-and-recover)) or from Linux. For the second
   way, put the pedal in update mode, close the editor and run:
   ```bash
   python3 tools/flash.py install work/patched/ampero_scenes.bin
   ```
   It needs the Ampero Editor installed in Wine, or its `.exe` with
   `--editor`: it reads from it the key that the pedal asks for.
4. **Turn the pedal off and on.**

### Set up the scenes

1. Load one of your patches, connect the pedal over USB and run:
   ```bash
   python3 tools/scenes.py gui
   ```
   A page opens in the browser (in Spanish). It always shows the patch that
   is loaded on the pedal, and the Ampero Editor can be open at the same
   time.
2. **Load the audio files** ("Cargar"): 2 minutes each at most. In all there
   is room for about 9 minutes in stereo or 15 in mono, with the normal
   quality. The first 4 and a half in mono are in a safe place. The rest is
   erased by a firmware update or a factory reset: the page tells which
   files, and they can be put back from a copy (see below).
3. **Turn on the scenes** you want ("Usar"), choose the audio ("Audio"), the
   times it sounds ("Veces"), the volume and the filters, and press "Guardar en la
   pedalera".
4. **Set the effects of each scene**: go to it with CTRL, change what you
   want on the pedal or in the editor, and **save**. The changes of a scene
   that are not saved are lost when you leave it.

The page writes what is done in `work/scenes-log/`, which helps to find out
what happened if something goes wrong.

### What removes scenes

- **Importing patches** from the editor, also your own backup: `.prst` files
  have no scenes, so each imported patch loses the ones of its position. The
  audio files stay.
- **Saving another patch over one with scenes.** The pedal asks first
  ("ERASE ITS SCENES?"; OK again to accept). The editor does not ask.

### Save a copy

The page has buttons to save all your patches, with their scenes, and the audio
files in a file, and to put them all back ("Copia en un archivo"); also
`python3 tools/scenes.py backup FILE` and `restore FILE`. A restore replaces
all the patches and scenes in the pedal; before, it saves a copy of them in
`work/scenes-copies/`. The global settings of the pedal are not in the copy.
It has been tried on one pedal only: save your patches with the editor too.

The scene mode uses free space of the pedal's memory. Its code takes the
place of a sound that comes with the firmware, and part of the audio files the
place of the other five. As far as we could find, nothing plays them. It includes the Opus decoder (libopus, BSD
licence: `arm/scenes/opus-COPYING.txt`). How it works: `docs/scenes.md`.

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
| `docs/scenes.md` | Scene mode with audio (in progress): design, formats and tests |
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

- The scene mode is experimental: the pedal has hung in some test versions,
  for a reason not known yet (`docs/pending.md`).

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
