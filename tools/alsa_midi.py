#!/usr/bin/env python3
"""MIDI ports for the PC tools (Linux).

SeqPort uses the ALSA sequencer, which several programs can use at the same
time: the Ampero Editor (through Wine) uses it too. RawPort opens the device
for itself alone. Both have send(bytes), receive(seconds) -> bytes, close().
"""

import ctypes as c
import errno
import os
import re
import select
import time

CLIENTS = "/proc/asound/seq/clients"
DUPLEX, NONBLOCK = 3, 1
READ, WRITE, SUBS_READ, SUBS_WRITE, NO_EXPORT = 1, 2, 32, 64, 128
INACTIVE = 256                          # not in the lists, from Linux 6.5
MIDI_GENERIC, APPLICATION = 2, 1 << 20
SYSEX, VARIABLE, DIRECT = 130, 1 << 2, 253
SUBSCRIBERS, ANY_PORT = 254, 253


class Event(c.Structure):               # snd_seq_event_t
    class Data(c.Union):
        class Ext(c.Structure):
            _pack_ = 1
            _layout_ = "ms"
            _fields_ = [("size", c.c_uint), ("data", c.c_void_p)]

        _pack_ = 1
        _layout_ = "ms"
        _fields_ = [("ext", Ext), ("raw", c.c_ubyte * 12)]

    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("type", c.c_ubyte), ("flags", c.c_ubyte),
                ("tag", c.c_ubyte), ("queue", c.c_ubyte),
                ("time", c.c_uint * 2), ("source", c.c_ubyte * 2),
                ("dest", c.c_ubyte * 2), ("data", Data)]


def library():
    lib = c.CDLL("libasound.so.2")
    pointer, number, text = c.c_void_p, c.c_int, c.c_char_p
    for name, *types in (
            ("open", pointer, text, number, number), ("close", pointer),
            ("set_client_name", pointer, text), ("client_id", pointer),
            ("create_simple_port", pointer, text, c.c_uint, c.c_uint),
            ("connect_to", pointer, number, number, number),
            ("connect_from", pointer, number, number, number),
            ("set_client_pool_input", pointer, c.c_size_t),
            ("event_output_direct", pointer, pointer),
            ("event_input", pointer, pointer),
            ("poll_descriptors", pointer, pointer, c.c_uint, c.c_short)):
        f = getattr(lib, "snd_seq_" + name)
        f.argtypes, f.restype = types, number
    return lib


def find_port(pattern, path=CLIENTS):
    """(client, port) of the first client whose name matches, or None."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    for m in re.finditer(r'^Client +(\d+) : "(.*)" \[.*\n  Port +(\d+) :',
                         text, re.M):
        if pattern.search(m[2]):
            return int(m[1]), int(m[3])
    return None


class SeqPort:
    def __init__(self, address=None, name="Scene page"):
        """address: (client, port) to connect to; None waits for others."""
        self.lib, self.seq = library(), None
        # Other programs must not connect to ours: the Ampero Editor took it
        # for the pedal, and its changes got lost. NO_EXPORT is not enough:
        # Wine lists it, the first one, and the editor opened after the page
        # did not find the pedal. Nor does our name say "Ampero".
        access = NO_EXPORT | INACTIVE if address else SUBS_READ | SUBS_WRITE
        seq = c.c_void_p()
        self._check(self.lib.snd_seq_open(c.byref(seq), b"default", DUPLEX,
                                          NONBLOCK))
        self.seq = seq
        try:
            self.lib.snd_seq_set_client_name(seq, name.encode())
            self._check(self.lib.snd_seq_set_client_pool_input(seq, 1000))
            self.port = self._check(self.lib.snd_seq_create_simple_port(
                seq, name.encode(), READ | WRITE | access,
                MIDI_GENERIC | APPLICATION))
            if address:
                self._check(self.lib.snd_seq_connect_to(
                    seq, self.port, *address))
                self._check(self.lib.snd_seq_connect_from(
                    seq, self.port, *address))
            poll = c.create_string_buffer(8)            # struct pollfd
            self._check(self.lib.snd_seq_poll_descriptors(
                seq, poll, 1, select.POLLIN))
            self.fd = c.c_int.from_buffer(poll).value
        except OSError:
            self.close()
            raise

    @property
    def address(self):
        return self.lib.snd_seq_client_id(self.seq), self.port

    @staticmethod
    def _check(result):
        if result < 0:
            raise OSError(-result, os.strerror(-result))
        return result

    def send(self, message):
        """One SysEx message."""
        data = c.create_string_buffer(bytes(message), len(message))
        e = Event(type=SYSEX, flags=VARIABLE, queue=DIRECT)
        e.source[1] = self.port
        e.dest[:] = SUBSCRIBERS, ANY_PORT
        e.data.ext.size, e.data.ext.data = len(message), c.addressof(data)
        end = time.monotonic() + 1
        while True:
            r = self.lib.snd_seq_event_output_direct(self.seq, c.byref(e))
            if r != -errno.EAGAIN or time.monotonic() > end:
                break
            time.sleep(0.002)                   # its queue is full
        self._check(r)

    def receive(self, seconds):
        """SysEx bytes, in pieces as they come; b"" if there are none."""
        out, end = b"", time.monotonic() + seconds
        while not out:
            while True:
                e = c.POINTER(Event)()
                r = self.lib.snd_seq_event_input(self.seq, c.byref(e))
                if r == -errno.EAGAIN:
                    break
                if r == -errno.ENOSPC:          # some were lost
                    continue
                self._check(r)
                if e and e.contents.type == SYSEX:
                    x = e.contents.data.ext
                    out += c.string_at(x.data, x.size)
            left = end - time.monotonic()
            if out or left <= 0 or not select.select([self.fd], [], [],
                                                     left)[0]:
                break
        return out

    def close(self):
        if self.seq:
            self.lib.snd_seq_close(self.seq)
            self.seq = None


class RawPort:
    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    def send(self, message):
        os.write(self.fd, message)

    def receive(self, seconds):
        if not select.select([self.fd], [], [], seconds)[0]:
            return b""
        return os.read(self.fd, 4096)

    def close(self):
        os.close(self.fd)
