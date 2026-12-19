# Ampero One recovery (safety net)

Before installing any modified firmware, the recovery path must be clear.
This is what has been confirmed so far (2026-12-03). Several pieces come
from other models or from unofficial sources and are marked as such.

## Practical conclusion

**There is an independent bootloader.** When the pedal enters update mode it
shows a **"Firmware Update / Restore"** screen and presents itself to the PC
as **a different USB device** from normal mode (the "bootloader device" /
"update-mode device"). That mode **survives a failed application flash**: if
an update fails, start it again from the editor until the pedal shows the
update screen.

Implication for the project: the official `.bin` file contains the
**ARM application + DSP + models + presets**, but **not the bootloader**. As
long as only those sections are modified and the bootloader is left alone,
the recovery path should always remain: enter update mode again and reflash
the official firmware. This reduces (it does not eliminate) the risk of
bricking the pedal.

## Entering forced update mode

**Ampero One (confirmed, 2026-12-04):** official instruction from the editor
itself (`Resource/Ampero/Background/update_firmware_mp80_en.png`, in the
V1.6.0 installer):

1. Hold down footswitch **"2"** (▶), footswitch **"CTRL"** and the
   **MENU/VALUE** knob (Main Knob).
2. Without releasing them, connect **power** and then **USB**.
3. Open Ampero Editor, press **Update**, choose the file and wait.

This is the One's normal update procedure, not an emergency one: the mode is
decided at power-up, before the application runs, so it does not depend on
the application firmware that is installed.

- Reference from other models: Ampero MP-100 uses "3" + "CTRL" + Main Knob;
  Ampero II Stomp (forum) uses 2nd + 3rd footswitch + Menu.

## USB identifiers

- Observed USB vendor ID: **`VID_84EF`** (shared by Valeton/Hotone/Sonicake).
  PID not documented for the One.
- Class: **USB-MIDI** device (the editor talks SysEx over USB-MIDI; see
  `firmware-format.md`). Recent Windows 11 builds bind a new MIDI driver
  instead of the generic "USB Audio Device", which can make the update hang
  at 0 %.

## Before any flashing test

1. ~~Confirm the button combination~~ (done: 2 + CTRL + MENU/VALUE).
2. Keep the official V3.1 firmware at hand to reflash.
3. Remember that **updating erases user presets**: back them up first.
4. Flash from a **real Windows PC** (see below).

## Where flashing works (tested 2026-12-04)

| Environment | Result |
|---|---|
| Editor under Wine (Linux) | Freezes (23 %, 47 %). |
| Windows 11 VM (libvirt) with SPICE USB redirection | Does not work: the host resets the device. |
| Real Windows PC | **Works** (loaded the `exp4` patch). |
| `tools/flash.py` (Linux) | **Works** (installed version 6 of the scene mode; `update-protocol.md`). |

Under Wine, `dmesg` shows `seq_midi: MIDI output buffer overrun` (mitigated
with `/sys/module/snd_seq_midi/parameters/output_buffer_size=1048576`, not
persistent) and `usb 3-6: urb status -115`. In update mode (`84ef:0020`) the
bulk endpoints advertise a `wMaxPacketSize` of 64 (IN) and 256 (OUT), which
is invalid at high speed (it must be 512). A VM's USB redirection still goes
through the Linux xHCI, so it inherits the problem. Hypothesis: the Linux
xHCI does not tolerate those descriptors and the Windows one does.

## Sources

- Driver fix project (unofficial, Windows 11):
  github.com/cesardamien/hotone-family-firmware-fix
- Hotone forum thread (Ampero II Stomp, button combination):
  community.hotoneaudio.com/forum/discussionDetail/?id=602
- Sweetwater guide (Windows 11 driver).
