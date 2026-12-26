"""The clock that the printer's computer, its MCU boards and the filament box share.
On a computer that is too slow for the emulation, it is a slow one: see qemu/clock.h.
"""
import mmap
import struct
import time


class Clock:
    LAYOUT = struct.Struct("<IIqqqq")   # struct shared_clock

    def __init__(self, path):
        """Makes the file."""
        now = time.monotonic_ns()
        path.write_bytes(self.LAYOUT.pack(0, 0, now, now, (1 << 63) - 1, 1000))
        with open(path, "r+b") as f:
            self.map = mmap.mmap(f.fileno(), 0)
        self.last = time.monotonic(), self.now()

    def now(self):
        """In seconds."""
        while True:
            state = self.LAYOUT.unpack_from(self.map)
            changes, _, wall, at, normal, slow = state
            since = max(0, time.monotonic_ns() - wall)
            if not changes & 1 and state == self.LAYOUT.unpack_from(self.map):
                break
        if since > normal:
            since = normal + (since - normal) * 1000 / slow
        return (at + since) / 1e9

    def speed(self):
        """How fast it went since the last call, 1 is real time."""
        (wall, now), self.last = self.last, (time.monotonic(), self.now())
        return (self.last[1] - now) / (self.last[0] - wall)
