"""reset-mcu.py DEVICE...: resets MCUs that a Klipper has set up, so that GoKlipper can
set them up again. Sends the firmware's own command for it, as Klipper does for
"Firmware restart" with "restart_method: command".
"""
import json
import os
import select
import sys
import termios
import time
import tty
import zlib

SYNC = 0x7e


def crc16(data):
    crc = 0xffff
    for byte in data:
        byte ^= crc & 0xff
        byte = (byte ^ byte << 4) & 0xff
        crc = (byte << 8 | crc >> 8) ^ byte >> 4 ^ byte << 3
    return crc


def number(value):
    """Klipper's encoding for numbers from 0 to 12287."""
    return bytes([value]) if value < 96 else bytes([value >> 7 | 0x80, value & 0x7f])


def read_number(data, i):
    byte = data[i]
    value = byte & 0x7f
    if byte & 0x60 == 0x60:
        value |= -0x20
    while byte & 0x80:
        i += 1
        byte = data[i]
        value = value << 7 | byte & 0x7f
    return value, i + 1


class Mcu:
    def __init__(self, device):
        self.fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        tty.setraw(self.fd)
        mode = termios.tcgetattr(self.fd)
        mode[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        mode[4] = mode[5] = termios.B576000
        termios.tcsetattr(self.fd, termios.TCSAFLUSH, mode)
        self.received = b""
        self.sequence = 0

    def send(self, payload):
        block = bytes([len(payload) + 5, 0x10 | self.sequence]) + payload
        os.write(self.fd, block + crc16(block).to_bytes(2, "big") + bytes([SYNC]))

    def blocks(self, seconds):
        """What arrives in that time. Every block names the number of the next command."""
        end = time.monotonic() + seconds
        while True:
            while len(self.received) >= 5:
                size = self.received[0]
                block = self.received[:size]
                if not 5 <= size <= 64 or len(block) == size and (
                        block[-1] != SYNC or crc16(block[:-3]) != int.from_bytes(block[-3:-1], "big")):
                    self.received = self.received[1:]
                    continue
                if len(block) < size:
                    break
                self.received = self.received[size:]
                self.sequence = block[1] & 0x0f
                yield block[2:-3]
            left = end - time.monotonic()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                return
            self.received += os.read(self.fd, 4096)

    def identify(self, offset):
        """A part of the firmware's list of commands."""
        for _ in range(20):
            self.send(number(1) + number(offset) + number(40))
            for payload in self.blocks(0.25):
                if payload[:1] == b"\0":
                    got, i = read_number(payload, 1)
                    if got == offset:
                        return payload[i + 1:i + 1 + payload[i]]
        raise OSError("does not answer")

    def commands(self):
        data = b""
        while True:
            part = self.identify(len(data))
            if not part:
                return json.loads(zlib.decompress(data))["commands"]
            data += part

    def reset(self):
        self.send(number(self.commands()["reset"]))
        time.sleep(0.5)     # until it has started again
        self.identify(0)


def main():
    failed = False
    for device in sys.argv[1:]:
        try:
            Mcu(device).reset()
            print("%s: reset" % device)
        except (OSError, KeyError, ValueError, zlib.error, termios.error) as e:
            failed = True
            print("%s: not reset, %r" % (device, e))
    sys.exit(failed)


main()
