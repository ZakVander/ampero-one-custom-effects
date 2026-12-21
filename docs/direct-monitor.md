# Direct monitor off (study)

Asked by the user (2026-12-20): a tenth button in GLOBAL (widget `0x80B`, hidden
by the firmware as `0x80A` was) to hear the guitar only through the computer.
The effects chain still goes to the PC over USB (to REAPER), but it is not
heard from the outputs. Only what comes back from the PC and the audio of the
scenes are heard.

Test on the pedal (user, 2026-12-20): turning the patch volume all the way down
also lowers what arrives in REAPER. So the patch volume cannot be used: the
cut has to go in the SHARC base program, between the chain and the outputs.

## Serial ports of the SHARC (base program, `sharc_disasm.py --core`)

Set up at `0x128F4F` (SPORT4/5, registers `0x800`) and `0x128FB0` (SPORT0/1,
`0xC00`): `SPCTL` of the even ones has bit 25 (transmit), so 0 and 4 send and 1
and 5 receive. Chained DMA, two blocks per port that alternate, 128 words each
(64 stereo samples), control blocks at `0x9A76C` + 8·k:

| Port | Direction | DMA buffers | Copy in the program |
|---|---|---|---|
| SPORT0 | out | `0x9A7A8`, `0x9A8A8` | from `0x98986` |
| SPORT1 | in | `0x9A828`, `0x9A928` | to `0x98A06` |
| SPORT4 | out | `0x9A9A8`, `0x9AAA8` | from `0x98A86` |
| SPORT5 | in | `0x9AA28`, `0x9AB28` | to `0x98B06` |

The copies are made at `0x125405` (interrupt of the ports, 128 words each).

## What each one carries (first reading, to confirm)

- **SPORT0 goes to the ARM: the USB recording.** What fills `0x98986`
  (`0x1258D5`-`0x125A28`) chooses among silence, the processed signal
  (`0x98C46` or `0x98BC6`, to whole numbers with `0x4E69CA3A`), the input as it
  is, or the input times a level (`0x98F06`): the REC MODE (dry or wet).
- **SPORT4 goes to the converter: the outputs.** Written at `0x12573F` from
  `0x98BC6`/`0x98C46`, with gains and limits.
- Before both, a gain that moves smoothly towards a target (`0x125915`,
  `0x125975`, in place on `0x98C46` and `0x98BC6`): the patch volume. This is why
  it also lowers the recording.
- Inputs (`0x12554D`): the samples of `0x98A06` and `0x98B06` become floating
  point (times `0x308C28F6`, about 2^-30) in `0x98BC6`/`0x98DC6`.
- At `0x1257ED`, if `DM(0x9907A)` is 0, `0x98DC6` times `0x3F0FF59A` (0.56) is
  added to a buffer of the chain: maybe the USB audio from the ARM, to confirm.

## Second reading (2026-12-20): the ports were the other way round

The block after the chain (`0x1256DC`-`0x125850`) says it better:

- **SPORT4 (`0x98A86`) is the USB recording, not the outputs.** The loop at
  `0x12573F` writes the chain (`0x98C46`) times the patch volume (the ramp in
  F0 towards `DM(M2, 0x98876)`), and for each side, if `DM(0x9904E)` or
  `DM(0x9904F)` is 0, the input as it is (`0x98BC6`) instead: the dry or wet
  recording of each side (REC). That is why the patch volume lowers what
  arrives in REAPER.
- **SPORT0 (`0x98986`) is the outputs.** After the recording is written,
  `0x125819` adds `0x987F4` to the chain (`0x98C46 += 0x987F4`); then
  `DM(0x99039)` (0 to 5, table at `0x9897F`) chooses how it goes to
  `0x98986`.
- **`0x987F4` is what is heard but not recorded:** `0x98B86` (24 bits, from
  `0x129294`) and, if `DM(0x9907A)` is 0, the input `0x98DC6` times 0.56
  (`0x1257ED`). The ARM sends the USB audio with the scenes mixed in
  (`FUN_000053d8`, SAI1 to the DSP), so `0x98DC6` should be it. With
  `DM(0x9907A)` not 0, that input takes the place of the guitar
  (`0x1255D7`): playing the PC through the chain.

So the cut for "monitor off" goes in the sum of `0x125819`: there the chain
can be multiplied by 0 or 1 (with a ramp) without touching the recording.

Still to confirm: three 32-bit VISA instructions that the disassembler does
not decode (`043EEF..`, `043EEA..`, the 214xx form `Ia = MODIFY(Ic, Mb)` of
type 7) set index registers of that part, and the sum must be checked with
them; the meaning of `0x98B86`; and whether output modes other than the
usual one (`0x99039`) take the chain from somewhere else.

## How the ARM tells the DSP (2026-12-20)

The base program takes messages of 0x60 words: the first one an id, then a
16-bit value in nibbles (`DM(1..4, I5)`, and a second one in 5..8). The
dispatcher is at `0x127A04`: ids `0x30010001` + n (n < 0x2E) go through the
table at `0x9900A`, ids `0x30020002` + n (n < 0x15) through `0x98FF5`. Some:

| Id | Handler | Writes |
|---|---|---|
| `0x3001001C` | `0x127F48` | `0x99040` |
| `0x3001001E` | `0x127F7B` | `0x9904E`, `0x9904F`: dry or wet recording of each side |
| `0x3001002D` | `0x1281EE` | `0x9907A`: the PC through the chain instead of the guitar |

Ids with `0x127A42` in the table do nothing (they fall through to the second
range and out): `0x30010002`, `...04`, `...06`, `...08`, `...09`, `...0B`, `...0D`,
`...0E`, `...10`, `...12`, `...14`, `...16`, `...18`, `...1A`, `...1B`, `...1D`,
`...1F`, `...20`, `...22`, `...24`, `...26`, `...2C`. One of them can be the
monitor: its entry in the table pointing to a handler of ours.

On the ARM each one has a small function that does the same: two buffers of
0x60 bytes cleared (`FUN_00000f28`), the value in nibbles from byte 0x11, the
header (`FUN_00027408(buffer, 0x11, id, 0x60)`), sent (`FUN_00027570`),
waited (`FUN_00027664`) and answered (`FUN_000274a0`). For `0x3001002D` it is
`FUN_00004298(value)`; for `0x3001001E` the one that ends at `0x442C`. The
scene mode can send its own id the same way.

## Done (scenes version 34)

1. **Cut point.** At `0x125788` the USB recording (SPORT4, `0x98A86`) is
   already written from `0x98C46` (the chain), and nothing has been added to
   it yet: then the chain gets processed and the ARM audio (USB playback and
   scenes, `0x1257ED`) and the drums (`0x125819`) are added to the same
   buffer, which goes to the outputs. The 6 bytes there, `R2 = DM(0x9905A)`,
   become `CALL fade` (`core/monitor.asm`), which does that load again before
   `RTS`.
2. **fade** multiplies the 128 words of `0x98C46` by a gain that goes to 0
   (OFF) or 1 (ON) in steps of 1/256 per sample (256 samples, about 5 ms):
   no click. At 1 it returns without touching them. The gain starts at 0, so
   at power on it fades in.
3. **Message `0x30010020`** (its entry `0x99029` pointed to `0x127A42`):
   `message` keeps the first nibble of the value (1 OFF) and jumps to the
   common return `0x127A62`.
4. **Room.** The code goes at 48-bit `0x8F000` (normal words `0x96800`...,
   no references to `0x95EFE`-`0x97FFF` in the program) and its data at
   `0x97FF0`. `tools/sharc_core.py` adds them as two new blocks before the
   FINAL_INIT block of block 1: block 1 grows 276 bytes, the header says so
   (`size1`, `start2`), the library and the table after it move as much and
   the same number of zeros at the end of the section go away. The program
   finds the library through the header (`0x124C45`); its sum does not
   change. `build_firmware.py --scenes` installs it.
5. **ARM.** `tell_monitor()` (scenes.c), in the main loop, sends the message
   as `FUN_00004298` does. ON at power on. Button `0x80B` of GLOBAL (it was
   hidden at `0x4715E`, now a nop) shows `Monitor ON`/`Monitor OFF` with its
   icon; the page sends op 16 and reads the state in op 0.
6. Tests: `tools/tests/test_sharc_core.py` (the fade in `sharc_sim`, the
   message, the structure of the firmware) and
   `test_arm_scenes.PedalMenu.test_monitor_in_global_and_from_the_page`.

Risk: a change in the base program that does not boot leaves the DSP
silent; recovery as in `docs/custom-effects.md` (official firmware).
