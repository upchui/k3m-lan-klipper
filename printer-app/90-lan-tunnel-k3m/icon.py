#!/usr/bin/env python3
"""icon.py: a small bridge in the status bar of the printer's screen, while the tunnel is on.

Green: the server is connected. Orange: it is not.

The bar belongs to Anycubic's program, which does not know of this and paints over it whenever
something else on the page changes. So this looks all the time, and is quicker than the screen,
which takes 17 ms for a picture: else the symbol would flicker. The field of the temperatures
reaches up to the symbols, and is painted several times per second while a heater is on. It only ever paints on black,
next to the symbols on the right, and paints nothing if there is no room. When the bar is
darkened, this is too.
"""
import mmap
import os
import signal
import sys
import time

SCREEN = "/dev/fb0"
ABOUT = "/sys/class/graphics/fb0/"
# The memory has the screen lying on its side: the bar is on the left edge, its right end
# on top. Places are x and y as one sees them, 4 bytes each: blue, green, red, unused.
LONG, SHORT = 480, 272
LINE = LONG * 4
BAR = 24                    # height of the bar
LEFT = 172                  # the temperatures end before it, also with three digits
COLOUR = int.from_bytes(b"\xff\xff\xff\0" * BAR, "little")

GREEN = 70, 215, 110
ORANGE = 255, 150, 30
TOP = 6
BRIDGE = [[int(dot, 16) for dot in line] for line in """
00f00000000f00
00f00000000f00
0afa000000afa0
0af0a0000a0fa0
a0f00aaaa00f0a
a0f00a00a00f0a
00f00a00a00f00
ffffffffffffff
ffffffffffffff
00f00000000f00
00f00000000f00
00f00000000f00""".split()]
WIDTH = len(BRIDGE[0])
LOOK = 0.003    # seconds between two looks at three dots of the symbol
LOOKS = 10      # after so many, one at all of it
CHECK = 1       # seconds until the connection and the other symbols are looked at again


def place(x, y):
    return (SHORT - 1 - x) * LINE + y * 4


class Icon:
    def __init__(self, screen):
        self.screen = screen
        self.numbers = memoryview(screen).cast("I")     # one for each dot
        self.dots = {}      # place: what it has now, what it had before
        self.lines = []     # the same as pieces of the memory: place, now, before
        self.some = [(0, self.numbers[0])] * 3      # three dots of it, as numbers
        self.bar = range(0), []     # the other symbols: columns, what they have

    def symbols(self):
        """Where the symbols of the bar begin, and how bright they are."""
        for x in range(LEFT, SHORT):
            start = place(x, 0)
            column = bytearray(self.screen[start:start + BAR * 4])
            for y in range(TOP, TOP + len(BRIDGE)):
                dot = self.dots.get(start + y * 4)
                if dot and column[y * 4:y * 4 + 4] == dot[0]:
                    column[y * 4:y * 4 + 4] = bytes(4)
            if int.from_bytes(column, "little") & COLOUR:
                bar = [self.screen[place(i, 0):place(i, BAR)] for i in range(x, SHORT)]
                return x, max(max(column[i::4]) for column in bar for i in range(3))
        return SHORT, 0     # none, so this is not the bar

    def whole(self):
        return all(self.screen[start:start + len(now)] == now for start, now, _ in self.lines)

    def wait(self):
        """Until a part of it is gone, but not for long. Most of the time is spent here, and
        the printer has one slow processor."""
        numbers, sleep = self.numbers, time.sleep
        (a, dot_a), (b, dot_b), (c, dot_c) = self.some
        for _ in range(LOOKS):
            sleep(LOOK)
            if numbers[a] != dot_a or numbers[b] != dot_b or numbers[c] != dot_c:
                return

    def mend(self):
        """Paints it again where it was, if there is what was there before. Is everything as it
        was then? If not, show() has to look at the whole bar, which takes much longer."""
        for start, now, before in self.lines:
            if self.screen[start:start + len(now)] == before:
                self.screen[start:start + len(now)] = now
        return self.whole() and self.columns(self.bar[0]) == self.bar[1]

    def columns(self, places):
        return [self.screen[i:i + BAR * 4] for i in places]

    def show(self, colour):
        end, light = self.symbols()
        left = max(end - 6 - WIDTH, LEFT + 1)
        dots = {}
        if left + WIDTH < end < SHORT:
            for y, line in enumerate(BRIDGE, TOP):
                for x, strength in enumerate(line, left):
                    if strength:
                        red, green, blue = (c * strength * light // (15 * 255) for c in colour)
                        dots[place(x, y)] = bytes((blue, green, red, 255))
        if dots != {i: dot[0] for i, dot in self.dots.items()}:
            self.erase()
        for i, dot in dots.items():
            now = self.screen[i:i + 4]
            if now != dot:
                self.dots[i] = dot, now
                self.screen[i:i + 4] = dot
        starts = [place(x, TOP) for x in range(left, left + WIDTH)] if dots else []
        self.lines = []
        for start in starts:
            now = self.screen[start:start + len(BRIDGE) * 4]
            before = bytearray(now)
            for i in range(0, len(now), 4):
                if start + i in self.dots:
                    before[i:i + 4] = self.dots[start + i][1]
            self.lines.append((start, now, bytes(before)))
        # Where the bridge has its road. Without a bridge, any dot
        middle = [start // 4 + 8 for start in starts[::6]] or [0] * 3
        self.some = [(i, self.numbers[i]) for i in middle]
        places = [place(x, 0) for x in range(end, SHORT)]
        self.bar = places, self.columns(places)

    def erase(self):
        for i, (dot, before) in self.dots.items():
            if self.screen[i:i + 4] == dot:
                self.screen[i:i + 4] = before
        self.dots = {}


def connected(port=7003):
    """Whether Klipper has the main MCU."""
    with open("/proc/net/tcp") as f:
        lines = [line.split() for line in f]
    return any(line[1].endswith(":%04X" % port) and line[3] == "01" for line in lines)


def about(name):
    with open(ABOUT + name) as f:
        return f.read().strip()


def main():
    try:
        size, bits, line = about("virtual_size"), about("bits_per_pixel"), about("stride")
    except OSError as e:
        sys.exit("icon.py: %s" % e)
    # A second picture below the first one does not matter
    if size.split(",")[0] != str(LONG) or (bits, line) != ("32", str(LINE)):
        sys.exit("icon.py: not for a screen with %s dots, %s bits, %s bytes" % (size, bits, line))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    icon = Icon(mmap.mmap(os.open(SCREEN, os.O_RDWR), SHORT * LINE))
    try:
        while True:
            icon.show(GREEN if connected() else ORANGE)
            end = time.monotonic() + CHECK
            while time.monotonic() < end:
                icon.wait()
                if not icon.whole() and not icon.mend():
                    break
    finally:
        icon.erase()


if __name__ == "__main__":
    main()
