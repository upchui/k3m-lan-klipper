#!/usr/bin/env python3
"""icon.py: a small bridge in the status bar of the printer's screen, while the tunnel is on.

Green: the server is connected. Orange: it is not.

The bar belongs to Anycubic's program, which does not know of this and paints over it now
and then. So this looks all the time. It only ever paints on black, next to the
symbols on the right, and paints nothing if there is no room. When the bar is darkened, this is too.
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


def place(x, y):
    return (SHORT - 1 - x) * LINE + y * 4


class Icon:
    def __init__(self, screen):
        self.screen = screen
        self.dots = {}      # place: what it has now, what it had before
        self.lines = {}     # the same as pieces of the memory, to compare it quickly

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
        return all(self.screen[i:i + len(line)] == line for i, line in self.lines.items())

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
        self.lines = {i: self.screen[i:i + len(BRIDGE) * 4] for i in starts}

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
            # While the nozzle heats up, its temperature is painted all the time, and
            # that field is a bit larger than its text
            for _ in range(30):
                time.sleep(0.03)
                if not icon.whole():
                    break
    finally:
        icon.erase()


if __name__ == "__main__":
    main()
