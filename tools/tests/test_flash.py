"""tools/flash.py against a simulated pedal in update mode."""

import os
import pty
import struct
import sys
import tempfile
import tty
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import flash  # noqa: E402
import fwtool  # noqa: E402

FW = os.environ.get("AMPERO_FW", "")
KEY = (bytes(range(64)), bytes(i % 90 + 33 for i in range(128)))
OK = b"\xf0\x7e\x48\x03\x7f\xf7"


def firmware(sizes=(1000, 700, 300, 129)):
    body, table, at = b"", b"", 0x20
    for k, n in enumerate(sizes):
        body += bytes((i * 7 + k) % 256 for i in range(n))
        table += struct.pack("<2I", at, n)
        at += n
    head = b"FRMW" + struct.pack("<I", at) + bytes((3, 0, 1, 3, 0, 0))
    fw = bytearray(head.ljust(16, b"\0") + b"Ampero One".ljust(16, b"\0") +
                   b"\1".ljust(16, b"\0") + table + body)
    fw[0x0E] = fwtool.compute_checksum(fw)
    return bytes(fw)


class FakePedal:
    """What the editor expects from the other side."""

    def __init__(self, size=64, trouble=lambda n, message: None):
        self.size, self.trouble = size, trouble
        self.replies, self.log, self.sections = [], [], {}
        self.open, self.count, self.finished = None, 0, 0

    def send(self, message):
        assert message[0] == 0xF0 and message[-1] == 0xF7
        assert all(b < 128 for b in message[1:-1])
        self.count += 1
        what = self.trouble(self.count, message)
        if what == "lost":
            return
        r = b"\xf0\x7e\x48\x03\x01\xf7" if what == "refused" \
            else self.reply(message[1:-1])
        if r and what != "silent":
            self.replies.append(r)

    def receive(self, seconds):
        return self.replies.pop(0) if self.replies else None

    def reply(self, m):
        if m == flash.END:
            self.finished += self.answered
            return None
        assert m[:2] == b"\x7e\x48"
        op, d = m[2], m[3:]
        self.log.append(op)
        if op == 1:
            return b"\xf0\x7e\x48\x01" + b"MP80".ljust(16, b"\0") + bytes(
                (1, 2, self.size >> 4, self.size & 15)) + b"\0\xf7"
        if op == 0x0B:
            assert d == b"\1V310", d
            return None
        if op == 0x7F:
            self.number = d[0]
            return b"\xf0\x7e\x48\x7f\xf7"
        if op == 2:
            v = int("".join("%x" % b for b in d), 16)
            self.length, self.packets = v >> 32, v & 0xFFFFFFFF
            self.data, self.last = b"", -1
        if op == 4:
            assert len(d) == 1 + 2 * self.size + 2
            n, part = d[0], d[1:-2]
            assert sum(part) & 0xFF == d[-2] << 4 | d[-1]
            if n == (self.last + 1) % 128:
                self.last += 1
                self.data += bytes(a << 4 | b for a, b in
                                   zip(part[::2], part[1::2]))
            else:
                assert n == self.last % 128     # repeated
        if op == 5:
            assert d == b"\x7b" and self.last + 1 == self.packets
            assert set(self.data[self.length:]) <= {0xFF}
            self.sections[self.number] = self.data[:self.length]
        if op == 7:
            return b"\xf0\x7e\x48\x07" + flash.nibbles(b"\1\2\3\4\5\6\7\x88"
                                                       ) + b"\xf7"
        if op == 8:
            self.answered = m == flash.answer(b"\1\2\3\4\5\6\7\x88", *KEY)
        return OK


def flasher(pedal):
    return flash.Flasher(pedal, timeout=0.01, slow=0.01, pause=0)


class Install(unittest.TestCase):
    def check(self, fw, pedal):
        f = flasher(pedal)
        f.install(fw, KEY)
        self.assertEqual(pedal.finished, 2)
        for number, _, data in flash.parts(fw):
            self.assertEqual(pedal.sections[number], data)
        self.assertEqual(list(pedal.sections), [0, 1, 2, 0x10])
        return f

    def test_everything_arrives(self):
        for size in (32, 64, 90, 128, 255):
            f = self.check(firmware(), FakePedal(size))
            self.assertEqual(f.repeated, 0)
        self.check(firmware((20000, 64, 1, 65)), FakePedal(64))  # > 128

    @unittest.skipUnless(os.path.exists(FW), "firmware not available")
    def test_official_firmware(self):
        with open(FW, "rb") as f:
            fw = f.read()
        self.assertEqual(flash.load(FW), fw)
        self.check(fw, FakePedal(255))

    def test_failed_packets_are_repeated(self):
        for kind in ("lost", "refused", "silent"):
            f = self.check(firmware(), FakePedal(trouble=lambda n, m: kind
                           if m[3] == 4 and n % 5 == 0 else None))
            self.assertGreater(f.repeated, 3)

    def test_stops_if_it_does_not_recover(self):
        for op in (1, 2, 4, 5, 7, 8, 0x7F):
            pedal = FakePedal(trouble=lambda n, m: "lost"
                              if m[3] == op else None)
            with self.assertRaises(flash.FlashError):
                flasher(pedal).install(firmware(), KEY)
            self.assertFalse(pedal.finished)

    def test_check_only_greets(self):
        pedal = FakePedal()
        self.assertEqual(flasher(pedal).hello()["size"], 64)
        self.assertEqual(pedal.log, [1])


class Files(unittest.TestCase):
    def load(self, fw):
        with tempfile.NamedTemporaryFile() as f:
            f.write(fw)
            f.flush()
            return flash.load(f.name)

    def test_bad_files_are_refused(self):
        fw = firmware()
        self.assertEqual(self.load(fw), fw)
        for bad in (b"", fw[:-1], fw + b"\0", b"X" + fw[1:],
                    fw[:200] + bytes((fw[200] ^ 1,)) + fw[201:],
                    fw.replace(b"Ampero One\0", b"Ampero Two\0")):
            with self.assertRaises(flash.FlashError):
                self.load(bad)

    @unittest.skipUnless(os.path.exists(os.path.expanduser(flash.EDITOR)),
                         "editor not installed")
    def test_key_of_the_editor(self):
        order, key = flash.read_key(flash.EDITOR)
        self.assertEqual((len(order), len(key)), (64, 128))
        self.assertTrue(all(b < 128 for b in order))
        with self.assertRaises(flash.FlashError):
            flash.read_key(__file__)

    def test_finds_only_the_update_mode(self):
        with tempfile.TemporaryDirectory() as d:
            for ids, error in ((None, "No encuentro"), ("001f", "normal"),
                               ("0020", None)):
                if ids:
                    os.makedirs(f"{d}/3-3/3-3:1.2/sound/card1/midiC1D0",
                                exist_ok=True)
                    for n, v in (("idVendor", "84ef"), ("idProduct", ids)):
                        with open(f"{d}/3-3/{n}", "w") as f:
                            f.write(v + "\n")
                if error:
                    with self.assertRaisesRegex(flash.FlashError, error):
                        flash.find(d)
                else:
                    self.assertEqual(flash.find(d), "/dev/snd/midiC1D0")


class Transfers(unittest.TestCase):
    def test_pieces_fit_in_a_usb_packet(self):
        master, slave = pty.openpty()
        tty.setraw(slave)
        sizes, real = [], os.write
        with mock.patch.object(flash.fcntl, "ioctl") as drain, \
                mock.patch.object(flash.os, "write", lambda fd, d: (
                    sizes.append(len(d)), real(fd, d))[1]):
            port = flash.Port(os.ttyname(slave))
            port.send(b"\xf0" + bytes(500) + b"\xf7")
        self.assertEqual(sizes, [192, 192, 118])
        self.assertEqual(drain.call_count, 3)
        os.write(master, b"\xfe\1\xf7\xf0\x7e\xfe\x48")
        self.assertIsNone(port.receive(0.05))
        os.write(master, b"\3\x7f\xf7")
        self.assertEqual(port.receive(1), OK)
        port.close()
        os.close(master)
        os.close(slave)


if __name__ == "__main__":
    unittest.main()
