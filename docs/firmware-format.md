# Format of the official Ampero One firmware

Analysis of `Ampero One_firmware_V3.1.bin` (10,750,288 bytes, `0xA40950`),
released on 2026-01-31 and compatible with Ampero Editor V1.5.0. This is a
static analysis: nothing in it was tested on the device.

Notation: little-endian integers. "Offset" is the absolute position inside
the file.

## Header (`0x00`–`0x4F`)

| Offset | Value (V3.1) | Interpretation |
|---|---|---|
| `0x00` | `"FRMW"` | Magic |
| `0x04` | `0x00A40920` | Size from `0x30` to the end (= file − 0x30) |
| `0x08` | bytes `03 00 01 03` | Version: `0x0B` = major, `0x0A` = minor (V2.1 has `03 00 01 02`). `0x08` = 3, not interpreted |
| `0x0C` | `0x00E30000` | **Checksum** in byte `0x0E` (see Integrity); `0x0C`, `0x0D` and `0x0F` are 0 |
| `0x10` | `"Ampero One"` | Model, zero-padded |
| `0x20` | `0x00000001` | Unknown |
| `0x30` | 4 × (offset, size) | Section table. Offsets are relative to `0x30` |

Section comparison with V2.1 (`0xD84110` bytes): ARM `0x4EC800`, SHARC
`0x7D9000` (much larger than in V3.1), models `0x468C0` (same) and presets
`0x78000` (same).

Section table (contiguous: each offset plus its size gives the next offset,
and the last one ends exactly at the end of the file):

| # | Rel. offset | Abs. offset | Size | Probable contents |
|---|---|---|---|---|
| 1 | `0x20` | `0x50` | `0x4EE040` (4.9 MB) | ARM application (i.MX RT, Cortex-M7) |
| 2 | `0x4EE060` | `0x4EE090` | `0x494000` (4.6 MB) | SHARC DSP code and data |
| 3 | `0x982060` | `0x982090` | `0x0468C0` (282 KB) | Amplifier and cabinet model data |
| 4 | `0x9C8920` | `0x9C8950` | `0x078000` (480 KB) | Factory presets and settings (`0xFF` padding) |

## Section 1: ARM

- `0x50`: 4-word sub-header: `0x0008001C`, `0x0004B204`, `0x000CB220`,
  `0x004A2E20`. Relations that hold in V2.1 and V3.1: `w3 = w1 + w2` and
  `w2 + 0x1C + w4` = section size (`0x4B220 + 0x4A2E20 = 0x4EE040`), that
  is, `w4` is the size of a block that starts at `w2 + 0x1C` and runs to the
  end. Meaning still to be confirmed.
- `0x60`: marker `55555555 AAAAAAAA A5A5A5A5`.
- `0x6C`: Cortex-M vector table: initial SP `0x20004C00` (DTCM), reset
  `0x000005A9` (Thumb). This points to an image linked at `0x0` (ITCM).
- Entropy map:
  - `0x00000–0x50000`: code (~7.0).
  - `0x50000–0xD0000`: low-entropy data.
  - `0xE0000–0x140000`: entropy 8.0, probably compressed (images or
    fonts?).
  - `0x140000–0x350000`: scattered resources.
  - `0x300000–0x350000`: zeros.
  - `0x3A0000–0x4EE000`: entropy ~6, to be determined.
- Strings of interest: effect and parameter names (~`0x4E3000`) and the
  control sources `MIDI`, `EXP 1`, `USB`, … `encodeKey Testing...` and
  `HOTONE MP80 PRODUCT` also appear.

## Section 2: SHARC

- `0x4EE090`: sub-header `0x10`, `0x00011B9C`, `0x00011BAC`, `0x003E8CEC`.
- Then comes data with entropy ~6, typical of 48-bit SHARC instructions.
  The format is still to be identified (Analog Devices loader stream?).

## Integrity

**Solved (2026-12-03, differential analysis V2.1 vs V3.1):** byte `0x0E` is
the **sum of all bytes from `0x30` to the end of the file, modulo 256** (the
same region measured by the size field at `0x04`).

| Version | Size | 8-bit sum of `file[0x30:]` | Byte `0x0E` |
|---|---|---|---|
| V2.1 | `0xD84110` | `0x09` | `0x09` |
| V3.1 | `0xA40950` | `0xE3` | `0xE3` |

No other variant tried (CRC32, CRC16, XOR, 16-bit sums, other regions)
matches in both files. To recompute it after modifying the firmware:
`file[0x0E] = sum(file[0x30:]) & 0xFF`.

**Confirmed in the editor:** the complete validation is `FUN_00447b80`
(single call from `FUN_0055cfd0`). It receives a copy of the header and the
pointer to the file, and returns:

| Code | Check |
|---|---|
| `−1` | Magic `FRMW` at `0x00` |
| `−2`/`−3`/`−5`/`−10` | Model at `0x10` (16 bytes) according to the connected device; `−3` = `"Ampero One"` |
| `−4` | 8-bit sum: `size = file[0x04]`, sums `file[0x30 .. 0x30+size)` with `PADDB` (SSE, modulo 256) and compares with `file[0x0E]` (`0x447c2a`–`0x447cb9`) |
| `0` | Correct |

The version is not validated and there is no other check of the file. After
validating it, the caller uses the section sizes from the header to split
it and send it. **Still unknown:** whether the pedal (bootloader or
application) performs its own verification on reception; that is not in the
editor.

### History (before the differential analysis)

CRC32 (zlib and MPEG-2), CRC16-CCITT and 8-, 16- and 32-bit sums were tried
over the whole payload and over each section. None of the results appears in
the headers or at the end of the file. **At that point no checksum had been
identified** by brute force, but the editor **does validate a CRC** (see
below). *(The 8-bit sum was missed because it was compared against full
32-bit words, not against byte `0x0E`.)*

### What was ruled out (2026-12-03)

- **It is not a standard compressed stream.** A scan for gzip (`1f 8b 08`),
  zlib (`78 01/9c/da`), LZ4 and xz signatures found 0 valid streams (488
  `78 xx` candidates, none decompresses). The entropy-8.0 regions are raw
  DSP code or encrypted data, not compression. Therefore the "CRC error" is
  **not** the CRC of an internal gzip.
- **A plain zlib CRC32 does not fit.** Exhaustive scan: CRC32 over
  `file[0x30:]`, `file[0x50:]`, each section (with and without its 16-byte
  sub-header, and without the last 4 bytes), and over the file with each
  header word zeroed, compared against every 32-bit word of the header and
  of the 4 sub-headers. **0 matches.**

### Where the validation lives (editor, by disassembly)

- The editor includes a complete **zlib**; its `crc32()` is `FUN_006187c0`
  (slice-by-8, tables at `0x01a52100`/`500`/`900`/`d00`, reflected poly
  `0xEDB88320`, `init=0xFFFFFFFF`, final XOR). All its ~40 callers are
  inside zlib/libpng/NAM itself (deflate, inflate, gzip), so that `crc32()`
  belongs to the library, not necessarily to the firmware check.
- The firmware error strings (`Firmware file CRC error`,
  `This firmware is not compatible with Ampero One`) **have no xrefs
  resolved** by Ghidra (they are built at runtime as CString/resource). The
  only one that does, `Firmware file type error`, is used by the **message
  formatter** `FUN_005aed10(obj, code)` with `code` ∈ {−1,−2,−3,−4}.
- The only caller of that formatter is the **giant dispatcher**
  `FUN_005ab540` (state machine for communication with the device; flashing
  is one case of the `switch`). The validation is in there, but it requires
  manual reading in the Ghidra GUI (a function of ~745 decompiled lines,
  with many `case`s).

**Outcome:** the CRC32 suspicion was false; the differential analysis
(V2.1 vs V3.1) found the 8-bit sum, and the real validation turned out to be
in `FUN_00447b80`, outside the dispatcher (see the start of this section).
It was found because `=FRMWt` is not a string but the instruction
`cmp eax, 0x574D5246` + `je`. The already-analyzed Ghidra project is in
`work/editor-ghidra/` (reusable with `-process -noanalysis`).

## Analysis of the Ampero Editor (V1.6.0 for Windows)

NSIS installer. The executable `Ampero Editor.exe` is a 32-bit PE32 (x86),
built with MFC/MSVC140 and without Qt (it uses MFC + Direct2D). Static
analysis; it was not executed.

### Transport: USB-MIDI (not HID, not WinUSB)

The only device DLL it imports is `WINMM.dll`. It uses the classic Windows
MIDI API: `midiInOpen`, `midiOutOpen`, `midiOutLongMsg`,
`midiInAddBuffer`, `midiInPrepareHeader`, etc.

**Conclusion:** the editor talks to the pedal **entirely over USB-MIDI using
SysEx** (`midiOutLongMsg` = sending long SysEx messages). Firmware updates
also travel over that channel. Although the One has no physical MIDI
connector, it presents itself as a class-compliant USB-MIDI device.

Implications:
- The update protocol can be **captured** (MIDI monitor or USB capture)
  without disassembling: by watching the SysEx the editor sends when
  updating.
- The reverse engineering of the Ampero II SysEx protocol
  (`github.com/dtnprt/ampero2-com-re`) is a direct reference (SysEx framing,
  LZO, command catalog).

### Firmware validation (editor strings)

- `=FRMWt` — not a string: these are the bytes of `cmp eax, 0x574D5246`
  (magic `FRMW`) inside `FUN_00447b80`.
- `Firmware file CRC error - file may be damaged` — the message says "CRC",
  but the real check is the 8-bit sum in byte `0x0E` (see Integrity).
- `Firmware file type error`.
- `This firmware is not compatible with Ampero One` / `... Ampero` —
  validates the model (internal code **MP80** = Ampero One; cf.
  `update_firmware_mp80`, `GeneralSettingContent_MP80`).
- C++ classes present: `FirmwareUpdate`, `UpdateFirmware`,
  `UpdateFirmwareContent`.
- Warnings: `CAUTION: ALL USER PRESETS WILL BE ERASED AFTER FIRMWARE UPDATING`
  → the update erases user presets.

The algorithm, region and return codes are in the Integrity section.

### Recovery

See `docs/recovery.md`: there is a bootloader with the "Firmware Update /
Restore" screen, entered with the 2 + CTRL + MENU/VALUE combination at
power-up.

## Whammy-type effect

- Name in the firmware: **Classic PS** (added in V2.1, "based on Whammy").
- Possibly related parameters: `Hi Pitch`, `Low Pitch`.
- Candidate strategy: quantize the EXP 1 value to semitones in the ARM code
  before sending it to the DSP parameter.
