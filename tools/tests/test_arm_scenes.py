"""The scene mode (tools/arm_scenes.py): what it changes in the
firmware and, with the unicorn package, how it runs in an emulator."""

import array
import contextlib
import dataclasses
import io
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import wave
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

import arm_names as an  # noqa: E402
import arm_scenes as sc  # noqa: E402
import build_firmware as bf  # noqa: E402
import fwtool  # noqa: E402
import scene_probe  # noqa: E402
import scene_store as st  # noqa: E402
import scenes  # noqa: E402
from sharc_encode import AsmError  # noqa: E402
from test_build_firmware import FW  # noqa: E402

try:
    import arm_emulator as emu
except ImportError:
    emu = None

RECORD = 0x22C
SAFETY = [st.physical(n) for n in (st.COPY, st.MARKS, st.FAULTS)]
HEADER = scene_probe.HEADER


def flash_addr(a):
    return bytes(a >> s & 0x7F for s in (21, 14, 7, 0))


unpack7 = scene_probe.unpack7


class Binary(unittest.TestCase):
    def test_compiled_from_the_sources(self):
        cc = os.environ.get("ARM_GCC") or shutil.which("arm-none-eabi-gcc")
        opus = os.environ.get("OPUS_SRC")
        if not cc or not opus:
            self.skipTest("arm-none-eabi-gcc or OPUS_SRC is not available")
        with open(sc.BINARY, "rb") as f:
            self.assertEqual(sc.compile_binary(cc, opus), f.read())


def have_opus():
    if not shutil.which("ffmpeg"):
        return False
    return b" libopus " in subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True).stdout


def wav(path, channels):
    """2 s, with another note on each channel."""
    v = array.array("h")
    for i in range(2 * st.RATE):
        for f in (220, 331)[:channels]:
            v.append(round(8000 * math.sin(2 * math.pi * f * i / st.RATE)))
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(st.RATE)
        w.writeframes(v.tobytes())


def tone(samples, f):
    """Amplitude of a frequency."""
    w = 2 * math.pi * f / st.RATE
    a = sum(v * math.cos(w * i) for i, v in enumerate(samples))
    b = sum(v * math.sin(w * i) for i, v in enumerate(samples))
    return 2 * math.hypot(a, b) / len(samples)


@unittest.skipUnless(os.path.exists(FW), "firmware not available")
class Install(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.new = sc.install(cls.fw)

    def test_only_changes_its_places(self):
        allowed = {0x0E}
        for addr, n in ((sc.CODE, os.path.getsize(sc.BINARY)),
                        *((j, 8) for j in sc.JUMPS),
                        *((a, 2) for a, _, _ in sc.TITLE),
                        *((a, 4) for a, _ in sc.HOOKS + sc.NAME_CALLS
                          + sc.VECTORS + sc.SHOWN)):
            o = an.file_offset(self.fw, addr)
            allowed.update(range(o, o + n))
        self.assertEqual(len(self.new), len(self.fw))
        changed = {i for i, (a, b) in enumerate(zip(self.fw, self.new))
                   if a != b}
        self.assertLessEqual(changed, allowed)
        self.assertEqual(self.new[0x0E], fwtool.compute_checksum(self.new))

    def test_code_is_inside_the_first_sound(self):
        _, start, end = struct.unpack("<3I", sc.SOUNDS_HEADER)
        self.assertGreaterEqual(sc.CODE, sc.SOUNDS + start)
        self.assertEqual(sc.END, sc.SOUNDS + end)
        self.assertLessEqual(sc.CODE + os.path.getsize(sc.BINARY), sc.END)

    def test_the_files_in_the_firmware_are_only_sounds(self):
        """After the space of scenes.bin, and before the end of the sounds."""
        (start, n), = [g for g in st.GAPS if g[0] < 0x56E040]
        offset = start - 0x80000 + 0x50             # of the firmware file
        n_sounds, *table = struct.unpack_from(
            "<13I", self.fw, an.file_offset(self.fw, sc.SOUNDS))
        end = sc.SOUNDS + table[n_sounds - 1] + table[-1]
        self.assertGreaterEqual(offset, an.file_offset(
            self.fw, sc.CODE + sc.CODE_MAX - 1) + 1)
        self.assertLessEqual(offset + n * 4096,
                             an.file_offset(self.fw, end - 1) + 1)
        new = bf.build(self.fw, scenes=True, bazz=True, fuzz=True,
                       tone_bender=True)
        self.assertEqual(new[offset:offset + n * 4096],
                         self.fw[offset:offset + n * 4096])

    def test_jumps_stay_inside_the_texts(self):
        self.assertEqual(len(sc.JUMPS), len(sc.HOOKS) + 1)
        self.assertEqual(len(set(sc.JUMPS)), len(sc.JUMPS))
        for j in sc.JUMPS:
            self.assertTrue(any(t <= j and j + 8 <= t + len(sc.JUMPS_TEXT)
                                for t in sc.JUMPS_AT), hex(j))

    def test_rejects_other_firmware(self):
        with self.assertRaises(AsmError):
            sc.install(self.new)
        with self.assertRaises(AsmError):
            sc.install(self.fw, b"SCN2" + bytes(32))


def foot(p, what, n=0, kind=4):
    """The event of a footswitch that is a CTRL: what 1 pressed, 0 released, 2
    held, 3 still held; kind 5: two at once."""
    for i in range(3):
        for at in (0x1FA, 0x202):               # pressed and held: CTRL
            p.uc.mem_write(0x200091A0 + at + 2 * i, b"\x08\0")
    event = 0x20030000
    p.uc.mem_write(event, (1000).to_bytes(4, "little") +
                   bytes((0, 0, what, kind << 4 | n)))
    p.call(0xED28, event)


def ctrl(p, n=0):
    foot(p, 1, n)
    foot(p, 0, n)


class PedalLink(scenes.Link):
    """scenes.Link over the emulated USB."""

    def __init__(self, pedal):
        self.pedal = pedal
        self.pending = b""

    def send(self, op, data, timeout=0):
        tag = scene_probe.SCENES + bytes((op,))
        r = self.pedal.usb(HEADER + b"\x11" + tag + data + b"\xf7")
        head = HEADER + b"\x12" + tag
        for m in r.split(b"\xf7"):
            if m.startswith(head):
                return m[len(head):]
        return None


@unittest.skipUnless(os.path.exists(FW), "firmware not available")
@unittest.skipUnless(emu, "the unicorn package is not available")
class Emulated(unittest.TestCase):
    OPTIONS = dict(bazz=True, fuzz=True, tone_bender=True)

    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            cls.fw = f.read()
        cls.scenes = emu.Pedal(bf.build(cls.fw, scenes=True, **cls.OPTIONS))
        cls.fresh = cls.scenes.snapshot()
        cls._plain = None
        if have_opus():
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "t.wav")
                wav(path, 2)
                cls.stereo = st.convert(path)
                cls.mono = st.convert(path, mono=True)

    @property
    def plain(self):
        cls = type(self)
        if cls._plain is None:
            cls._plain = emu.Pedal(bf.build(self.fw, **self.OPTIONS))
        return cls._plain

    def setUp(self):
        self.scenes.power_on(self.fresh)        # nothing from the last test
        for start, n in st.GAPS:
            self.scenes.flash[start:start + n * 4096] = b"\xff" * n * 4096
        self.scenes.writes = []
        self.link = PedalLink(self.scenes)
        self.store = st.Store(self.link)
        self.link.reload()                      # silence, from the last test
        self.scenes.audio()

    def tearDown(self):
        """Nothing is written outside the gaps and the user patches."""
        for a in self.scenes.writes:
            self.assertTrue(0x778000 <= a < 0x786000 or any(
                s <= a < s + n * 4096 for s, n in st.GAPS), hex(a))

    def load(self, pedal, factory, slot=0):
        """Loads a factory patch from a user slot."""
        o = emu.FACTORY_PATCHES + factory * RECORD
        at = emu.USER_PATCHES + slot * RECORD
        pedal.flash[at:at + RECORD] = pedal.flash[o:o + RECORD]
        return self.reload(pedal, slot)

    def reload(self, pedal, slot=0):
        self.assertEqual(pedal.call(0x25878, slot, 1, emu.PATCH), 0)
        if pedal is self.scenes:
            pedal.loop()
        return pedal.live()

    def use(self, *numbers, files=(), slot=0, mono=(), volume=70):
        """Turns scenes on in a patch."""
        files = dict(files)
        self.store.set_config(slot, volume, [
            (n in numbers, files.get(n), n in mono, 70)
            for n in range(1, 17)])

    def press(self, pedal, ctrl=0):
        pedal.modules, pedal.params, pedal.sysex = [], [], []
        globals()["ctrl"](pedal, ctrl)
        if pedal is self.scenes:
            pedal.loop()
        return pedal.live()

    def save(self, slot=0):
        self.scenes.call(0x28980, slot)
        self.scenes.loop()

    def turn(self, up, times=1):
        """Encoder on the home screen."""
        event = 0x20030000
        for _ in range(times):
            self.scenes.uc.mem_write(event, bytes((0,) * 6 + (up, 0x30)))
            self.scenes.call(0x22F78, event)

    def ask(self, pedal, *data):
        """[(address, data)] of the replies, through the USB buffers."""
        out = []
        for m in pedal.usb(HEADER + bytes((0x11, *data, 0xF7))).split(
                b"\xf7")[:-1]:
            self.assertEqual(m[:9], HEADER + b"\x12")
            out.append((int.from_bytes(m[9:13], "big"), m[13:]))
        return out

    def scene(self):
        return self.link.state()["scene"]

    def blocks(self, n):
        """(left, right) of n audio blocks, with the main loop."""
        out = []
        for i in range(n):
            out += self.scenes.audio()
            if i % 8 == 0:
                self.scenes.loop()
        return [a for a, _ in out], [b for _, b in out]

    def add(self, audio, name="test"):
        return self.store.add(name, audio)

    # --- Patches without scenes ---

    def test_patches_without_scenes_work_as_before(self):
        for factory in range(0, 99, 7):
            with self.subTest(factory=factory):
                self.assertEqual(self.load(self.scenes, factory),
                                 self.load(self.plain, factory))
                for ctrl in (0, 1, 2, 1, 0):
                    self.assertEqual(self.press(self.scenes, ctrl),
                                     self.press(self.plain, ctrl))
                    for what in ("modules", "params", "sysex"):
                        self.assertEqual(getattr(self.scenes, what),
                                         getattr(self.plain, what))
                self.assertEqual(self.scene(), 0)

    def test_save_without_scenes_is_the_original(self):
        for pedal in (self.scenes, self.plain):
            self.load(pedal, 5)
            effect = pedal.live()[2][0]
            pedal.call(0x2AEEC, 2, effect, 1, 33)
            pedal.call(0x28980, 3)
        a, b = (bytes(p.flash[0x778000:0x786000])
                for p in (self.scenes, self.plain))
        self.assertEqual(a[3 * RECORD:4 * RECORD], b[3 * RECORD:4 * RECORD])
        self.assertTrue(all(
            0x778000 <= w < 0x786000 or w in SAFETY
            for w in self.scenes.writes))

    # --- Scenes ---

    def test_only_used_scenes(self):
        self.use(2, 5, 16)
        self.load(self.scenes, 1)
        seen = []
        for ctrl in (0, 1, 2, 1, 0):
            self.press(self.scenes, ctrl)
            seen.append(self.scene())
        self.assertEqual(seen, [2, 5, 16, 0, 2])

    def test_save_in_a_scene_stores_the_differences(self):
        self.use(1, 2)
        base = self.load(self.scenes, 1)
        before = bytes(self.scenes.flash[0x778000:0x786000])
        p = self.scenes
        self.press(p)
        amp, dly = base[2], base[7]
        value = 12 if amp[2][0] != 12 else 13
        p.call(0x2AEEC, 2, amp[0], 0, value)
        p.call(0x4B54, 7, dly[0], 1 - dly[1])
        one = p.live()
        self.save()
        self.assertEqual(self.scene(), 1)       # still there
        self.assertEqual(p.live(), one)
        self.assertEqual(p.flash[0x778000:0x786000], before)
        self.assertEqual(self.press(p), base)   # scene 2: no changes yet
        self.assertEqual(self.press(p), base)   # scene 0
        self.assertEqual(self.press(p), one)
        self.assertEqual(self.reload(p), base)  # as after turning it on
        self.assertEqual(self.press(p), one)
        # Changing only the second does not touch the first.
        self.press(p)
        p.call(0x2AEEC, 2, amp[0], 0, value + 5)
        two = p.live()
        self.save()
        self.assertEqual(self.press(p), base)
        self.assertEqual(self.press(p), one)
        self.assertEqual(self.press(p), two)

    def test_unsaved_changes_in_a_scene_are_lost(self):
        self.use(1)
        base = self.load(self.scenes, 1)
        self.press(self.scenes)
        self.scenes.call(0x2AEEC, 2, base[2][0], 0, 7)
        self.assertEqual(self.press(self.scenes), base)
        self.assertEqual(self.press(self.scenes), base)

    def test_changes_in_scene_0_are_kept(self):
        self.use(1)
        self.load(self.scenes, 1)
        effect = self.scenes.live()[2][0]
        self.scenes.call(0x2AEEC, 2, effect, 1, 33)
        changed = self.scenes.live()
        self.press(self.scenes)
        self.assertEqual(self.press(self.scenes), changed)

    def test_save_in_scene_0_stores_the_patch_and_the_volume(self):
        self.use(1, volume=80)
        base = self.load(self.scenes, 1)
        self.scenes.call(0x2AEEC, 2, base[2][0], 1, 33)
        self.turn(1, 5)                         # not the volume in scene 0
        self.save()
        self.assertEqual(self.store.config(0).volume, 80)
        self.assertEqual(self.reload(self.scenes)[2][2][1], 33)
        self.assertEqual(self.link.state()["general"], 80)

    def test_second_save_does_not_write_again(self):
        self.use(1)
        self.load(self.scenes, 1)
        self.press(self.scenes)
        self.turn(0)
        self.scenes.writes = []
        self.save()
        self.save()
        self.assertEqual([w for w in self.scenes.writes if w not in SAFETY],
                         [st.physical(st.CONFIGS)])
        self.assertEqual(self.store.config(0).scenes[0].volume, 68)

    def test_copy_takes_the_scenes_along(self):
        self.use(1, 3)
        base = self.load(self.scenes, 1)
        self.press(self.scenes)
        self.scenes.call(0x2AEEC, 2, base[2][0], 0, 7)
        one = self.scenes.live()
        self.save()
        self.save(6)                            # from scene 1: the patch
        self.assertEqual(self.reload(self.scenes, 6), base)
        self.assertEqual(self.press(self.scenes), one)
        self.assertEqual(self.press(self.scenes), base)     # scene 3
        self.assertEqual(self.reload(self.scenes), base)    # the original
        self.assertEqual(self.press(self.scenes), one)

    def test_copy_takes_what_is_not_saved_in_the_scene(self):
        """Editing a scene of a patch and saving to another one."""
        self.use(1, 3)
        p = self.scenes
        base = self.load(p, 1)
        self.press(p)
        p.call(0x2AEEC, 2, base[2][0], 0, 7)
        one = p.live()
        before = self.store.config(0), bytes(p.flash[0x778000:0x778000
                                                     + RECORD])
        for _ in range(2):                      # the pedal calls twice
            p.call(0x28980, 8)
        p.loop()
        self.assertEqual((self.scene(), p.live()), (0, base))
        self.assertEqual(self.press(p), one)
        self.assertEqual(self.press(p), base)   # scene 3
        self.assertEqual((self.store.config(0), bytes(
            p.flash[0x778000:0x778000 + RECORD])), before)
        self.assertEqual(self.reload(p), base)
        self.assertEqual(self.press(p), base)   # there it was not saved

    # --- Writes that survive a cut ---

    def saved_patches(self):
        """User patches with different contents, and a SAVE ready."""
        p = self.scenes
        for n in range(16):
            a = emu.USER_PATCHES + n * RECORD
            o = emu.FACTORY_PATCHES + n * RECORD
            p.flash[a:a + RECORD] = p.flash[o:o + RECORD]
        self.use(1)
        self.reload(p, 0)
        on = p.snapshot()
        p.call(0x2AEEC, 2, p.live()[2][0], 1, 33)
        self.addCleanup(p.power_on, on)
        return p, on, p.snapshot(), bytes(p.flash)

    def turn_on(self):
        """As after a power cut: the patch is loaded and the loop starts."""
        p = self.scenes
        p.power_on(self.fresh)
        p.call(0x25878, 0, 1, emu.PATCH)
        p.loop()
        return p.live()

    def test_save_survives_a_cut_anywhere(self):
        p, on, ready, flash = self.saved_patches()
        first, last = 0x778000, 0x77A000
        old = flash[first:last]
        p.fault = lambda n, name, addr: None
        p.commands = 0
        p.call(0x28980, 0)
        total, new = p.commands, bytes(p.flash[first:last])
        self.assertGreater(total, 70)
        self.assertNotEqual(old, new)
        seen = set()
        for at in range(1, total + 1):
            p.flash[:] = flash
            p.power_on(ready)

            def fault(n, name, addr):
                if n == at:                     # half done
                    size = {"erase": 4096, "program": 256}.get(name, 0)
                    for i in range(size // 2):
                        p.flash[addr + i] = 0xFF if size > 256 else 0
                    raise emu.PowerCut
            p.fault, p.commands = fault, 0
            with self.assertRaises(emu.PowerCut):
                p.call(0x28980, 0)
            self.turn_on()
            now = bytes(p.flash[first:last])
            self.assertIn(now, (old, new), at)
            seen.add(now == new)
            self.assertTrue(self.link.state()["enabled"])
        self.assertEqual(seen, {False, True})

    def test_nothing_is_erased_if_it_cannot_write(self):
        """The first write is tried on a sector of the scene mode."""
        p, on, ready, flash = self.saved_patches()
        self.turn_on()
        flash = bytes(p.flash)
        p.fault = lambda n, name, addr: \
            "ignore" if name == "program" else None
        src = 0x20030000
        p.uc.mem_write(src, b"abcd")
        self.assertEqual(p.call(0xF8E4, src, 0x7F0000, 4), 1)
        p.call(0x28980, 0)
        for a, b in ((st.physical(st.CONFIGS), 0x660000),
                     (0x700000, 0x800000)):
            self.assertEqual(p.flash[a:b], flash[a:b])

    def test_the_old_write_lost_the_patches(self):
        """What happened with version 5, with the original function."""
        p = self.plain
        for n in range(16):
            a = emu.USER_PATCHES + n * RECORD
            p.flash[a:a + RECORD] = p.flash[emu.FACTORY_PATCHES:][:RECORD]
        p.call(0x25878, 1, 1, emu.PATCH)

        def cut(n, name, addr):
            if name == "program":
                raise emu.PowerCut
        p.fault = cut
        try:
            with self.assertRaises(emu.PowerCut):
                p.call(0x28980, 1)
        finally:
            p.fault = None
        self.assertEqual(p.flash[0x778000:0x779000], b"\xff" * 4096)

    def test_failures_of_the_flash_are_tried_again(self):
        for kind in ("ignore",):
            for name in ("erase", "program", "enable"):
                p, on, ready, flash = self.saved_patches()
                failed = []

                def fault(n, what, addr):
                    if what == name and len(failed) < 3 and (
                            name == "enable" or addr >> 12 == 0x778):
                        failed.append(n)
                        return kind
                p.fault = fault
                self.assertEqual(p.call(0x28980, 0), 0)
                p.fault = None
                p.loop()
                self.assertEqual(self.reload(p)[2][2][1], 33, (kind, name))
                self.assertEqual(p.flash[0x778000 + RECORD:0x77A000],
                                 flash[0x778000 + RECORD:0x77A000])
                self.assertTrue(self.store.faults())
                p.power_on(on)

    def test_a_hang_in_the_middle_loses_nothing(self):
        """The functions of the firmware wait for ever: power cycle."""
        for name in ("erase", "program"):
            p, on, ready, flash = self.saved_patches()
            p.fault = lambda n, what, addr: \
                "stuck" if what == name and addr >> 12 == 0x778 else None
            with self.assertRaisesRegex(RuntimeError, "still running"):
                p.call(0x28980, 0)
            self.turn_on()
            self.assertEqual(p.flash[0x778000 + RECORD:0x77A000],
                             flash[0x778000 + RECORD:0x77A000])
            self.assertEqual(p.live()[2][2][1], 33)
            p.power_on(on)

    def test_dead_flash_and_the_copy_stays(self):
        """It never works again until the pedal is turned off."""
        p, on, ready, flash = self.saved_patches()
        p.fault = lambda n, name, addr: \
            "ignore" if addr >> 12 == 0x778 and name == "program" else None
        p.call(0x28980, 0)
        p.loop()
        self.assertEqual(self.title()[:4], "ERR ")
        p.call(0x28980, 9)                      # not over the good copy
        self.turn_on()
        self.assertEqual(p.flash[0x778000 + RECORD:0x77A000],
                         flash[0x778000 + RECORD:0x77A000])
        self.assertEqual(p.live()[2][2][1], 33)
        steps = [f["step"] for f in self.store.faults()]
        self.assertIn(st.FAULT_STEPS.index("power cut"), steps)

    # --- The scene on the screen ---

    def title(self):
        """Name that the home screen gets."""
        return self.scenes.string(self.scenes.call(
            0xB340, self.link.state()["patch"]))

    def test_scene_on_the_screen(self):
        p = self.scenes
        p.call(0x25878, 0, 1, emu.PATCH)
        self.load(p, 1)
        name = p.string(p.call(0x15EC8, 0))
        self.assertEqual(self.title(), name)    # no scenes: as always
        self.use(1, 12)
        for text in ("E0 ", "E1 ", "E12 ", "E0 ", "E1 "):
            self.assertEqual(self.title(), (text + name)[:16])
            self.press(p)
        self.reload(p)                          # the editor selects it
        self.assertEqual(self.title(), ("E0 " + name)[:16])
        self.assertEqual(p.string(p.call(0x15EC8, 0)), name)
        self.assertEqual(p.string(p.call(0xB340, 5)),
                         p.string(p.call(0x15EC8, 5)))

    def test_screen_is_drawn_again_on_changing_scene(self):
        p = self.scenes
        self.use(1)
        self.load(p, 1)
        drawn = []
        p.stub(0x224DC, lambda window, slot, *_: drawn.append(slot) or 0)
        self.addCleanup(p.stubs.pop, 0x224DC)
        home = 0x200053FC
        p.uc.mem_write(home + 0x18, bytes(4))
        p.uc.mem_write(emu.STATE + 0x538, b"\1\0\0\0")
        p.loop()
        drawn.clear()
        p.loop()
        self.assertEqual(drawn, [])
        self.press(p)
        p.loop()
        self.assertEqual(drawn, [0])
        p.uc.mem_write(emu.STATE + 0x538, b"\2\0\0\0")   # another screen
        self.press(p)
        self.assertEqual(drawn, [0])

    def test_copy_without_scenes_removes_the_old_ones(self):
        self.use(1, slot=6)
        self.load(self.scenes, 1, slot=2)
        self.save(6)
        self.assertIsNone(self.store.config(6))

    def test_effect_changed_in_a_scene(self):
        """The effect of a module also belongs to the scene."""
        self.use(1, 2)
        p = self.scenes
        base = self.load(p, 1)
        self.press(p)
        effect = 2 if base[7][0] != 2 else 3
        p.call(0x4B54, 7, effect, 1)            # another delay
        p.call(0x2AEEC, 7, effect, 0, 17)
        one = p.live()
        self.assertEqual((one[7][0], one[7][2][0]), (effect, 17))
        self.save()
        self.assertEqual(self.playing(self.press(p)), self.playing(base))
        self.assertEqual(self.playing(self.press(p)), self.playing(base))
        self.assertEqual(self.playing(self.press(p)), self.playing(one))

    @staticmethod
    def with_on(want, zero):
        """want, with the effects on and off as in zero: a scene that does
        not turn them on or off keeps them as scene 0 (version 33)."""
        return [(e, z[1], v) for (e, _, v), z in zip(want[:9], zero)] + \
            want[9:]

    def playing(self, live):
        """Without the parameters the effects do not have; at the end, the
        order of the chain."""
        return [(e, on, v[:self.scenes.call(0x18954, m, e)])
                for m, (e, on, v) in enumerate(live)] + [self.scenes.order(),
                                                         self.exp(),
                                                         self.quick()]

    def move(self, order):
        """As the editor does: FUN_00029584."""
        at = emu.PATCH + 0x1000
        self.scenes.uc.mem_write(at, struct.pack("<9H", *order))
        self.scenes.call(0x29584, at)

    def change_all(self, seed):
        """Moves everything a patch can change, as the user could."""
        p, r = self.scenes, random.Random(seed)
        for m in range(9):
            if m == 4:                          # CAB: only on and off
                effect = p.live()[m][0]
            else:
                effect = r.randrange(min(p.u16(0x803655C0 + 2 * m), 30))
            p.call(0x4B54, m, effect, r.randrange(2))
            for k in range(min(p.call(0x18954, m, effect), 15)):
                p.call(0x2AEEC, m, effect, k,
                       r.randint(0, p.call(0x168CC, m, effect, k)))
        self.move(r.sample(range(9), 9))
        m = r.randrange(9)
        effect = p.u16(0x200091A0 + 0x30E + 2 * m)
        self.assign(m, effect, r.randrange(p.call(0x18954, m, effect)),
                    r.randint(0, 100), r.randint(0, 100))
        p.call(0x2A3E0, 0, r.randrange(2))
        self.place(0)
        m = r.randrange(9)
        effect = p.u16(0x200091A0 + 0x30E + 2 * m)
        p.call(0x2A7A0, r.randrange(3), m, effect,
               r.randrange(p.call(0x18954, m, effect)))
        return self.playing(p.live())

    EXP = 0x200091A0 + 0x49A            # 58 bytes

    def exp(self):
        return bytes(self.scenes.uc.mem_read(self.EXP, 58))

    def place(self, up):
        """The expression pedal, and the calls that take it there."""
        p = self.scenes
        # The calibration: positions, and the curve of the sensor.
        p.uc.mem_write(0x200091A0 + 0x50C, struct.pack("<3H", 0, 0, 4095))
        p.uc.mem_write(0x20004C2C + 44, struct.pack("<2f", 168, 956))
        p.uc.mem_write(0x20004C7C + 2, struct.pack("<H", 4095 * up))
        for _ in range(30):
            p.call(0xBE14, p.call(0x159D0, 1), 0)

    def assign(self, module, effect, param, low=0, high=100):
        """The first of its four, as the editor does."""
        p, at, now = self.scenes, emu.PATCH + 0x1000, self.exp()
        for i, v in enumerate((module, effect, param)):
            p.uc.mem_write(at + 8 * i, struct.pack(
                "<4H", v, *now[5 + 8 * i:8 + 8 * i]))
        p.call(0x2A274, 0, at, at + 8, at + 16)
        for i, v in enumerate((low, high, 0)):
            p.uc.mem_write(self.EXP + 34 + 8 * i, bytes((v,)))

    def reassign(self):
        """What the firmware does with the pedals if the effect changes."""
        for i in range(8):
            e = self.exp()
            if e[4 + i] < 9:
                effect = self.scenes.u16(0x200091A0 + 0x30E + 2 * e[4 + i])
                if e[12 + i] != effect:
                    self.scenes.uc.mem_write(self.EXP + 12 + i,
                                             bytes((effect,)))
                    if e[20 + i] >= self.scenes.call(0x18954, e[4 + i],
                                                     effect):
                        self.scenes.uc.mem_write(self.EXP + 20 + i, b"\0")

    def quick(self):
        """The parameters on the home screen: modules, effects, parameters.
        Those of an effect that is not in use, as the firmware leaves them on
        drawing them: the first parameter of the one in use."""
        q = list(struct.unpack("<9H", self.scenes.uc.mem_read(
            0x200091A0 + 0x4F6, 18)))
        for i in range(3):
            if q[i] < 9:
                effect = self.scenes.u16(0x200091A0 + 0x30E + 2 * q[i])
                if q[3 + i] != effect:
                    q[3 + i], q[6 + i] = effect, 0
        return tuple(q)

    def click(self):
        """The encoder on the home screen. Whether it was for us."""
        event, seen = 0x20030000, 0x200053FC + 0x30
        p = self.scenes
        p.uc.mem_write(event, bytes((0,) * 7 + (0x44,)))
        p.uc.mem_write(0x200053FC + 1, b"\0")
        p.uc.mem_write(seen, b"\xee" * 4)
        p.call(0x22F78, event)
        return p.u32(seen) == 0xEEEEEEEE

    def test_each_scene_has_its_pedal(self):
        self.use(1, 2, 3)
        p = self.scenes
        self.load(p, 1)
        param = lambda n: p.u16(0x200091A0 + 0x326 + 2 * n)
        volume = lambda: p.u16(0x200091A0 + 0x548)
        self.place(0)
        self.assign(0, p.u16(0x200091A0 + 0x30E), 0)
        p.call(0x2A3E0, 0, 0)
        self.save()
        patch = self.exp()
        self.link.go_to(1)
        self.assertEqual(self.exp(), patch)
        p.call(0x4B54, 0, 18, 1)
        self.assign(0, 18, 1, 10, 90)
        p.call(0x2A3E0, 0, 1)
        self.save()
        own = self.exp()
        c = self.store.config(0)
        self.assertEqual([s.own_pedal > 0 for s in c.scenes[:3]],
                         [True, False, False])
        for again in (False, True):
            self.link.go_to(0)
            self.assertEqual(self.exp(), patch)
            # Pressed in scene 0: the others do not get it, 0 keeps it.
            p.call(0x2A3E0, 0, 1)
            pressed = self.exp()
            self.link.go_to(2)
            self.assertEqual(self.exp(), patch)
            self.assertEqual(volume(), 255)     # not in silence
            self.place(1)
            self.place(0)
            self.assertEqual(volume(), 0)       # and then it is the volume
            self.link.go_to(1)
            self.assertEqual(self.exp(), own)
            self.assertEqual(volume(), 255)
            self.place(0)
            self.assertEqual(param(1), 10)
            self.place(1)
            self.assertEqual(param(1), 90)
            notes = self.told(p, 1000)
            # What is assigned, from where to where, and that it is pressed.
            for note in ("0000010001002701", "0000010300000000",
                         "000002000a", "000002015a", "000206240001"):
                self.assertIn(bytes.fromhex(note), notes)
            self.link.go_to(0)
            self.assertEqual(self.exp(), pressed)
            self.reload(p)
            self.assertEqual(self.exp(), patch)
        # A wrong assignment stops the firmware: that of the patch stays.
        c = self.store.config(0)
        c.scenes[2].values = bytes((0xA4, 0, 0xAC, 99, 0x80 | 0x34, 99))
        self.store._write_config(0, c.pack())
        self.reload(p)
        self.link.go_to(3)
        self.assertEqual(self.exp(), patch)

    def test_the_pedal_of_the_patch_moves_the_effect_of_the_scene(self):
        """As the user had it: FX1, first parameter, another effect."""
        p = self.scenes
        self.load(p, 1)
        p.call(0x4B54, 0, 7, 1)
        self.assign(0, 7, 0, 10, 90)
        p.call(0x2A3E0, 0, 0)
        self.save()
        self.use(1)
        self.reload(p)
        self.link.go_to(1)
        p.call(0x4B54, 0, 18, 1)
        self.save()
        for again in (False, True):
            for scene, effect in ((0, 7), (1, 18)):
                self.link.go_to(scene)
                self.assertEqual(p.live()[0][0], effect)
                self.assertEqual(self.exp()[12], effect)
                p.call(0x2A3E0, 0, 1)
                for up, value in ((0, 10), (1, 90)):
                    self.place(up)
                    self.assertEqual(p.live()[0][2][0], value)
            self.reload(p)
        # A parameter that the other effect does not have: the first.
        p.call(0x4B54, 0, 7, 1)
        self.assign(0, 7, 3)
        self.save()
        self.link.go_to(1)
        self.assertEqual((self.exp()[12], self.exp()[20]), (18, 0))

    def test_each_scene_has_its_quick_parameters(self):
        p = self.scenes
        self.load(p, 1)
        p.call(0x2A7A0, 0, 2, p.u16(0x200091A0 + 0x30E + 4), 1)
        self.save()
        self.use(1, 2, 3)
        self.reload(p)
        patch = self.quick()
        self.assertEqual(patch[6], 1)
        self.link.go_to(1)
        self.assertEqual(self.quick(), patch)
        p.call(0x4B54, 0, 18, 1)
        p.call(0x2A7A0, 1, 0, 18, 2)
        own = self.quick()
        self.assertNotEqual(own, patch)
        self.save()
        c = self.store.config(0)
        self.assertEqual([s.own_quick > 0 for s in c.scenes[:3]],
                         [True, False, False])
        self.assertEqual(c.scenes[0].own_pedal, 0)
        for again in (False, True):
            for scene, want in ((2, patch), (1, own), (0, patch)):
                self.link.go_to(scene)
                self.assertEqual(self.quick(), want)
                notes = self.told(p, 1000)
                # FX1 in the second: what FUN_0002611c sends.
                self.assertEqual(bytes.fromhex("0002030003002702") in notes,
                                 scene == 1)
            self.reload(p)
        c.scenes[2].values = bytes((0xE0, 0, 0xE3, 99))      # wrong
        self.store._write_config(0, c.pack())
        self.reload(p)
        self.link.go_to(3)
        self.assertEqual(self.quick(), patch)

    def patch_volume(self, value=None):
        """Patch Volume, 0-255; with a value, as its knob sets it."""
        if value is not None:
            self.scenes.call(0x2B15C, value)
        return self.scenes.u16(0x200091A0 + 0x2F4)

    def test_each_scene_has_its_patch_volume(self):
        """Version 38: what is saved in one, also in 0, is only of it."""
        p = self.scenes
        self.load(p, 1)
        patch = self.patch_volume()
        self.use(1, 2, 3)
        self.reload(p)
        volumes = {0: patch, 1: 255, 2: 0, 3: patch}
        for n in (1, 2):
            self.link.go_to(n)
            self.assertEqual(self.patch_volume(), patch)
            self.patch_volume(volumes[n])
            self.save()
            self.assertEqual(self.patch_volume(), volumes[n])
        for new in (patch, 77, 254):
            self.link.go_to(0)
            self.patch_volume(new)
            self.save()                         # of the patch
            volumes[0] = new
            for again in (False, True):
                for n in (3, 0, 2, 1, 2, 0, 1, 3, 0):
                    self.link.go_to(n)
                    self.assertEqual(self.patch_volume(), volumes[n], (n, new))
                self.reload(p)
                self.assertEqual(self.patch_volume(), new)
        self.assertEqual([s.own_volume for s in self.store.config(0).scenes[:4]],
                         [True, True, True, False])
        self.link.go_to(1)                      # not saved: lost
        self.patch_volume(10)
        self.link.go_to(2)
        self.link.go_to(1)
        self.assertEqual(self.patch_volume(), 255)
        self.link.go_to(0)                      # as the other values of 0
        self.patch_volume(33)
        self.link.go_to(1)
        self.link.go_to(0)
        self.assertEqual(self.patch_volume(), 33)

    def test_the_patch_volume_goes_to_the_dsp_and_to_the_editor(self):
        p, sent = self.scenes, []
        self.load(p, 1)
        patch = self.patch_volume()
        self.use(1, 2)
        self.reload(p)
        self.link.go_to(1)
        self.patch_volume(200)
        self.save()
        self.link.go_to(0)
        self.told(p, 1000, 40)
        p.stub(0x3D80, lambda v, *_: sent.append(v) or 1)
        self.addCleanup(p.stubs.pop, 0x3D80)
        said = []
        p.stub(0x26250, lambda v, *_: said.append(v) or 0)
        self.addCleanup(p.stubs.pop, 0x26250)
        self.link.go_to(1)
        self.assertEqual(sent, [200])           # once
        self.told(p, 1000, 40)
        self.assertEqual(said[-1], 200)
        self.link.go_to(2)
        self.link.go_to(0)                      # the same: not again
        self.assertEqual(sent, [200, patch])
        self.told(p, 1000, 40)
        self.assertEqual(said[-1], patch)

    def test_the_patch_volume_is_copied_with_the_scenes(self):
        p = self.scenes
        self.load(p, 1)
        patch = self.patch_volume()
        self.use(1, 2)
        self.reload(p)
        self.link.go_to(1)
        self.patch_volume(222)
        self.save()
        self.save(7)                            # to another position
        self.assertEqual(p.call(0x25878, 7, 1, emu.PATCH), 0)
        p.loop()
        for n, want in ((0, patch), (1, 222), (2, patch)):
            self.link.go_to(n)
            self.assertEqual(self.patch_volume(), want)
        self.reload(p)
        self.store.copy_effects(0, 2, 1)
        self.link.go_to(2)
        self.assertEqual(self.patch_volume(), 222)
        c = self.store.config(0)                # out of its range
        c.scenes[0].values = bytes((0x91, 0x80 | 0x2C, 2))
        self.store._write_config(0, c.pack())
        self.reload(p)
        self.link.go_to(1)
        self.assertEqual(self.patch_volume(), patch)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_a_sequence_changes_the_patch_volume(self):
        self.tones(0.3, 0.3)
        self.link.go_to(2)
        self.patch_volume(60)
        self.save()
        self.link.go_to(0)
        patch = self.patch_volume()
        self.assertNotEqual(patch, 60)
        for shared, then in ((False, 60), (True, patch)):
            self.one_volume_kept(shared)
            self.link.go_to(0)
            self.press(self.scenes)
            self.assertEqual(self.patch_volume(), patch)
            self.assertEqual(self.until_it_ends(), 2)
            self.assertEqual(self.patch_volume(), then)

    def one_volume_kept(self, on):
        """As one_volume, with all the rest of the scenes as it is."""
        c = self.store.config(0)
        c.master.one_volume = on
        self.store._write_config(0, c.pack())
        self.link.reload()

    def one_volume(self, on):
        """GLOBAL or INDIVIDUAL, stored as the page does it."""
        c = self.store.config(0)
        self.store.set_config(0, c.volume, [
            (s.used, s.file, s.mono, s.volume, s.times) for s in c.scenes],
            master=dataclasses.replace(c.master, one_volume=on))

    def test_one_patch_volume_for_all_the_scenes(self):
        p = self.scenes
        self.load(p, 1)
        self.use(1, 2, 3)
        self.reload(p)
        self.patch_volume(50)
        self.save()
        for n, v in ((1, 70), (2, 40)):
            self.link.go_to(n)
            self.patch_volume(v)
            self.save()

        def all_are(*want):
            for n in (1, 2, 0, 3, 0, 2):
                self.link.go_to(n)
                self.assertEqual(self.patch_volume(), want[n], n)
        own = self.patch_volume
        self.link.go_to(3)
        third = own()
        all_are(50, 70, 40, third)
        self.link.go_to(1)
        self.patch_volume(99)                   # not saved
        self.one_volume(True)
        self.assertEqual(self.patch_volume(), 50)       # at once: that of 0
        all_are(50, 50, 50, 50)
        self.patch_volume(60)                   # in scene 2: for all
        all_are(60, 60, 60, 60)
        self.reload(p)                          # not saved
        all_are(50, 50, 50, 50)
        for n, v in ((1, 61), (3, 255), (0, 5), (2, 60)):
            self.link.go_to(n)
            self.patch_volume(v)
            self.save()                         # in any: stored
            all_are(v, v, v, v)
            self.reload(p)
            all_are(v, v, v, v)
        all_are(60, 60, 60, 60)
        self.save(7)                            # to another position
        self.assertEqual(p.call(0x25878, 7, 1, emu.PATCH), 0)
        p.loop()
        self.assertTrue(self.store.config(7).master.one_volume)
        all_are(60, 60, 60, 60)
        self.load_slot(0)
        self.link.go_to(2)
        self.one_volume(False)
        self.assertEqual(self.patch_volume(), 40)       # at once: its own
        all_are(60, 70, 40, third)
        self.reload(p)
        all_are(60, 70, 40, third)

    def test_shared_volume_changes_only_that_of_the_patch(self):
        """As SAVE in scene 0 with only the volume changed, byte by byte."""
        p = self.scenes
        for slot in (0, 7):                     # 7 lies in two sectors
            for n in range(9):
                a = emu.USER_PATCHES + n * RECORD
                o = emu.FACTORY_PATCHES + (n + 1) * RECORD
                p.flash[a:a + RECORD] = p.flash[o:o + RECORD]
            c = st.Config(master=st.Master(one_volume=True))
            c.scenes[0].used = c.scenes[1].used = True
            self.store._write_config(slot, c.pack())
            self.load_slot(slot)
            area = slice(emu.USER_PATCHES, emu.USER_PATCHES + 9 * RECORD)
            self.link.go_to(0)
            self.save(slot)                     # as the firmware writes it
            self.load_slot(slot)
            before = bytes(p.flash[area])
            self.patch_volume(200)
            self.save(slot)
            want = bytes(p.flash[area])
            self.assertNotEqual(want, before)
            p.flash[area] = before
            self.load_slot(slot)
            live = p.live()
            p.call(0x2AEEC, 2, live[2][0], 1, 33)   # of scene 0, no SAVE
            self.assertNotEqual(p.live(), live)
            self.link.go_to(1)
            self.patch_volume(200)
            self.save(slot)
            self.assertEqual(bytes(p.flash[area]), want, slot)

    def test_the_editor_saves_the_shared_volume(self):
        """As the user did it on 2026-12-23, with the editor's messages."""
        p = self.scenes
        self.load(p, 1)
        self.use(1, 2, 3)
        self.one_volume(True)
        self.reload(p)
        before = self.patch_volume()
        self.link.go_to(1)
        self.patch_volume(70)
        self.assertNotEqual(before, 70)
        p.usb(HEADER + bytes.fromhex("120002060701 00 f7"))
        name = b"A PATCH".ljust(17, b"\0")
        p.usb(HEADER + bytes.fromhex("12100000000100") + name + b"\xf7")
        for _ in range(20):
            p.loop()
        self.load_slot(1)
        self.load_slot(0)
        self.assertEqual(self.patch_volume(), 70)
        self.link.go_to(3)
        self.assertEqual(self.patch_volume(), 70)

    def shared_volume_cut(self, part):
        """The power goes at one of each four commands to the flash."""
        p = self.scenes
        self.saved_patches()
        self.one_volume(True)
        self.reload(p, 0)
        self.link.go_to(1)
        self.patch_volume(222)
        ready, flash = p.snapshot(), bytes(p.flash)
        area = slice(0x778000, 0x77A000)
        old = flash[area]
        p.fault, p.commands = lambda n, name, addr: None, 0
        p.call(0x28980, 0)
        total, new = p.commands, bytes(p.flash[area])
        self.assertNotEqual(old, new)
        self.assertGreater(total, 70)
        for at in range(1 + part, total + 1, 4):
            p.flash[:] = flash
            p.power_on(ready)

            def fault(n, name, addr):
                if n == at:
                    size = {"erase": 4096, "program": 256}.get(name, 0)
                    for i in range(size // 2):
                        p.flash[addr + i] = 0xFF if size > 256 else 0
                    raise emu.PowerCut
            p.fault, p.commands = fault, 0
            with self.assertRaises(emu.PowerCut):
                p.call(0x28980, 0)
            self.turn_on()
            self.assertIn(bytes(p.flash[area]), (old, new), at)
            self.assertTrue(self.store.config(0).master.one_volume, at)

    def test_shared_volume_survives_a_cut_1(self):
        self.shared_volume_cut(0)

    def test_shared_volume_survives_a_cut_2(self):
        self.shared_volume_cut(1)

    def test_shared_volume_survives_a_cut_3(self):
        self.shared_volume_cut(2)

    def test_shared_volume_survives_a_cut_4(self):
        self.shared_volume_cut(3)

    def load_slot(self, slot):
        p = self.scenes
        self.assertEqual(p.call(0x25878, slot, 1, emu.PATCH), 0)
        p.loop()

    def patch_volume_at_random(self, seed):
        """Against a model of what the user has been told."""
        p, r = self.scenes, random.Random(seed)
        self.load(p, 1)
        self.use(1, 2, 3)
        self.reload(p)
        live = zero = patch = self.patch_volume()
        own, scene, shared, log = [None] + [patch] * 3, 0, False, []
        for _ in range(90):
            what = r.choice(("go", "go", "turn", "turn", "save", "switch",
                             "reload"))
            log.append(what)
            if what == "turn":
                live = r.randrange(256)
                self.patch_volume(live)
                log.append(live)
                if shared or not scene:
                    zero = live
            elif what == "go":
                scene = r.randrange(4)
                self.link.go_to(scene)
                log.append(scene)
                live = zero if shared or not scene else own[scene]
            elif what == "save":
                self.save()
                if shared or not scene:
                    patch = live
                else:
                    own[scene] = live
            elif what == "switch":
                shared = not shared
                self.one_volume(shared)
                if scene:
                    live = zero if shared else own[scene]
            else:
                self.reload(p)
                scene, live, zero = 0, patch, patch
            self.assertEqual(self.patch_volume(), live, log)

    def test_patch_volume_at_random_1(self):
        self.patch_volume_at_random(1)

    def test_patch_volume_at_random_2(self):
        self.patch_volume_at_random(2)

    def test_patch_volume_at_random_3(self):
        self.patch_volume_at_random(3)

    def test_copy_and_restore_of_all_the_patches(self):
        p = self.scenes
        area = emu.USER_PATCHES, emu.USER_PATCHES + 14 * 4096
        for slot in range(99):
            o = emu.FACTORY_PATCHES + slot * RECORD
            at = emu.USER_PATCHES + slot * RECORD
            p.flash[at:at + RECORD] = p.flash[o:o + RECORD]
        self.use(1, 2)
        self.reload(p)
        self.link.go_to(1)
        self.change_all(5)
        self.save()
        self.reload(p)
        good = bytes(p.flash[area[0]:area[1]]), self.store.configs()
        zero = self.playing(p.live())
        self.link.go_to(1)
        one = self.playing(p.live())
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.scenes")
            self.assertEqual(st.save_copy(self.store, path), (99, 0, []))
            self.link.go_to(0)
            self.change_all(6)
            self.save()
            for slot in (30, 98):
                at = emu.USER_PATCHES + slot * RECORD
                p.flash[at:at + RECORD] = b"\xff" * RECORD
            self.use(3, slot=30)
            self.reload(p)
            self.assertNotEqual(self.playing(p.live()), zero)
            got = st.restore_copy(self.store, path)
        self.assertEqual([x.split()[0] for x in got["patches"]],
                         ["1", "31", "99"])
        self.assertEqual((bytes(p.flash[area[0]:area[1]]),
                          self.store.configs()), good)
        p.loop()                                # without loading it again
        self.assertEqual(self.scene(), 0)
        self.assertEqual(self.playing(p.live()), zero)
        self.link.go_to(1)
        self.assertEqual(self.playing(p.live()), one)

    def test_patches_from_the_pc_are_checked(self):
        p, data = self.scenes, bytes(range(256)) * 16
        before = bytes(p.flash)
        for sector in (14, 15, 16383):
            with self.assertRaises(st.StoreError):
                self.link.write_patch_sector(sector, data)
        r = self.link.request(14, scenes.number(0, 2) +
                              scenes.number(zlib.crc32(data) ^ 1, 5))
        self.assertEqual(r, b"\2")
        self.assertEqual(bytes(p.flash), before)

    def test_each_scene_has_its_order(self):
        self.use(1, 2, 3)
        p = self.scenes
        self.load(p, 1)
        patch = p.order()
        want = {0: patch, 1: tuple(range(8, -1, -1)), 2: patch,
                3: (patch[1], patch[0], *patch[2:])}
        for scene in (1, 3):
            self.link.go_to(scene)
            self.move(want[scene])
            self.save()
        c = self.store.config(0)
        self.assertEqual([s.own_order for s in c.scenes[:3]],
                         [True, False, True])
        self.assertEqual([len(s.values) for s in c.scenes[:3]], [4, 0, 4])
        for again in (False, True):
            for scene in (0, 1, 2, 3, 2, 0):
                p.orders.clear()
                before = p.order()
                self.link.go_to(scene)
                self.assertEqual(p.order(), want[scene])
                self.assertEqual(p.orders, [want[scene]] * (
                    before != want[scene]))     # only if it changes
                self.assertEqual(self.told(p, 1000)[1],
                                 b"\0\2\6\x0d" + bytes(want[scene]))
            self.reload(p)
        # Another order in the patch does not reach the scenes.
        self.move(want[3])
        self.save()
        self.assertEqual(p.order(), want[3])
        for scene in (1, 2, 3):
            self.link.go_to(scene)
            self.assertEqual(p.order(), want[scene])
        self.assertFalse(self.store.config(0).scenes[2].own_order)
        # A wrong number is not an order.
        c = self.store.config(0)
        c.scenes[0].values = b"\x90\x80\x93\x16"          # 9!
        self.store._write_config(0, c.pack())
        self.reload(p)
        self.link.go_to(1)
        self.assertEqual(p.order(), want[3])

    def test_scenes_are_independent(self):
        """Nothing done in a scene, with or without SAVE, reaches others."""
        for factory in (1, 5, 40):
            with self.subTest(factory=factory):
                self.store.set_config(0, 0, None)
                self.use(1, 2, 3)
                p = self.scenes
                base = self.playing(self.load(p, factory))
                want = [base] * 4
                for scene in (1, 2):
                    self.link.go_to(scene)
                    want[scene] = self.change_all(scene)
                    self.save()
                for k in range(4):              # 3 has never been saved
                    self.link.go_to(k)
                    self.assertEqual(self.playing(p.live()), want[k], k)
                # Scene 0: changed, not stored, and then stored.
                self.link.go_to(0)
                want[0] = self.change_all(9)
                for stored in (False, True, True):
                    if stored:
                        self.save()
                    for k in (1, 2, 3, 0):
                        self.link.go_to(k)
                        # 3, never saved: its effects as in scene 0
                        self.assertEqual(self.playing(p.live()), want[k] if
                                         stored or k != 3 else
                                         self.with_on(want[3], want[0]),
                                         (stored, k))
                self.reload(p)                  # as after turning it on
                for k in (0, 1, 2, 3, 0):
                    self.link.go_to(k)
                    self.assertEqual(self.playing(p.live()), want[k], k)
                # Not stored in scene 2: lost, and no trace in the rest.
                self.link.go_to(2)
                self.change_all(33)
                for k in (0, 1, 2, 3):
                    self.link.go_to(k)
                    self.assertEqual(self.playing(p.live()), want[k], k)

    def test_the_page_notices_a_save(self):
        self.use(1)
        base = self.load(self.scenes, 1)
        self.press(self.scenes)
        marks = {self.store.mark(0)}
        for value in (5, 6):
            self.scenes.call(0x2AEEC, 2, base[2][0], 0, value)
            self.save()
            marks.add(self.store.mark(0))
        self.assertEqual(len(marks), 3)
        self.assertEqual(self.store.mark(1), "ffffffff")

    def test_copy_scene_0_to_a_scene(self):
        self.use(1, 2)
        p = self.scenes
        self.load(p, 1)
        want = []
        for scene in (1, 2, 0):
            self.link.go_to(scene)
            want.append(self.change_all(scene + 5))
            self.save()
        self.store.copy_effects(0, 1)
        for later in (False, True):             # it is a copy, not a link
            for scene, state in ((1, want[2]), (2, want[1])):
                self.link.go_to(scene)
                self.assertEqual(self.playing(p.live()), state)
            self.link.go_to(0)
            if not later:
                self.change_all(50)
                self.save()
        self.store.copy_effects(0, 1, 2)        # from another scene
        for scene in (1, 2):
            self.link.go_to(scene)
            self.assertEqual(self.playing(p.live()), want[1])

    def test_turning_off_in_scene_0(self):
        """As the user found it: SAVE in scene 0 with effects off."""
        self.use(1, 2)
        p = self.scenes
        base = self.load(p, 1)
        for m in range(9):
            p.call(0x4B54, m, base[m][0], 1 - base[m][1])
        self.save()
        zero = p.live()
        self.assertEqual(self.press(p), base)
        self.assertEqual(self.press(p), base)
        self.assertEqual(self.press(p), zero)

    def test_ctrl_only_changes_the_scene(self):
        """As the user found it (version 33): CTRL 3 of the patch turns FX1
        on and off; turned on, not stored, and a scene added: CTRL went to
        scene 1 and turned FX1 off. A scene keeps the effects that it does
        not turn on or off as they are, and the assignment of CTRL is not
        used."""
        p, ST = self.scenes, 0x200091A0
        base = self.load(p, 1)
        p.uc.mem_write(ST + 0x4DA + 2, (p.u16(ST + 0x4DA + 2) | 4)
                       .to_bytes(2, "little"))   # CTRL 3: FX1
        p.call(0x4B54, 1, base[1][0], 0)
        self.save()
        self.use(1, 2)
        self.reload(p)
        p.call(0x4B54, 1, base[1][0], 1)        # on, and not stored
        zero = p.live()
        for scene in (1, 2, 0, 1):
            self.assertEqual(self.press(p, 2), zero)
            self.assertEqual(self.scene(), scene)
        p.call(0x4B54, 3, base[3][0], 1 - base[3][1])
        self.save()                             # its own state in scene 1
        own = p.live()
        self.assertEqual(self.press(p, 2), zero)                # 2
        self.press(p, 2)                                        # 0
        self.assertEqual(self.press(p, 2), own)                 # 1

    def test_ctrl_works_when_pressed_and_holding_is_nothing(self):
        """Version 36: the scene changes when CTRL is pressed, not when it is
        released, and holding it does not tap the tempo any more."""
        p, ST = self.scenes, 0x200091A0
        self.load(p, 1)
        self.use(1, 2)
        self.reload(p)
        tempo = p.u32(ST + 0x4F2)
        for want in (1, 2, 0):
            for what in (1, 2, 3, 3, 0):        # 0 does not come if held
                foot(p, what, 2)
                p.loop()
                self.assertEqual(self.scene(), want)
        self.assertEqual(p.u16(ST + 0x4D4) >> 2 & 1, 0)
        self.assertEqual(p.u32(ST + 0x4F2), tempo)
        p.uc.mem_write(ST + 0x4D4, b"\x04\0")   # it tapped, before
        self.press(p, 2)
        self.assertEqual(self.scene(), 1)
        self.assertEqual(p.u16(ST + 0x4D4) >> 2 & 1, 0)

    def test_held_ctrl_taps_the_tempo_without_scenes(self):
        ST = 0x200091A0
        for p in (self.plain, self.scenes):
            self.load(p, 1)
            foot(p, 1, 2)
            foot(p, 2, 2)
            self.assertEqual(p.u16(ST + 0x4D4) >> 2 & 1, 1)
            foot(p, 2, 2)
            self.assertEqual(p.u16(ST + 0x4D4) >> 2 & 1, 0)

    def test_two_footswitches_at_once_are_not_a_ctrl(self):
        p = self.scenes
        self.use(1, 2, 3)
        self.load(p, 1)
        self.press(p, 2)
        foot(p, 1, 2)
        p.loop()
        self.assertEqual(self.scene(), 2)
        foot(p, 0, 1, kind=5)                   # with the one beside it
        p.loop()
        self.assertEqual(self.scene(), 1)
        self.press(p, 2)
        self.assertEqual(self.scene(), 2)
        foot(p, 0, 1, kind=5)                   # nothing to take back
        p.loop()
        self.assertEqual(self.scene(), 2)
        for what in (1, 2, 3):                  # nor after holding it
            foot(p, what, 2)
        foot(p, 0, 0, kind=5)
        p.loop()
        self.assertEqual(self.scene(), 3)

    def test_other_uses_of_the_footswitches_are_left(self):
        """A CTRL that is the switch of the pedal or taps the tempo, or a
        footswitch that is not a CTRL, does what it did."""
        p, ST = self.scenes, 0x200091A0
        self.use(1)
        self.load(p, 1)
        for use in (1, 2):
            p.uc.mem_write(ST + 0x4D6, bytes((use << 4, 0)))
            self.press(p, 2)
            self.assertEqual(self.scene(), 0)
        p.uc.mem_write(ST + 0x4D6, b"\0\0")
        self.press(p, 2)
        self.assertEqual(self.scene(), 1)

    def test_sixteen_scenes_survive_a_new_patch(self):
        self.use(*range(1, 17))
        p = self.scenes
        base = self.playing(self.load(p, 1))
        for seed in (4, 5):
            self.change_all(seed)
            self.save()                 # it does not fit: "ERR"
        zero = self.playing(p.live())
        for k in range(1, 17):
            self.link.go_to(k)
            self.assertEqual(self.playing(p.live()),
                             self.with_on(base, zero), k)

    def values(self):
        return sum(len(s.values) for s in self.store.config(0).scenes)

    # --- FS TARGET: the external footswitches 4 and 5 ---

    def targets(self, of, used=(1, 2, 3), slot=0, **more):
        """of: {scene: (FS4, FS5)}, a bit for each module."""
        c = st.Config(targets=of.get(0, (0, 0)), **more)
        c.scenes = [dataclasses.replace(
            s, used=n in used, targets=of.get(n, (0, 0)))
            for n, s in enumerate(c.scenes, 1)]
        self.store.write_configs({slot: c})
        self.reload(self.scenes, slot)
        return c

    def lit(self, p=None):
        return sum(on << m for m, (_, on, _) in
                   enumerate((p or self.scenes).live()))

    def external(self, fs, p=None):
        """A whole press of FS4 or FS5, and what changed."""
        p, before = p or self.scenes, self.lit(p)
        for what in (1, 2, 3, 0):               # pressed, held and released
            foot(p, what, fs + 1)
            if what == 1:
                pressed = self.lit(p)
        self.assertEqual(self.lit(p), pressed)  # only when it is pressed
        return before ^ pressed

    def test_targets_change_each_chosen_module_by_itself(self):
        p, r = self.scenes, random.Random(40)
        self.load(p, 3)
        of = {n: (r.randrange(512), r.randrange(512)) for n in range(4)}
        of[2] = 0x1FF, 0
        self.targets(of)
        for scene in (0, 1, 2, 3, 0):
            self.link.go_to(scene)
            parameters = [(e, v) for e, _, v in p.live()]
            for fs in (4, 5, 5, 4, 4):
                for m in range(9):              # mixed, on and off
                    if r.random() < .5:
                        e, on, _ = p.live()[m]
                        p.call(0x4B54, m, e, 1 - on)
                self.assertEqual(self.external(fs), of[scene][fs - 4])
            self.assertEqual(self.link.state()["scene"], scene)
            self.assertEqual([(e, v) for e, _, v in p.live()], parameters)

    def test_targets_change_what_sounds_and_tell_the_editor(self):
        p = self.scenes
        self.load(p, 3)
        self.targets({1: (0x1FF, 0b101)})
        self.link.go_to(1)
        self.told(p, 1000, 40)
        for fs, chosen in ((4, 0x1FF), (5, 0b101)):
            sent, said = [], []
            p.stub(0x3328, lambda m, e, on, *_: sent.append((m, on)) or 1)
            p.stub(0x25DB8, lambda m, e, on, *_: said.append((m, on)) or 0)
            self.external(fs)
            for a in (0x3328, 0x25DB8):
                p.stubs.pop(a)
            want = [(m, on) for m, (_, on, _) in enumerate(p.live())
                    if chosen >> m & 1]
            self.assertEqual(sent, want)        # once each, as it is now
            self.assertEqual(said, want)

    def function_of_external(self, p, function):
        """FS4 and FS5 have this function in the settings of the pedal."""
        seen = []
        p.stub(0xEC9C, lambda a, n, what, *_: seen.append(n) or 0)
        self.addCleanup(p.stubs.pop, 0xEC9C, None)
        return seen

    def test_the_setting_of_the_pedal_only_counts_without_scenes(self):
        p = self.scenes
        self.load(p, 3)
        seen = self.function_of_external(p, 0)
        self.use()                              # stored, but all off
        self.reload(p)
        for fs, n in ((4, 0xB), (5, 0xD)):
            self.assertEqual(self.external(fs), 0)
            self.assertEqual(seen, [n])
            seen.clear()
        self.store.set_config(0, 0, None)       # never had any
        self.reload(p)
        self.external(4), self.external(5)
        self.assertEqual(seen, [0xB, 0xD])
        seen.clear()
        self.assertEqual(p.call(0x25878, 99, 1, emu.PATCH), 0)  # factory
        p.loop()
        self.external(4), self.external(5)
        self.assertEqual(seen, [0xB, 0xD])
        seen.clear()
        self.use(2)                             # scenes and nothing chosen
        self.reload(p)
        for scene in (0, 2):
            self.link.go_to(scene)
            self.assertEqual((self.external(4), self.external(5)), (0, 0))
        self.targets({0: (1, 2)}, used=())      # only of the patch
        self.assertEqual((self.external(4), self.external(5)), (1, 2))
        self.assertEqual(seen, [])

    def test_other_footswitches_are_as_before_with_targets(self):
        p = self.scenes
        self.load(p, 3)
        self.targets({n: (0x1FF, 0x1FF) for n in range(4)})
        for want in (1, 2, 3, 0):
            before = self.lit()
            ctrl(p)
            p.loop()
            self.assertEqual(self.link.state()["scene"], want)
            self.assertEqual(self.lit(), before)

    def test_save_keeps_the_targets_and_what_they_changed(self):
        p = self.scenes
        self.load(p, 3)
        of = {n: (1 << n, 0x100 >> n) for n in range(4)}
        self.targets(of)

        def stored():
            c = self.store.config(0)
            return [c.targets, *(s.targets for s in c.scenes[:3])]
        lit = {}
        for scene in (2, 0, 1):
            self.link.go_to(scene)
            self.assertEqual(self.external(4), of[scene][0])
            lit[scene] = self.lit()
            self.save()
            self.assertEqual(stored(), [of[n] for n in range(4)])
        self.reload(p)
        for scene, want in lit.items():
            self.link.go_to(scene)
            self.assertEqual(self.lit(), want)
            self.assertEqual(self.external(5), of[scene][1])

    def test_targets_go_with_the_patch_to_another_slot(self):
        p = self.scenes
        self.load(p, 3)
        of = {n: (n + 1, 0x1FF - n) for n in range(4)}
        self.targets(of)
        self.link.go_to(1)
        self.save(5)
        self.reload(p, 5)
        c = self.store.config(5)
        self.assertEqual([c.targets, *(s.targets for s in c.scenes[:3])],
                         [of[n] for n in range(4)])

    def test_random_targets_saves_and_changes(self):
        """Against a model of the rules, with SAVE in any scene."""
        p = self.scenes
        for seed in (1, 2):
            r = random.Random(400 + seed)
            self.load(p, 1 + seed)
            of = {n: (r.randrange(512), r.randrange(512)) for n in range(17)}
            self.targets(of, used=range(1, 17))
            scene, lit = 0, self.lit()
            stored = {0: lit}           # never saved: as the patch now
            for step in range(60):
                what = r.random()
                if what < .5:
                    fs = r.choice((4, 5))
                    self.external(fs)
                    lit ^= of[scene][fs - 4]
                elif what < .8:
                    if scene == 0:
                        patch = lit             # E0 stays as it was left
                    scene = r.randrange(17)
                    self.link.go_to(scene)
                    lit = stored.get(scene, patch) if scene else patch
                elif what < .9:
                    self.save()
                    if scene == 0:          # the others stay as they were
                        stored = {n: stored.get(n, stored[0])
                                  for n in range(17)}
                    stored[scene] = lit
                    self.assertEqual(self.link.state()["scene"], scene)
                    if scene:
                        patch = stored[0]
                else:
                    self.reload(p)
                    scene, lit = 0, stored[0]
                self.assertEqual(self.lit(), lit, (seed, step))
            c = self.store.config(0)
            self.assertEqual([c.targets, *(s.targets for s in c.scenes)],
                             [of[n] for n in range(17)])

    def test_effects_that_do_not_fit_with_targets_keep_the_scene(self):
        """The targets take 51 bytes: SAVE says it does not fit and leaves
        everything as it was, targets too."""
        p = self.scenes
        self.load(p, 3)
        c = st.Config(targets=(3, 5))
        n = st.VALUES - st.TARGET_BYTES
        value = b"\x00\x01"
        c.scenes = [dataclasses.replace(s, used=i < 3, targets=(i, 1))
                    for i, s in enumerate(c.scenes)]
        c.scenes[0] = dataclasses.replace(
            c.scenes[0], values=value * (n // 2 - 1))
        self.store.write_configs({0: c})
        self.reload(p)
        self.assertEqual(self.store.config(0), c)
        before = self.store.mark(0)
        self.link.go_to(2)
        self.biggest(p)
        self.save()
        self.assertTrue(self.title().startswith("ERR"), self.title())
        self.assertEqual(self.store.mark(0), before)

    def random_saves(self, seed, scenes, saves, everything):
        """SAVE in any scene, also in 0, changes that one and no other."""
        p, r = self.scenes, random.Random(seed)
        self.store.set_config(0, 0, None)
        self.use(*range(1, scenes + 1))
        self.load(p, 1 + seed % 20)
        want = [self.playing(p.live())] * (scenes + 1)
        for turn in range(saves):
            k = 0 if r.random() < .5 else r.randint(1, scenes)
            self.link.go_to(k)
            for _ in range(r.randint(1, 6)):
                m = r.randrange(9)
                effect = p.live()[m][0]
                if m != 4 and r.random() < .25:
                    effect = r.randrange(min(p.u16(0x803655C0 + 2 * m), 30))
                    p.call(0x4B54, m, effect, r.randrange(2))
                if n := min(p.call(0x18954, m, effect), 15):
                    q = r.randrange(n)
                    p.call(0x2AEEC, m, effect, q,
                           r.randint(0, p.call(0x168CC, m, effect, q)))
            if everything:
                self.change_all(r.randrange(1 << 30))
            self.reassign()
            want[k] = self.playing(p.live())
            self.save()
            self.assertFalse(self.title().startswith("ERR"), "no room")
            self.reload(p)
            for j in range(scenes + 1):
                self.link.go_to(j)
                self.assertEqual(self.playing(p.live()), want[j],
                                 (seed, turn, k, j))

    def test_random_saves_in_two_scenes(self):
        self.random_saves(2, 2, 12, False)

    def test_random_saves_in_five_scenes(self):
        self.random_saves(7, 5, 10, True)

    def test_random_saves_in_twelve_scenes(self):
        self.random_saves(5, 12, 10, False)

    def test_random_saves_in_sixteen_scenes(self):
        self.random_saves(37, 16, 8, False)

    def test_random_saves_of_everything_in_eleven_scenes(self):
        self.random_saves(37, 11, 8, True)

    def test_random_saves_that_failed_before_version_23(self):
        """A time that loaded cut, and the USB queue going round."""
        for seed in (24, 27):
            self.random_saves(seed, 16, 9, False)

    def biggest(self, p, shift=0):
        """The effects with more parameters, with high values."""
        for m in range(9):
            if m == 4:
                effect = p.live()[m][0]
            else:
                count = min(p.u16(0x803655C0 + 2 * m), 80)
                effect = sorted(range(count), key=lambda e: -p.call(
                    0x18954, m, e))[shift]
            p.call(0x4B54, m, effect, 1)
            for k in range(min(p.call(0x18954, m, effect), 15)):
                p.call(0x2AEEC, m, effect, k, p.call(0x168CC, m, effect, k))

    def test_scenes_that_do_not_fit(self):
        """SAVE stores all or nothing, and says it."""
        p = self.scenes
        self.load(p, 1)
        self.biggest(p)
        self.save()
        self.use(*range(1, 17))         # all as scene 0: they take nothing
        self.reload(p)
        big = self.playing(p.live())
        self.assertEqual(self.values(), 0)
        self.biggest(p, 1)              # now they are all different from it
        self.reassign()
        other = self.playing(p.live())
        before = bytes(p.flash)
        p.writes = []
        self.save()
        self.assertTrue(self.title().startswith("ERR "))
        self.assertEqual(self.playing(p.live()), other)     # still there
        self.save(3)                    # and to another place
        self.link.go_to(1)
        self.save(3)                    # also from another scene
        self.assertEqual(p.writes, [])
        self.assertEqual(bytes(p.flash), before)
        for k in range(1, 17):
            self.link.go_to(k)
            self.assertEqual(self.playing(p.live()), big, k)
        self.link.go_to(0)
        self.assertEqual(self.playing(p.live()), other)
        # Eleven fit, whatever they are, and SAVE works again.
        self.store.set_config(0, 0, None)
        self.reload(p)
        self.use(*range(1, 12))
        self.reload(p)
        self.biggest(p, 1)
        self.reassign()
        self.save()
        self.assertTrue(self.title().startswith("E0 "))
        self.assertGreater(self.values(), 1300)
        for k, want in ((1, big), (11, big), (0, other)):
            self.link.go_to(k)
            self.assertEqual(self.playing(p.live()), want)

    def test_a_time_is_not_cut_on_loading(self):
        """With the same effect following the tempo in the last patch."""
        out = 0x20030000
        for m, pick in ((0, 0), (0, -1), (1, 3), (6, 0), (6, -1), (7, 2)):
            p = self.plain
            effect = [e for e in range(p.u16(0x803655C0 + 2 * m))
                      if p.call(0x1B3F8, m, e, out)][pick]
            p.call(0x1B3F8, m, effect, out)
            switch, time = p.u16(out), p.u16(out + 2)
            got = []
            for pedal in (self.plain, self.scenes):
                for slot, values in enumerate(((0, 47), (1, 4))):
                    self.load(pedal, 25, slot)
                    pedal.call(0x4B54, m, effect, 1)
                    for k, v in zip((switch, time), values):
                        pedal.call(0x2AEEC, m, effect, k, v)
                    pedal.call(0x28980, slot)
                self.reload(pedal, 1)
                self.assertEqual(pedal.live()[m][2][time], 4)
                self.reload(pedal, 0)
                got.append(pedal.live()[m][2][time])
            self.assertNotEqual(got[0], 47)     # the official firmware
            self.assertEqual(got[1], 47, (m, effect))

    def test_the_usb_queue_does_not_go_round(self):
        p = self.scenes
        self.use(1, 2)
        self.load(p, 1)
        p.usb(b"")
        p.uc.mem_write(emu.USB + 6, struct.pack("<HH", 9000, 9000))
        p.loop()
        self.assertEqual((p.u16(emu.USB + 6), p.u16(emu.USB + 8)), (0, 0))
        # Not while there is something to be sent.
        p.uc.mem_write(emu.USB + 6, struct.pack("<HH", 9000, 8990))
        p.call(0x3094C)
        self.assertGreaterEqual(p.u16(emu.USB + 6), 9000)
        p.uc.mem_write(emu.USB + 6, struct.pack("<HH", 0, 0))

    def test_damaged_scenes_are_ignored(self):
        self.use(1)
        self.scenes.flash[st.physical(st.CONFIGS) + 100] ^= 1
        self.load(self.scenes, 1)
        self.press(self.scenes)
        self.assertEqual(self.scene(), 0)
        self.assertFalse(self.link.state()["enabled"])

    # --- Encoder ---

    def test_encoder_is_the_volume_only_in_scenes_1_to_16(self):
        cursor = 0x200053FC
        for scenes in (False, True):            # scene 0: as it was
            if scenes:
                self.use(1)
            self.load(self.scenes, 1)
            self.scenes.uc.mem_write(cursor + 3, b"\0")
            at = self.scenes.uc.mem_read(cursor + 1, 1)
            self.turn(1)
            self.assertNotEqual(self.scenes.uc.mem_read(cursor + 1, 1), at)
        self.assertEqual(self.link.state()["general"], 70)
        self.press(self.scenes)
        at = self.scenes.uc.mem_read(cursor + 1, 1)
        self.turn(0, 60)
        s = self.link.state()
        self.assertEqual((s["general"], s["volume"]), (70, 0))
        self.assertEqual(self.scenes.uc.mem_read(cursor + 1, 1), at)

    def volumes(self):
        """In use: general, and those of scenes 1 and 2."""
        out = []
        for k in (1, 2, 0):
            self.link.go_to(k)
            out.append(self.link.state()["volume"])
        return [self.link.state()["general"], *out[:2]]

    def test_volumes_last_until_another_patch_or_save(self):
        self.use(1, 2, volume=60)               # general: 60
        self.load(self.scenes, 3, slot=1)
        self.load(self.scenes, 1)
        self.press(self.scenes)
        self.turn(1, 10)                        # scene 1: 90
        self.press(self.scenes)
        self.turn(0, 20)                        # scene 2: 30
        self.press(self.scenes)
        self.assertEqual(self.volumes(), [60, 90, 30])
        self.assertEqual(self.volumes(), [60, 90, 30])
        self.reload(self.scenes, 1)             # another patch, no SAVE
        self.reload(self.scenes)
        self.assertEqual(self.volumes(), [60, 70, 70])
        for scene in (0, 1, 2):                 # SAVE in any: all of them
            self.link.go_to(1)
            self.turn(1)
            self.link.go_to(2)
            self.turn(0)
            want = self.volumes()
            self.link.go_to(scene)
            self.save()
            self.reload(self.scenes, 1)
            self.reload(self.scenes)
            self.assertEqual(self.volumes(), want)
        self.assertEqual(want, [60, 76, 64])

    # --- Audio ---

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_stereo_file_plays_once_on_its_channels(self):
        self.use(1, files={1: self.add(self.stereo)})
        self.load(self.scenes, 1)
        self.assertEqual(self.blocks(5)[0], [0] * 320)
        self.press(self.scenes)
        n = self.stereo.samples // 64
        left, right = self.blocks(n)
        part = slice(8192, 8192 + 22050)
        for side, own, other in ((left, 220, 331), (right, 331, 220)):
            level = tone(side[part], own)
            self.assertGreater(level, 20 * tone(side[part], other))
            # -23 LUFS in all, two sines: about -23 dBFS each.
            self.assertTrue(0.04 < level / 2 ** 23 < 0.14, level / 2 ** 23)
        self.blocks(3)
        self.assertEqual(self.blocks(50), ([0] * 3200, [0] * 3200))
        self.assertEqual(self.scene(), 1)
        self.assertFalse(self.link.state()["playing"])
        self.assertEqual(self.link.player()[1], 0)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_a_file_sounds_the_times_chosen(self):
        p = self.scenes
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.wav")
            wav(path, 1)
            short = st.convert(path)
        short.samples = 13000                   # not whole frames nor blocks
        a, n = self.add(short), short.samples

        def sound(times, blocks):
            """What is heard, after entering the scene."""
            self.store.set_config(0, 70, [(i < 2, a, False, 70, times)
                                          for i in range(16)])
            self.load(p, 1)
            self.blocks(2)
            self.press(p)
            self.assertEqual(self.scene(), 1)
            self.blocks(1)                      # the next one starts it
            return list(zip(*self.blocks(blocks)))

        once = sound(1, n // 64 + 60)
        self.assertTrue(any(map(any, once[n - 200:n])))
        self.assertFalse(any(map(any, once[n:])))
        three = sound(3, 3 * n // 64 + 60)
        self.assertEqual(three[:3 * n], 3 * once[:n])       # without gaps
        self.assertFalse(any(map(any, three[3 * n:])))
        self.assertEqual(self.link.player()[1], 0)
        self.assertFalse(any(map(any, sound(0, 60))))
        self.assertFalse(self.link.state()["playing"])
        self.assertEqual(self.store.config(0).scenes[0].times, 0)
        # SAVE keeps it, in the scene and when the patch goes elsewhere.
        sound(5, 4)
        self.save()
        self.save(2)
        for slot in (0, 2):
            self.assertEqual(self.store.config(slot).scenes[0].times, 5)
        # Leaving the scene stops it.
        self.reload(p)
        self.press(p)
        self.blocks(20)
        self.link.go_to(0)
        self.blocks(2)
        self.assertFalse(any(map(any, zip(*self.blocks(2 * n // 64)))))

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_mono_checkbox_and_mono_file(self):
        a, b = self.add(self.stereo), self.add(self.mono)
        self.use(1, 2, files={1: a, 2: b}, mono={1})
        self.load(self.scenes, 1)
        for _ in range(2):
            self.press(self.scenes)
            left, right = self.blocks(400)
            self.assertEqual(left, right)
            for f in (220, 331):
                self.assertGreater(tone(left[8192:], f), 2 ** 23 * 0.02)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_balance_of_the_audio(self):
        p, a = self.scenes, self.add(self.stereo)
        part = slice(6400, 6400 + 8820)

        def levels(balance, scene=1):
            self.store.set_config(0, 70, [(i < 2, a, False, 70, 1, i == 1,
                                           20000) for i in range(16)], balance)
            self.load(p, 1)
            self.blocks(2)
            self.link.go_to(scene)
            self.blocks(1)
            left, right = self.blocks(240)
            return tone(left[part], 220), tone(right[part], 331)

        centre = levels(0)
        for balance, want in ((-100, (1, 0)), (100, (0, 1)), (-50, (1, .25)),
                              (30, (.49, 1))):
            for scene in (1, 2):                # 2: also with the filter
                got = levels(balance, scene)
                for g, c, w in zip(got, centre, want):
                    self.assertAlmostEqual(g / c, w, delta=0.02)
        self.save()                             # SAVE keeps it
        self.save(2)
        self.assertEqual([self.store.config(s).balance for s in (0, 2)],
                         [30, 30])
        self.use(1)                             # and the old way to store
        self.assertEqual(self.store.config(0).balance, 30)

    def filtered(self, file, cutoff):
        """What is heard in scene 1 with that cutoff; None: no filter."""
        self.store.set_config(0, 70, [
            (i < 2, file if i == 0 else None, False, 70, 1,
             cutoff is not None, cutoff or st.CUTOFF) for i in range(16)])
        self.load(self.scenes, 1)
        self.blocks(2)
        self.press(self.scenes)
        self.blocks(1)
        return self.blocks(420)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_lowpass_of_the_audio(self):
        """As the Hi Cut of the CAB: the bilinear transform, Q 0.707."""
        def gain(f, cutoff):
            x = (math.tan(math.pi * f / st.RATE) /
                 math.tan(math.pi * cutoff / st.RATE))
            return 1 / math.hypot(1 - x * x, x / 0.707)

        a = self.add(self.stereo)
        plain = self.filtered(a, None)
        part = slice(8192, 8192 + 13230)        # whole cycles, or almost
        for cutoff in (20, 60, 200, 331, 1000, 20000):
            got = self.filtered(a, cutoff)
            for side, f in zip(range(2), (220, 331)):
                with self.subTest(cutoff=cutoff, f=f):
                    ratio = (tone(got[side][part], f) /
                             tone(plain[side][part], f))
                    self.assertAlmostEqual(
                        20 * math.log10(ratio / gain(f, cutoff)), 0, delta=0.3)
        self.assertEqual(self.filtered(a, None), plain)     # off again
        self.assertEqual(self.link.player()[1], 0)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_filters_change_while_the_audio_sounds(self):
        """A STORE (the page's or the pedal's: both read the config again)
        changes the filters at once, without starting the audio again
        (version 33)."""
        a = self.add(self.stereo)

        def config(cutoff):
            self.store.set_config(0, 70, [
                (i < 2, a if i == 0 else None, False, 70, 1,
                 cutoff is not None, cutoff or st.CUTOFF) for i in range(16)])
        config(None)
        self.load(self.scenes, 1)
        self.blocks(2)
        self.press(self.scenes)
        self.blocks(1)
        part = slice(2048, 2048 + 13230)
        before = self.blocks(260)
        # As the pedal's STORE, which writes without stopping the audio: the
        # page's writes stop it, unless op 9 says NO_STOP.
        self.link.send(9, bytes((4,)))
        self.addCleanup(self.link.send, 9, bytes((0,)))
        config(200)
        self.blocks(20)
        after = self.blocks(260)
        x = math.tan(math.pi * 331 / st.RATE) / math.tan(math.pi * 200 / st.RATE)
        want = 1 / math.hypot(1 - x * x, x / 0.707)
        ratio = tone(after[1][part], 331) / tone(before[1][part], 331)
        self.assertAlmostEqual(20 * math.log10(ratio / want), 0, delta=0.5)
        self.assertEqual(self.scene(), 1)

    def through(self, file, own=st.Master(), master=st.Master()):
        """What is heard in scene 1 with those filters."""
        self.store.set_config(0, 70, [
            (i < 2, file if i == 0 else None, False, 70, 1, own.lowpass,
             own.cutoff, own.highpass, own.high_cutoff) for i in range(16)],
            master=master)
        self.load(self.scenes, 1)
        self.blocks(2)
        self.press(self.scenes)
        self.blocks(1)
        return self.blocks(420)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_highpass_and_filters_for_all(self):
        """Alone, together, and all four, against the formula."""
        def gain(f, high, cutoff):
            x = (math.tan(math.pi * f / st.RATE) /
                 math.tan(math.pi * cutoff / st.RATE))
            return (x * x if high else 1) / math.hypot(1 - x * x, x / 0.707)

        a, part = self.add(self.stereo), slice(8192, 8192 + 13230)
        plain = self.through(a)
        off = st.Master()
        for own, master in (
                *((st.Master(True, hz), off)
                  for hz in (20, 60, 200, 331, 1000)),
                (off, st.Master(True, 331)),
                (off, st.Master(lowpass=True, cutoff=200)),
                (st.Master(True, 200, True, 400), off),
                (st.Master(True, 100, True, 900),
                 st.Master(True, 250, True, 300))):
            got = self.through(a, own, master)
            for side, f in zip(range(2), (220, 331)):
                want = 1
                for m in (own, master):
                    if m.highpass:
                        want *= gain(f, True, m.high_cutoff)
                    if m.lowpass:
                        want *= gain(f, False, m.cutoff)
                with self.subTest(own=own, master=master, f=f):
                    ratio = (tone(got[side][part], f) /
                             tone(plain[side][part], f))
                    self.assertAlmostEqual(
                        20 * math.log10(ratio / want), 0, delta=0.3)
        # Nothing is left of these tones, and nothing strange is added.
        got = self.through(a, st.Master(True, 20000))
        self.assertLess(max(map(abs, got[0][8192:])),
                        max(map(abs, plain[0])) / 1000)
        self.assertEqual(self.through(a), plain)        # off again
        self.assertEqual(self.link.player()[1], 0)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_mono_for_all(self):
        """Left 220 Hz, right 331: half of both on each side, also filtered
        and with the balance, which goes after."""
        a, part = self.add(self.stereo), slice(8192, 8192 + 13230)
        levels = lambda got: [[tone(side[part], f) for f in (220, 331)]
                              for side in got]
        (low, _), (_, high) = levels(self.through(a))
        own, f = st.Master(lowpass=True, cutoff=200), st.Master
        filtered = levels(self.through(a, own, f(True, 331)))
        for name, got, want in (
                ("alone", self.through(a, master=f(mono=True)),
                 (low / 2, high / 2)),
                ("filtered", self.through(a, own, f(True, 331, mono=True)),
                 (filtered[0][0] / 2, filtered[1][1] / 2))):
            with self.subTest(name):
                self.assertEqual(got[0], got[1])
                for x, y in zip(levels(got)[0], want):
                    self.assertAlmostEqual(x / y, 1, delta=0.03)
        # Only the right: it has the left too. And so in the next scene.
        self.store.set_config(0, 70, [
            (i < 2, a, False, 70, 1, False, 5000, False, 100)
            for i in range(16)], balance=100, master=f(mono=True))
        self.load(self.scenes, 1)
        self.blocks(2)
        for s in (1, 2):
            self.press(self.scenes)
            self.blocks(1)
            left, right = self.blocks(420)
            with self.subTest(scene=s):
                self.assertEqual(max(map(abs, left[part])), 0)
                self.assertAlmostEqual(tone(right[part], 220) / (low / 2), 1,
                                       delta=0.03)
        self.save()
        self.save(2)
        self.assertEqual([self.store.config(s).master for s in (0, 2)],
                         [f(mono=True)] * 2)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_filters_for_all_are_kept(self):
        a, all_ = self.add(self.stereo), st.Master(True, 1000, False, 60)
        p = self.scenes
        level = tone(self.through(a)[1][8192:8192 + 13230], 331)
        self.store.set_config(0, 70, [
            (i < 2, a, False, 70, 1, False, 5000, i == 0, 90)
            for i in range(16)], master=all_)
        self.load(p, 1)
        self.blocks(2)
        for s in (1, 2):                        # both scenes have it
            self.press(p)
            self.blocks(1)
            got = tone(self.blocks(300)[1][4096:4096 + 13230], 331)
            with self.subTest(scene=s):
                self.assertLess(got, 0.2 * level)
        self.save()
        self.save(2)
        for slot in (0, 2):
            c = self.store.config(slot)
            self.assertEqual(c.master, all_)
            self.assertEqual([s.highpass for s in c.scenes[:3]],
                             [True, False, False])
            self.assertEqual({s.high_cutoff for s in c.scenes}, {90})

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_lowpass_is_of_each_scene_and_is_kept(self):
        p, a = self.scenes, self.add(self.stereo)
        self.store.set_config(0, 70, [
            (i < 2, a, False, 70, 1, i == 0, 60) for i in range(16)])
        self.load(p, 1)
        self.blocks(2)
        heard = []
        for _ in range(2):
            self.press(p)
            self.blocks(1)
            heard.append(tone(self.blocks(300)[1][8192:], 331))
        self.assertLess(heard[0], heard[1] / 20)
        # Leaving a filtered scene: its last block is filtered too.
        self.link.go_to(1)
        self.blocks(1)
        left, _ = self.blocks(200)
        self.link.go_to(2)
        cut, _ = self.blocks(1)
        self.assertLessEqual(max(map(abs, cut)), 1.1 * max(
            map(abs, left[-2000:])))
        # SAVE keeps it, in the scene and when the patch goes elsewhere.
        self.link.go_to(1)
        self.save()
        self.save(2)
        for slot in (0, 2):
            c = self.store.config(slot)
            self.assertEqual([s.lowpass for s in c.scenes[:3]],
                             [True, False, False])
            self.assertEqual({s.cutoff for s in c.scenes}, {60})

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_changing_scene_cuts_without_a_click(self):
        a = self.add(self.stereo)
        self.use(1, 2, files={1: a})
        self.load(self.scenes, 1)
        self.press(self.scenes)
        left, _ = self.blocks(60)
        step = max(abs(x - y) for x, y in zip(left[640:], left[641:]))
        self.press(self.scenes)                 # no file
        cut, _ = self.blocks(1)
        joined = left[-1:] + cut + [0]
        self.assertTrue(any(cut))
        self.assertLess(max(abs(x - y) for x, y in zip(joined, joined[1:])),
                        2 * step)
        self.assertEqual(self.blocks(20)[0], [0] * 1280)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_quick_presses_play_the_last_file_from_its_start(self):
        a, b = self.add(self.mono), self.add(self.stereo)
        self.use(1, 2, files={1: a, 2: b})
        self.load(self.scenes, 1)
        self.press(self.scenes)
        self.press(self.scenes)
        self.blocks(1)
        self.scenes.loop()
        first = self.blocks(40)
        self.assertNotEqual(*first)             # the stereo one
        self.reload(self.scenes)
        self.blocks(2)
        self.link.go_to(2)
        self.blocks(1)
        self.scenes.loop()
        self.assertEqual(self.blocks(40), first)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_volume_changes_the_level(self):
        self.use(1, files={1: self.add(self.mono)})
        self.load(self.scenes, 1)
        self.press(self.scenes)
        before = tone(self.blocks(200)[0][6400:], 220)
        self.turn(0, 10)                        # 70 -> 50: (5/7)^2
        self.blocks(2)
        after = tone(self.blocks(200)[0][6400:], 220)
        self.assertAlmostEqual(after / before, 25 / 49, delta=0.05)
        self.turn(0, 40)
        self.blocks(2)
        self.assertEqual(self.blocks(10)[0], [0] * 640)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_the_click_mutes_all_the_scenes(self):
        """Version 36: from any scene, also 0 and those without audio, until
        another click or another patch."""
        f = self.add(self.mono)
        self.use(1, 2, 3, files={1: f, 2: f})
        self.load(self.scenes, 1)
        self.press(self.scenes)
        self.assertTrue(any(self.blocks(100)[0]))
        self.assertTrue(self.click())
        self.blocks(2)
        self.assertEqual(self.title()[:3], "M1 ")
        self.assertFalse(any(self.blocks(50)[0]))
        self.turn(1)                            # the volume does not end it
        self.blocks(2)
        self.assertFalse(any(self.blocks(50)[0]))
        self.assertTrue(self.link.state()["playing"])       # it goes on
        for title in ("M2 ", "M3 ", "M0 ", "M1 "):
            self.press(self.scenes)
            self.assertEqual(self.title()[:3], title)
            self.assertFalse(any(self.blocks(60)[0]))
        self.assertTrue(self.click())
        self.blocks(2)
        self.assertTrue(any(self.blocks(50)[0]))
        self.assertEqual(self.title()[:3], "E1 ")
        self.link.go_to(0)
        self.blocks(2)                          # it fades out in one
        self.assertTrue(self.click())           # before going in
        self.assertEqual(self.title()[:3], "M0 ")
        self.press(self.scenes)
        self.assertFalse(any(self.blocks(60)[0]))
        self.save()                             # SAVE does not end it
        self.assertEqual(self.title()[:3], "M1 ")
        self.link.go_to(0)
        self.save()
        self.assertEqual(self.title()[:3], "M0 ")
        self.reload(self.scenes)                # loading a patch does
        self.assertEqual(self.title()[:3], "E0 ")
        self.press(self.scenes)
        self.assertTrue(any(self.blocks(100)[0]))

    def test_without_scenes_the_click_does_what_it_did(self):
        self.load(self.scenes, 1)
        self.assertFalse(self.click())

    # --- Sequences ---

    def sequence(self, *links, used=(1, 2, 3, 4, 5), silent=(), times=1,
                 slot=0):
        """Scenes with a short audio; those of links go on to the next."""
        if not hasattr(self, "short"):
            self.short = self.add(dataclasses.replace(
                self.mono, samples=20 * 64))
        c = st.Config()
        for n in used:
            c.scenes[n - 1] = dataclasses.replace(
                c.scenes[n - 1], used=True, times=times,
                file=None if n in silent else self.short,
                goes_on=n in links)
        self.store._write_config(slot, c.pack())
        self.link.reload()

    def until_it_ends(self, most=400):
        """Audio until the scene changes or it is silent; the scene."""
        was = self.scene()
        for _ in range(most):
            self.scenes.audio()
            self.scenes.loop()
            s = self.link.state()
            if s["scene"] != was:
                break
        return self.scene()

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_a_sequence_runs_by_itself_to_its_last_scene(self):
        self.sequence(2, 3)                     # E1, E2-E4, E5
        self.load(self.scenes, 1)
        p = self.scenes
        self.press(p)
        self.assertEqual(self.until_it_ends(), 1)           # on its own
        self.press(p)
        self.assertEqual([self.until_it_ends() for _ in range(3)], [3, 4, 4])
        self.press(p)
        self.assertEqual(self.scene(), 5)
        self.assertEqual(self.until_it_ends(), 5)
        self.press(p)
        self.assertEqual(self.scene(), 0)
        self.assertEqual(self.until_it_ends(60), 0)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_ctrl_cuts_the_sequence_until_a_first_scene(self):
        self.sequence(1, 2, 4)                  # E1-E3, E4-E5
        self.load(self.scenes, 1)
        p = self.scenes
        self.press(p)
        self.assertEqual(self.until_it_ends(), 2)
        self.press(p)                           # in the middle
        self.assertEqual(self.scene(), 3)
        self.assertEqual(self.until_it_ends(), 3)
        self.press(p)                           # the first of the next one
        self.assertEqual(self.until_it_ends(), 5)
        self.press(p)
        self.press(p)                           # round again: E1
        self.press(p)                           # cut in the first one
        self.assertEqual(self.scene(), 2)
        self.assertEqual(self.until_it_ends(), 2)
        for _ in range(5):                      # 3 4 5 0 1
            self.press(p)
        self.assertEqual([self.until_it_ends() for _ in range(3)], [2, 3, 3])

    def steady(self, seconds, hz=440, volume=0.5):
        """A file with a tone, encoded: no silence at its ends."""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.wav")
            n = int(seconds * 44100)
            with wave.open(path, "wb") as w:
                w.setparams((1, 2, 44100, n, "NONE", ""))
                w.writeframes(array.array("h", (
                    int(volume * 32767 * math.sin(2 * math.pi * hz * i / 44100))
                    for i in range(n))).tobytes())
            return st.convert(path, mono=True)

    def tones(self, *seconds, links=None, **more):
        """Scenes 1, 2... with a tone of those lengths, in a sequence."""
        c = st.Config()
        for i, t in enumerate(seconds):
            c.scenes[i] = dataclasses.replace(
                c.scenes[i], used=True, file=self.add(self.steady(t)),
                goes_on=i + 1 < len(seconds) if links is None
                else i + 1 in links, **more)
        self.store._write_config(0, c.pack())
        self.load(self.scenes, 1)
        self.press(self.scenes)

    def silences(self, sound):
        """Lengths of the runs of near silence inside the sound."""
        loud = [i for i, v in enumerate(sound) if abs(v) > 20000]
        return [b - a for a, b in zip(loud, loud[1:]) if b - a > 40]

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_there_is_no_gap_between_the_scenes_of_a_sequence(self):
        """Version 37: the audio of the next one is already behind."""
        lengths = 0.3, 0.7, 0.211, 0.4          # in no way whole blocks
        self.tones(*lengths)
        total = sum(self.store.files[i].samples for i in range(4))
        left, seen = [], []
        for _ in range(total // 64 + 20):
            left += [a for a, _ in self.scenes.audio()]
            self.scenes.loop()
            seen.append(self.scene())
        self.assertEqual(self.silences(left), [])
        loud = [i for i, v in enumerate(left) if abs(v) > 20000]
        self.assertLess(abs(loud[-1] - loud[0] - total), 100)
        at = 0                          # each scene comes with its audio
        for n in range(1, 4):
            at += self.store.files[n - 1].samples
            self.assertLessEqual(abs(seen.index(n + 1) - at / 64), 2)
        self.assertEqual(seen[-1], 4)
        self.assertFalse(self.link.state()["playing"])

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_each_joined_audio_has_its_own_settings(self):
        """Volume, filters and times change at the join, not before."""
        c = st.Config()
        f = self.add(self.steady(0.5, 1000))
        for i, more in enumerate((dict(volume=70, times=2),
                                  dict(volume=35),
                                  dict(volume=70, lowpass=True, cutoff=100),
                                  dict(volume=70))):
            c.scenes[i] = dataclasses.replace(
                c.scenes[i], used=True, file=f, goes_on=i < 3, **more)
        self.store._write_config(0, c.pack())
        self.load(self.scenes, 1)
        self.press(self.scenes)
        n = self.store.files[0].samples
        left = []
        for _ in range(5 * n // 64):
            left += [a for a, _ in self.scenes.audio()]
            self.scenes.loop()

        def level(a, b):
            part = left[int(a * n):int(b * n)]
            return math.sqrt(sum(v * v for v in part) / len(part))
        base = level(0.2, 1.8)
        for a, b, want in ((1.9, 1.98, 1), (2.03, 2.2, 0.25),
                           (2.8, 2.98, 0.25), (3.1, 3.9, 0.01),
                           (4.05, 4.8, 1)):
            self.assertAlmostEqual(level(a, b) / base, want, delta=0.06 * max(
                want, 0.3), msg=(a, b))

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_what_stops_a_sequence_also_drops_the_joined_audio(self):
        """The mute, SAVE, CTRL and a change from the PC come when the next
        audio is already decoded: none of it is heard."""
        p, SCREEN = self.scenes, 0x200091A0 + 0x538
        self.addCleanup(p.uc.mem_write, SCREEN, bytes(p.uc.mem_read(SCREEN, 4)))
        for what in ("mute", "save", "ctrl", "pc", "volume"):
            with self.subTest(what=what):
                p.uc.mem_write(SCREEN, b"\1\0\0\0")
                self.store.refresh()
                self.tones(0.5, 0.5, 0.5)
                n = 0.5 * 44100 / 64
                self.blocks(int(n * 0.6))
                if what == "mute":
                    self.assertTrue(self.click())
                elif what == "save":
                    p.uc.mem_write(SCREEN, b"\3\0\0\0")
                elif what == "ctrl":
                    self.press(p)
                    self.assertEqual(self.scene(), 2)
                elif what == "volume":
                    self.turn(1)
                else:
                    c = self.store.config(0)
                    c.scenes[0].goes_on = False
                    self.store._write_config(0, c.pack())
                    self.link.reload()
                p.loop()
                self.blocks(int(n * (0.5 if what != "ctrl" else 1.1)))
                self.assertEqual(self.scene(), 2 if what in (
                    "ctrl", "volume") else 1)
                if what != "volume":
                    self.assertFalse(any(self.blocks(40)[0]))
                    self.assertFalse(self.link.state()["playing"])
                if what == "save":              # it closes: now it goes on
                    p.uc.mem_write(SCREEN, b"\1\0\0\0")
                    self.blocks(20)
                    self.assertEqual(self.scene(), 2)
                    self.assertTrue(any(self.blocks(40)[0]))
                self.reload(p)                  # it takes the mute off

    def sounds_as_it_says(self, seed):
        """Buttons at any time, also around the joins: what sounds is always
        the audio of the scene on the screen, or nothing."""
        p, rng, SCREEN = self.scenes, random.Random(seed), 0x200091A0 + 0x538
        self.addCleanup(p.uc.mem_write, SCREEN, bytes(p.uc.mem_read(SCREEN, 4)))
        notes = [500 + 400 * i for i in range(5)]
        c = st.Config()
        for i, hz in enumerate(notes):
            c.scenes[i] = dataclasses.replace(
                c.scenes[i], used=True, goes_on=i in (0, 1, 3),
                times=1 + i % 2, file=self.add(self.steady(
                    0.15 + 0.07 * i, hz), str(hz)))
        self.store._write_config(0, c.pack())
        self.load(p, 1)
        muted, seen, heard = False, set(), 0
        for step in range(45):
            what = rng.random()
            if muted and what < 0.5:
                self.click()
                muted = False
            elif what < 0.2 or not self.link.state()["playing"]:
                self.press(p)
            elif what < 0.3:
                self.click()
                muted = not muted
            elif what < 0.35:
                p.uc.mem_write(SCREEN, bytes((rng.choice((1, 3)), 0, 0, 0)))
            elif what < 0.4:
                self.link.reload()
            else:
                p.uc.mem_write(SCREEN, b"\1\0\0\0")
            for _ in range(rng.randint(1, 40)):
                p.audio()
                p.loop()
            for _ in range(3):                  # what was before fades
                before = self.scene()
                sound = []
                for _ in range(12):
                    sound += [a for a, _ in p.audio()]
                    p.loop()
                if self.scene() == before:
                    break
            level = [tone(sound, hz) for hz in notes]
            most = max(range(5), key=lambda i: level[i])
            if level[most] < 100000 or not self.link.state()["playing"]:
                continue                        # it ended
            self.assertFalse(muted, step)
            self.assertEqual(most + 1, self.scene(), (step, level))
            seen.add(most)
            heard += 1
        self.assertGreater(heard, 10)
        self.assertGreater(len(seen), 3)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_what_sounds_is_the_scene_shown(self):
        self.sounds_as_it_says(1)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_what_sounds_is_the_scene_shown_again(self):
        self.sounds_as_it_says(2)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_a_sequence_waits_for_all_the_times(self):
        self.sequence(1, times=3)
        self.load(self.scenes, 1)
        self.press(self.scenes)
        n = 0
        while self.scene() == 1 and n < 400:
            self.scenes.audio()
            self.scenes.loop()
            n += 1
        self.assertEqual(self.scene(), 2)
        self.assertGreaterEqual(n, 60)
        self.assertLess(n, 66)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_muted_no_scene_changes_by_itself(self):
        self.sequence(1, 2, 3)
        self.load(self.scenes, 1)
        p = self.scenes
        self.click()
        self.press(p)
        self.assertEqual(self.until_it_ends(), 1)
        self.click()                            # it ended: CTRL decides
        self.assertEqual(self.until_it_ends(80), 1)
        self.link.go_to(1)
        self.click()
        for _ in range(8):
            p.audio()
            p.loop()
        self.click()                            # it had not ended
        self.assertEqual([self.until_it_ends() for _ in range(3)], [2, 3, 4])

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_no_change_while_the_save_screen_is_open(self):
        self.sequence(1, 2)
        self.load(self.scenes, 1)
        p, SCREEN = self.scenes, 0x200091A0 + 0x538
        self.addCleanup(p.uc.mem_write, SCREEN, bytes(p.uc.mem_read(SCREEN, 4)))
        self.press(p)
        p.uc.mem_write(SCREEN, b"\x03\0\0\0")
        self.assertEqual(self.until_it_ends(), 1)
        before = self.store.config(0)
        self.save()                             # in scene 1, and kept
        self.assertEqual(self.scene(), 1)
        self.assertEqual([s.goes_on for s in self.store.config(0).scenes],
                         [s.goes_on for s in before.scenes])
        p.uc.mem_write(SCREEN, b"\x01\0\0\0")
        self.assertEqual([self.until_it_ends() for _ in range(3)], [2, 3, 3])

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_sequences_that_are_not_right_stop(self):
        """As an older page or a lost file could leave them."""
        p = self.scenes
        self.sequence(1, 2, 3, used=(1, 2, 4))  # 3 is off
        self.load(p, 1)
        self.press(p)
        self.assertEqual([self.until_it_ends() for _ in range(2)], [2, 2])
        self.press(p)
        self.assertEqual(self.scene(), 4)
        self.sequence(1, 2, silent=(2,))        # 2 without audio: it waits
        self.reload(p)
        self.press(p)
        self.assertEqual([self.until_it_ends() for _ in range(2)], [2, 2])
        self.press(p)
        self.assertEqual(self.scene(), 3)
        self.sequence(*range(1, 17), used=range(1, 17))     # 16 has no next
        self.reload(p)
        self.press(p)
        self.assertEqual([self.until_it_ends() for _ in range(16)],
                         [*range(2, 17), 16])

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_a_damaged_audio_stops_the_sequence(self):
        """It is cut before its end: the pedal does not run ahead."""
        self.sequence(1, 2)
        packets, data, at = [], bytearray(self.mono.data), 0
        while at + 2 <= len(data):
            packets.append(at)
            at += 2 + int.from_bytes(data[at:at + 2], "little")
        cut = packets[8]                        # a length that cannot be
        data[cut:cut + 2] = b"\xff\xff"
        bad = self.add(dataclasses.replace(self.mono, data=bytes(data)),
                       "bad")
        c = self.store.config(0)
        c.scenes[1].file = bad
        self.store._write_config(0, c.pack())
        self.load(self.scenes, 1)
        self.press(self.scenes)
        self.assertEqual([self.until_it_ends() for _ in range(2)], [2, 2])
        self.assertFalse(self.link.state()["playing"])
        self.press(self.scenes)
        self.assertEqual(self.scene(), 3)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_the_sequences_survive_a_save_in_scene_0_and_a_copy(self):
        self.sequence(1, 3)
        self.load(self.scenes, 1)
        self.save()
        self.save(5)
        for slot in (0, 5):
            self.assertEqual(st.sequences(self.store.config(slot).scenes),
                             [(1, 2), (3, 4)])

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_damaged_file_does_not_hang(self):
        i = self.add(self.stereo)
        at = st.physical(self.store.files[i].pieces[0][0])
        self.use(1, files={1: i})
        noise = os.urandom(3696)
        self.scenes.flash[at + 400:at + 4096] = noise
        f = self.store.files[i]                 # past the check of the file
        self.store.files[i] = dataclasses.replace(f, check=st.check_of(
            [zlib.crc32(self.scenes.flash[at:at + 4096])]))
        self.store._write_directory()
        self.load(self.scenes, 1)
        self.press(self.scenes)
        self.blocks(300)
        self.reload(self.scenes)
        self.blocks(1)
        self.assertEqual(self.blocks(5)[0], [0] * 320)

    # --- Storage ---

    def fill(self, pieces, i=60):
        """A file that takes the space, without writing it."""
        self.store.files[i] = st.File("x", pieces, sum(
            n for _, n in pieces) * 4096, 1, 0, 1, 0)
        self.store._write_directory()

    def test_files_are_stored_and_deleted_in_every_gap(self):
        data = bytes(range(251)) * 100
        audio = st.Audio(data, 44100, 312, 1, 0, None)
        safe = ((0, 25), (26, 162))
        for taken, pieces, at in (
                (safe, ((591, 7),), 0x786000),
                ((*safe, (591, 106)), ((241, 7),), 0x70E000),
                ((*safe, (591, 106), (241, 106)), ((347, 7),), 0x45C000)):
            self.fill(taken)
            i = self.add(audio, "cañón " + "a" * 60)
            self.assertEqual(self.store.files[i].pieces, pieces)
            self.assertEqual(self.scenes.flash[at:at + len(data)], data)
            self.store.refresh()
            self.assertEqual(self.store.files[i].name, "cañón " + "a" * 16)
            self.assertFalse(self.store.lost(i))
            self.use(4, files={4: i}, slot=9)
            with self.assertRaisesRegex(st.StoreError, "10"):
                self.store.delete(i)
            self.use(4, slot=9)
            self.store.delete(i)
            self.assertIsNone(st.Store(self.link).files[i])

    def sound(self, i):
        """What the file plays, from its first sample."""
        self.use(1, files={1: i})
        self.load(self.scenes, 1)
        self.blocks(2)                          # the last one is cut
        self.press(self.scenes)
        left = self.blocks(len(self.stereo.data) // 4096 * 130 + 200)[0]
        start = next((k for k, v in enumerate(left) if v), None)
        if start is None:
            return None
        while not left[-1]:
            left.pop()
        return left[start:]

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_a_file_sounds_the_same_in_every_gap(self):
        want = self.sound(self.add(self.stereo))
        self.assertGreater(len(set(want)), 1000)
        n = self.store.files[0].sectors
        self.assertGreater(n, 1)
        data = self.stereo.data
        first = self.store.files[0]
        for pieces in (((591, n),), ((241, n),), ((347, n),),
                       ((696, 1), (346, n - 1)) if n == 2 else
                       ((696, 1), (346, 1), (347, n - 2)),
                       ((24, 1), (589, n - 1)) if n < 4 else
                       ((24, 1), (590, 1), (26, 1), (241, n - 3))):
            f = dataclasses.replace(first, pieces=pieces)
            self.store.files[0] = dataclasses.replace(
                f, check=self.store._write_file(f, data, lambda *_: None))
            self.store._write_directory()
            self.assertEqual(self.sound(0), want, pieces)
            # Without any of its pieces, silence and not noise.
            for sector, _ in pieces:
                at = st.physical(sector)
                kept = bytes(self.scenes.flash[at:at + 4096])
                for other in (b"\xff" * 4096, b"\x40\0" * 2048):
                    self.scenes.flash[at:at + 4096] = other
                    self.assertTrue(self.store.lost(0))
                    self.assertIsNone(self.sound(0))
                self.scenes.flash[at:at + 4096] = kept
        # As stored before version 23, also in the second gap.
        self.store.files[0] = dataclasses.replace(
            first, pieces=((241, n),), check=None)
        for k in range(n):
            self.link.write_sector(241 + k, data[4096 * k:4096 * (k + 1)]
                                   .ljust(4096, b"\xff"))
        self.store._write_directory()
        self.assertEqual(self.sound(0), want)

    def test_a_file_in_the_wrong_place_is_not_played(self):
        i = self.add(self.stereo)
        f, n = self.store.files[i], self.store.files[i].sectors
        for pieces in (((180, n + 10),), ((24, n + 1),), ((697, n),),
                       ((340, n + 10),), ((589, n + 10),), ((0, 1),)):
            self.store.files[i] = dataclasses.replace(f, pieces=pieces)
            self.store.files[i].check = st.check_of(
                [self.link.sector_crc(s) if s < 697 else 0
                 for s, _ in pieces])
            self.store._write_directory()
            self.assertIsNone(self.sound(i), pieces)

    def test_changes_from_the_pc_keep_what_save_stored(self):
        self.use(1)
        base = self.load(self.scenes, 1)
        self.press(self.scenes)
        self.scenes.call(0x2AEEC, 2, base[2][0], 0, 7)
        one = self.scenes.live()
        self.save()
        self.scenes.call(0x2AEEC, 2, base[2][0], 0, 9)      # not saved
        edited = self.scenes.live()
        self.use(1, 2)                          # stays where it is
        self.assertEqual(self.scene(), 1)
        self.assertEqual(self.scenes.live(), edited)
        self.save()                             # and stores the scene
        self.assertEqual(self.press(self.scenes), base)     # scene 2
        self.assertEqual(self.press(self.scenes), base)     # scene 0
        self.assertEqual(self.press(self.scenes), edited)
        self.assertNotEqual(one, edited)
        self.use(2)                             # scene 1 is removed
        self.assertEqual(self.scene(), 0)
        self.assertEqual(self.scenes.live(), base)
        self.store.set_config(0, 0, None)
        self.assertIsNone(self.store.config(0))
        self.assertFalse(self.link.state()["enabled"])

    def test_write_is_refused_if_it_is_not_right(self):
        ones = zlib.crc32(b"\1" * 4096)
        for o in range(0, 4096, 112):
            self.link.check(4, scenes.number(o, 2) + scenes.pack7(
                b"\1" * min(112, 4096 - o)))
        self.scenes.writes = []
        for sector, crc in ((30, ones ^ 1), (st.SECTORS, ones),
                            (st.SECTORS + 5, ones), (0x3FFF, ones)):
            r = self.link.request(5, scenes.number(sector, 2) +
                                  scenes.number(crc, 5))
            self.assertEqual(r, b"\2" if crc != ones else b"\0")
        r = self.link.request(4, scenes.number(4095, 2) +
                              scenes.pack7(b"ab"))
        self.assertEqual(r, b"\0")
        self.assertEqual(self.scenes.writes, [])

    def test_the_read_fifo_is_never_emptied_twice(self):
        for k in range(3):
            self.link.write_sector(st.CONFIGS, bytes((k,)) * 4096)
            self.link.read_sector(st.CONFIGS)
            self.scenes.call(0x23854, 0x700000, 4096, 0x20030000)
            self.assertFalse(self.scenes.wedged)

    def test_the_notices_tell_each_step_of_a_write(self):
        p = self.scenes
        self.addCleanup(p.power_on, p.snapshot())
        head = HEADER + b"\x12" + scene_probe.SCENES + b"\x0a"
        data = bytes(range(256)) * 16

        def order(options):
            """Steps noted by one write, and by the main loops after it."""
            self.link.check(9, bytes((options,)))
            for o in range(0, 4096, 112):
                self.link.check(4, scenes.number(o, 2) +
                                scenes.pack7(data[o:o + 112]))
            p.loop()
            r = p.usb(HEADER + b"\x11" + scene_probe.SCENES + b"\x05" +
                      scenes.number(150, 2) +
                      scenes.number(zlib.crc32(data), 5) + b"\xf7")
            notes = [m[len(head):] for m in r.split(b"\xf7")
                     if m.startswith(head)]
            self.assertTrue(all(len(m) + 14 <= 64 for m in notes))
            self.assertEqual(self.store_sector(150), data)
            return [scene_probe.unpack7(m)[0] for m in notes]

        steps = [s for s in order(1) if s < 20]
        self.assertEqual(steps[:5], [1, 2, 3, 5, 4])
        self.assertEqual(steps[-4:], [9, 10, 11, 12])
        for options in (1, 3, 5, 7, 9):     # the same data: no write
            check = [] if options & 8 else [5]
            self.assertEqual([s for s in order(options) if s < 20],
                             [1, 2, 3, *check, 4, 10, 11, 12])
        self.assertEqual(order(0), [])

    def test_the_import_of_the_editor_drops_the_scenes(self):
        """With its real function, called from its real place."""
        p = self.scenes
        self.addCleanup(p.power_on, p.snapshot())
        buffer = 0x2000EB18
        kept = (1, 4, 7)            # 1 and 4 share the sector of 0 and 5
        for slot in kept:
            self.use(3, slot=slot)
        others = [self.store.config(slot) for slot in kept]
        self.use(1, 2, slot=0)
        self.reload(p)
        self.press(p)                       # in a scene of the loaded patch
        for slot in (5, 0, 98):             # 0 is loaded; 98 has no scenes
            if slot == 5:
                self.use(1, 2, slot=slot)
            self.assertEqual(self.store.config(slot) is None, slot == 98)
            at = 0x778000 + slot * 0x22C
            old = bytes(p.flash[at:at + 0x22C])
            p.uc.mem_write(buffer, bytes(0x39A))
            p.uc.mem_write(buffer + 2, bytes((slot >> 4, slot & 15)))
            p.uc.reg_write(emu.UC_ARM_REG_SP, emu.STACK)
            p.uc.reg_write(emu.ARGS[0], buffer)
            p.error = None
            p.uc.emu_start(0x2CE9E | 1, 0x2CEA2, count=20_000_000)
            self.assertIsNone(p.error)
            self.assertEqual(p.uc.reg_read(emu.UC_ARM_REG_PC), 0x2CEA2)
            p.loop()
            self.assertNotEqual(bytes(p.flash[at:at + 0x22C]), old)
            self.assertIsNone(self.store.config(slot))
            self.assertEqual(self.scene(), 0)
            self.assertEqual([self.store.config(s) for s in kept], others)

    def test_the_save_screen_asks_before_losing_scenes(self):
        """With its real function; only the windows are simulated."""
        p = self.scenes
        self.addCleanup(p.power_on, p.snapshot())
        texts, fake = [], {
            0x3329A: lambda w, *_: w,               # window = its number
            0x33204: lambda w, n, *_: n,
            0x2D66E: lambda w, a, *_: (texts.append((w, p.string(a))), 0)[1],
            0x21D46: lambda w, to, *_: 0}           # name being written
        p.stubs.update(fake)
        self.addCleanup(lambda: [p.stubs.pop(a) for a in fake])
        screen = struct.unpack("<I", p.uc.mem_read(0x28CB0, 4))[0]
        self.assertNotEqual(screen, 0x44A05)
        ask, plain = (0x831, "ERASE ITS SCENES?"), (0x831, "SAVE")
        slot = 0x200055E8

        def press(button, code=2):
            m = 0x20030000
            p.uc.mem_write(m, struct.pack("<4I", 0x26, 1, button, code))
            p.call(screen & ~1, m)
            out = texts[:]
            texts.clear()
            return out

        def go_to(n):
            p.uc.mem_write(slot, struct.pack("<I", n))

        for loaded_has in (False, True):
            self.use(*((1,) if loaded_has else ()), slot=0)
            if not loaded_has:
                self.store.set_config(0, None, None)
            self.use(1, 2, slot=1)
            self.use(3, slot=2)
            self.store.set_config(4, None, None)
            self.reload(p)
            before = bytes(p.flash)
            go_to(1)
            self.assertEqual(press(0x802, 1), [])       # pressed
            self.assertEqual(press(0x802), [ask])
            self.assertEqual(bytes(p.flash), before)
            self.assertEqual(press(0x805), [plain])     # previous: to 0
            self.assertEqual(p.u32(slot), 0)
            go_to(1)
            self.assertEqual(press(0x802), [ask])       # asks again
            go_to(2)
            self.assertEqual(press(0x802), [ask])       # and for each one
            self.assertEqual(bytes(p.flash), before)
            self.assertEqual(press(0x802), [])
            p.loop()
            self.assertNotEqual(bytes(p.flash), before)
            self.assertEqual(self.store.config(2) is not None, loaded_has)
            self.assertIsNotNone(self.store.config(1))
            self.reload(p)
            go_to(4)                                    # it has no scenes
            before = bytes(p.flash)
            self.assertEqual(press(0x802), [])
            self.assertNotEqual(bytes(p.flash), before)
            self.reload(p)
            go_to(0)                                    # its own place
            self.assertEqual(press(0x802), [])

    def test_the_editor_is_told_when_the_page_changes_the_scene(self):
        p = self.scenes
        self.addCleanup(p.power_on, p.snapshot())
        self.load(p, 15)                        # has a synced time
        self.use(1)
        self.reload(p)
        p.uc.mem_write(0x200091A0 + 0x4F2, struct.pack("<H", 500))  # tempo
        self.press(p)                       # scene 1, with another value
        effect = p.u16(0x200091A0 + 0x30E)
        value = p.u16(0x200091A0 + 0x326) ^ 1
        p.call(0x2AEEC, 0, effect, 0, value)
        self.save()
        for scene, shown in ((0, value ^ 1), (1, value)):
            r = p.usb(HEADER + b"\x11" + scene_probe.SCENES + b"\x03" +
                      bytes((scene,)) + b"\xf7")
            told = [m for m in r.split(b"\xf7")
                    if m.startswith(HEADER + b"\x12\x10\x01\x00\x02")]
            self.assertEqual([m[-3:] for m in told],
                             [bytes((0, shown >> 7, shown & 127))])
            self.assertEqual(p.u32(0x2000621C), 0)

    def told(self, p, ms, turns=19):
        """What the pedal tells the editor after `ms`, without the header."""
        p.uc.mem_write(emu.USB + 4, struct.pack("<H", 1))        # connected
        p.uc.mem_write(0x20004C14, struct.pack(
            "<I", p.u32(0x20004C14) + ms))
        collect, p.packets = p.stubs.pop(0x2C0FC), b""
        try:
            for _ in range(turns):
                p.loop()
                before = None
                while before != len(p.packets):
                    before = len(p.packets)
                    p.call(0x20A78)
        finally:
            p.stubs[0x2C0FC] = collect
        out = b""
        for i in range(0, len(p.packets), 4):
            n = {5: 1, 6: 2}.get(p.packets[i] & 15, 3)
            out += p.packets[i + 1:i + 1 + n]
        return [m[9:] for m in out.split(b"\xf7") if m.startswith(HEADER)]

    LOADED = b"\x00\x02\x06\x04\x01"

    def check_told(self, p, notes):
        """The patch loaded first, and then every value there is now."""
        state = 0x200091A0
        self.assertEqual(notes[0], self.LOADED +
                         bytes((p.u16(state + 0x1E6) + 1,)))
        self.assertEqual(len([m for m in notes
                              if m.startswith(self.LOADED)]), 1)
        for m in range(9):
            head = bytes((0x10, m + 1, 0))
            effect = p.u16(state + 0x30E + 2 * m)
            count = min(p.call(0x18954, m, effect), 15)
            got = {n[6]: n[7] << 7 | n[8] for n in notes
                   if n.startswith(head + b"\x02")}
            live = {i: p.u16(state + 0x326 + 0x1E * m + 2 * i)
                    for i in range(count)}
            # A time that follows the tempo would be sent multiplied.
            buf = emu.PATCH + 0x1000
            n = p.call(0x1B3F8, m, effect, buf)
            for k in range(n):
                switch, time = p.u16(buf + 6 * k), p.u16(buf + 6 * k + 2)
                if live[switch]:
                    self.assertNotIn(time, got)
                    del live[time]
                    self.tempo = True
            self.assertEqual(got, live)
            self.assertEqual([n[4] for n in notes
                              if n.startswith(head + b"\x00")],
                             [p.uc.mem_read(state + 0x48E + m, 1)[0] * 127])

    def test_the_editor_gets_all_the_values(self):
        p = self.scenes
        self.addCleanup(p.power_on, p.snapshot())
        self.load(p, 15)                        # has a synced time
        self.use(1)
        self.reload(p)
        self.told(p, 1000, 30)
        self.assertEqual(self.told(p, 1000), [])        # once only
        self.press(p)
        self.assertEqual(self.told(p, 50), [])          # several presses, once
        self.check_told(p, self.told(p, 100))
        self.assertTrue(self.tempo)             # this patch has one
        self.assertEqual(self.told(p, 1000), [])
        self.save()                                     # in a scene
        self.assertEqual(self.told(p, 400), [])  # the editor is not ready yet
        self.check_told(p, self.told(p, 200))
        p.call(0x25878, 2, 1, emu.PATCH)        # this patch has no scenes
        self.assertEqual([m for m in self.told(p, 1000)
                          if m.startswith(self.LOADED)], [])
        p.call(0x25878, 0, 1, emu.PATCH)
        self.told(p, 0, 1)
        self.check_told(p, self.told(p, 200))

    def test_the_editor_is_not_told_while_it_asks(self):
        p = self.scenes
        self.addCleanup(p.power_on, p.snapshot())
        self.use(1)
        self.reload(p)
        self.told(p, 1000, 30)
        self.press(p)
        p.uc.mem_write(0x2000621C, struct.pack("<I", 1))
        self.assertEqual(self.told(p, 1000), [])
        p.uc.mem_write(0x2000621C, struct.pack("<I", 0))
        self.check_told(p, self.told(p, 0))

    def test_no_code_is_fetched_from_where_there_is_none(self):
        """The MPU, with the real values of the firmware's FUN_000057d0."""
        p = self.scenes
        self.addCleanup(p.power_on, p.snapshot())
        ctrl, rnr, rbar, rasr = range(0xE000ED94, 0xE000EDA4, 4)
        banks, state = {}, {"region": 0}

        def write(uc, access, addr, size, value, _):
            if addr == rnr:
                state["region"] = value
                uc.mem_write(rasr, struct.pack("<I", banks.get(value, 0)))
            elif addr in (rbar, rbar + 8):      # with its region in it
                state["region"] = value & 15
            elif addr in (rasr, rasr + 8):
                banks[state["region"]] = value

        hook = p.uc.hook_add(emu.UC_HOOK_MEM_WRITE, write, begin=ctrl,
                             end=rasr + 0x18)
        self.addCleanup(p.uc.hook_del, hook)
        p.power_on(self.fresh)
        p.call(0x57D0)
        before = dict(banks)
        self.assertEqual(sorted(before), list(range(9)))
        self.assertEqual(p.u32(ctrl), 5)
        self.assertFalse(any(v >> 28 & 1 for v in before.values()))
        for _ in range(2):
            p.loop()
            self.assertEqual(banks, {n: v | (n < 4) << 28
                                     for n, v in before.items()})

    def test_the_usb_tells_where_the_main_program_hangs(self):
        p = self.scenes
        self.addCleanup(p.power_on, p.snapshot())
        p.stubs[0x2FCB4] = lambda *a: 0         # the USB driver
        self.addCleanup(p.stubs.pop, 0x2FCB4)
        p.uc.mem_write(emu.USB + 4, struct.pack("<H", 1))    # connected
        frame = (1, 2, 3, 4, 5, 0x6789, 0x12344, 0x01000000)
        top, stack = emu.STACK - 0x100, emu.STACK
        head = HEADER + b"\x12" + scene_probe.SCENES + b"\x0c"

        def run(vector, times, loop):
            p.packets = b""
            collect = p.stubs.pop(0x2C0FC)
            emu.STACK = top
            p.uc.mem_write(top, struct.pack("<12I", *frame, 8, 0x4AC3D, 9,
                                            0x20001))
            try:
                for _ in range(times):
                    p.cycles = (p.cycles + 600_000_000) & 0xFFFFFFFF
                    p.call(vector, 0)
                    p.uc.mem_write(0x200091A0 + 0x584, bytes(2))    # sent
                    if loop:
                        emu.STACK = stack
                        p.loop()
                        emu.STACK = top
            finally:
                emu.STACK = stack
                p.stubs[0x2C0FC] = collect
            out = b""
            for i in range(0, len(p.packets), 4):
                n = {5: 1, 6: 2}.get(p.packets[i] & 15, 3)
                out += p.packets[i + 1:i + 1 + n]
            return [struct.unpack("<10I", scene_probe.unpack7(m[len(head):]))
                    for m in out.split(b"\xf7")[:-1]
                    if m.startswith(head)]

        for at, _ in sc.VECTORS[:2]:
            vector = p.u32(at) & ~1
            p.loop()
            self.assertEqual(run(vector, 8, True), [])
            p.loop()
            notes = {n[0]: n for n in run(vector, 12, False)}
            self.assertEqual(set(notes), {0, 1, 2, 3})
            self.assertEqual(notes[0][2:], (0x12344, 0x6789, 0x01000000,
                                            1, 2, 3, 4, 5))
            self.assertEqual(notes[1][1], top)
            self.assertEqual(notes[2][1:3], (0x4AC3D, 0x20001))

    def test_a_fault_of_the_processor_is_told(self):
        p = self.scenes
        before = p.snapshot()
        self.addCleanup(p.power_on, before)
        self.addCleanup(p.stubs.pop, 0x306B8)
        self.addCleanup(p.stubs.pop, 0x306AC)
        attended = []
        p.stub(0x306B8, lambda *_: (attended.append(112), 0)[1])
        p.stub(0x306AC, lambda *_: (attended.append(113), 0)[1])
        uc = p.uc
        head = HEADER + b"\x12" + scene_probe.SCENES + b"\x0d"
        for sp, good in ((emu.STACK - 0x200, True), (0x30, False)):
            p.power_on(before)
            uc.mem_write(emu.USB + 4, struct.pack("<H", 1))
            if good:
                uc.mem_write(sp, struct.pack("<10I", 1, 2, 3, 4, 5, 0x6789,
                                             0x2AEEC, 0x01000000, 8, 0x4AC3D))
            uc.mem_write(0xE000E20C, struct.pack("<I", 3 << 16))
            uc.mem_write(0xE000ED28, struct.pack("<I", 0x8200))
            attended.clear()
            p.packets, p.error, notes = b"", None, {}
            collect = p.stubs.pop(0x2C0FC)
            for r, v in zip(emu.SAVED, range(0x40, 0x48)):
                uc.reg_write(r, v)
            uc.reg_write(emu.UC_ARM_REG_SP, sp)
            uc.reg_write(emu.UC_ARM_REG_LR, 0xFFFFFFF9)
            try:
                uc.emu_start(p.u32(4 * 3), emu.RETURN, count=400_000)
            finally:
                p.stubs[0x2C0FC] = collect
            self.assertIsNone(p.error)
            out = b""
            for i in range(0, len(p.packets), 4):
                n = {5: 1, 6: 2}.get(p.packets[i] & 15, 3)
                out += p.packets[i + 1:i + 1 + n]
            for m in out.split(b"\xf7")[:-1]:
                self.assertTrue(m.startswith(head))
                v = struct.unpack("<10I", scene_probe.unpack7(m[len(head):]))
                notes[v[0]] = v[1:]
            self.assertEqual(set(notes), {0, 1, 2, 3})
            queue = (p.u16(emu.USB + 6) - p.u16(emu.USB + 8)) % 0x2400
            self.assertLess(queue, 200)                 # none pile up
            self.assertEqual(notes[1][0], 0x8200)
            self.assertEqual(notes[1][4:6], (sp, 0xFFFFFFF9))
            self.assertEqual(notes[3][:8], tuple(range(0x40, 0x48)))
            self.assertEqual(set(attended), {112, 113})
            self.assertEqual(p.u32(0xE000E28C), 3 << 16)
            if good:
                self.assertEqual(notes[0][:8], (0x2AEEC, 0x6789, 0x01000000,
                                                1, 2, 3, 4, 5))
                self.assertEqual(notes[1][7], p.u32(0x2AEEC))
                self.assertEqual(notes[2][0], 0x4AC3D)
            else:
                self.assertEqual(notes[0][:3], (0, 0, 0))

    def test_reads_the_memory(self):
        with open(sc.BINARY, "rb") as f:
            code = f.read()
        for o in (0, 0x10000):
            r = self.link.check(11, scenes.number(sc.CODE + o, 5))
            self.assertEqual(r, code[o:o + 256])
        for a in (0x7FFFFFFF, 0x81FFFF01, 0x402A8000):
            self.assertEqual(self.link.request(11, scenes.number(a, 5)),
                             b"\0")

    def store_sector(self, n):
        a = st.physical(n)
        return bytes(self.scenes.flash[a:a + 4096])

    def test_names_and_state(self):
        self.load(self.scenes, 1)
        o = emu.FACTORY_PATCHES + RECORD
        name = bytes(self.scenes.flash[o:o + 16]).split(b"\0")[0].decode()
        self.assertEqual(self.link.names()[0], name.strip())
        self.assertEqual(self.link.state()["patch"], 0)

    def test_official_reads_still_work(self):
        for address in ((0, 2, 4, 8), (0, 2, 6, 0xD), (0, 0, 2, 0)):
            self.load(self.scenes, 3)
            self.load(self.plain, 3)
            self.assertEqual(self.ask(self.scenes, *address, 0),
                             self.ask(self.plain, *address, 0))

    def test_sector_summary(self):
        self.scenes.flash[0x56F010:0x56F013] = b"\x80\x01\xff"
        for addr in (0x700000, 0x56F000, 0x7FF000):
            sector = bytes(self.scenes.flash[addr:addr + 4096])
            (_, r), = self.ask(self.scenes, 0x7E, 0x53, 0x43, 1,
                               *flash_addr(addr))
            self.assertTrue(all(b < 0x80 for b in r))
            self.assertEqual(r[0], 1)
            self.assertEqual(unpack7(r[1:]), struct.pack(
                "<IH", zlib.crc32(sector), sum(b != 0xFF for b in sector)))

    def test_flash_read(self):
        for addr in (0x700000, 0x7FFF00, 0x700123):
            (tag, r), = self.ask(self.scenes, 0x7E, 0x53, 0x43, 2,
                                 *flash_addr(addr))
            self.assertEqual((tag, r[0]), (0x7E534302, 1))
            self.assertTrue(all(b < 0x80 for b in r))
            self.assertEqual(unpack7(r[1:]),
                             bytes(self.scenes.flash[addr:addr + 256]))

    def test_out_of_range_or_failed_reads(self):
        for op, addr in ((1, 0x7FF001), (2, 0x7FFF01), (2, 0xFFFFFFF)):
            self.scenes.reads = []
            (_, r), = self.ask(self.scenes, 0x7E, 0x53, 0x43, op,
                               *flash_addr(addr))
            self.assertEqual((r, self.scenes.reads), (b"\0", []))
        self.scenes.flash_error = 0x800
        try:
            for op in (1, 2):
                (_, r), = self.ask(self.scenes, 0x7E, 0x53, 0x43, op,
                                   *flash_addr(0x700000))
                self.assertEqual(r[0], 0)
        finally:
            self.scenes.flash_error = 0
            self.scenes.fifo = b""              # not for the next test
            self.scenes.ready = self.scenes.early = False
            self.scenes.wedged = False

    def test_probe_finds_what_is_in_the_gaps(self):
        test = self

        class Link(scene_probe.Link):
            def ask(self, op, addr=None, timeout=0):
                data = b"" if addr is None else flash_addr(addr)
                (_, r), = test.ask(test.scenes, 0x7E, 0x53, 0x43, op, *data)
                return r

        def check():
            out = io.StringIO()
            gaps = [("A", 0x56F000, 0x573000)]          # enough, and fast
            with contextlib.redirect_stdout(out), \
                    unittest.mock.patch.object(scene_probe, "GAPS", gaps):
                ok = scene_probe.check_gaps(Link(None), d)
            return ok, out.getvalue()

        flash = self.scenes.flash
        with tempfile.TemporaryDirectory() as d:
            saved = bytes(flash[0x56F000:0x571000])
            flash[0x56F000:0x571000] = b"\xff" * 0x2000
            try:
                ok, text = check()
                self.assertTrue(ok, text)
                self.assertIn("WelcomeToAmpero", text)
                self.assertEqual(os.listdir(d), [])
                flash[0x570FFF] = 0
                ok, text = check()
                self.assertFalse(ok)
                self.assertIn("0x570000-0x571000: 1 bytes", text)
                self.assertEqual(os.listdir(d), ["570000.bin"])
                with open(os.path.join(d, "570000.bin"), "rb") as f:
                    self.assertEqual(f.read(), flash[0x570000:0x571000])
            finally:
                flash[0x56F000:0x571000] = saved

    def test_probe_refuses_the_version_that_hangs(self):
        link = unittest.mock.Mock()
        link.ask.return_value = b"\1\0\0\4"
        with self.assertRaises(SystemExit):
            scene_probe.check_gaps(link)
        link.read.assert_not_called()
        link.sector.assert_not_called()

    def test_no_unaligned_multiple_access(self):
        pedal = emu.Pedal(sc.install(self.fw), strict=True)
        pedal.call(0x23854, 0x700000, 256, 0x20030000)
        with self.assertRaisesRegex(RuntimeError, "unaligned"):
            pedal.call(0x23854, 0x700000, 256, 0x20030002)
        self.scenes, old = pedal, self.scenes
        try:
            self.link = PedalLink(pedal)
            self.store = st.Store(self.link)
            files = {}
            if have_opus():
                files = {1: self.add(self.stereo), 2: self.add(self.mono)}
            self.use(1, 2, files=files)
            self.load(pedal, 1)
            vectors = pedal.uc.mem_read(0, 1024)
            for _ in range(6):                  # twice each scene
                self.press(pedal)
                self.blocks(20)
                self.turn(1)
                self.save()
            self.assertEqual(pedal.uc.mem_read(0, 1024), vectors)
            self.assertGreater(len([a for a in pedal.checked
                                    if a >= sc.CODE]), 20)
            self.link.names()
            self.link.player()
        finally:
            self.scenes = old


@unittest.skipUnless(os.path.exists(FW), "firmware not available")
@unittest.skipUnless(emu, "the unicorn package is not available")
class PedalMenu(unittest.TestCase):
    """The scene settings on the pedal's screen (arm/scenes/ui.c), with the
    firmware's own GUI: what they write is what the page writes for the
    same choices (docs/pedal-scene-menu.md)."""

    # Places to touch: the centres of what ui.c draws.
    BACK, STORE, REMOVE = (93, 39), (706, 39), (58, 291)
    LEFT, RIGHT = (54, 422), (746, 422)
    ON_OFF, TEST, COPY = (198, 317), (400, 317), (602, 317)
    PATCH = (58, 223)
    SCENES_ICON = (556, 290)                    # in GLOBAL
    MONITOR_ICON = (712, 290)

    @staticmethod
    def tile(n):
        return (196 + (n - 1) % 4 * 170, 122 + (n - 1) // 4 * 66)

    @staticmethod
    def value(k):
        return (198 + 202 * k, 443)

    @staticmethod
    def answer(i, of):
        return ((400,), (270, 530), (180, 400, 620))[of - 1][i], 330

    @classmethod
    def setUpClass(cls):
        with open(FW, "rb") as f:
            fw = f.read()
        cls.p = emu.Pedal(bf.build(fw, scenes=True, bazz=True, fuzz=True,
                                   tone_bender=True))
        cls.p.gui()
        cls.fresh = cls.p.snapshot()

    def setUp(self):
        p = self.p
        p.power_on(self.fresh)
        for start, n in st.GAPS:
            p.flash[start:start + n * 4096] = b"\xff" * n * 4096
        self.link = PedalLink(p)
        self.store = st.Store(self.link)
        self.link.reload()

    def touch(self, at):
        self.p.touch(*at)

    def open_menu(self):
        self.p.go_screen(8)
        self.touch(self.SCENES_ICON)
        self.p.draw()
        self.assertEqual(self.p.screen_number(), 12)

    def raw(self, slot=0):
        data = self.link.read_sector(st.CONFIGS + slot // st.PER_SECTOR)
        at = slot % st.PER_SECTOR * st.CONFIG_SIZE
        return data[at:at + st.CONFIG_SIZE]

    def files(self, *names):
        """Entries of audio files (only their names are read here)."""
        for i, name in enumerate(names):
            self.store.files[i] = st.File(name, ((st.DIRECTORY + 1, 1),),
                                          100, 48000, 0, 2, 0)
        self.store._write_directory()

    def start(self, config):
        self.store._write_config(0, config.pack())
        self.link.reload()

    def test_global_or_individual_patch_volume(self):
        c = st.Config()
        c.scenes[0].used = c.scenes[1].used = True
        c.scenes[0].values = bytes((0x91, 0x46))
        self.start(c)
        before = self.raw()
        self.open_menu()
        self.touch(self.RIGHT)
        self.touch(self.value(2))
        for cancel in (True, False):
            self.p.encoder(1)
            self.touch(self.answer(0 if cancel else 1, 2))
            self.assertEqual(self.raw(), before)        # only with STORE
            if cancel:
                self.touch(self.STORE)
                self.assertEqual(self.raw(), before)    # nothing to store
        self.touch(self.STORE)
        c.master.one_volume = True
        self.assertEqual(self.raw(), c.pack())  # their own ones stay
        self.p.encoder(1)                       # back, without a question
        self.touch(self.STORE)
        self.assertEqual(self.raw(), before)

    def test_mono_changes_with_the_finger(self):
        self.switch_with_the_finger(False)

    def test_patch_volume_changes_with_the_finger(self):
        self.switch_with_the_finger(True)

    def switch_with_the_finger(self, right):
        c = st.Config()
        c.scenes[0].used = True
        self.start(c)
        self.open_menu()

        def is_now(what):
            self.touch(self.STORE)
            got = st.unpack_config(self.raw())
            self.assertEqual(what(got), want)
        x, y = self.value(2)
        if right:
            self.touch(self.RIGHT)

        def what(got):
            return got.master.one_volume if right else got.master.mono
        for want in (True, False, True, False):             # a touch
            self.touch((x, y))
            if right and want:
                self.touch(self.answer(1, 2))
            is_now(what)
        for xs, want in (((x, x - 90), False), ((x, x + 90), True),
                         ((x, x + 40, x + 90, x - 90), True),
                         ((x, x - 90), False),
                         ((x, x + 10), True)):              # as a touch
            was = what(st.unpack_config(self.raw()))
            self.p.drag(y, *xs)
            if right and want and not was:
                self.touch(self.answer(1, 2))
            is_now(what)
        if right:
            return
        self.touch(self.tile(1))                # the mono of a scene
        self.touch(self.RIGHT)
        x, y = self.value(0)
        for want in (True, False):
            self.touch((x, y))
            is_now(lambda g: g.scenes[0].mono)
        want = True
        self.p.drag(y, x, x + 60)
        is_now(lambda g: g.scenes[0].mono)

    def test_touching_patch_volume_asks_and_can_be_cancelled(self):
        c = st.Config()
        c.scenes[0].used = True
        self.start(c)
        before = self.raw()
        self.open_menu()
        self.touch(self.RIGHT)
        x, y = self.value(2)
        for slide in (False, True):
            self.p.drag(y, x, x + 90) if slide else self.touch((x, y))
            self.touch(self.answer(0, 2))
            self.touch(self.STORE)
            self.assertEqual(self.raw(), before)

    def with_values(self):
        """Scenes 1, 2 and 3, the last two with effects of their own."""
        c = st.Config()
        c.scenes[0].used = c.scenes[1].used = c.scenes[2].used = True
        c.scenes[1] = dataclasses.replace(
            c.scenes[1], power_mask=3, power=1,
            values=bytes((0x12, 0x05, 0x23, 0x85, 0x01)))
        c.scenes[2] = dataclasses.replace(
            c.scenes[2], power_mask=4, power=4, values=bytes((0x31, 0x40)))
        return c

    def by_page(self, before, change):
        """The config the page writes from the same flash."""
        p = self.p
        mine = bytes(p.flash)
        p.flash[:] = before
        self.link.reload()
        change()
        theirs = self.raw()
        p.flash[:] = mine
        return theirs

    def test_monitor_in_global_and_from_the_page(self):
        """The tenth button of GLOBAL and op 16 send message 0x30010020 to
        the DSP (core/monitor.asm), from the main loop, as the firmware
        sends its settings; the icon and the text follow (version 34)."""
        p, sent = self.p, []

        def header(buf, size, ident, n):
            sent.append((ident, size, n, bytes(p.uc.mem_read(buf + 0x11, 4))))
            return 0
        p.stub(0x27408, header)
        for a in (0x27570, 0x27664):
            p.stub(a, lambda *_: 0)
        p.stub(0x274A0, lambda *_: 1)

        def icon():
            rows = p.pixels()
            return [r[636:789] for r in rows[228:350]]
        self.assertFalse(self.link.state()["monitor_off"])
        p.go_screen(8)
        on = icon()
        self.assertGreater(sum(v != on[0][0] for r in on for v in r), 300)
        self.touch(self.MONITOR_ICON)
        p.draw()
        self.assertEqual(p.screen_number(), 8)
        self.assertTrue(self.link.state()["monitor_off"])
        self.assertEqual(sent, [(0x30010020, 0x11, 0x60, bytes((1, 0, 0, 0)))])
        off = icon()
        self.assertNotEqual(off, on)
        p.go_screen(1)
        p.go_screen(8)                          # it stays as it was
        self.assertEqual(icon(), off)
        p.loop()
        self.assertEqual(len(sent), 1)          # sent once
        self.link.set_monitor(False)            # from the page
        p.loop()
        self.assertEqual(sent[-1], (0x30010020, 0x11, 0x60, bytes(4)))
        self.assertFalse(self.link.state()["monitor_off"])
        p.go_screen(1)
        p.go_screen(8)
        self.assertEqual(icon(), on)

    def test_global_has_the_icon_that_opens_the_menu(self):
        p = self.p
        p.go_screen(8)
        rows = p.pixels()
        lit = sum(rows[y][x] >> 11 > 20 for y in range(240, 320)
                  for x in range(500, 610))
        self.assertGreater(lit, 200)            # the icon is drawn
        self.touch(self.SCENES_ICON)
        p.draw()
        self.assertEqual(p.screen_number(), 12)
        self.touch(self.BACK)                   # nothing changed: it leaves
        p.draw()
        self.assertEqual(p.screen_number(), 8)

    def test_the_pedal_writes_what_the_page_writes(self):
        self.files("rain", "crowd")
        self.start(self.with_values())
        before = bytes(self.p.flash)
        self.open_menu()
        p = self.p
        p.encoder(3)                            # general volume: 76
        self.touch(self.value(1))
        p.encoder(-2)                           # balance: L 10
        self.touch(self.value(2))               # mono for all: a switch
        self.touch(self.RIGHT)
        self.touch(self.value(0))
        p.encoder(3)                            # HPF on, 2 steps up
        self.touch(self.value(1))
        p.encoder(-2)                           # LPF on, 1 step down
        self.touch(self.tile(1))
        p.encoder(2)                            # audio: "crowd"
        self.touch(self.value(1))
        p.encoder(2)                            # 3 times
        self.touch(self.value(2))
        p.encoder(-5)                           # volume 60
        self.touch(self.RIGHT)
        self.touch(self.value(0))               # mono
        self.touch(self.value(1))
        p.encoder(1)                            # HPF on, 100 Hz
        self.touch(self.value(2))
        p.encoder(-4)                           # LPF on, 3 steps down
        self.touch(self.BACK)
        self.touch(self.tile(5))
        self.touch(self.ON_OFF)                 # scene 5 on
        self.touch(self.BACK)
        self.touch(self.tile(3))
        self.touch(self.ON_OFF)                 # scene 3 off
        self.touch(self.STORE)
        self.assertEqual(p.screen_number(), 12)
        mine = self.raw()
        c = st.unpack_config(mine)
        self.assertEqual((c.volume, c.balance), (76, -10))
        m = c.master
        self.assertEqual((m.mono, m.highpass, m.lowpass), (True, True, True))
        self.assertEqual((m.high_cutoff, m.cutoff), (112, 4719))
        one = c.scenes[0]
        self.assertEqual((one.used, one.file, one.times, one.volume),
                         (True, 1, 3, 60))
        self.assertEqual((one.mono, one.highpass, one.high_cutoff,
                          one.lowpass, one.cutoff),
                         (True, True, 100, True, 4204))
        self.assertEqual([s.used for s in c.scenes[:5]],
                         [True, True, False, False, True])
        self.assertEqual(c.scenes[1].values, bytes((0x12, 0x05, 0x23, 0x85,
                                                     0x01)))

        def page():
            self.store.set_config(0, c.volume, [
                (s.used, s.file, s.mono, s.volume, s.times, s.lowpass,
                 s.cutoff, s.highpass, s.high_cutoff) for s in c.scenes],
                balance=c.balance, master=c.master)
        self.assertEqual(mine, self.by_page(before, page))
        self.assertEqual(self.link.state()["scene"], 0)

    def test_copy_from_and_remove_as_the_page(self):
        self.start(self.with_values())
        p = self.p
        for to, source in ((1, 3), (3, 0), (2, 1)):
            before = bytes(p.flash)
            self.open_menu()
            self.touch(self.tile(to))
            self.touch(self.COPY)
            self.touch(self.tile(source) if source else self.PATCH)
            self.touch(self.answer(1, 2))       # COPY
            mine = self.raw()
            self.assertEqual(mine, self.by_page(
                before, lambda: self.store.copy_effects(0, to, source)),
                (to, source))
        self.assertEqual(st.unpack_config(mine).scenes[0].values,
                         bytes((0x31, 0x40)))
        self.touch(self.BACK)
        self.touch(self.REMOVE)
        self.touch(self.answer(0, 2))           # CANCEL
        self.assertIsNotNone(st.unpack_config(self.raw()))
        self.touch(self.REMOVE)
        self.touch(self.answer(1, 2))
        self.assertEqual(self.raw(), b"\xff" * st.CONFIG_SIZE)
        self.assertIsNone(self.store.config(0))

    def test_a_scene_without_the_source_cannot_be_chosen(self):
        self.start(self.with_values())
        before = bytes(self.p.flash)
        self.open_menu()
        self.touch(self.tile(1))
        self.touch(self.COPY)
        for n in (1, 4):                        # itself, and one off
            self.touch(self.tile(n))
            self.touch(self.answer(1, 2))
        self.assertEqual(bytes(self.p.flash), before)

    def test_back_asks_if_something_is_not_stored(self):
        p = self.p
        self.open_menu()
        before = bytes(p.flash)
        p.encoder(2)
        self.touch(self.BACK)
        self.assertEqual(p.screen_number(), 12)
        self.touch(self.answer(2, 3))           # CANCEL
        self.touch(self.BACK)
        self.touch(self.answer(1, 3))           # DISCARD
        p.draw()
        self.assertEqual(p.screen_number(), 8)
        self.assertEqual(bytes(p.flash), before)
        self.assertIsNone(self.store.config(0))
        self.touch(self.SCENES_ICON)            # the first touch counts
        p.draw()
        p.encoder(-1)
        self.touch(self.BACK)
        self.touch(self.answer(0, 3))           # STORE
        p.draw()
        self.assertEqual(p.screen_number(), 8)
        self.assertEqual(self.store.config(0).volume, 68)

    def test_the_encoder_click_goes_to_the_next_value(self):
        p = self.p
        self.open_menu()
        p.encoder_click()
        p.encoder(1)                            # balance
        p.encoder_click()
        p.encoder(1)                            # mono
        self.touch(self.STORE)
        c = self.store.config(0)
        self.assertEqual((c.volume, c.balance, c.master.mono), (70, 5, True))

    def test_a_finger_slides_the_values(self):
        """Version 34: the values are bars as those of the effects, and a
        finger sliding on one turns it as the knob: a step each 4 pixels of
        the volume, 5 of the balance; it may leave the box."""
        p = self.p
        self.open_menu()
        x, y = self.value(0)
        p.drag(y, x, x + 15, x + 40)            # 10 steps: 70 -> 90
        x, y = self.value(1)
        p.drag(y, x, x - 25, x - 25)            # 5 steps: L 25
        rows = p.pixels()
        filled = rows[425][113]
        self.assertNotEqual(rows[425][280], filled)     # 90 of 100
        self.assertEqual(rows[425][390], filled)        # left of the centre
        self.assertNotEqual(rows[425][370], filled)
        self.assertNotEqual(rows[425][420], filled)
        x, y = self.value(0)
        p.drag(y, x, x - 3)                     # less than a step
        self.touch(self.STORE)
        c = self.store.config(0)
        self.assertEqual((c.volume, c.balance), (90, -25))

    def test_only_what_changes_is_painted_again(self):
        """Version 35: a value that moves paints again only the row below,
        its box in a scene and STORE (the first time); the screen is then
        the same as painted whole."""
        p = self.p

        def whole():
            before = p.pixels()
            self.touch(self.value(self.focus_now))  # a full paint, same state
            return before, p.pixels()
        self.open_menu()
        self.focus_now = 0
        p.encoder(3)                            # STORE lights up too
        a, b = whole()
        self.assertEqual(a, b)
        self.touch(self.tile(1))
        self.touch(self.value(2))
        self.focus_now = 2
        x, y = self.value(2)
        p.drag(y, x, x + 9, x + 30)             # the volume of scene 1
        self.touch(self.RIGHT)
        self.touch(self.value(1))
        self.focus_now = 1
        p.encoder(5)                            # its HPF
        a, b = whole()
        self.assertEqual(a, b)

    def test_a_short_touch_still_chooses_the_value(self):
        p = self.p
        self.open_menu()
        x, y = self.value(1)
        p.drag(y, x, x + 2)
        p.encoder(1)
        self.touch(self.STORE)
        self.assertEqual(self.store.config(0).balance, 5)

    def test_footswitches_work_in_the_menu(self):
        """They go where GLOBAL sends them, and CTRL changes the scene: the
        screen of a scene follows it (asked by the user, version 32)."""
        p = self.p
        self.start(self.with_values())
        self.assertEqual(p.call(0x25878, 0, 1, emu.PATCH), 0)   # loaded
        p.loop()
        self.open_menu()
        seen = []
        p.stub(0xED28, lambda e, *_: seen.append(e) or 0)
        self.addCleanup(p.stubs.pop, 0xED28, None)
        p.event((0,) * 6 + (0, 0x40))
        self.assertEqual(seen, [p.EVENT])
        p.stubs.pop(0xED28)                     # where CTRL is taken now
        self.touch(self.tile(1))
        for _ in range(2):                      # CTRL: scenes 1 and 2
            ctrl(p)
            p.draw()
        self.assertEqual(self.link.state()["scene"], 2)
        self.touch(self.ON_OFF)                 # scene 2, as followed
        self.touch(self.STORE)
        self.assertEqual([s.used for s in self.store.config(0).scenes[:3]],
                         [True, False, True])
        p.draw()                                # off: to 0, as from the page
        self.assertEqual(self.link.state()["scene"], 0)
        for want in (1, 3, 0):                  # 2 is off; 0: the list
            ctrl(p)
            p.draw()
            self.assertEqual(self.link.state()["scene"], want)
        self.touch(self.tile(4))                # the list answers
        self.touch(self.ON_OFF)
        self.touch(self.STORE)
        self.assertTrue(self.store.config(0).scenes[3].used)

    @unittest.skipUnless(have_opus(), "ffmpeg with libopus not available")
    def test_changes_are_heard_before_store(self):
        """Volume, balance, mono and filters: the audio takes those of the
        screen while they change; without STORE, it goes back (version 33,
        asked by the user)."""
        p = self.p
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.wav")
            wav(path, 2)
            a = self.store.add("t", st.convert(path))
        self.store.set_config(0, 70, [(i < 1, a if i == 0 else None, False,
                                       70, 1) for i in range(16)])
        self.assertEqual(p.call(0x25878, 0, 1, emu.PATCH), 0)
        p.loop()
        ctrl(p)                                 # scene 1
        p.loop()

        def blocks(n):
            out = []
            for i in range(n):
                out += p.audio()
                if i % 8 == 0:
                    p.loop()
            return [b for _, b in out]          # the right one, 331 Hz

        def level():
            blocks(40)
            return tone(blocks(210)[2048:2048 + 8820], 331)
        plain = level()
        self.open_menu()
        self.touch(self.tile(1))
        self.touch(self.value(2))
        p.encoder(-10)                          # volume 50
        self.assertEqual(self.link.state()["volume"], 50)
        self.touch(self.RIGHT)
        self.touch(self.value(1))
        p.encoder(40)                           # high-pass, about 1 kHz
        self.assertLess(level() / plain, 0.2)
        self.touch(self.BACK)                   # to the list
        self.touch(self.BACK)
        self.touch(self.answer(1, 3))           # DISCARD
        p.draw()
        self.assertEqual(p.screen_number(), 8)
        self.assertEqual(self.link.state()["volume"], 70)
        self.assertAlmostEqual(20 * math.log10(level() / plain), 0,
                               delta=0.3)
        self.assertFalse(self.store.config(0).scenes[0].highpass)

    # --- FS TARGET ---
    @staticmethod
    def target(n):
        """A scene in the list."""
        return (58, 280) if not n else (196 + (n - 1) % 4 * 170,
                                        137 + (n - 1) // 4 * 96)

    @staticmethod
    def block(fs, m):
        return 150 + 75 * m, 156 + 128 * (fs - 4)

    def test_targets_are_chosen_as_on_the_page(self):
        self.with_audio(used=(1, 2, 7))
        before = bytes(self.p.flash)
        self.open_menu()
        self.touch(self.TARGETS_TAB)
        self.touch(self.target(3))              # off: it does not open
        self.touch(self.block(4, 8))
        want = {0: (0b1, 0b100000000), 2: (0x1FF, 0), 7: (0, 0b10100)}
        for n, chosen in want.items():
            self.touch(self.target(n))
            for fs, v in enumerate(chosen, 4):
                for m in range(9):
                    if v >> m & 1:
                        self.touch(self.block(fs, m))
            self.touch(self.block(5, 0))        # and taken away
            self.touch(self.block(5, 0))
            self.touch(self.BACK)
        self.assertEqual(self.store.config(0).targets, (0, 0))  # not yet
        self.touch(self.STORE)
        c = self.store.config(0)
        self.assertEqual({n: t for n, t in enumerate(
            [c.targets, *(s.targets for s in c.scenes)]) if any(t)}, want)

        def page():
            app = scenes.App(self.link, self.store)
            data = app.patch(0)
            data["targets"] = want[0]
            for n in (2, 7):
                data["scenes"][n - 1]["targets"] = want[n]
            app.save(0, json.loads(json.dumps(data)))
        self.assertEqual(self.raw(), self.by_page(before, page))
        self.touch(self.TARGETS_TAB)            # and none again
        for n, chosen in want.items():
            self.touch(self.target(n))
            for fs, v in enumerate(chosen, 4):
                for m in range(9):
                    if v >> m & 1:
                        self.touch(self.block(fs, m))
            self.touch(self.BACK)
        self.touch(self.STORE)
        self.link.reload()

        def nothing():
            app = scenes.App(self.link, self.store)
            app.save(0, json.loads(json.dumps(app.patch(0))))
        self.assertEqual(self.raw(), self.by_page(before, nothing))

    def test_stored_targets_work_at_once(self):
        p = self.p
        self.with_audio(used=(1,))
        self.assertEqual(p.call(0x25878, 0, 1, emu.PATCH), 0)
        p.loop()
        self.open_menu()
        self.touch(self.TARGETS_TAB)
        self.touch(self.target(0))
        self.touch(self.block(5, 3))

        def press():
            before = [on for _, on, _ in p.live()]
            foot(p, 1, 6)
            foot(p, 0, 6)
            return [m for m, (_, on, _) in enumerate(p.live())
                    if on != before[m]]
        self.assertEqual(press(), [])           # not stored
        self.touch(self.STORE)
        self.assertEqual(press(), [3])

    def test_the_screen_of_the_targets_follows_ctrl(self):
        p = self.p
        self.with_audio(used=(1, 2))
        self.assertEqual(p.call(0x25878, 0, 1, emu.PATCH), 0)
        p.loop()
        self.open_menu()
        self.touch(self.TARGETS_TAB)
        self.touch(self.target(0))
        for n in (1, 2, 0):
            ctrl(p)
            p.draw()
            self.touch(self.block(4, n))
        self.touch(self.STORE)
        c = self.store.config(0)
        self.assertEqual([c.targets, *(s.targets for s in c.scenes[:3])],
                         [(1, 0), (2, 0), (4, 0), (0, 0)])

    def test_copy_from_takes_the_targets(self):
        self.with_audio(used=(1, 2, 3))
        c = self.store.config(0)
        c.targets = 5, 6
        c.scenes[1] = dataclasses.replace(c.scenes[1], targets=(7, 8))
        self.store.write_configs({0: c})
        self.link.reload()
        for source, want in ((2, (7, 8)), (0, (5, 6)), (3, (0, 0))):
            before = bytes(self.p.flash)
            self.open_menu()
            self.touch(self.tile(1))
            self.touch(self.COPY)
            self.touch(self.tile(source) if source else (58, 160))
            self.touch(self.answer(1, 2))
            got = self.store.config(0)
            self.assertEqual(got.scenes[0].targets, want)
            self.assertEqual((got.targets, got.scenes[1].targets),
                             ((5, 6), (7, 8)))
            self.assertEqual(self.raw(), self.by_page(
                before, lambda: self.store.copy_effects(0, 1, source)))
            self.p.go_screen(1)
            self.p.draw()

    def test_targets_that_do_not_fit_are_told(self):
        c = st.Config()
        c.scenes[0] = dataclasses.replace(
            c.scenes[0], used=True,
            values=b"\x00\x01" * ((st.VALUES - st.TARGET_BYTES) // 2 + 1))
        self.start(c)
        before = bytes(self.p.flash)
        self.open_menu()
        self.touch(self.TARGETS_TAB)
        self.touch(self.target(1))
        self.touch(self.block(4, 0))
        self.touch(self.answer(0, 1))           # OK
        self.touch(self.STORE)
        self.assertEqual(self.store.config(0), c)
        with self.assertRaisesRegex(st.StoreError, "do not fit"):
            self.store.set_config(
                0, 70, [(s.used, s.file, s.mono, s.volume)
                        for s in c.scenes], targets=(1, 0))
        self.assertEqual(self.store.config(0), c)
        self.assertEqual(len(before), len(self.p.flash))

    def test_any_touch_in_the_targets(self):
        self.touches_in_the_targets(random.Random(40))

    def test_any_other_touch_in_the_targets(self):
        self.touches_in_the_targets(random.Random(41))

    def touches_in_the_targets(self, r):
        """At random against a model: scenes, blocks, and STORE."""
        used = [n for n in range(1, 17) if n % 5]
        self.with_audio(used=used)
        self.open_menu()
        self.touch(self.TARGETS_TAB)
        want, inside = {n: [0, 0] for n in range(17)}, None
        for step in range(75):
            if inside is None:
                n = r.randrange(17)
                self.touch(self.target(n))
                if n == 0 or n in used:
                    inside = n
            elif r.random() < .7:
                fs, m = r.choice((4, 5)), r.randrange(9)
                self.touch(self.block(fs, m))
                want[inside][fs - 4] ^= 1 << m
            else:
                self.touch(self.BACK)
                inside = None
            if step % 25 == 24:
                self.touch(self.STORE)
                c = self.store.config(0)
                self.assertEqual(
                    [list(t) for t in (c.targets, *(
                        s.targets for s in c.scenes))],
                    [want[n] for n in range(17)], step)

    # --- Sequences ---
    SCENES_TAB, SEQUENCES_TAB, TARGETS_TAB = (248, 25), (400, 25), (552, 25)
    REMOVE_ONE = (58, 155)

    def with_audio(self, used=range(1, 17), silent=()):
        self.files("one", "two")
        c = st.Config()
        for n in used:
            c.scenes[n - 1] = dataclasses.replace(
                c.scenes[n - 1], used=True, file=None if n in silent else 0)
        self.start(c)

    def stored(self):
        self.touch(self.STORE)
        return st.sequences(self.store.config(0).scenes)

    def pick(self, *scenes_):
        for n in scenes_:
            self.touch(self.tile(n))

    def test_sequences_are_made_and_removed(self):
        self.with_audio()
        self.open_menu()
        self.touch(self.SEQUENCES_TAB)
        self.pick(2, 4, 7, 11)
        self.assertEqual(st.sequences(self.store.config(0).scenes), [])
        self.assertEqual(self.stored(), [(2, 4), (7, 11)])
        self.pick(5, 9)                         # over another one: no
        self.pick(5, 3)                         # backwards: no
        self.pick(5, 5)                         # one scene: no
        self.pick(15, 16)
        self.assertEqual(self.stored(), [(2, 4), (7, 11), (15, 16)])
        self.pick(3)
        self.touch(self.REMOVE_ONE)
        self.assertEqual(self.stored(), [(7, 11), (15, 16)])
        self.touch(self.REMOVE_ONE)             # none is chosen
        self.pick(5, 6)                         # the gap is used again
        self.assertEqual(self.stored(), [(5, 6), (7, 11), (15, 16)])
        self.touch(self.REMOVE)
        self.touch(self.BACK)                   # not stored: it asks
        self.touch(self.answer(1, 3))           # DISCARD
        self.assertEqual(len(st.sequences(self.store.config(0).scenes)), 3)
        self.open_menu()
        self.touch(self.SEQUENCES_TAB)
        self.touch(self.REMOVE)
        self.assertEqual(self.stored(), [])

    def test_eight_sequences(self):
        self.with_audio()
        self.open_menu()
        self.touch(self.SEQUENCES_TAB)
        self.pick(*range(1, 17))
        self.assertEqual(self.stored(), [(n, n + 1) for n in range(1, 17, 2)])

    def test_scenes_off_or_without_audio_cut_the_sequences(self):
        self.with_audio(used=[n for n in range(1, 17) if n != 6], silent=(3,))
        self.open_menu()
        self.touch(self.SEQUENCES_TAB)
        self.pick(1, 4)                         # 3 has no audio
        self.pick(3, 5)                         # nothing after 5
        self.pick(6)
        self.assertEqual(self.stored(), [])
        self.pick(1, 2, 4, 5)
        self.assertEqual(self.stored(), [(1, 2), (4, 5)])

    def test_the_audio_of_a_sequence_can_change_but_not_go(self):
        self.with_audio()
        self.open_menu()
        self.touch(self.SEQUENCES_TAB)
        self.pick(1, 2)
        self.touch(self.SCENES_TAB)
        self.touch(self.tile(2))
        p, seen = self.p, set()
        self.touch(self.value(0))
        for _ in range(5):
            p.encoder(1)
            self.touch(self.STORE)
            seen.add(self.store.config(0).scenes[1].file)
        self.assertEqual(seen, {0, 1})
        self.touch(self.value(1))
        for _ in range(3):
            p.encoder(-1)
        self.touch(self.STORE)
        self.assertEqual(self.store.config(0).scenes[1].times, 1)
        self.touch(self.BACK)
        self.touch(self.tile(3))                # in none
        self.touch(self.value(1))
        p.encoder(-1)
        self.touch(self.STORE)
        self.assertEqual(self.store.config(0).scenes[2].times, 0)

    def test_turning_off_a_scene_of_a_sequence_asks(self):
        self.with_audio()
        self.open_menu()
        self.touch(self.SEQUENCES_TAB)
        self.pick(1, 3, 4, 6)
        self.touch(self.SCENES_TAB)
        self.touch(self.tile(2))
        self.touch(self.ON_OFF)
        self.touch(self.answer(0, 2))           # CANCEL
        self.assertEqual(self.stored(), [(1, 3), (4, 6)])
        self.assertTrue(self.store.config(0).scenes[1].used)
        self.touch(self.ON_OFF)
        self.touch(self.answer(1, 2))           # TURN OFF
        self.assertEqual(self.stored(), [(4, 6)])
        self.assertFalse(self.store.config(0).scenes[1].used)
        self.touch(self.ON_OFF)                 # on again: no question
        self.assertEqual(self.stored(), [(4, 6)])
        self.assertTrue(self.store.config(0).scenes[1].used)

    def touches_at_random(self, rng, steps=24):
        """The most sequences there have been at once."""
        self.with_audio(silent=(5,), used=[n for n in range(1, 17)
                                           if n != 12])
        self.open_menu()
        self.touch(self.SEQUENCES_TAB)
        places = [self.REMOVE_ONE, self.SEQUENCES_TAB, self.SCENES_TAB,
                  self.ON_OFF, self.value(0), self.value(1), self.answer(1, 2)]
        most = 0
        for step in range(steps):
            what = rng.random()
            if what < 0.7:                  # near each other, any order
                n = rng.randint(1, 16)
                self.pick(n, max(1, min(16, n + rng.randint(-1, 4))))
            elif what < 0.75:
                self.p.encoder(rng.choice((-1, 1)))
            elif what < 0.8:
                self.touch(self.BACK)
            else:
                self.touch(rng.choice(places))
            if step % 6 == 5 and self.p.screen_number() == 12:
                self.touch(self.STORE)
                scenes_ = self.store.config(0).scenes
                st.check_sequences(scenes_)
                most = max(most, len(st.sequences(scenes_)))
                self.p.go_screen(1)             # and back to the tab
            if self.p.screen_number() != 12:
                self.open_menu()
                self.touch(self.SEQUENCES_TAB)
        return most

    def test_any_touch_leaves_right_sequences(self):
        """At random, always the same: what STORE writes is what the page
        would accept, and the pedal says the same of each scene."""
        self.assertGreater(self.touches_at_random(random.Random(36)), 1)

    def test_any_other_touch_leaves_right_sequences(self):
        self.assertGreater(self.touches_at_random(random.Random(37)), 1)

    def test_test_does_what_probar_does(self):
        """TEST, as "Test" on the page: to that scene, with its effects;
        only with everything stored and the scene on (version 33)."""
        p = self.p
        self.start(self.with_values())
        self.assertEqual(p.call(0x25878, 0, 1, emu.PATCH), 0)
        p.loop()
        self.open_menu()
        self.touch(self.tile(3))
        p.encoder(2)                            # not stored: nothing
        self.touch(self.TEST)
        self.assertEqual(self.link.state()["scene"], 0)
        self.touch(self.STORE)
        self.touch(self.TEST)
        p.draw()
        self.assertEqual(self.link.state()["scene"], 3)
        mine = p.live()
        self.link.go_to(0)
        self.link.go_to(3)                      # what the page does
        self.assertEqual(p.live(), mine)
        self.touch(self.BACK)
        self.touch(self.tile(4))                # off: nothing
        self.touch(self.TEST)
        self.assertEqual(self.link.state()["scene"], 3)

    def test_factory_patches_have_no_scenes(self):
        p = self.p
        p.uc.mem_write(emu.STATE + 0x1E6, struct.pack("<H", 120))
        before = bytes(p.flash)
        self.open_menu()
        for at in (self.STORE, self.REMOVE, self.tile(1), self.value(0)):
            self.touch(at)
        p.encoder(3)
        self.assertEqual(bytes(p.flash), before)
        self.touch(self.BACK)
        p.draw()
        self.assertEqual(p.screen_number(), 8)


if __name__ == "__main__":
    unittest.main()
