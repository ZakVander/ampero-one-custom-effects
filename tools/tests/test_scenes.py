"""The scene program for the PC (tools/scenes.py, tools/scene_store.py),
with a pedal made of a byte array."""

import contextlib
import http.client
import json
import os
import re
import struct
import sys
import tempfile
import threading
import unittest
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

    def read_sector(self, n):
        return self.sectors.get(n, b"\xff" * st.SECTOR)

    def write_sector(self, n, data):
        st.physical(n)
        assert len(data) == st.SECTOR
        self.sectors[n] = data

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


def audio(size):
    return st.Audio(b"\x05" * size, 44100, 312, 2, 0.0, -3.0)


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
        self.assertEqual(st.SECTORS, 347)
        self.assertEqual([st.physical(n) for n in (0, 240, 241, 346, 347, 452)],
                         [0x56F000, 0x65F000, 0x70E000, 0x777000, 0x786000,
                          0x7EF000])
        for n in (-1, 453):
            with self.assertRaises(ValueError):
                st.physical(n)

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
        f = st.File("á" * 30, 26, 5000, 44100, 312, 2)
        self.assertEqual(len(f.pack()), st.FILE_SIZE)
        self.assertEqual(st.unpack_file(f.pack()).name, "á" * 19)

    def test_files_and_scenes_of_version_5(self):
        link, c = FakeLink(), st.Config(40)
        c.scenes[3] = st.Scene(True, 1, False, 60, 4, 4, b"\x23\7")
        sector = st.OLD_CONFIGS + 2
        link.sectors[sector] = b"\xff" * 2048 + c.pack()
        files = [st.File("a", 26, 3 * 4096, 1, 0, 1),
                 st.File("b", 186, 8000 * 4, 1, 0, 1)]
        data = bytes(i % 253 for i in range(8 * 4096))
        for k in range(8):
            link.sectors[186 + k] = data[k * 4096:(k + 1) * 4096]
        link.sectors[st.DIRECTORY] = b"".join(
            f.pack() for f in files).ljust(4096, b"\xff")
        s = st.Store(link)
        self.assertTrue(s.upgrade())
        s = st.Store(link)
        self.assertEqual(s.config(5), c)
        self.assertIsNone(s.config(4))
        self.assertEqual(s.files[0], files[0])
        f = s.files[1]
        self.assertFalse(range(max(f.sector, st.COPY),
                               min(f.sector + 8, st.UNSAFE)))
        self.assertEqual(b"".join(link.read_sector(f.sector + k)
                                  for k in range(8)), data)
        self.assertEqual(link.read_sector(sector), b"\xff" * 4096)
        self.assertFalse(s.upgrade())
        s.set_config(5, 0, None)                # they do not come back
        self.assertFalse(s.upgrade())
        self.assertIsNone(s.config(5))

    def test_space_is_reused_and_files_do_not_overlap(self):
        s = st.Store(FakeLink())
        for n in (100, 50, 50):
            s.add("x", audio(n * st.SECTOR))
        s.delete(1)
        self.assertEqual(s.free_runs(), [(0, 25), (126, 62), (291, 56)])
        s.add("y", audio(56 * st.SECTOR))       # first where it is safe
        self.assertEqual(s.files[1].sector, 126)
        self.assertFalse(s.lost(2))
        s.link.sectors[s.files[2].sector] = b"\xff" * st.SECTOR
        self.assertTrue(s.lost(2))
        s.add("w", audio(5 * st.SECTOR))
        self.assertEqual(s.files[3].sector, 182)
        with self.assertRaises(st.StoreError):
            s.add("z", audio(57 * st.SECTOR))
        taken = [n for f in s.files if f
                 for n in range(f.sector, f.sector + f.sectors)]
        self.assertEqual(len(taken), len(set(taken)))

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
        self.assertIn(b"Escenas", page)

    def test_save_and_read(self):
        _, data = self.ask("POST", "/patch?slot=3")
        patch = json.loads(data)
        self.assertFalse(patch["exists"])
        self.assertEqual(patch["name"], "P3")
        self.assertEqual({s["times"] for s in patch["scenes"]}, {1})
        patch["scenes"][1].update(used=True, mono=True, volume=30, times=32)
        status, data = self.ask("POST", "/save?slot=3", json.dumps(patch))
        self.assertEqual(status, 200)
        got = json.loads(data)
        self.assertTrue(got["exists"])
        self.assertEqual(got["scenes"], patch["scenes"])
        self.assertEqual(json.loads(self.ask(
            "POST", "/save?slot=3", "null")[1])["exists"], False)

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
        self.assertEqual(self.ask("POST", "/copy?slot=3&scene=2")[0], 200)
        got = self.app.store.config(3)
        self.assertEqual(got.scenes[0], c.scenes[0])
        self.assertEqual(got.scenes[1], st.Scene(True, 2, True, 44))
        self.assertEqual(self.ask("POST", "/copy?slot=4&scene=2")[0], 400)
        self.assertEqual(self.ask("POST", "/copy?slot=3&scene=0")[0], 400)

    def test_all_is_written_in_the_log(self):
        with tempfile.TemporaryDirectory() as d:
            journal = scenes.Journal(d)
            self.server.RequestHandlerClass = scenes.handler(
                self.app, "key", journal)
            patch = json.loads(self.ask("POST", "/patch?slot=3")[1])
            patch["scenes"][1].update(used=True, mono=True, volume=30)
            self.ask("POST", "/log", "botón: Guardar\nen".encode())
            self.ask("POST", "/log", b"foreign", token="other")
            self.ask("POST", "/save?slot=3", json.dumps(patch))
            for _ in range(3):
                self.ask("POST", "/watch?slot=3")       # nothing new: once
                self.ask("POST", "/copy?slot=4&scene=2")
            self.app.link.state = lambda: dict(
                scene=2, enabled=True, playing=True, patch=3, general=70,
                volume=30)
            self.ask("POST", "/watch?slot=3")
            self.ask("POST", "/save?slot=x", "{")
            with open(journal.path, encoding="utf-8") as f:
                lines = [x[14:].rstrip("\n") for x in f]
        text = "\n".join(lines)
        self.assertEqual(lines[0], "página    botón: Guardar en")
        self.assertIn("acción    empieza: guardar el patch 4: volumen general "
                      "70; escena 2: sin audio, 1 vez, volumen 30, mono", lines)
        self.assertRegex(text, r"acción    hecho en [\d.]+ s: guardar el "
                               "patch 4\n")
        self.assertIn("pedalera  patch 4, escena 0, con escenas sí, audio "
                      "sonando no, volumen general 70, volumen de la escena "
                      "0", lines)
        self.assertIn("pedalera  escena 2, audio sonando sí, volumen de la "
                      "escena 30", lines)
        self.assertIn("ERROR     copiar la escena 0 a la 2 del patch 5: ",
                      text)
        self.assertNotIn("foreign", text)

    def test_without_a_place_for_the_log(self):
        with tempfile.NamedTemporaryFile() as f:
            journal = scenes.Journal(f.name)            # not a folder
            with open(os.devnull, "w") as null, \
                    contextlib.redirect_stderr(null):
                journal.write("página", "x")
            journal.write("página", "x")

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
