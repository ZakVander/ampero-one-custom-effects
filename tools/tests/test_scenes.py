"""The scene program for the PC (tools/scenes.py, tools/scene_store.py),
with a pedal made of a byte array."""

import contextlib
import dataclasses
import http.client
import json
import os
import re
import struct
import sys
import tempfile
import threading
import unittest
import zipfile
import zlib
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import alsa_midi  # noqa: E402
import scene_probe  # noqa: E402
import scene_store as st  # noqa: E402
import scenes  # noqa: E402


class FakeLink:
    def __init__(self):
        self.sectors = {}
        self.reloads = 0
        self.area = bytearray(b"".join(
            f"P{slot}".encode().ljust(st.RECORD, b"\0")
            for slot in range(st.USER_PATCHES)).ljust(
                st.PATCH_SECTORS * st.SECTOR, b"\x77"))
        self.loads, self.left = 0, None     # writes until it is cut

    def write(self):
        if self.left is not None:
            self.left -= 1
            if self.left < 0:
                raise st.StoreError("cut")

    def patch_area(self):
        return bytes(self.area)

    def write_patch_sector(self, n, data):
        assert len(data) == st.SECTOR and 0 <= n < st.PATCH_SECTORS
        self.write()
        self.area[n * st.SECTOR:(n + 1) * st.SECTOR] = data

    def set_patch(self, slot, data):
        self.area[slot * st.RECORD:(slot + 1) * st.RECORD] = \
            data.ljust(st.RECORD, b"\0")

    def load_patch(self):
        self.loads += 1

    def read_sector(self, n):
        return self.sectors.get(n, b"\xff" * st.SECTOR)

    def write_sector(self, n, data):
        st.physical(n)
        assert len(data) == st.SECTOR
        self.write()
        self.sectors[n] = data

    def sector_crc(self, n):
        return zlib.crc32(self.read_sector(n))

    def patch(self, slot):
        return bytes(self.area[slot * st.RECORD:(slot + 1) * st.RECORD])

    def read_end(self, n, end):
        return self.read_sector(n)[end - 256:end]

    def reload(self):
        self.reloads += 1

    def name(self, slot):
        return f"P{slot}"

    def state(self):
        return dict(scene=0, enabled=True, playing=False, patch=3,
                    general=70, volume=0)

    def go_to(self, scene):
        self.scene = scene


def audio(size, seed=5):
    data = bytes((i * seed + i // 4096) % 251 for i in range(size))
    return st.Audio(data, 44100, 312, 2, 0.0, -3.0)


def erase(link, why):
    """As an update of the firmware or a factory reset."""
    for first, n, what in st.FILE_RUNS:
        if what == why:
            for k in range(first, first + n):
                link.sectors[k] = b"\x20" * st.SECTOR


class SharedPort(unittest.TestCase):
    """The ALSA sequencer, with a pedal that is another client."""

    def test_two_programs_at_once(self):
        try:
            pedal = alsa_midi.SeqPort(name="fake pedal")
        except (OSError, AttributeError) as e:
            self.skipTest(f"no ALSA sequencer: {e}")
        self.addCleanup(pedal.close)
        a, b = (alsa_midi.SeqPort(pedal.address) for _ in range(2))
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        stop = threading.Event()

        def answer():
            pending = b""
            while not stop.is_set():
                pending += pedal.receive(0.05)
                while (end := pending.find(b"\xf7")) >= 0:
                    m, pending = pending[:end], pending[end + 1:]
                    pedal.send(m[:8] + b"\x12" + m[9:] + b"\xf7")

        t = threading.Thread(target=answer)
        t.start()
        try:
            links = scene_probe.Link(a), scene_probe.Link(b)
            for n in range(50):
                for k, link in enumerate(links):
                    data = bytes((k, n)) + bytes(range(120))
                    self.assertEqual(link.send(4 + k, data, 1.0), data)
        finally:
            stop.set()
            t.join()

    def test_other_programs_do_not_see_it(self):
        """As Wine lists them: the editor took ours for the pedal."""
        try:
            pedal = alsa_midi.SeqPort(name="fake pedal")
        except (OSError, AttributeError) as e:
            self.skipTest(f"no ALSA sequencer: {e}")
        self.addCleanup(pedal.close)
        page = alsa_midi.SeqPort(pedal.address)
        self.addCleanup(page.close)
        lib, c = pedal.lib, alsa_midi.c
        info = c.create_string_buffer(lib.snd_seq_port_info_sizeof())

        def ports(client):
            lib.snd_seq_port_info_set_client(info, client)
            lib.snd_seq_port_info_set_port(info, -1)
            n = 0
            while lib.snd_seq_query_next_port(pedal.seq, info) >= 0:
                n += 1
            return n

        self.assertEqual(ports(pedal.address[0]), 1)
        self.assertEqual(ports(page.address[0]), 0)

    def test_find_port(self):
        with tempfile.NamedTemporaryFile("w") as f:
            f.write('Client  14 : "Midi Through" [Kernel Legacy]\n'
                    '  Port   0 : "x" (RWe-) [In/Out]\n'
                    'Client  20 : "HOTONE MP80 PRODUCT" [Kernel Legacy]\n'
                    '  Port   0 : "HOTONE MIDI 1" (RWeX) [In/Out]\n')
            f.flush()
            self.assertEqual(alsa_midi.find_port(scene_probe.CARD, f.name),
                             (20, 0))
            self.assertIsNone(alsa_midi.find_port(re.compile("z"), f.name))


class Store(unittest.TestCase):
    def test_gaps(self):
        self.assertEqual(st.SECTORS, 697)
        self.assertEqual(
            [st.physical(n) for n in (0, 240, 241, 346, 347, 590, 591, 696)],
            [0x56F000, 0x65F000, 0x70E000, 0x777000, 0x45C000, 0x54F000,
             0x786000, 0x7EF000])
        for n in (-1, 697):
            with self.assertRaises(ValueError):
                st.physical(n)
        runs = sorted((a, a + n) for a, n, _ in st.FILE_RUNS)
        used = [n for a, b in runs for n in range(a, b)]
        self.assertEqual(len(used), len(set(used)))
        self.assertEqual(
            set(range(st.SECTORS)) - set(used),
            {st.DIRECTORY, *range(st.COPY, st.CONFIGS + st.CONFIG_SECTORS)})

    def test_pack7(self):
        for n in (0, 1, 7, 8, 224):
            data = bytes(i * 37 & 0xFF for i in range(n))
            self.assertEqual(scene_probe.unpack7(scenes.pack7(data)), data)

    def test_records(self):
        c = st.Config(40)
        c.scenes[0].values = bytes((0x23, 0x80 | 500 & 127, 500 >> 7, 0x24, 5))
        c.scenes[15] = st.Scene(True, 63, True, 100, 0x1FF, 0x155, b"\x8f\1")
        self.assertEqual(c.scenes[0].places(), [(2, 3), (2, 4)])
        self.assertEqual(c.scenes[15].places(), [(8, st.THE_EFFECT)])
        self.assertEqual(st.unpack_config(c.pack()), c)
        damaged = bytearray(c.pack())
        damaged[9] ^= 1
        self.assertIsNone(st.unpack_config(damaged))
        self.assertIsNone(st.unpack_config(b"\xff" * 2048))
        # Times it sounds: 0 in the byte, as stored before version 22, is 1.
        for times, byte in ((1, 0), (0, 1), (2, 3), (32, 33)):
            c.scenes[0].times = times
            self.assertEqual(c.pack()[8 + 3], byte)
            self.assertEqual(st.unpack_config(c.pack()).scenes[0].times,
                             times)
        # The low-pass; a patch stored before version 24 has zeros there.
        self.assertEqual(c.pack()[-36:-4], bytes(32))
        c.scenes[1].lowpass, c.scenes[1].cutoff = True, 20000
        c.scenes[2].cutoff = 20                 # off, and remembered
        self.assertEqual(st.unpack_config(c.pack()), c)
        self.assertEqual(c.pack()[-34:-30], struct.pack("<2H", 20000, 20))
        c.scenes[3].lowpass = True
        self.assertEqual(c.pack()[-30:-28], struct.pack("<H", st.CUTOFF))
        self.assertEqual(c.pack()[5], 0)        # in the centre, as before 24
        c.balance = -100
        self.assertEqual(st.unpack_config(c.pack()), c)
        # The high-pass, and the filters for all the scenes.
        self.assertEqual(c.pack()[-72:-36], bytes(36))
        self.assertEqual(c.pack()[6:8], bytes(2))
        c.scenes[1].highpass, c.scenes[1].high_cutoff = True, 20000
        c.scenes[15].high_cutoff = 20
        c.master = st.Master(True, 30, False, 9000, True, True)
        self.assertEqual(st.unpack_config(c.pack()), c)
        self.assertEqual(c.pack()[-72:-68], struct.pack("<2H", 30, 9000))
        self.assertEqual(c.pack()[-66:-64], struct.pack("<H", 20000))
        self.assertEqual(c.pack()[6:8], b"\x2a\0")
        # One of version 24 to 28, with values where the high-pass is now.
        old = bytearray(st.Config().pack())
        full = b"\x23\xff\x7f" * 614
        struct.pack_into("<H", old, 8 + 8, len(full))
        old[168:168 + len(full)] = full
        old[-4:] = struct.pack("<I", zlib.crc32(old[:-4]))
        got = st.unpack_config(old)
        self.assertEqual(got.scenes[0].values, full[:1806])
        self.assertEqual(got.master, st.Master())
        self.assertEqual({(s.highpass, s.high_cutoff, s.cutoff)
                          for s in got.scenes}, {(False, 100, 5000)})
        self.assertEqual(st.unpack_config(got.pack()), got)
        c.scenes[4].values = bytes(st.VALUES)
        with self.assertRaises(ValueError):
            c.pack()
        f = st.File("á" * 12, ((26, 2), (591, 3)), 20000, 44100, 312, 2, 77)
        self.assertEqual(len(f.pack()), st.FILE_SIZE)
        self.assertEqual(st.unpack_file(f.pack()), f)
        self.assertEqual(f.numbers, [26, 27, 591, 592, 593])
        self.assertEqual(f.erased_by, [st.FACTORY])
        self.assertEqual(st.cut("á" * 30, st.NAME), "á" * 12)
        damaged = bytearray(f.pack())
        damaged[9] ^= 1
        self.assertIsNone(st.unpack_file(damaged))

    def test_files_stored_before_version_23(self):
        old = st.File("á" * 30, ((26, 2),), 5000, 44100, 312, 2)
        self.assertEqual(old.pack()[:4], b"ASCF")
        got = st.unpack_file(old.pack())
        self.assertEqual((got.name, got.pieces, got.check),
                         ("á" * 19, ((26, 2),), None))
        self.assertEqual(got.pack(), old.pack())

    def test_the_order_in_which_the_space_is_filled(self):
        s = st.Store(FakeLink())
        for n in (100, 80, 100, 100, 240, 10):
            s.add("x", audio(n * st.SECTOR))
        self.assertEqual([f.pieces for f in s.files[:6]], [
            ((26, 100),),
            ((126, 62), (0, 18)),       # split, but in the safe gap
            ((591, 100),), ((241, 100),), ((347, 240),),
            ((18, 7), (691, 3))])       # split: it does not fit whole
        self.assertEqual([f.erased_by for f in s.files[:6]],
                         [[], [], ["factory"], ["update"], ["update"],
                          ["factory"]])
        for i, n in enumerate((100, 80, 100, 100, 240, 10)):
            self.assertEqual(s.read_file(i), audio(n * st.SECTOR).data)
            self.assertFalse(s.lost(i))
        taken = [n for f in s.files if f for n in f.numbers]
        self.assertEqual(len(taken), len(set(taken)))
        erase(s.link, "factory")
        self.assertEqual([s.lost(i) for i in range(6)],
                         [False, False, True, False, False, True])
        with self.assertRaisesRegex(st.StoreError, "No space left"):
            s.add("z", audio(40 * st.SECTOR))

    def test_all_the_space_can_be_used(self):
        s = st.Store(FakeLink())
        for _ in range(4):
            s.add("x", audio(160 * st.SECTOR))
        self.assertEqual(sum(n for _, n, _ in s.free_runs()), 3)
        s.add("y", audio(3 * st.SECTOR))
        self.assertEqual(s.free_runs(), [])
        for i in range(4):
            self.assertEqual(s.read_file(i), audio(160 * st.SECTOR).data)

    def test_too_many_small_gaps(self):
        s = st.Store(FakeLink())
        for n in (12, 12, *[10] * 53):
            s.add("x", audio(n * st.SECTOR))
        for i in (3, 10, 20, 30, 40, 50):
            s.delete(i)
        free = sum(n for _, n, _ in s.free_runs())
        self.assertGreater(free, 55)
        with self.assertRaisesRegex(st.StoreError, "small pieces"):
            s.add("y", audio(free * st.SECTOR))

    def test_copy_in_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.scenes")
            s = st.Store(FakeLink())
            sizes = (187, 106, 100)     # safe, factory, update
            for i, n in enumerate(sizes):
                s.add(f"audio {i}", audio(n * st.SECTOR - 7, i + 3))
            for slot in (4, 5, 98):
                s.set_config(slot, slot, [
                    (i < 3, i if i < 3 else None, False, 50, i)
                    for i in range(16)])
            want = {n: s.config(n) for n in (4, 5, 98)}
            self.assertEqual(st.save_copy(s, path), (99, 3, []))
            area = s.link.patch_area()
            # An update: only what is missing is written, in its place.
            erase(s.link, "update")
            s.set_config(4, 99, None)
            s.set_config(5, 77, [(True, 2, False, 50)] * 16)
            kept = s.config(5)
            got = st.restore_copy(s, path, scenes=False)
            self.assertEqual(got, dict(files=["audio 2"], patches=[],
                                       scenes=[]))
            self.assertEqual([s.read_file(i) for i in range(3)], [
                audio(n * st.SECTOR - 7, i + 3).data
                for i, n in enumerate(sizes)])
            self.assertFalse(any(map(s.lost, range(3))))
            self.assertEqual(s.config(5), kept)
            self.assertIsNone(s.config(4))
            # All: also the patches, and a new one loses its scenes.
            s.link.set_patch(98, b"other")
            s.link.set_patch(20, b"new")
            s.set_config(98, 1, None)
            s.set_config(20, 1, [(True, 1, False, 50)] * 16)
            got = st.restore_copy(s, path)
            self.assertEqual(got, dict(files=[], patches=["21 P20", "99 P98"],
                                       scenes=["5 P4", "6 P5", "99 P98"]))
            self.assertEqual((s.link.patch_area(), s.link.loads), (area, 1))
            self.assertEqual(s.config(4), want[4])
            self.assertEqual(s.config(5), want[5])
            self.assertEqual(s.config(98), want[98])
            self.assertIsNone(s.config(20))
            s.link.left = 0                 # again: nothing to write
            self.assertEqual(st.restore_copy(s, path)["patches"], [])
            s.link.left = None
            # Another pedal: the files have other numbers.
            t = st.Store(FakeLink())
            t.add("mine", audio(50, 9))
            self.assertEqual(len(st.restore_copy(t, path)["scenes"]), 3)
            c = t.config(98)
            self.assertEqual([x.file for x in c.scenes[:4]], [1, 2, 3, None])
            self.assertEqual(t.read_file(3), s.read_file(2))
            self.assertEqual(t.files[0].name, "mine")
            # Without space nothing is changed.
            t = st.Store(FakeLink())
            t.add("big", audio(243 * st.SECTOR))
            t.add("big", audio(106 * st.SECTOR))
            before = dict(t.link.sectors)
            with self.assertRaisesRegex(st.StoreError, "There is no space"):
                st.restore_copy(t, path)
            self.assertEqual(t.link.sectors, before)

    def test_a_restore_that_is_cut(self):
        """No patch is left with the scenes of another one, at any point, and
        doing it again ends it."""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.scenes")
            s = st.Store(FakeLink())
            used = range(0, 99, 9)
            for slot in used:
                s.set_config(slot, slot, [(True, None, False, 50)] * 16)
            st.save_copy(s, path)
            good = s.link.patch_area(), s.configs()
            for slot in range(0, 99, 2):
                s.link.set_patch(slot, f"other {slot}".encode())
                s.set_config(slot, 100, [(True, None, True, 9)] * 16)
            now = bytes(s.link.area), dict(s.link.sectors), s.configs()
            cut = 0
            while True:
                s.link.area[:], s.link.sectors = now[0], dict(now[1])
                s.link.left = cut
                try:
                    st.restore_copy(s, path)
                    break
                except st.StoreError:
                    pass
                for slot, c in enumerate(s.configs()):
                    if c is None:
                        continue
                    r = s.link.patch(slot)
                    at = slot * st.RECORD
                    self.assertIn((r, c), [
                        (a[at:at + st.RECORD], cs[slot])
                        for a, cs in (good, (now[0], now[2]))], (cut, slot))
                s.link.left = None
                st.restore_copy(s, path)
                self.assertEqual((s.link.patch_area(), s.configs()), good)
                cut += 1
            self.assertGreater(cut, 60)
            self.assertEqual((s.link.patch_area(), s.configs()), good)

    def test_a_copy_of_before(self):
        """Version 1: only the patches with scenes; the others stay."""
        with tempfile.TemporaryDirectory() as d:
            path, s = os.path.join(d, "a"), st.Store(FakeLink())
            s.set_config(4, 70, [(True, None, False, 50)] * 16)
            want = s.config(4), s.link.patch(4)
            st.save_copy(s, path)
            with zipfile.ZipFile(path) as z:
                info = json.loads(z.read("scenes.json"))
            info.update(version=1, patches=info["patches"][4:5])
            with zipfile.ZipFile(path, "w") as z:      # the old name
                z.writestr("escenas.json", json.dumps(info))
            for slot in (4, 5):
                s.link.set_patch(slot, b"other")
                s.set_config(slot, 1, [(True, None, False, 5)] * 16)
            kept = s.config(5), s.link.patch(5)
            st.restore_copy(s, path)
            self.assertEqual((s.config(4), s.link.patch(4)), want)
            self.assertEqual((s.config(5), s.link.patch(5)), kept)

    def test_a_copy_without_what_is_lost(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.scenes")
            s = st.Store(FakeLink())
            s.add("big", audio(187 * st.SECTOR))
            s.add("gone", audio(9000))
            s.set_config(0, 70, [(True, 1, False, 50)] * 16)
            erase(s.link, "factory")
            self.assertEqual(st.save_copy(s, path), (99, 1, ["gone"]))
            t = st.Store(FakeLink())
            st.restore_copy(t, path)
            self.assertIsNone(t.config(0).scenes[0].file)

    def test_files_that_are_not_a_copy(self):
        with tempfile.TemporaryDirectory() as d:
            path, s = os.path.join(d, "a"), st.Store(FakeLink())
            s.add("x", audio(5000))
            s.set_config(0, 70, [(True, 0, False, 50)] * 16)
            st.save_copy(s, path)
            with zipfile.ZipFile(path) as z:
                info = json.loads(z.read("scenes.json"))
                sound = z.read("audio/00.bin")
            cases = [lambda i: i.update(format="x"),
                     lambda i: i.update(version=3),
                     lambda i: i.pop("files"),
                     lambda i: i["files"][0].update(crc=1),
                     lambda i: i["files"][0].update(channels=3),
                     lambda i: i["files"][0].update(id=7),
                     lambda i: i["patches"][0].update(slot=99),
                     lambda i: i["patches"][0].update(scenes="AAAA"),
                     lambda i: i["patches"][0].update(patch="?"),
                     lambda i: i["patches"][0].update(patch="AAAA"),
                     lambda i: i["patches"][1].update(slot=0)]
            for n, change in enumerate(cases):
                bad = json.loads(json.dumps(info))
                change(bad)
                with zipfile.ZipFile(path, "w") as z:
                    z.writestr("scenes.json", json.dumps(bad))
                    z.writestr("audio/00.bin", sound)
                before = dict(s.link.sectors)
                with self.subTest(n), self.assertRaises(st.StoreError):
                    st.restore_copy(s, path)
                self.assertEqual(s.link.sectors, before)
            for data in (b"", b"PK\3\4 no", sound):
                with open(path, "wb") as f:
                    f.write(data)
                with self.assertRaises(st.StoreError):
                    st.restore_copy(s, path)

    def test_neighbour_patches_are_kept(self):
        s = st.Store(FakeLink())
        one = [(True, None, False, 50)] * 16
        s.set_config(4, 10, one)
        s.set_config(5, 20, one)
        s.set_config(4, 0, None)
        self.assertIsNone(s.config(4))
        self.assertEqual(s.config(5).volume, 20)
        with self.assertRaises(st.StoreError):
            s.set_config(5, 20, [(True, 3, False, 50)] * 16)
        with self.assertRaises(st.StoreError):
            s.set_config(99, 20, one)


class Page(unittest.TestCase):
    def setUp(self):
        self.app = scenes.App(FakeLink())
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), scenes.handler(self.app, "key"))
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def ask(self, method, path, body=None, token="key"):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        c.request(method, path, body, {"X-Token": token} if token else {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_needs_the_token(self):
        self.assertEqual(self.ask("GET", "/")[0], 404)
        self.assertEqual(self.ask("POST", "/overview", token=None)[0], 403)
        status, page = self.ask("GET", "/?token=key")
        self.assertEqual(status, 200)
        self.assertIn(b"Scenes", page)

    def test_the_colours_are_kept(self):
        def shown():
            return self.ask("GET", "/?token=key")[1].split(
                b'data-theme="')[1].split(b'"')[0]
        self.assertEqual(shown(), b"")              # no file to keep it
        self.assertEqual(self.ask("POST", "/theme?id=red")[0], 200)
        with tempfile.TemporaryDirectory() as d:
            self.app.theme = os.path.join(d, "theme.txt")
            self.assertEqual(shown(), b"")
            self.ask("POST", "/theme?id=red")
            self.assertEqual(shown(), b"red")
            for wrong in ("", "%22%3E", "../x", "a" * 21):
                self.ask("POST", "/theme?id=" + wrong)
            self.ask("POST", "/theme?id=blue", token="other")
            self.assertEqual(shown(), b"red")
            with open(self.app.theme, "w") as f:
                f.write('"><script>')
            self.assertEqual(shown(), b"")

    def test_save_and_read(self):
        _, data = self.ask("POST", "/patch?slot=3")
        patch = json.loads(data)
        self.assertFalse(patch["exists"])
        self.assertEqual(patch["name"], "P3")
        self.assertEqual({s["times"] for s in patch["scenes"]}, {1})
        patch["scenes"][1].update(used=True, mono=True, volume=30, times=32,
                                  lowpass=True, cutoff=20000,
                                  highpass=True, high_cutoff=20)
        patch["master"] = dict(highpass=True, high_cutoff=40,
                               lowpass=False, cutoff=7000, mono=True,
                               one_volume=True)
        status, data = self.ask("POST", "/save?slot=3", json.dumps(patch))
        self.assertEqual(status, 200)
        got = json.loads(data)
        self.assertTrue(got["exists"])
        self.assertEqual(got["scenes"], patch["scenes"])
        self.assertEqual(got["balance"], 0)
        self.assertEqual(got["master"], patch["master"])
        for balance, status in ((-100, 200), (101, 400), (35, 200)):
            patch["balance"] = balance
            self.assertEqual(self.ask("POST", "/save?slot=3",
                                      json.dumps(patch))[0], status)
        self.assertEqual(self.app.store.config(3).balance, 35)
        for wrong in (19, 20001):
            for where in (patch["scenes"][1], patch["master"]):
                for key in ("cutoff", "high_cutoff"):
                    good, where[key] = where[key], wrong
                    status, data = self.ask("POST", "/save?slot=3",
                                            json.dumps(patch))
                    where[key] = good
                    self.assertEqual(status, 400)
                    self.assertIn("20 to 20000 Hz", json.loads(data)["error"])
        self.assertEqual(json.loads(self.ask(
            "POST", "/save?slot=3", "null")[1])["exists"], False)

    def test_sequences(self):
        """Version 36: runs of scenes on and with audio."""
        patch = json.loads(self.ask("POST", "/patch?slot=3")[1])
        self.app.store.files[0] = st.File("a", ((st.DIRECTORY + 1, 1),), 100,
                                          48000, 0, 2, 0)
        self.app.store._write_directory()
        sc = patch["scenes"]
        for s in sc:
            self.assertIs(s["goes_on"], False)
            s.update(used=True, file=0)

        def save():
            return self.ask("POST", "/save?slot=3", json.dumps(patch))
        for n in (1, 2, 7, 15):                 # E2-E4, E8-E9, E16
            sc[n]["goes_on"] = n != 15
        status, data = save()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["scenes"], sc)
        c = self.app.store.config(3)
        self.assertEqual(st.sequences(c.scenes), [(2, 4), (8, 9)])
        for n, key, wrong in ((1, "used", False), (3, "used", False),
                              (2, "file", None), (3, "times", 0),
                              (8, "file", None), (15, "goes_on", True)):
            good, sc[n][key] = sc[n][key], wrong
            status, data = save()
            sc[n][key] = good
            self.assertEqual(status, 400, (n, key))
        self.assertEqual(self.app.store.config(3), c)
        sc[4].update(used=False, file=None, times=0)    # in none
        self.assertEqual(save()[0], 200)
        with self.assertRaises(st.StoreError):          # used by scenes
            self.app.store.delete(0)
        for s in sc:                            # a page of before
            del s["goes_on"]
        self.assertEqual(save()[0], 200)
        self.assertEqual(st.sequences(self.app.store.config(3).scenes), [])

    def test_targets(self):
        """Version 40: the external footswitches in each scene."""
        def ask(path, body=""):
            status, data = self.ask("POST", path, body)
            return status, json.loads(data)
        patch = ask("/patch?slot=3")[1]
        self.assertEqual(patch["blocks"], list(st.MODULES))
        self.assertEqual(patch["targets"], [0, 0])
        patch["scenes"][1].update(used=True, targets=[0x1FF, 0x101])
        patch["targets"] = [1, 2]
        status, got = ask("/save?slot=3", json.dumps(patch))
        self.assertEqual((status, got["targets"]), (200, [1, 2]))
        self.assertEqual(got["scenes"][1]["targets"], [0x1FF, 0x101])
        self.assertEqual(got["scenes"][0]["targets"], [0, 0])
        c = self.app.store.config(3)
        self.assertEqual((c.targets, c.scenes[1].targets),
                         ((1, 2), (0x1FF, 0x101)))
        for wrong in ([512, 0], [0, -1], [1], [1, 2, 3]):
            for where in (patch, patch["scenes"][0]):
                good, where["targets"] = where["targets"], wrong
                self.assertEqual(ask("/save?slot=3", json.dumps(patch))[0],
                                 400)
                where["targets"] = good
        self.assertEqual(self.app.store.config(3), c)
        for d in (patch, *patch["scenes"]):     # a page of before
            del d["targets"]
        self.assertEqual(ask("/save?slot=3", json.dumps(patch))[0], 200)
        self.assertEqual(self.app.store.config(3), c)
        for source, want in ((2, (0x1FF, 0x101)), (0, (1, 2)), (5, (0, 0))):
            self.assertEqual(
                ask(f"/copy?slot=3&scene=1&source={source}")[0], 200)
            self.assertEqual(self.app.store.config(3).scenes[0].targets, want)

    def test_targets_in_the_flash(self):
        """At the end of the values, only if there are any."""
        plain = st.Config(scenes=[st.Scene(True, values=b"\x01\x02")] * 16)
        before = plain.pack()
        self.assertFalse(before[6] & st.TARGETS)
        c = dataclasses.replace(plain, targets=(0x1FF, 0x155))
        c.scenes = [dataclasses.replace(s, targets=(i, 511 - i))
                    for i, s in enumerate(c.scenes)]
        data = c.pack()
        self.assertEqual(st.unpack_config(data), c)
        at = 8 + 10 * st.SCENES + st.VALUES - st.TARGET_BYTES
        self.assertEqual(data[8:at], before[8:at])
        self.assertEqual(data[at:at + 3], bytes((0xFF, 0xAB, 0x02)))
        full = b"\x01\x02" * ((st.VALUES - st.TARGET_BYTES) // 2)
        for more, fits in ((b"", True), (b"\x01\x02", False)):
            one = st.Config(targets=(1, 0))
            one.scenes[0] = st.Scene(True, values=full + more)
            if fits:
                self.assertEqual(st.unpack_config(one.pack()), one)
            else:
                self.assertRaises(ValueError, one.pack)
            one.targets = st.NO_TARGETS         # then there is room
            self.assertEqual(st.unpack_config(one.pack()), one)

    def test_targets_in_a_copy(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.scenes")
            s = st.Store(FakeLink())
            s.set_config(4, 50, [(i < 3, None, False, 50) for i in range(16)],
                         targets=(3, 0x100))
            want = s.config(4)
            st.save_copy(s, path)
            s.set_config(4, 50, None)
            st.restore_copy(s, path)
            self.assertEqual(s.config(4), want)
            self.assertEqual(s.config(4).targets, (3, 0x100))

    def test_watch_notices_a_save(self):
        def ask(path):
            return json.loads(self.ask("POST", path)[1])

        mark = ask("/patch?slot=3")["mark"]
        self.assertEqual(ask("/watch?slot=3")["mark"], mark)
        c = st.Config()
        c.scenes[0] = st.Scene(True, power_mask=0x1FF, power=5)
        self.app.store._write_config(3, c.pack())       # as the pedal does
        self.assertNotEqual(ask("/watch?slot=3")["mark"], mark)
        self.assertEqual(ask("/patch?slot=3")["scenes"][0]["modules"],
                         ["FX1", "AMP"])

    def test_copy_the_patch_to_a_scene(self):
        c = st.Config()
        for i in (0, 1):
            c.scenes[i] = st.Scene(True, 2, True, 44, 0x1FF, 5, b"\x23\7")
        self.app.store._write_config(3, c.pack())
        self.assertEqual(
            self.ask("POST", "/copy?slot=3&scene=2&source=0")[0], 200)
        got = self.app.store.config(3)
        self.assertEqual(got.scenes[0], c.scenes[0])
        self.assertEqual(got.scenes[1], st.Scene(True, 2, True, 44))
        # From another scene: its effects, not its audio.
        c.scenes[1] = st.Scene(True, 1, False, 20, lowpass=True, cutoff=300)
        self.app.store._write_config(3, c.pack())
        self.assertEqual(
            self.ask("POST", "/copy?slot=3&scene=2&source=1")[0], 200)
        c.scenes[1] = st.Scene(True, 1, False, 20, 0x1FF, 5, b"\x23\7",
                               lowpass=True, cutoff=300)
        self.assertEqual(self.app.store.config(3), c)
        for wrong in ("slot=4&scene=2&source=0", "slot=3&scene=0&source=1",
                      "slot=3&scene=2&source=2", "slot=3&scene=2&source=17",
                      "slot=3&scene=2&source=-1"):
            self.assertEqual(self.ask("POST", "/copy?" + wrong)[0], 400)
        self.assertEqual(self.app.store.config(3), c)
        c.scenes[0].values = bytes(st.VALUES // 2 + 2)      # no room for two
        c.scenes[1].values = b""
        self.app.store._write_config(3, c.pack())
        status, data = self.ask("POST", "/copy?slot=3&scene=2&source=1")
        self.assertEqual(status, 400)
        self.assertIn("do not fit", json.loads(data)["error"])
        self.assertEqual(self.app.store.config(3), c)

    def test_the_pedal_does_not_reply(self):
        told, link = [], self.app.link
        link.heard, link.there, link.replies = 0.0, True, True
        link.connect_again = lambda: link.there
        state = link.state

        def ask_state():
            if not link.replies:
                raise st.StoreError("The pedal stopped replying")
            return state()

        link.state = ask_state
        with tempfile.TemporaryDirectory() as d:
            journal = scenes.Journal(d)
            guard = scenes.Guard(self.app, journal, told.append)

            def alive():
                return json.loads(self.ask("POST", "/alive")[1])["trouble"]

            self.assertIsNone(alive())                  # no guard
            self.app.guard = guard
            guard.look()
            self.assertIsNone(alive())
            link.replies = False
            guard.look()
            guard.look()
            self.assertTrue(alive()["frozen"])
            self.assertEqual(len(told), 1)              # only once
            link.there = False                          # turned off...
            guard.look()
            self.assertFalse(alive()["frozen"])
            link.there = True                           # ... starting...
            guard.look()
            self.assertEqual(len(told), 1)
            link.replies = True                         # ... and on
            guard.look()
            self.assertIsNone(alive())
            link.replies, link.there = False, False     # off is no alarm
            guard.look()
            self.assertEqual(len(told), 1)
            link.heard = scenes.time.monotonic()        # it has just replied
            guard.trouble = None
            guard.look()
            self.assertIsNone(alive())
            with open(journal.path, encoding="utf-8") as f:
                text = f.read()
        self.assertEqual([text.count(x) for x in (
            "NOT REPLYING", "OFF OR", "REPLIES AGAIN")], [2, 2, 1])

    def test_all_is_written_in_the_log(self):
        with tempfile.TemporaryDirectory() as d:
            journal = scenes.Journal(d)
            self.server.RequestHandlerClass = scenes.handler(
                self.app, "key", journal)
            patch = json.loads(self.ask("POST", "/patch?slot=3")[1])
            patch["scenes"][1].update(used=True, mono=True, volume=30,
                                      lowpass=True, cutoff=800)
            patch["balance"] = -40
            patch["master"]["mono"] = True
            self.ask("POST", "/log", "button: Store\nin".encode())
            self.ask("POST", "/log", b"foreign", token="other")
            self.ask("POST", "/save?slot=3", json.dumps(patch))
            for _ in range(3):
                self.ask("POST", "/watch?slot=3")       # nothing new: once
                self.ask("POST", "/copy?slot=4&scene=2&source=0")
            self.app.link.state = lambda: dict(
                scene=2, enabled=True, playing=True, patch=3, general=70,
                volume=30)
            self.ask("POST", "/watch?slot=3")
            self.ask("POST", "/save?slot=x", "{")
            with open(journal.path, encoding="utf-8") as f:
                lines = [x[14:].rstrip("\n") for x in f]
        text = "\n".join(lines)
        self.assertEqual(lines[0], "page      button: Store in")
        self.assertIn("action    starts: save patch 4: general volume "
                      "70, balance 40 to the left, all in mono; scene 2: no audio, 1 time, volume 30, mono, "
                      "low-pass 800 Hz", lines)
        self.assertRegex(text, r"action    done in [\d.]+ s: save "
                               "patch 4\n")
        self.assertIn("pedal     patch 4, scene 0, with scenes yes, audio "
                      "playing no, general volume 70, scene volume "
                      "0", lines)
        self.assertIn("pedal     scene 2, audio playing yes, scene volume "
                      "30", lines)
        self.assertIn("ERROR     copy scene 0 to 2 of patch 5: ",
                      text)
        self.assertNotIn("foreign", text)

    def test_without_a_place_for_the_log(self):
        with tempfile.NamedTemporaryFile() as f:
            journal = scenes.Journal(f.name)            # not a folder
            with open(os.devnull, "w") as null, \
                    contextlib.redirect_stderr(null):
                journal.write("page", "x")
            journal.write("page", "x")

    def test_copy_and_restore(self):
        self.app.store.add("x", audio(5000))
        patch = json.loads(self.ask("POST", "/patch?slot=3")[1])
        patch["scenes"][1].update(used=True, file=0)
        self.ask("POST", "/save?slot=3", json.dumps(patch))
        status, copy = self.ask("POST", "/backup")
        self.assertEqual((status, copy[:2]), (200, b"PK"))
        self.ask("POST", "/save?slot=3", "null")
        self.ask("POST", "/delete?id=0")
        self.app.link.set_patch(7, b"other")
        with tempfile.TemporaryDirectory() as d:
            self.app.copies = os.path.join(d, "copies")
            status, data = self.ask("POST", "/restore?scenes=1", copy)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data), dict(
                files=["x"], patches=["8 P7"], scenes=["4 P3"]))
            # What there was is kept first.
            [before] = os.listdir(self.app.copies)
            _, patches = st.read_copy(os.path.join(self.app.copies, before))
            self.assertEqual(patches[7][1], "other")
            self.assertIsNone(patches[3][3])
            # If it cannot be, nothing is changed.
            self.app.link.set_patch(7, b"other")
            self.app.copies = os.path.join(d, "copies", before)
            status, data = self.ask("POST", "/restore?scenes=1", copy)
            self.assertEqual(status, 400)
            self.assertIn("Nothing has been changed", json.loads(data)["error"])
            self.assertEqual(self.app.link.patch(7)[:5], b"other")
            self.app.copies = None
        got = json.loads(self.ask("POST", "/patch?slot=3")[1])
        self.assertEqual(got["scenes"], patch["scenes"])
        info = json.loads(self.ask("POST", "/overview")[1])
        self.assertEqual(info["files"][0]["erased_by"], [])
        self.assertFalse(info["files"][0]["lost"])
        self.assertEqual(self.ask("POST", "/restore?scenes=1", b"no")[0], 400)

    def test_errors_are_explained(self):
        patch = json.loads(self.ask("POST", "/patch?slot=3")[1])
        patch["scenes"][0]["times"] = 33
        for path, body in (("/save?slot=3", json.dumps(patch)),
                           ("/save?slot=3", "{}"), ("/delete?id=5", None),
                           ("/nothing", None), ("/patch", None)):
            status, data = self.ask("POST", path, body)
            self.assertEqual(status, 400, path)
            self.assertTrue(json.loads(data)["error"])


if __name__ == "__main__":
    unittest.main()
