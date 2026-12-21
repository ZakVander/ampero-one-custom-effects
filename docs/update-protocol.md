# Firmware update protocol

Read from `Ampero Editor.exe` V1.6.0 (class `FirmwareUpdate`,
`0x55BCA0`-`0x55D3A0`, and `0x447B80`-`0x448980`), and written in
`tools/flash.py`. It installed version 6 of the scene mode on the pedal on
2026-12-18: 119,449 packets of 90 bytes in a few minutes, none repeated. The
user patches, the scenes and the audio files stayed the same.

Unlike after an update with the editor, the screen did not go black at the
end. The closing message had been sent once; sent again later, nothing
changed on USB. The pedal started normally after a power cycle.

SysEx over USB-MIDI, `F0 7E 48 <command> ... F7`, in update mode
(`84ef:0020`). Data goes in nibbles, one per byte, the high one first.

| Message | Meaning |
|---|---|
| `01` | Hello. Reply: name (16), version (2) and, at `0x15` and `0x16` counted from `7E`, the data bytes per packet |
| `0B 01 'V'/'B' d d d` | Type (`V` if the word at 8 of the file is 3) and version; no reply is waited for, only 200 ms |
| `7F` + section | Opens a section; the reply repeats `7F` |
| `02` + size + packets | 8 nibbles each |
| `04` + number mod 128 + data + sum | Packet, filled with `0F`; 8-bit sum of its nibbles |
| `05 7B` | End of a section |
| `07` | After the last section; the reply brings 8 bytes |
| `08` + 8 bytes + key | Each byte, inverted, XOR 8 bytes of a 128-byte key, chosen by a table |
| `F0 21 25 7F "MP-P" 12 00 00 05 02 F7` | End; the editor sends it twice and waits for no reply |

The replies are `03 7F` if it is right. The editor waits 5 s and repeats a
packet up to 3 times. Sections, in this order: ARM (0), models (1), presets
(2), DSP (`0x10`); each one starts again from `0B`.

The key and the table are Hotone's: `flash.py` reads them from the editor
installed on the PC, and they are not in this repository.

**Why Wine hangs (hypothesis):** the pedal takes 256 bytes per USB packet,
192 of MIDI, and in normal mode longer transfers arrive damaged
(`scenes.md`). `flash.py` sends at most 192 at a time and waits for them to
leave.

The presets section is `0x78000` long, up to `0x778000`: an update may erase
the second gap of the scene mode (to be confirmed on the pedal).
