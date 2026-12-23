#!/usr/bin/env python3
"""MIDI port for the PC tools on Windows, with the same interface as those of
alsa_midi.py: send(bytes), receive(seconds) -> bytes, close().

It uses WinMM, the classic MIDI API, which the Ampero Editor uses too. Many
Windows drivers let only one program open a port at a time.
"""

import ctypes as c
import time

BUFFERS, BUFFER = 32, 1024
DONE = 1                                # MHDR_DONE
# MMSYSERR_ALLOCATED, and MMSYSERR_NOMEM, which the USB driver of Windows
# gives for a port that another program has open.
IN_USE = (4, 7)


class Header(c.Structure):              # MIDIHDR
    # Windows packs it, 112 bytes in 64 bits, and this one takes 120: the
    # fields used here are at the same place in both, and the functions take
    # a size that is larger than theirs, not a smaller one.
    _fields_ = [("data", c.c_void_p), ("length", c.c_uint32),
                ("recorded", c.c_uint32), ("user", c.c_size_t),
                ("flags", c.c_uint32), ("next", c.c_void_p),
                ("reserved", c.c_size_t), ("offset", c.c_uint32),
                ("more", c.c_size_t * 8)]


class Caps(c.Structure):                # the start of MIDIINCAPSW, OUTCAPSW
    _fields_ = [("maker", c.c_uint16), ("product", c.c_uint16),
                ("version", c.c_uint32), ("name", c.c_wchar * 32),
                ("rest", c.c_uint32 * 3)]


IN_CAPS, OUT_CAPS = 76, 84              # their sizes


def library():
    lib = c.WinDLL("winmm")
    number, pointer, handle = c.c_uint32, c.c_void_p, c.c_void_p
    for way in ("midiIn", "midiOut"):
        for name, *types in (
                ("GetNumDevs",), ("GetDevCapsW", c.c_size_t, pointer, number),
                ("Open", pointer, number, c.c_size_t, c.c_size_t, number),
                ("PrepareHeader", handle, pointer, number),
                ("UnprepareHeader", handle, pointer, number),
                ("Reset", handle), ("Close", handle)):
            f = getattr(lib, way + name)
            f.argtypes, f.restype = types, number
    for name, *types in (("midiInAddBuffer", handle, pointer, number),
                         ("midiInStart", handle),
                         ("midiOutLongMsg", handle, pointer, number),
                         ("timeBeginPeriod", number),
                         ("timeEndPeriod", number)):
        f = getattr(lib, name)
        f.argtypes, f.restype = types, number
    return lib


def ports(lib=None):
    """([names of the inputs], [names of the outputs]), by number."""
    lib, out = lib or library(), []
    for way, size in (("midiIn", IN_CAPS), ("midiOut", OUT_CAPS)):
        names = []
        for n in range(getattr(lib, way + "GetNumDevs")()):
            caps = Caps()
            bad = getattr(lib, way + "GetDevCapsW")(n, c.byref(caps), size)
            names.append("" if bad else caps.name)
        out.append(names)
    return tuple(out)


def find_port(pattern, lib=None):
    """(input, output) numbers of the first ports whose names match, or
    None."""
    found = [next((n for n, name in enumerate(names) if pattern.search(name)),
                  None) for names in ports(lib)]
    return None if None in found else tuple(found)


class WinPort:
    def __init__(self, address, lib=None):
        """address: (input, output), from find_port."""
        self.lib = lib or library()
        self.input = self.output = None
        self.queue, self.next = [], 0
        # Without it, a sleep can last 16 ms, and there is one per message.
        self.lib.timeBeginPeriod(1)
        try:
            self.output = self._open("midiOut", address[1])
            self.input = self._open("midiIn", address[0])
            for _ in range(BUFFERS):
                data = c.create_string_buffer(BUFFER)
                h = Header(data=c.addressof(data), length=BUFFER)
                self._check(self._header("midiInPrepareHeader", self.input, h))
                self.queue.append((h, data))
                self._check(self._header("midiInAddBuffer", self.input, h))
            self._check(self.lib.midiInStart(self.input))
        except OSError:
            self.close()
            raise

    def _open(self, way, number):
        handle = c.c_void_p()
        self._check(getattr(self.lib, way + "Open")(
            c.byref(handle), number, 0, 0, 0))      # no callback: we look
        return handle

    def _header(self, name, handle, header):
        return getattr(self.lib, name)(handle, c.byref(header),
                                       c.sizeof(Header))

    @staticmethod
    def _check(error):
        if error in IN_USE:
            raise OSError("the MIDI port of the pedal is in use by another "
                          "program; close the Ampero Editor and try again")
        if error:
            raise OSError(f"Windows MIDI error {error}")

    def _opened(self):
        # After close(), or a failed reconnection.
        if not self.input or not self.output:
            raise OSError("the MIDI port of the pedal is closed")

    def send(self, message):
        """One SysEx message. Returns when Windows has sent it."""
        self._opened()
        data = c.create_string_buffer(bytes(message), len(message))
        h = Header(data=c.addressof(data), length=len(message))
        self._check(self._header("midiOutPrepareHeader", self.output, h))
        try:
            self._check(self._header("midiOutLongMsg", self.output, h))
            end = time.monotonic() + 1
            while not h.flags & DONE:
                if time.monotonic() > end:
                    raise OSError("Windows could not send the MIDI message")
                time.sleep(0.0005)
        finally:
            if self._header("midiOutUnprepareHeader", self.output, h):
                # Windows still has it: it must give it back before the
                # memory is freed.
                self.lib.midiOutReset(self.output)
                self._header("midiOutUnprepareHeader", self.output, h)

    def receive(self, seconds):
        """SysEx bytes, in pieces as they come; b"" if there are none."""
        self._opened()
        out, end = b"", time.monotonic() + seconds
        while True:
            # Windows fills the buffers in the order it got them.
            while (h := self.queue[self.next][0]).flags & DONE:
                out += c.string_at(h.data, h.recorded)
                h.recorded = 0
                self._check(self._header("midiInAddBuffer", self.input, h))
                self.next = (self.next + 1) % BUFFERS
            if out or time.monotonic() >= end:
                return out
            time.sleep(0.0005)

    def close(self):
        if self.lib is None:
            return
        if self.input:
            self.lib.midiInReset(self.input)        # gives the buffers back
            for h, _ in self.queue:
                self._header("midiInUnprepareHeader", self.input, h)
            self.lib.midiInClose(self.input)
        if self.output:
            self.lib.midiOutReset(self.output)
            self.lib.midiOutClose(self.output)
        self.lib.timeEndPeriod(1)
        self.input = self.output = self.lib = None
