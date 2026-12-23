# Tools

## `editor_xml.py`

Adapts the Ampero Editor XML files to the Asym Gate and the Wave Shaper
(names, knobs, help text and image), and, with options, to the Fuzz Factory,
the Bazz Fuss and the Tone Bender; see `effects/asym-gate/description.md`,
"Ampero Editor", and `effects/wave-shaper/description.md`.
It writes the folders `File/` and `Image/` (default `work/editor`) to paste
into the editor's `Resource/Ampero`. The original XML files come from
`editor_installer.py`, which reads them from the ZIP downloaded from
Hotone, the installer `.exe` (an NSIS installer, read with the standard
library) or an installed editor, and checks their SHA-256.

## `build_firmware.py`

Builds the project's complete firmware (pedal + Asym Gate + Wave Shaper,
and, with options, the Bazz Fuss, the Fuzz Factory and the Tone Bender)
from the official one; see the main README and `docs/slots.md`. It uses
`arm_pedal.py` (pedal threshold), `sharc_patch.relocate` (DSP modules in the
space freed by the Sound Clones) and `arm_slots.py` (parameter count, names,
default values, switches and effect name of each slot). Every step checks
that the bytes it changes are the V3.1 ones. `arm_names.py` and
`arm_params.py` (the versions that used Screamood and Sound Clone) remain as
a library: `arm_slots.py` uses their low-level functions.

## Scene mode (in progress, `docs/scenes.md`)

- `scenes.py` edits the scenes and loads the audio files over USB (Linux, and
  Windows, not yet tested on a pedal; needs `ffmpeg`): `scenes.py gui` opens a page in the browser.
  All that is done there is written in `work/scenes-log/DATE.txt`.
  `scene_store.py` has the format and the conversion to Opus.
- `alsa_midi.py`: MIDI ports for those programs, shared with the editor.
- `winmm_midi.py`: the same for `scenes.py` on Windows. `scenes.py check`
  tests the connection and only reads.
- `arm_scenes.py` installs the scene mode (`build_firmware.py --scenes`);
  `--compile --opus DIR` rebuilds `arm/scenes/scenes.bin` from the C source
  (needs `arm-none-eabi-gcc` and the source of libopus 1.6.1; with another
  compiler version the bytes can change. 15.3 was used).
- `arm_emulator.py` runs functions of a built firmware in an emulator. It
  needs the `unicorn` and `capstone` Python packages; without them those tests are skipped.
- `flash.py` installs a firmware from Linux, with the pedal in update mode
  (`docs/update-protocol.md`): `check` only greets it, `install FILE` flashes.
  Needs the key of an installed Ampero Editor.
- `scene_probe.py` tests the pedal from the PC over USB (Linux): scene
  changes with MIDI, audio, and whether the flash gaps are empty.

## Reference models

`gate_model.py` and `wave_shaper_model.py`: the effects in Python, in
float32 and with the same order of operations as the SHARC modules, which
must match bit for bit in the simulator (`sharc_sim.py`).

`fuzz_factory_model.py`: simulation of the Fuzz Factory circuit with the DK
method (float64), validated against ngspice; `fuzz_ref.py` generates the
references. `fuzz_rt_model.py`: float32 variant with an iteration cap
(Phase 1, exploratory; discarded because of cost and convergence).
`fuzz_char.py` characterizes the circuit with ngspice for plan B;
`fuzz_hybrid_model.py` is the hybrid model (filters + asymmetric clipping
with RC clamping and per-knob, per-level parameters) and
`fuzz_hybrid_fit.py` fits it (`nelder_mead.py` for the AC response and
`fuzz_hybrid_batch.py`, with numpy, for the core). See
`effects/fuzz-factory/spice/README.md`. `fuzz_sharc_model.py` is the hybrid
model in float32 with the same order of operations as the
`effects/fuzz-factory/` module (compact 8-bit tables, approximations of
log2/exp2/1/x/tanh); with `--data` it generates `ff_data.inc`. See
`effects/fuzz-factory/description.md`.

`tb_model.py`: the Tone Bender MK III (float64, trapezoidal rule at 8x),
validated against ngspice with `tb_compare.py` (`TB_ITERS`/`TB_ITERS1` for
fixed iteration counts); `tb_rt_study.py` studies oversampling and
iterations. `tb_sharc_model.py` is the float32 version with the same order
of operations as the `effects/tone-bender/` module; with `--data` it
generates `tb_data.inc`. See `effects/tone-bender/model.md`.

## `fwtool.py`

```bash
python3 tools/fwtool.py info     <firmware.bin>          # header and sections
python3 tools/fwtool.py checksum <firmware.bin> [--fix]  # verify/fix byte 0x0E
python3 tools/fwtool.py extract  <firmware.bin> <dir>    # ARM section + initial RAM
```

`extract` splits the two blocks of the ARM section (`blob1_0x0.bin`,
`blob2_0x80000000.bin`) and reproduces the boot-time `__scatterload`: it
copies and decompresses (`armlink` LZ) the initialized data regions
(`ram_0x<destination>.bin`). The addresses of the copy and decompression
routines are those of V3.1; for another version they must be checked.

## Ghidra scripts (`ghidra/`)

Written in Java (PyGhidra is not available). Run them with
`/opt/ghidra/support/analyzeHeadless` and `-scriptPath tools/ghidra`.

Creating the ARM project from scratch:

```bash
python3 tools/fwtool.py extract "<V3.1.bin>" work/arm-v3.1
G=/opt/ghidra/support/analyzeHeadless
$G work/arm-ghidra ampero_arm \
   -import work/arm-v3.1/blob2_0x80000000.bin -loader BinaryLoader \
   -loader-baseAddr 0x80000000 -processor ARM:LE:32:Cortex \
   -scriptPath tools/ghidra -preScript AddBlob1.java "$PWD/work/arm-v3.1/blob1_0x0.bin"
$G work/arm-ghidra ampero_arm -process -scriptPath tools/ghidra \
   -preScript AddRam.java "$PWD/work/arm-v3.1"
```

Queries (add `-process -noanalysis -readOnly -scriptPath tools/ghidra`):

| Script | Arguments | What it does |
|---|---|---|
| `AddBlob1.java` | `<blob1.bin>` | Adds block 1 at `0x0` and creates `Reset_Handler` |
| `AddRam.java` | `<dir>` | Adds the initialized RAM regions and the BSS |
| `Multi.java` | `<output.c> <addr>...` | Decompiles several functions (with their callers) |
| `Tree2.java` | `<addr> <depth> <output.c>` | Decompiles a function and its callees down to `depth` levels (creates it if it does not exist) |
| `Refs.java` | `<addr>...` | References and literal occurrences of each address |
| `Dis2.java` | `<start> <end>` | Disassembles a range |
| `EmuNames.java` | `<output> <patch|->` | Emulates `GetParaName`, the default value (`FUN_00016790`) and the maximum (`GetParaMaxVal`) for every type, algorithm and parameter, optionally with a patch applied in memory (verification of `arm_names.py` and `arm_params.py`) |
| `EmuPedal.java` | `<vectors> <output> <patch> <stages>` | Writes the pedal low-pass filter and dead zone (`0x45AA`, `0x4AD4`; "addr hex" lines, in memory), disassembles them and emulates them with the vectors from `pedal_lpf_model.py --vectors` (compare with `--compare`); stages: 2 or 4 |
| `DumpTree.java`, `DumpAt.java`, `Disasm.java` | — | Used with the Windows editor (`work/editor-ghidra`) |
