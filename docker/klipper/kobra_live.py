#!/usr/bin/env python3
"""kobra_live.py - shows live in the browser what Klipper sends to the printer.

    sudo python3 kobra_live.py                         # live, on the default network card
    sudo python3 kobra_live.py -i ens18 --port 8099
    python3 kobra_live.py --read capture.pcap          # play back a recording

For k3m-lan-klipper, where the serial lines of the Kobra 3 Max go over the network. It needs only
Python 3.9+ and tcpdump. It just listens: it opens no connection to the printer and sends nothing
to it.

To show the page inside another one, such as Mainsail:
  - It has to run where the traffic to the ports 7003 to 7020 passes: on the server itself, or in
    the network namespace of the Klipper container. It needs root there, or the capability NET_RAW.
  - All addresses in the page are relative. It works under every path that ends in "/", such as
    /live/. "./" is the page, "./stream" the data as server-sent events. A proxy must not buffer
    them. "./#statistics" opens the page with the statistics.
  - There is no login. Who may see it is up to the proxy: the page explains a 401 or 403 from
    "./stream". It can only be looked at, there is nothing to control.
  - It ends with an error when the network card disappears. Let the service restart it then.

Memory: everything that is kept has a fixed limit. In tests it took 30 MB, and less than 100 MB with
30 pages that had stopped reading. The system enforces MEMORY_LIMIT on top of that, so a mistake in
here cannot take the memory that Klipper needs. The statistics go back 24 hours at most and begin
anew with the script, nothing of them is written to the disk.
"""
import argparse
import bisect
import collections
import itertools
import json
import math
import os
import re
import resource
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import threading
import time
import traceback
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MEMORY_LIMIT = 400      # MB
LONGEST_TEXT = 20000    # characters of one message in the list of commands, longer ones are cut
MOST_PAGES = 30         # open at the same time

# ---------------------------------------------------------------- Kobra 3 Max

# The ports of the tunnel: both boards, the ACE Pro, what the printer's screen gets to know, a
# second ACE Pro that is plugged into the first, and the line of one or two ACE 2 Pro
MAIN, NOZZLE, ACE, SCREEN, ACE2, BUS = 7003, 7005, 7010, 7020, 7011, 7012
NAMES = {MAIN: "Main MCU", NOZZLE: "Nozzle MCU", ACE: "ACE Pro", SCREEN: "Screen", ACE2: "Second ACE Pro",
         BUS: "ACE 2 Pro"}
FREQ = 72e6

# Axis: (mm per step, sign of the direction bit). From ACEPRO's printer_K3M.cfg:
# rotation_distance / (200 full steps * 16 microsteps)
AXES = {"X": (32 / 3200, 1), "Y": (48 / 3200, 1), "Y1": (48 / 3200, 1),
        "Z": (8 / 3200, 1), "E": (4.604715 / 3200, -1)}

# What is behind which number (oid)? These come from a recording of a real print. Once the script
# sees Klipper connect, it takes the real configuration instead.
DEFAULT_ROLES = {
    MAIN: {7: "X", 10: "Y", 11: "Y1", 12: "Z", 13: "bed_temp", 14: "bed_heat"},
    NOZZLE: {3: "E", 8: "nozzle_temp"},
}
PIN_ROLES = {
    MAIN: {"PA5": "X", "PC4": "Y", "PC8": "Y1", "PC9": "Z", "PC0": "bed_temp",
           "PA0": "bed_heat", "PB0": "board_fan"},
    NOZZLE: {"PA12": "E", "PA0": "nozzle_temp", "PB8": "nozzle_heat", "PB6": "part_fan",
             "PB9": "nozzle_fan"},
}
ROLE_NAME = {"bed_temp": "Bed", "nozzle_temp": "Nozzle", "bed_heat": "Bed heater",
             "nozzle_heat": "Nozzle heater", "part_fan": "Part fan",
             "nozzle_fan": "Hotend fan", "board_fan": "Board fan"}

# Command numbers as seen in that recording. They depend on the firmware. When Klipper connects, it
# fetches the whole dictionary from the MCU, and the script reads along.
DEFAULT_FORMATS = {
    0x00: "identify_response offset=%u data=%.*s",
    0x01: "identify offset=%u count=%c",
    0x0b: "queue_digital_out oid=%c clock=%u on_ticks=%u",
    0x11: "set_next_step_dir oid=%c dir=%c",
    0x12: "queue_step oid=%c interval=%u count=%hu add=%hi",
    0x2a: "tmcuart_send oid=%c write=%*s read=%c",
    0x4d: "analog_in_state oid=%c next_clock=%u value=%hu",
    0x50: "tmcuart_response oid=%c read=%*s",
}

# Thermistor of the nozzle (degrees, ohms), from temperature_sensors.cfg of the Klipper fork
NOZZLE_NTC = [
    (-20, 3.005e+06), (0, 947500), (20, 340700), (40, 136800), (60, 60250), (80, 28750),
    (100, 14690), (120, 7973), (140, 4560), (160, 2732), (180, 1705), (200, 1104), (220, 738.6),
    (240, 509), (260, 360.3), (280, 261.2), (285, 241.9), (290, 224.3), (295, 208.3),
    (300, 193.6), (305, 180), (310, 167.6), (315, 156.2), (320, 145.7), (325, 136), (330, 127.1),
    (335, 118.9), (340, 111.4), (345, 104.4), (350, 98), (360, 78),
]

TMC_ADDR = {MAIN: {3: "X", 1: "Y", 0: "Y1", 2: "Z"}, NOZZLE: {0: "E"}}
TMC_REG = {0x00: "GCONF", 0x01: "GSTAT", 0x02: "IFCNT", 0x06: "IOIN", 0x10: "IHOLD_IRUN",
           0x11: "TPOWERDOWN", 0x12: "TSTEP", 0x13: "TPWMTHRS", 0x14: "TCOOLTHRS",
           0x40: "SGTHRS", 0x41: "SG_RESULT", 0x42: "COOLCONF", 0x6a: "MSCNT",
           0x6c: "CHOPCONF", 0x6f: "DRV_STATUS", 0x70: "PWMCONF"}
TMC_FAULTS = [(0, "getting hot"), (1, "overheated"), (2, "short circuit"), (3, "short circuit"),
              (4, "short circuit"), (5, "short circuit")]


def ntc_temp(role, value):
    """ADC value (sum of 8 readings of 12 bits) in degrees Celsius, with a 4.7 kOhm pull-up."""
    share = value / (4095 * 8)
    if not 0.0005 < share < 0.9995:
        return None
    ohm = 4700 * share / (1 - share)
    if role == "bed_temp":
        return 1 / (1 / 298.15 + math.log(ohm / 1e5) / 3950) - 273.15
    for (t1, r1), (t2, r2) in zip(NOZZLE_NTC, NOZZLE_NTC[1:]):
        if r2 <= ohm <= r1:
            return t1 + (t2 - t1) * math.log(ohm / r1) / math.log(r2 / r1)
    return None


# ---------------------------------------------------------- Klipper protocol

def crc16(data):
    crc = 0xffff
    for byte in data:
        byte ^= crc & 0xff
        byte = (byte ^ (byte << 4)) & 0xff
        crc = ((byte << 8) | (crc >> 8)) ^ (byte >> 4) ^ (byte << 3)
    return crc & 0xffff


def read_int(data, pos):
    byte = data[pos]
    pos += 1
    value = byte & 0x7f
    if byte & 0x60 == 0x60:
        value |= -0x20
    while byte & 0x80:
        byte = data[pos]
        pos += 1
        value = (value << 7) | (byte & 0x7f)
    return value, pos


class Format:
    def __init__(self, text):
        self.text = text
        self.name, *args = text.split()
        self.args = [a.split("=", 1) for a in args]

    def read(self, data, pos):
        out = {}
        for name, kind in self.args:
            if kind.endswith("s"):
                size = data[pos]
                pos += 1
                if pos + size > len(data):
                    raise IndexError
                out[name] = data[pos:pos + size]
                pos += size
            else:
                value, pos = read_int(data, pos)
                if kind in ("%u", "%c", "%hu"):
                    value &= 0xffffffff
                out[name] = value
        return out, pos


class Framer:
    """Cuts Klipper's messages out of the stream: length, number, content, CRC, 0x7e."""

    def __init__(self):
        self.buf = b""
        self.bad = 0
        self.synced = False     # before that comes the key check of the tunnel, not Klipper

    def reset(self):
        self.buf = b""
        self.synced = False

    def feed(self, data):
        self.buf += data
        out, pos, buf = [], 0, self.buf
        while len(buf) - pos >= 5:
            size = buf[pos]
            if not 5 <= size <= 64 or buf[pos + 1] & 0xf0 != 0x10:
                if buf[pos] != 0x7e:
                    self.bad += self.synced
                pos += 1
                continue
            if len(buf) - pos < size:
                break
            frame = buf[pos:pos + size]
            if frame[-1] != 0x7e or crc16(frame[:-3]) != frame[-3] << 8 | frame[-2]:
                self.bad += self.synced
                pos += 1
                continue
            self.synced = True
            out.append((frame[1] & 0x0f, frame[2:-3]))
            pos += size
        self.buf = buf[pos:]
        return out


class AceFramer(Framer):
    """Messages of the ACE Pro: 0xff 0xaa, length, JSON, CRC, 0xfe. See PROTOCOL.md of ACEPRO."""

    def feed(self, data):
        self.buf += data
        out = []
        while (start := self.buf.find(b"\xff\xaa")) >= 0:
            self.buf = self.buf[start:]
            size = 7 + int.from_bytes(self.buf[2:4], "little")
            if len(self.buf) < 4 or size <= 2100 and len(self.buf) < size:
                return out
            frame = self.buf[:size]
            try:
                if size > 2100 or frame[-1] != 0xfe or crc16(frame[4:-3]) != frame[-3] | frame[-2] << 8:
                    raise ValueError
                out.append(dict(json.loads(frame[4:-3])))
                self.buf = self.buf[size:]
                self.synced = True
            except (ValueError, TypeError):
                self.bad += self.synced
                self.buf = self.buf[2:]
        self.buf = self.buf[-1:]                # may be the first half of the next beginning
        return out


def protobuf(data):
    """The fields of a message: number, and a list of what is in it, which are numbers and bytes."""
    fields, pos = collections.defaultdict(list), 0

    def number():
        nonlocal pos
        value = shift = 0
        while True:
            byte = data[pos]
            pos += 1
            value |= (byte & 0x7f) << shift
            shift += 7
            if byte < 0x80:
                return value
    while pos < len(data):
        tag = number()
        if tag & 7 == 0:
            value = number()
        else:
            size = number() if tag & 7 == 2 else {1: 8, 5: 4}[tag & 7]
            value, pos = data[pos:pos + size], pos + size
        fields[tag >> 3].append(value)
    return fields


class BusFramer(Framer):
    """Messages of the ACE 2 Pro: 0xff 0xaa, address, number, command, length, protobuf, CRC, 0xfe.
    They come out like those of the ACE Pro, with the address of the box in it. See ACEPRO's
    protocol_ace2.py and emulator/printer/ace2.py."""
    METHODS = {0: "discover_device", 1: "assign_device_id", 6: "get_status", 7: "get_info", 9: "stop",
               10: "update_speed", 11: "drying", 13: "get_filament_info", 14: "set_rfid_enable",
               19: "set_feed_check", 64: "get_temp", 73: "get_key_state", 76: "get_feed_info"}
    MOVES = "feed_filament", "unwind_filament", "start_feed_assist", "start_rollback_assist"
    SLOTS = {0: "ready", 1: "feeding", 2: "unwinding", 3: "assisting", 4: "assisting", 5: "preloading"}

    def feed(self, data):
        self.buf += data
        out = []
        while (start := self.buf.find(b"\xff\xaa")) >= 0:
            self.buf = self.buf[start:]
            if len(self.buf) < 7 or len(self.buf) < 10 + self.buf[6]:
                return out
            size = 10 + self.buf[6]
            frame = self.buf[:size]
            try:
                if frame[-1] != 0xfe or crc16(frame[2:-3]) != frame[-3] | frame[-2] << 8:
                    raise ValueError
                out.append(self.message(frame[2], frame[3] | frame[4] << 8, frame[5], frame[7:-3]))
                self.buf = self.buf[size:]
                self.synced = True
            except (ValueError, IndexError, KeyError):
                self.bad += self.synced
                self.buf = self.buf[2:]
        self.buf = self.buf[-1:]
        return out

    def message(self, address, number, command, payload):
        fields = protobuf(payload)

        def one(field, default=0):
            return fields[field][0] if fields[field] else default
        method = self.METHODS.get(command, "command %d" % command)
        message = {"id": number, "box": address & 0x7f}
        if not address & 0x80:
            params = {}
            if command == 1:
                message["assign"], params = one(4), {"device_id": one(4)}
            elif command == 8:
                method = self.MOVES[one(4)] if one(4) < 4 else method
                params = {"index": one(1), "speed": one(2), "length": one(3)}
            elif command == 11:
                params = {"temp": one(1), "duration": one(2)}
            elif command in (9, 10, 13, 14):
                params = {"index": one(1)}
                if command in (10, 14):
                    params["speed" if command == 10 else "enable"] = one(2)
            return dict(message, method=method, params=params)
        result, code = {}, 0
        if command == 0:
            result = {"uid": "-".join("%08x" % one(i) for i in (1, 2, 3))}
        elif command == 6:
            dryer = protobuf(one(2, b""))
            slots = [protobuf(slot) for slot in fields[9]]
            state = {i: self.SLOTS.get((slot[1] or [0])[0], "fault") for i, slot in enumerate(slots)}
            result = {"status": {1: "ready", 2: "busy"}.get(one(1), "fault"),
                      "action": next((name for name in state.values() if name != "ready"), ""),
                      "temp": one(3), "humidity": one(4), "fan_speed": 0,
                      "dryer_status": {"status": "drying" if (dryer[1] or [0])[0] in (1, 2) else "stop",
                                       "target_temp": (dryer[2] or [0])[0], "remain_time": (dryer[4] or [0])[0]},
                      # Whether there is a spool: no, without a chip, with one, not known yet
                      "slots": [{"index": i, "status": state[i] if (slot[2] or [0])[0] else "empty",
                                 "rfid": 2 * ((slot[2] or [0])[0] == 2)} for i, slot in enumerate(slots)]}
        elif command == 7:
            result = {"model": "ACE 2 Pro", "firmware": one(1, b"").decode("ascii", "replace")}
        elif command == 13:
            hot = protobuf(one(6, b""))
            colour = ((protobuf(one(5, b""))[1] or [0])[0]).to_bytes(4, "big")
            result = {"index": one(1), "sku": one(3, b"").decode("ascii", "replace"),
                      "type": one(4, b"").decode("ascii", "replace"), "color": list(colour[:3]),
                      "extruder_temp": {"min": (hot[1] or [0])[0], "max": (hot[2] or [0])[0]}}
        elif command in (1, 8, 9, 10, 11, 14, 19):
            code = one(1)
        return dict(message, code=code, msg="refused, code %d" % code if code else "done", result=result)


class ScreenFramer(Framer):
    """JSON messages that end with the byte 3, as in Klipper's own API."""

    def feed(self, data):
        *parts, self.buf = (self.buf + data).split(b"\x03")
        if len(self.buf) > 2000000:             # that is no message any more
            self.buf = b""
        out = []
        for part in parts:
            try:
                # The key check of the tunnel may be right before the first one
                out.append(dict(json.loads(part if self.synced else part[max(0, part.find(b'{"')):])))
                self.synced = True
            except (ValueError, TypeError):
                self.bad += self.synced
        return out


# ------------------------------------------------------------------- ACE Pro

class Ace:
    """What is known about a filament box. It says most of that itself, once per second. But it
    only knows spools with a chip. Material and colour of the others, and which one is loaded, are
    in the messages for the printer's screen."""

    def __init__(self, number):
        self.number = number    # 0 or 1. The slots of the second one are T4 to T7
        self.seen = 0.0         # when it answered last
        self.trip = None        # how long that took, in seconds
        self.asked = {}         # requests that wait for their answer
        self.info, self.status = {}, {}
        self.details = {}       # slot: answer to get_filament_info
        self.by_hand = {}       # slot: (material, colour)
        self.loaded = None      # slot that is in the printer
        self.assist = None      # slot that follows the extruder
        self.move = None        # (slot, "feeding" or "unwinding", mm, mm/s)

    def request(self, message, when):
        if message.get("method") == "stop":     # of an ACE 2 Pro, for everything a slot does
            message = dict(message, method="stop_feed_assist" if self.assist == message["params"].get("index")
                           else "stop_feed_filament")
        self.asked[message.get("id")] = message.get("method"), message.get("params") or {}, when
        while len(self.asked) > 50:
            del self.asked[next(iter(self.asked))]

    def answer(self, message, when):
        """Returns the method that this is the answer to."""
        method, params, since = self.asked.pop(message.get("id"), (None, {}, None))
        result = message.get("result") or {}
        self.seen = when
        if since:
            self.trip = when - since
        if message.get("code"):
            return method
        slot = params.get("index") if params.get("index") in range(16) else None
        if "slots" in result and "dryer_status" in result:
            self.status = result
            if not result.get("action"):
                self.move = None
        elif method == "get_info":
            self.info = result
        elif method == "get_filament_info":
            self.details[slot] = result
        elif method in ("feed_filament", "unwind_filament"):
            self.move = (slot, "feeding" if method[0] == "f" else "unwinding",
                         params.get("length"), params.get("speed"))
        elif method in ("stop_feed_filament", "stop_unwind_filament"):
            self.move = None
        elif method in ("update_feeding_speed", "update_unwinding_speed") and self.move:
            self.move = (*self.move[:3], params.get("speed"))
        elif method == "start_feed_assist":
            self.assist = slot
        elif method == "stop_feed_assist":
            self.assist = None
        return method

    def hub(self, news):
        """From the messages for the screen. They only have what has changed."""
        if "current_filament" in news:
            box, _, slot = str(news["current_filament"]).partition("-")
            self.loaded = int(slot) if box == str(self.number) and slot.isdigit() else None
        boxes = news.get("filament_hubs") or []
        for i, box in enumerate(boxes):
            for slot in box.get("slots", []) if box.get("id", i) == self.number else []:
                self.spool(slot.get("index"), slot)

    def spool(self, index, slot):
        if index not in range(16):
            return
        if slot.get("rfid") != 2 and slot.get("type"):
            self.by_hand[index] = slot["type"], list(slot.get("color") or (0, 0, 0))[:3]
        else:
            self.by_hand.pop(index, None)

    def state(self, now):
        if now - self.seen > 120 or not self.status:
            return None
        slots = []
        for i, slot in enumerate(self.status.get("slots", [])):
            index, chip = slot.get("index", i), slot.get("rfid") == 2
            told = dict(self.details.get(index) or {}, **slot)      # an ACE 2 Pro only says it there
            kind, colour = (told.get("type"), told.get("color")) if chip else self.by_hand.get(index, (None, None))
            hot = (self.details.get(index) or {}).get("extruder_temp") or {} if chip else {}
            slots.append({"index": index, "status": slot.get("status"), "type": kind, "color": colour,
                          "chip": chip, "sku": told.get("sku") if chip else None,
                          "hot": [hot["min"], hot["max"]] if hot.get("max") else None})
        dryer = self.status.get("dryer_status") or {}
        return {
            "number": self.number, "silent": max(0, now - self.seen), "trip": self.trip and self.trip * 1000,
            "model": self.info.get("model"), "firmware": self.info.get("firmware"),
            "status": self.status.get("status"), "action": self.status.get("action"),
            "temp": self.status.get("temp"), "fan": self.status.get("fan_speed"),
            "humidity": self.status.get("humidity"),
            "drying": dryer.get("status") == "drying", "target": dryer.get("target_temp"),
            "left": dryer.get("remain_time"), "slots": slots,
            "loaded": self.assist if self.loaded is None else self.loaded, "assist": self.assist, "move": self.move,
        }


# -------------------------------------------------------------------- Motors

class Stepper:
    def __init__(self, axis, port):
        self.axis, self.port = axis, port
        self.scale = AXES[axis][0] * AXES[axis][1]
        self.total = 0          # steps in both directions
        self.reset()

    def reset(self):
        self.clock = 0          # clock of the last step, never wraps
        self.exact = False      # clock is the real clock of the MCU
        self.shift = None       # otherwise: seconds to add to clock / freq
        self.dir = 1
        self.sign = 0           # direction for the list of commands, 0 = not known yet
        self.steps = 0
        self.begin = 0          # clock at which the last command began
        self.heard = 0.0        # when that command came
        self.brackets = []      # (boundary, earliest, latest time in seconds)
        self.t, self.p = [], []  # knots: time, position in mm
        self.need_bracket = None
        self.last_start = 0.0

    def at(self, when):
        """Position at a time, linear between the knots."""
        i = bisect.bisect_right(self.t, when)
        if i == 0:
            return self.p[0] if self.p else self.steps * self.scale
        if i == len(self.t):
            return self.p[-1]
        t0, t1 = self.t[i - 1], self.t[i]
        return self.p[i - 1] + (self.p[i] - self.p[i - 1]) * (when - t0) / (t1 - t0)

    def forget(self, before):
        i = bisect.bisect_right(self.t, before) - 1
        if i > 200:
            del self.t[:i], self.p[:i]

    def knot(self, when):
        if self.t and when <= self.t[-1]:
            when = self.t[-1] + 1e-7
        self.t.append(when)
        self.p.append(self.steps * self.scale)
        if len(self.t) > 60000:         # that is minutes, and a second is needed
            del self.t[:30000], self.p[:30000]


class Mcu:
    def __init__(self, port):
        self.port = port
        self.name = NAMES[port]
        self.formats = {k: Format(v) for k, v in DEFAULT_FORMATS.items()}
        self.has_dict = False
        self.pins = {}
        self.strings = {}
        self.roles = dict(DEFAULT_ROLES[port])
        self.freq = FREQ
        self.pwm_max = 255
        self.anchor = None      # (clock, wall time)
        self.identify = {}
        self.cycles = {14: 0.1 * FREQ} if port == MAIN else {}
        self.seq = None
        self.sent = {}
        self.unknown = 0
        self.parsed = 0
        self.last_step = 0.0    # when the last step command came
        self.previous = None    # motor of the previous step command in this batch
        self.until = 0.0        # time of the last step that the MCU knows, only if the clock is known
        self.tmc = collections.deque(maxlen=8)

    def use_dict(self, info):
        self.formats = {}
        for part in ("commands", "responses", "output"):
            for text, number in info.get(part, {}).items():
                self.formats[number] = Format(text) if part != "output" else Format("output")
        self.has_dict = True
        self.unknown = self.parsed = 0
        self.freq = float(info.get("config", {}).get("CLOCK_FREQ", FREQ))
        self.pwm_max = float(info.get("config", {}).get("PWM_MAX", 255))
        enums = info.get("enumerations", {})
        self.pins = self._enum(enums.get("pin", {}))
        self.strings = self._enum(enums.get("static_string_id", {}))

    @staticmethod
    def _enum(entries):
        out = {}
        for name, value in entries.items():
            if isinstance(value, list):
                base = re.match(r"(.*?)(\d+)$", name)
                for i in range(value[1]):
                    out[value[0] + i] = f"{base[1]}{int(base[2]) + i}"
            else:
                out[value] = name
        return out

    def wall(self, clock):
        """Wall time of a 32 bit clock of the MCU."""
        if self.anchor is None:
            return None
        diff = (clock - self.anchor[0] + 0x80000000 & 0xffffffff) - 0x80000000
        return self.anchor[1] + diff / self.freq

    def messages(self, data):
        """All commands of a message. Skips an unknown one if everything after it makes sense."""
        out, pos = [], 0
        while pos < len(data):
            fmt = self.formats.get(data[pos])
            if fmt is None or fmt.name == "output":
                self.unknown += 1
                skip = self._resync(data, pos + 1)
                out.append((f"unknown_{data[pos]}", {"data": data[pos + 1:skip]}))
                if skip is None:
                    break
                pos = skip
                continue
            try:
                args, pos = fmt.read(data, pos + 1)
            except IndexError:
                self.unknown += 1
                break
            out.append((fmt.name, args))
        self.parsed += 1
        return out

    def _resync(self, data, pos):
        for _ in range(7):
            if pos >= len(data):
                return None
            if self._clean(data, pos):
                return pos
            try:
                _, pos = read_int(data, pos)
            except IndexError:
                return None
        return None

    def _clean(self, data, pos):
        while pos < len(data):
            fmt = self.formats.get(data[pos])
            if fmt is None:
                return False
            try:
                args, pos = fmt.read(data, pos + 1)
            except IndexError:
                return False
            role = self.roles.get(args.get("oid"))
            if fmt.name in ("queue_step", "set_next_step_dir") and role not in AXES:
                return False
        return True


# ------------------------------------------------------------------- Decoder

GRID = 0.002            # the path is sampled this often, in seconds
POINT = struct.Struct("<QiiiBI")        # tick, x and y in 1/1000 mm, z in 1/10000 mm, flags, layer
RANK = "X", "Y", "Y1", "Z", "E"
WAYS = {port: (2 * i, 2 * i + 1) for i, port in enumerate(NAMES)}      # to the printer, from the printer
EVENT = 2 * len(NAMES)
GAP = 0.06              # a pause this long separates two batches of step commands


class Ring:
    """Forgets its oldest entries, so it cannot grow beyond its limits. Remembers what the open
    pages have already got."""

    def __init__(self, most, weight=None, heaviest=0):
        self.items, self.most = collections.deque(), most
        self.weight, self.heaviest, self.load = weight, heaviest, 0
        self.count = self.sent = 0      # how many ever came, and how many of them the pages have

    def put(self, item):
        self.items.append(item)
        self.count += 1
        if self.weight:
            self.load += self.weight(item)
        while len(self.items) > self.most or self.load > self.heaviest:
            old = self.items.popleft()
            if self.weight:
                self.load -= self.weight(old)

    def news(self):
        """What came since the last call, and the number of the first of it."""
        n = min(self.count - self.sent, len(self.items))
        self.sent = self.count
        return [*itertools.islice(reversed(self.items), n)][::-1], self.count - n

    def known(self):
        """What the open pages have already, and the number of the first of it."""
        n = max(0, len(self.items) - (self.count - self.sent))
        return [*itertools.islice(self.items, n)], self.count - len(self.items)

    def clear(self):
        self.items.clear()
        self.load = 0


class Statistics:
    """Numbers over time, in three resolutions with a fixed number of entries each. An entry is
    [time, round trip: median and slowest in ms, bytes to and from the printer, reserve in ms,
     commands, motor steps, mm on the way, mm3 of filament, repeated, missed, damaged, longest
     silence in ms], and what adds up is per second, apart from the three kinds of faults."""

    RINGS = (1, 600), (10, 720), (120, 720)     # seconds per entry, entries: 10 min, 2 h, 24 h
    EDGES = 0.5, 1, 2, 3, 5, 10, 20, 50, 100    # ms, round trips are sorted into these classes
    GONE = 60               # seconds without a sign of the printer, then there is no connection

    def __init__(self):
        self.rings = [collections.deque(maxlen=most) for _, most in self.RINGS]
        self.news = collections.deque(maxlen=250)       # (ring, entry) that the open pages do not have
        self.changed = False    # old entries have gone, the pages need everything anew
        self.damaged = 0
        self.traffic = {}       # port: [connections, since, then for each way: packets, bytes, messages]
        self.heard = {}         # port: when the printer last sent something
        self.classes = [0] * (len(self.EDGES) + 1)
        self.start(None)

    def start(self, second):
        self.second = second
        self.trips, self.reserve, self.silence = [], None, 0.0
        self.bytes = [0, 0]
        self.commands = self.steps = self.again = self.missed = 0
        self.way = self.filament = 0.0

    def connection(self, port, when):
        entry = self.traffic.setdefault(port, [0, when, [0, 0, 0], [0, 0, 0]])
        entry[0] += 1
        entry[1] = when
        self.heard.pop(port, None)

    def packet(self, port, to_printer, size, closes, when):
        entry = self.traffic.setdefault(port, [1, when, [0, 0, 0], [0, 0, 0]])[2 if to_printer else 3]
        entry[0] += 1
        entry[1] += size
        self.bytes[not to_printer] += size
        if closes:
            self.heard.pop(port, None)
        elif not to_printer and port in (MAIN, NOZZLE):     # they report a temperature every 0.3 seconds
            self.quiet(when - self.heard.get(port, when))
            self.heard[port] = when

    def quiet(self, seconds):
        if seconds < self.GONE:
            self.silence = max(self.silence, seconds)

    def message(self, port, to_printer):
        if port in self.traffic:
            self.traffic[port][2 if to_printer else 3][2] += 1

    def trip(self, seconds):
        self.classes[bisect.bisect_right(self.EDGES, seconds * 1000)] += 1
        if len(self.trips) < 5000:
            self.trips.append(seconds * 1000)

    def roll(self, now, damaged):
        """Close the entry of this second when it is over."""
        second = int(now)
        if self.second is None:
            self.second = second
        if second < self.second or second > self.second + 100:
            for ring in self.rings:             # was the clock set back?
                while ring and ring[-1][0] >= second:
                    ring.pop()
                    self.changed = True
            self.heard.clear()
            self.start(second)
            return
        while self.second < second:
            for heard in self.heard.values():
                self.quiet(self.second + 1 - heard)
            trips = self.trips
            entry = [self.second, round(statistics.median(trips), 2) if trips else None,
                     round(max(trips), 2) if trips else None, *self.bytes,
                     None if self.reserve is None else round(self.reserve * 1000),
                     self.commands, self.steps, round(self.way, 1), round(self.filament, 2),
                     self.again, self.missed, damaged - self.damaged,
                     round(self.silence * 1000) if self.silence else None]
            self.damaged = damaged
            self.put(0, entry)
            for ring in 1, 2:
                length, part = self.RINGS[ring][0], self.RINGS[ring - 1][0]
                if (self.second + 1) % length:
                    break
                begin = self.second + 1 - length
                entries = [e for e in [*self.rings[ring - 1]][-length // part:] if e[0] >= begin]
                self.put(ring, self.merge(begin, entries))
            self.start(self.second + 1)

    def put(self, ring, entry):
        self.rings[ring].append(entry)
        self.news.append((ring, entry))

    @staticmethod
    def merge(begin, entries):
        def over(function, i):
            values = [e[i] for e in entries if e[i] is not None]
            return round(function(values), 2) if values else None
        kinds = (statistics.median, max, statistics.mean, statistics.mean, min, statistics.mean, statistics.mean,
                 statistics.mean, statistics.mean, sum, sum, sum, max)
        return [begin, *(over(kind, i + 1) for i, kind in enumerate(kinds))]

    def take(self):
        news = [*self.news]
        self.news.clear()
        return news


class Tally:
    """What has been done since a certain moment."""

    def __init__(self, fed=0.0):
        self.printed = self.travelled = 0.0             # mm
        self.printing = self.travelling = self.still = 0.0      # seconds
        self.last, self.between = None, 0.0     # when it last printed, and how long it travelled since
        self.since = fed                        # mm of filament that had been fed before
        self.retracted = self.layers = self.fastest = 0

    def move(self, step, printing, when):
        if not printing:
            self.travelled += step
            self.travelling += GRID
            self.between += GRID
            return
        self.printed += step
        self.printing += GRID
        if self.last is not None:
            self.still += max(0.0, when - self.last - GRID - self.between)
        self.last, self.between = when, 0.0

    def state(self, fed):
        return [self.printed, self.travelled, self.printing, self.travelling, self.still,
                fed - self.since, self.retracted, self.layers, self.fastest]


class Thinner:
    """Leaves out the points that a straight move at constant speed passes anyway. That is about
    nine of ten, so that even a very large layer fits on the page."""

    NEAR = 0.012            # mm
    LONGEST = 50            # points, the page should not have to wait for the end of a long line

    def __init__(self):
        self.start = self.last = None
        self.limits = None

    def add(self, point):
        """point: tick, x, y, z, flags, layer. Returns the points that are final now."""
        done = []
        if self.last is None or point[4] & 2:
            done += self.flush()
            self.start = self.last = point
            self.limits = None
            return done + [point]
        if self.last is not self.start and point[4:] != self.last[4:]:
            done += self.flush()
        if not self.fits(point):
            done += self.flush()
            self.fits(point)
        self.last = point
        return done

    def fits(self, point):
        tick, x, y, z = point[:4]
        t0, x0, y0, z0 = self.start[:4]
        span = tick - t0
        vx, vy, slack = (x - x0) / span, (y - y0) / span, self.NEAR / span
        if self.limits:
            x1, x2, y1, y2 = self.limits
            moved = x != x0 or y != y0 or abs(z - z0) > 0.01
            if not (x1 <= vx <= x2 and y1 <= vy <= y2) or moved and span > self.LONGEST:
                return False
            self.limits = (max(x1, vx - slack), min(x2, vx + slack),
                           max(y1, vy - slack), min(y2, vy + slack))
        else:
            self.limits = vx - slack, vx + slack, vy - slack, vy + slack
        return True

    def flush(self):
        if self.last is self.start:
            return []
        self.start, self.limits = self.last, None
        return [self.last]


class Decoder:
    def __init__(self, cache_file=None):
        self.lock = threading.RLock()
        self.cache_file = cache_file
        self.mcus = {p: Mcu(p) for p in (MAIN, NOZZLE)}
        self.steppers = {a: Stepper(a, NOZZLE if a == "E" else MAIN) for a in AXES}
        self.now = 0.0
        self.warm_since = None
        self.warm = []          # commands from before the motors are aligned
        self.horizons = collections.deque(maxlen=50)
        self.base = None        # the path begins at this time, its points count from here
        self.tick = 0
        self.thin = Thinner()
        self.path = Ring(100000)
        self.raw = None         # last position, before thinning out
        self.knot = None        # last point of the path: tick, x, y
        self.break_next = True  # the next point has no connection to the one before
        self.e_top = self.e_low = None
        self.back = False       # the extruder has pulled the filament back
        self.out = 0.0          # mm of filament that came out, as far as one can tell
        self.fed = 0.0          # mm that the extruder has fed, minus what it has pulled back
        self.sheet = 0          # number of the drawing, a new one for each layer
        self.used = {}          # places that have a line on it, and at which height: see new_line()
        self.line = False       # a line is being drawn right now
        self.layer, self.layer_height = 1, None
        self.z_from, self.z_until, self.z_net = None, 0.0, 0.0
        self.homed = False      # since the last line
        self.printed = -1e9     # when filament last came out
        self.stats = Statistics()
        self.job, self.all = Tally(), Tally()           # this print, and since the script runs
        self.still = 0.0        # self.all.still when the last line began
        self.layers = collections.deque(maxlen=300)     # of this print: number, seconds, mm
        self.layers_new, self.layer_from = False, (0.0, 0.0)
        self.ended = False      # the current layer is in this list already
        self.temps, self.heat, self.drivers = {}, {}, {}
        self.aces = {ACE: Ace(0), ACE2: Ace(1)}
        self.screen = {}        # requests of the screen that wait for their answer
        self.counts = collections.Counter()
        self.log = Ring(20000, lambda row: len(row[2]) if len(row) == 3 else 0, 4000000)
        self.alert = None
        self.rtt = collections.deque(maxlen=400)
        self.retrans = self.lost = 0
        self.last_packet = 0.0
        self.rate = collections.deque(maxlen=20000)
        self.speed = self.flow = 0.0
        self._load()

    # -- Memory: dictionary and numbers, so that they survive a restart of the script

    def _load(self):
        if not self.cache_file or not os.path.exists(self.cache_file):
            return
        try:
            with open(self.cache_file) as f:
                saved = json.load(f)
            for ace, name in zip(self.aces.values(), ("spools", "spools2")):
                ace.by_hand = {int(k): (kind, colour) for k, (kind, colour) in saved.get(name, {}).items()}
            for port, mcu in self.mcus.items():
                entry = saved.get(str(port))
                if entry:
                    mcu.use_dict(entry["dict"])
                    if entry.get("roles"):
                        mcu.roles = {int(k): v for k, v in entry["roles"].items()}
                    mcu.cycles.update({int(k): v for k, v in entry.get("cycles", {}).items()})
                    mcu.raw = entry["dict"]
        except (OSError, ValueError, KeyError, TypeError) as err:
            print(f"Cannot read {self.cache_file}, going on without it: {err}")

    def _save(self):
        if not self.cache_file:
            return
        data = {str(p): {"dict": m.raw, "roles": m.roles, "cycles": m.cycles}
                for p, m in self.mcus.items() if m.has_dict}
        data["spools"], data["spools2"] = (ace.by_hand for ace in self.aces.values())
        try:
            with open(self.cache_file + ".new", "w") as f:
                json.dump(data, f)
            os.replace(self.cache_file + ".new", self.cache_file)
        except OSError as err:
            print(f"Cannot write {self.cache_file}: {err}")

    def event(self, text):
        self.note(EVENT, text, self.now)
        print(time.strftime("%H:%M:%S", time.localtime(self.now)), text, flush=True)

    def note(self, way, text, when):
        if len(text) > LONGEST_TEXT:
            text = f"{text[:LONGEST_TEXT]} ... and {len(text) - LONGEST_TEXT} more characters"
        self.log.put((when, way, text))

    def count(self, name):
        if name not in self.counts and len(self.counts) >= 300:
            name = "others"
        self.counts[name] += 1

    def forget(self):
        """Out of memory. That should not happen, but if it does, this is what can go."""
        self.path.clear()
        self.log.clear()
        self.used.clear()
        self.warm.clear()

    # -- Input

    def rewind(self, when):
        """The clock of this computer was set back: forget all times, keep the positions."""
        self.now = when
        self.horizons.clear()
        for mcu in self.mcus.values():
            mcu.anchor, mcu.last_step, mcu.until = None, 0.0, 0.0
            mcu.sent.clear()
        for stepper in self.steppers.values():
            stepper.t, stepper.p, stepper.brackets, stepper.need_bracket = [], [], [], None
            stepper.last_start = 0.0
        self.restart_warmup()

    def connection(self, port, when, first):
        with self.lock:
            if first:
                self.stats.connection(port, when)
            if port not in self.mcus:
                return
            mcu = self.mcus[port]
            mcu.seq = None
            mcu.sent.clear()
            mcu.anchor = None
            mcu.identify = {}
            self.alert = None

    def repeated(self):
        self.retrans += 1
        self.stats.again += 1

    def gap(self, port):
        with self.lock:
            self.lost += 1
            self.stats.missed += 1
            if port in self.mcus:
                self.mcus[port].seq = None
                self.event(f"{NAMES[port]}: packets missed, the position may be off from here on")
            else:
                self.event(f"{NAMES[port]}: packets missed")

    def text(self, port, to_printer, message, when):
        """A JSON message of the ACE Pro or for the screen."""
        with self.lock:
            self.now = max(self.now, when)
            way = WAYS[port][not to_printer]
            self.stats.message(port, to_printer)
            spools = [dict(ace.by_hand) for ace in self.aces.values()]
            if port in self.aces or port == BUS:
                # The first box on the bus gets the address 1, the second one 2. 0 is for all without one
                box = message.get("box", 0) - 1
                ace = self.aces[port] if port != BUS else list(self.aces.values())[box] if box in (0, 1) else Ace(box)
                if "method" in message:
                    ace.request(message, when)
                    name, body = message["method"], message.get("params")
                else:
                    name = ace.answer(message, when) or "answer"
                    body = message.get("result")
                    name += f": {message.get('msg') or 'done'}" + (" (refused)" if message.get("code") else "")
                if to_printer:
                    self.count(f"{'second ACE' if port == ACE2 or port == BUS and box == 1 else 'ACE'} {name}")
            elif "method" in message:
                name, body = message["method"], message.get("params")
                if message.get("id") is not None:
                    self.screen[message["id"]] = name, body or {}
                    while len(self.screen) > 100:
                        del self.screen[next(iter(self.screen))]
                news = body.get("status") if isinstance(body, dict) else None
                if isinstance(news, dict):
                    body = news
                    self.hub(news)
                self.count(f"screen {name}")
            else:
                name, asked = self.screen.pop(message.get("id"), ("answer", {}))
                body = message.get("result", message.get("error"))
                if isinstance(body, dict):
                    if name == "filament_hub/filament_info" and asked.get("id", 0) in (0, 1):
                        self.aces[(ACE, ACE2)[asked.get("id", 0)]].spool(body.get("index"), body)
                    elif isinstance(body.get("status"), dict):
                        self.hub(body["status"])
                name += ":"
            if [ace.by_hand for ace in self.aces.values()] != spools:
                self._save()
            self.note(way, f"{name} {json.dumps(body, ensure_ascii=False)}" if body else name, when)

    def hub(self, news):
        for ace in self.aces.values():
            ace.hub(news.get("filament_hub") or {})

    def frame(self, port, to_printer, seq, data, when):
        with self.lock:
            if when < self.now - 2:
                self.rewind(when)
            self.now = max(self.now, when)
            mcu = self.mcus[port]
            way = WAYS[port][not to_printer]
            self.stats.message(port, to_printer)
            if to_printer:
                if mcu.seq is not None and seq != mcu.seq and (seq - mcu.seq & 15) > 3:
                    self.repeated()
                    self.note(way, f"message {seq} sent again, {len(data)} bytes", when)
                    return
                mcu.seq = seq + 1 & 15
                # Only time messages that do not queue behind another one
                mcu.sent[seq] = when if not mcu.sent else None
            else:
                if not data:
                    sent = mcu.sent.get(seq - 1 & 15)
                    for old in [k for k in mcu.sent if (seq - 1 - k & 15) < 12]:
                        del mcu.sent[old]
                    if sent is not None and 0 <= when - sent < 30:
                        self.rtt.append(when - sent)
                        self.stats.trip(when - sent)
                    self.count("ack")
                    self.note(way, f"ack, next is {seq}", when)
                    return
            for name, args in mcu.messages(data):
                self.count(name)
                self.stats.commands += to_printer
                text = self.handle(mcu, name, args, when)
                if name == "queue_step" and mcu.roles.get(args["oid"]) in AXES:
                    # By far the most frequent one. The page puts it into words
                    stepper = self.steppers[mcu.roles[args["oid"]]]
                    self.log.put((when, way, RANK.index(stepper.axis), args["interval"], args["count"],
                                  args["add"], stepper.sign))
                else:
                    self.note(way, text or self.plain(name, args), when)
            if mcu.has_dict and mcu.parsed == 200 and mcu.unknown > 60:
                self.event(f"{mcu.name}: the stored dictionary does not fit any more, dropped")
                fresh = Mcu(port)
                mcu.formats, mcu.has_dict, mcu.roles = fresh.formats, False, fresh.roles

    @staticmethod
    def plain(name, a):
        values = "".join(f" {k}={v.hex() if isinstance(v, bytes) else v}" for k, v in a.items())
        return name + values

    def handle(self, mcu, name, a, when):
        """Carry out what a command does. Returns it in words if there are better ones than its own."""
        role = mcu.roles.get(a.get("oid"))
        text = None
        if name == "queue_step":
            if role in AXES:
                self.queue_step(mcu, self.steppers[role], a, when)
        elif name == "set_next_step_dir":
            if role in AXES:
                stepper = self.steppers[role]
                if stepper.shift is None and not stepper.exact:
                    self.warm.append(("dir", stepper, a["dir"]))
                else:
                    stepper.dir = 1 if a["dir"] else -1
                stepper.sign = 1 if bool(a["dir"]) == (AXES[role][1] > 0) else -1
                text = f"{role}: direction {'+' if stepper.sign > 0 else '−'}"
        elif name == "stepper_stop_on_trigger":         # it is about to home or probe
            self.homed = self.homed or role == "Z"
        elif name == "reset_step_clock":
            if role in AXES:
                stepper = self.steppers[role]
                self.warm = [c for c in self.warm if c[1] is not stepper]
                stepper.clock = stepper.begin = a["clock"]
                stepper.exact, stepper.brackets, stepper.need_bracket = True, [], None
                self.homed = self.homed or role == "Z"
                text = f"{role}: clock set anew"
        elif name == "stepper_position":
            if role in AXES:
                stepper = self.steppers[role]
                pos = (a["pos"] + 0x80000000 & 0xffffffff) - 0x80000000
                if pos != stepper.steps:
                    stepper.steps = pos
                    stepper.t, stepper.p = stepper.t[-1:], [pos * stepper.scale] * len(stepper.t[-1:])
                    self.break_next, self.raw = True, None
                text = f"{role}: step counter {pos}"
        elif name == "analog_in_state":
            clock = a["next_clock"] - int(0.292 * mcu.freq)
            guess = mcu.wall(clock)
            if guess is None or abs(guess - when) > 0.5:
                guess = when
            mcu.anchor = (clock & 0xffffffff, guess + 0.1 * (when - guess))
            if role in ("bed_temp", "nozzle_temp"):
                temp = ntc_temp(role, a["value"])
                self.temps[role] = temp
                if temp is not None:
                    text = f"{ROLE_NAME[role]}: {temp:.1f} °C"
        elif name in ("queue_digital_out", "queue_pwm_out"):
            if name == "queue_digital_out":
                cycle = mcu.cycles.get(a["oid"])
                share = min(1, a["on_ticks"] / cycle) if cycle else None
            else:
                share = a["value"] / mcu.pwm_max
            if role and share is not None:
                self.heat[role] = share
                text = f"{ROLE_NAME.get(role, role)}: {share * 100:.0f}%"
        elif name == "set_digital_out_pwm_cycle":
            mcu.cycles[a["oid"]] = a["cycle_ticks"]
            self._save()
        elif name == "tmcuart_send":
            text = self.tmc_send(mcu, a)
        elif name == "tmcuart_response":
            text = self.tmc_reply(mcu, a)
        elif name == "identify_response":
            self.identify(mcu, a)
        elif name in ("config_stepper", "config_analog_in", "config_digital_out", "config_pwm_out"):
            self.configure(mcu, name, a)
        elif name == "allocate_oids":
            mcu.roles = {}
            self.alert = None
            self.event(f"{mcu.name}: Klipper sends a new configuration")
        elif name in ("shutdown", "is_shutdown"):
            reason = mcu.strings.get(a.get("static_string_id"), "unknown reason")
            if not self.alert:
                self.alert = (round(when, 3), f"{mcu.name} shut down: {reason}")
                self.event(self.alert[1])
        return text

    # -- Dictionary and configuration

    def identify(self, mcu, a):
        if a["offset"] == 0:
            mcu.identify = {}
        if a["data"] and len(mcu.identify) < 5000:
            mcu.identify[a["offset"]] = a["data"]
        blob = b""
        while len(blob) in mcu.identify:
            blob += mcu.identify[len(blob)]
        if not a["data"] or len(a["data"]) < 40:
            try:
                info = json.loads(zlib.decompressobj().decompress(blob, 4000000))
            except (zlib.error, ValueError):
                return
            mcu.identify = {}
            mcu.raw = info
            mcu.use_dict(info)
            self.event(f"{mcu.name}: got the command dictionary, firmware {info.get('version', '?')},"
                       f" {len(mcu.formats)} commands")
            self._save()

    def configure(self, mcu, name, a):
        pin = mcu.pins.get(a.get("step_pin", a.get("pin")))
        role = PIN_ROLES[mcu.port].get(pin)
        if not role:
            return
        mcu.roles[a["oid"]] = role
        if role in AXES:
            stepper = self.steppers[role]
            last = stepper.t[-1:]
            stepper.reset()
            stepper.t, stepper.p = last, [0.0] * len(last)
            stepper.exact = True        # after its start, the MCU counts from clock 0
            self.break_next, self.raw = True, None
        self._save()

    # -- TMC2209: 8 data bits between a start and a stop bit

    @staticmethod
    def uart_bytes(raw):
        bits = int.from_bytes(raw, "little")
        return [bits >> (10 * i + 1) & 0xff for i in range(len(raw) * 8 // 10)]

    def tmc_send(self, mcu, a):
        raw = self.uart_bytes(a["write"])
        if len(raw) < 4:
            return None
        axis = TMC_ADDR[mcu.port].get(raw[1], "?")
        reg = TMC_REG.get(raw[2] & 0x7f, hex(raw[2] & 0x7f))
        if raw[2] & 0x80 and len(raw) >= 8:
            return f"Driver {axis}: {reg} = 0x{int.from_bytes(bytes(raw[3:7]), 'big'):08x}"
        mcu.tmc.append((axis, reg))
        return f"Driver {axis}: read {reg}"

    def tmc_reply(self, mcu, a):
        raw = self.uart_bytes(a["read"])
        if len(raw) < 8 or not mcu.tmc:
            return None
        axis, asked = mcu.tmc.popleft()
        reg = TMC_REG.get(raw[2], hex(raw[2]))
        if reg != asked:
            mcu.tmc.clear()
            return None
        value = int.from_bytes(bytes(raw[3:7]), "big")
        if reg == "DRV_STATUS":
            faults = sorted({t for bit, t in TMC_FAULTS if value >> bit & 1})
            self.drivers[axis] = {"cs": value >> 16 & 31, "faults": faults}
            return f"Driver {axis}: current {(value >> 16 & 31) + 1} of 32, {', '.join(faults) or 'no fault'}"
        return f"Driver {axis}: {reg} = 0x{value:08x}"

    # -- Steps and time
    #
    # For each step, Klipper only names the distance to the previous one. Once the script knows the
    # clock of a reset_step_clock, all times are exact. If it joins in the middle of a print, the
    # beginning is missing. Two rules of Klipper (steppersync.c, motion_queuing.py) then help:
    #  1. It calculates all motors up to the same point in time and sends that as one batch. The
    #     last command before the pause begins before that point, the next step comes after it.
    #  2. Within a batch, the commands of an MCU are sorted by their beginning.

    def queue_step(self, mcu, stepper, a, when):
        if when - mcu.last_step > GAP:
            mcu.previous = None
            for other in self.steppers.values():
                if other.port == mcu.port:
                    other.need_bracket = when
        mcu.last_step = when
        interval, count, add = a["interval"], a["count"], a["add"]
        self.stats.steps += count
        stepper.total += count
        if not stepper.exact and count == 1:
            interval = self.after_pause(mcu, stepper, interval, when)
        stepper.heard = when
        if stepper.need_bracket is not None:
            base = 0.0
            if stepper.exact:
                base = mcu.wall(stepper.clock)
                base = None if base is None else base - stepper.clock / mcu.freq
            if stepper.clock and base is not None:
                stepper.brackets.append((stepper.need_bracket, base + stepper.begin / mcu.freq,
                                         base + (stepper.clock + interval) / mcu.freq))
                del stepper.brackets[:-12]
            stepper.need_bracket = None
            if stepper.shift is not None and not stepper.exact:
                self.nudge(stepper)
        if stepper.exact:
            if mcu.anchor is None:
                mcu.anchor = (stepper.clock + interval & 0xffffffff, when + 0.25)
            # How long could the MCU still go on with what it had until now?
            if mcu.wall(stepper.clock + interval) < mcu.until + 0.05 and mcu.until > when - 1:
                reserve = mcu.until - when
                if self.stats.reserve is None or reserve < self.stats.reserve:
                    self.stats.reserve = reserve
            self.steps(mcu, stepper, interval, count, add)
            mcu.until = max(mcu.until, stepper.t[-1])
        elif stepper.shift is None:
            if self.warm_since is None:
                self.warm_since = when
            if len(self.warm) > 100000:
                self.warm.clear()
            if mcu.previous is None:
                self.warm.append(("pause", mcu))
                mcu.previous = stepper
            self.warm.append(("step", stepper, interval, count, add))
            stepper.begin = stepper.clock
            stepper.clock += interval * count + add * (count * (count - 1) // 2)
        else:
            self.keep_order(mcu, stepper, interval)
            self.steps(mcu, stepper, interval, count, add)

    def after_pause(self, mcu, stepper, interval, when):
        """The distance to the previous step has 32 bits, that is one minute. Find out from the time
        how many minutes have to be added."""
        turn = 1 << 32
        if stepper.shift is None:
            turns = round(((when - stepper.heard) * mcu.freq - interval) / turn) if stepper.heard else 0
            return interval + max(0, turns) * turn
        due = stepper.shift + (stepper.clock + interval) / mcu.freq
        turns = max(0, round((when + 0.4 - due) * mcu.freq / turn))
        if -1 < due + turns * turn / mcu.freq - when < 3:
            return interval + turns * turn
        self.restart_warmup()           # Klipper counts anew, for example after homing
        stepper.clock = stepper.begin = 0
        return int(0.01 * mcu.freq)

    def keep_order(self, mcu, stepper, interval):
        """Rule 2: if a command seems to begin before the previous one, the alignment is off.
        The motor that comes later in RANK then moves."""
        start = stepper.shift + stepper.clock / mcu.freq
        before = mcu.previous
        mcu.previous = stepper
        if before in (None, stepper) or before.exact or before.shift is None or interval > 0.02 * mcu.freq:
            return 0.0
        late = before.shift + before.begin / mcu.freq - start
        if late <= 0:
            return 0.0
        if RANK.index(stepper.axis) > RANK.index(before.axis):
            stepper.shift += late
        else:
            before.shift -= late
        return late

    def steps(self, mcu, stepper, interval, count, add):
        """Turn a step command into knots, about one every 2 ms."""
        freq, start = mcu.freq, stepper.clock
        first = start + interval
        if stepper.exact:
            base = mcu.wall(first) - first / freq
            stepper.last_start = max(stepper.last_start, base + start / freq) \
                if interval < freq else base + first / freq
        else:
            base = stepper.shift
            stepper.last_start = base + start / freq
        stepper.begin = start
        length = interval * count + add * (count * (count - 1) // 2)
        parts = max(1, min(count, int(length / freq / GRID) + 1)) if count > 1 else 1
        if stepper.t and interval > 0.01 * freq:
            # The motor stood still: hold the position, do not glide over
            stepper.knot(base + first / freq - 0.001)
        done = 0
        for i in range(1, parts + 1):
            n = count * i // parts
            stepper.steps += (n - done) * stepper.dir
            done = n
            stepper.knot(base + (start + interval * n + add * (n * (n - 1) // 2)) / freq)
        stepper.clock = start + length

    def restart_warmup(self):
        self.finish_warmup(force=True)          # do not lose the steps that are still waiting
        self.warm_since, self.warm = None, []
        self.break_next = True
        for stepper in self.steppers.values():
            if not stepper.exact:
                stepper.shift, stepper.brackets = None, []
                stepper.need_bracket = None

    @staticmethod
    def match(ref, other, shift_ref, last=12):
        """The shifts of other against ref that fit all boundaries they share."""
        low, high = -1e30, 1e30
        for wall_a, lo_a, hi_a in reversed(ref.brackets[-last:]):
            for wall_b, lo_b, hi_b in other.brackets[-last:]:
                if abs(wall_a - wall_b) < 0.05:
                    new_low = max(low, lo_a + shift_ref - hi_b)
                    new_high = min(high, hi_a + shift_ref - lo_b)
                    if new_low <= new_high:
                        low, high = new_low, new_high
        return (low, high) if high < 1e29 else None

    def nudge(self, stepper):
        """Readjust: at first each batch narrows it down, later the two crystals drift apart."""
        refs = {"X": "Y", "Y": "X", "Y1": "X"}.get(stepper.axis, "XY")
        for ref in (self.steppers[r] for r in refs):
            if stepper.axis == "X" and not ref.exact or not ref.exact and ref.shift is None:
                continue
            found = self.match(ref, stepper, 0.0 if ref.exact else ref.shift,
                               2 if stepper.axis == "E" else 12)
            if found:
                stepper.shift = min(max(stepper.shift, found[0]), found[1])

    def finish_warmup(self, force=False):
        waiting = [s for s in self.steppers.values() if any(c[1] is s for c in self.warm)]
        if self.warm_since is None or not waiting:
            return
        age = self.now - self.warm_since
        if age < 1.2 and not force:
            return
        ref = max(waiting, key=lambda s: (s.port == MAIN, s.axis != "Z", sum(c[1] is s for c in self.warm)))
        if not ref.brackets and age < 5 and not force:
            return
        exact = [s for s in self.steppers.values() if s.exact and s.brackets]
        found = exact and self.match(exact[0], ref, 0.0)
        if found:
            ref.shift = sum(found) / 2
        elif ref.brackets:
            ref.shift = ref.brackets[-1][0] + 0.3 - ref.brackets[-1][1]
        else:
            ref.shift = self.now + 0.3 - ref.clock / FREQ
        for stepper in self.steppers.values():
            if stepper is ref or stepper.exact:
                continue
            found = self.match(ref, stepper, ref.shift)
            if found:
                stepper.shift = sum(found) / 2
            else:
                stepper.shift = ref.shift + (ref.clock - stepper.clock) / FREQ
        for stepper in waiting:
            # Before the first change of direction, it was the other one
            first = next((c[2] for c in self.warm if c[0] == "dir" and c[1] is stepper), None)
            if first is not None and not stepper.t:
                stepper.dir = -1 if first else 1
        for _ in range(50):             # first align, then output
            if self.replay(waiting, False) < 1e-6:
                break
        self.replay(waiting, True)
        self.warm_since, self.warm = None, []

    def replay(self, waiting, output):
        worst = 0.0
        for stepper in waiting:
            stepper.clock -= sum(c[2] * c[3] + c[4] * (c[3] * (c[3] - 1) // 2)
                                 for c in self.warm if c[0] == "step" and c[1] is stepper)
        for command in self.warm:
            if command[0] == "pause":
                command[1].previous = None
                continue
            kind, stepper, *rest = command
            if kind == "dir":
                if output:
                    stepper.dir = 1 if rest[0] else -1
                continue
            mcu = self.mcus[stepper.port]
            worst = max(worst, self.keep_order(mcu, stepper, rest[0]))
            if output:
                self.steps(mcu, stepper, *rest)
            else:
                interval, count, add = rest
                stepper.begin = stepper.clock
                stepper.clock += interval * count + add * (count * (count - 1) // 2)
        return worst

    # -- Path of the nozzle

    def seek(self, when):
        """Go on at another time. The ticks never go back, the page relies on that."""
        if self.base is None:
            self.base = when
        ahead = int((when - self.base) / GRID)
        if ahead > self.tick:
            self.tick = ahead
        else:
            self.tick += 1
            self.base = when - self.tick * GRID
        self.break_next = True

    def advance(self, now, final=False):
        """Work out everything of the path that is certainly complete."""
        with self.lock:
            if now < self.now - 2:
                self.rewind(now)
            self.now = max(self.now, now)
            while self.rate and self.rate[0][0] < self.now - 2:
                self.rate.popleft()
            self.stats.roll(self.now, sum(f.bad for f in FRAMERS.values()))
            self.finish_warmup(final)
            known = [s for s in (self.steppers[a] for a in "XYZ") if s.t]
            if not known:
                return
            quiet = now - self.mcus[MAIN].last_step
            end = max(s.t[-1] for s in known)
            # Klipper sends the commands sorted by their beginning
            # At rest a little more than all of them, for the look ahead below: or the path would
            # end before the nozzle does
            horizon = end + 0.06 if quiet > 0.6 else min(max(s.last_start for s in known), end)
            # The extruder is on another connection, give its commands time to arrive
            self.horizons.append((now, horizon))
            ready = None
            while self.horizons and (final or self.horizons[0][0] <= now - 0.1):
                ready = self.horizons.popleft()[1]
            if final:
                ready = end
            elif ready is not None:
                ready -= 0.055      # walk() looks this far ahead
            if ready is None:
                return
            begin = None if self.base is None else self.base + self.tick * GRID
            if begin is None or begin < ready - 30 or begin > ready + 5:
                self.seek(max(min(s.t[0] for s in known), ready - 30))
                self.e_top = None
            elif ready - begin > 1:
                # Nothing moved for a while: go straight to where it goes on
                following = [s.t[bisect.bisect_right(s.t, begin)] for s in known if s.t[-1] > begin]
                if following and min(following) - 0.1 > begin:
                    self.tick = int((min(min(following), ready) - 0.1 - self.base) / GRID)
                    self.e_top = None           # the extruder may have moved meanwhile
            begin = self.base + self.tick * GRID
            before = self.out
            length = self.walk(ready)
            span = self.base + self.tick * GRID - begin
            if span > 0.02:
                push = (self.out - before) * math.pi * 1.75 ** 2 / 4
                keep = math.exp(-span / 0.5)
                self.speed = self.speed * keep + length / span * (1 - keep)
                self.flow = self.flow * keep + push / span * (1 - keep)
                self.stats.way += length
                self.stats.filament += push
            else:
                self.emit(self.thin.flush())
                if quiet > 1.5:
                    self.speed = self.flow = 0.0
            if self.used and not self.ended and self.now - self.printed > 60:
                self.end_layer(self.job.last or self.layer_from[0])     # the print is over, or it waits
            for stepper in self.steppers.values():
                stepper.forget(begin - 1)

    def walk(self, ready):
        """Follow the nozzle until "ready". Returns the length of the way in mm."""
        x, y, z, e = (self.steppers[a].at for a in "XYZE")
        length = 0.0
        while self.base + (self.tick + 1) * GRID <= ready:
            self.tick += 1
            t = self.base + self.tick * GRID
            here = px, py, pz, pe = x(t), y(t), z(t), e(t)
            step = 0.0
            if self.raw:
                self.fed += pe - self.raw[3]
                if not self.break_next:
                    step = math.dist(here[:2], self.raw[:2])
            self.raw = here
            length += step
            self.follow_z(z, t, step)

            # Filament comes out if the extruder pushes and is not still taking back a retraction.
            # After a change of filament it has pushed a lot, but may never reach the old mark.
            back = self.e_top is not None and self.e_top - pe > 0.15
            if back and not self.back:
                self.job.retracted += 1
                self.all.retracted += 1
            self.back = back
            if self.e_top is None or pe >= self.e_top:
                self.out += pe - self.e_top if self.e_top is not None else 0.0
                self.e_top = self.e_low = pe
            else:
                self.e_low = min(self.e_low, pe)
                if pe - self.e_low > 5:
                    self.out += pe - self.e_low
                    self.e_top = self.e_low = pe
            push = max(e(t + 0.03) - pe, pe - e(t - 0.03))
            printing = self.e_top - pe < 0.15 and push > 0.003
            if step:
                self.job.move(step, printing, t)
                self.all.move(step, printing, t)
            if not printing:
                self.line = False
            else:
                self.printed = self.now
                # A layer begins where a line is drawn: X or Y moves, filament flows and Z rests. Not
                # while the nozzle still lifts, nor where it only purges.
                t += 0.05
                if (self.z_from is None and e(t) - pe > 0.003 and abs(z(t) - pz) < 0.02 + 0.25 * step
                        and math.dist((x(t), y(t)), here[:2]) > 0.2):
                    spot = int(px // 3), int(py // 3)
                    if not self.line:
                        self.new_line(self.used.get(spot), pz, t - 0.05)
                    self.line = True
                    if len(self.used) < 100000:
                        self.used[spot] = pz
            flags = printing + 2 * self.break_next
            self.break_next = False
            self.emit(self.thin.add((self.tick, round(px, 3), round(py, 3), round(pz, 4), flags, self.sheet)))
        return length

    def follow_z(self, z, t, step):
        """Add up the steep Z moves: layer changes and Z hops. The bed mesh moves Z too, but by less
        than 1.2% of the way that the nozzle makes meanwhile."""
        if abs(z(t + 0.004) - z(t - 0.004)) > 0.006 + 0.012 * 4 * step:
            if self.z_from is None:
                self.z_from = z(max(t - 0.004, self.z_until))
        elif self.z_from is not None:
            self.z_until = t + 0.004
            self.z_net += z(self.z_until) - self.z_from
            self.z_from = None

    def new_line(self, below, z, t):
        """A line begins: on this layer or on a new one? Slicers may spread the change over a long
        travel move, and then it looks just like the bed mesh. But where this layer already has a
        line, "below", the mesh is the same. So if this one is higher there, the layer is new."""
        up = self.z_net if below is None else z - below
        lower = up < (-1 if below is None else -0.5)
        if self.homed or up > 0.05 or lower:
            if self.used and not self.ended:
                self.end_layer(t)
            if self.homed:                      # the next print
                self.job = Tally(self.fed)
                self.all.still = self.still     # the time between two prints is not part of either
            if self.homed or lower:             # the same for the next object of a print
                self.layer, self.layer_height = 1, None
                self.layers.clear()
                self.layers_new = True
            elif self.used:
                self.layer += 1
                self.layer_height = self.z_net if abs(self.z_net - up) < 0.03 else up
            self.sheet += 1
            self.used = {}
        elif self.ended:                        # it was only a pause
            self.layers.pop()
            self.job.layers -= 1
            self.all.layers -= 1
        if not self.used:
            self.layer_from = t, self.job.printed
        self.ended = False
        self.still = self.all.still
        self.homed, self.z_net = False, 0.0

    def end_layer(self, t):
        begin, printed = self.layer_from
        self.layers.append((self.layer, round(t - begin, 1), round(self.job.printed - printed, 1)))
        self.layers_new = self.ended = True
        self.job.layers += 1
        self.all.layers += 1

    def emit(self, points):
        for tick, x, y, z, flags, sheet in points:
            if flags == 1 and self.knot and tick - self.knot[0] >= 5:
                speed = math.dist((x, y), self.knot[1:]) / (tick - self.knot[0]) / GRID
                for tally in self.job, self.all:
                    tally.fastest = max(tally.fastest, speed)
            self.knot = tick, x, y
            x, y, z = (max(-2e9, min(2e9, v)) for v in (x * 1000, y * 1000, z * 10000))
            self.path.put(POINT.pack(tick, round(x), round(y), round(z), flags, sheet))

    def last_layers(self):
        """The drawing for a new page: this layer and the one before."""
        points = []
        for point in reversed(self.path.known()[0]):
            if POINT.unpack(point)[5] < self.sheet - 1 or len(points) >= 80000:
                break
            points.append(point)
        return points[::-1]

    def totals(self):
        with self.lock:
            return {
                "job": self.job.state(self.fed), "all": self.all.state(self.fed), "trips": self.stats.classes,
                "motors": {a: [s.total, s.total * abs(s.scale)] for a, s in self.steppers.items()},
                "traffic": {NAMES[port]: [n, self.now - since, *to, *back]
                            for port, (n, since, to, back) in sorted(self.stats.traffic.items())
                            # The server also looks for boxes that are not there
                            if port not in (*self.aces, BUS) or back[2]},
            }

    def state(self):
        with self.lock:
            rtt = sorted(self.rtt)
            place = {a: s.p[-1] for a, s in self.steppers.items() if s.p}
            return {
                "temps": self.temps, "heat": self.heat, "drivers": self.drivers,
                "speed": self.speed, "flow": self.flow, "place": place,
                "layer": self.layer if self.printed > 0 else None, "height": self.layer_height,
                "rtt": rtt[len(rtt) // 2] * 1000 if rtt else None,
                "slowest": rtt[-1] * 1000 if rtt else None,
                "again": self.retrans, "missed": self.lost,
                "damaged": sum(f.bad for f in FRAMERS.values()),
                "kbs": sum(n for _, n in self.rate) / 2000,
                "counts": self.counts.most_common(8),
                "silent": self.now - self.last_packet,
                "still": self.now - max(m.last_step for m in self.mcus.values()),
                "printing": self.now - self.printed < 1.5,
                "aces": [box for ace in self.aces.values() if (box := ace.state(self.now))], "alert": self.alert, "freq": [self.mcus[p].freq for p in (MAIN, NOZZLE)],
            }


# ----------------------------------------------------------- Packets and TCP

FRAMERS = {}


class Flow:
    """Puts one direction of a TCP connection back into order."""

    def __init__(self, decoder, port, to_printer):
        self.decoder, self.port, self.to_printer = decoder, port, to_printer
        self.framer = FRAMERS[port, to_printer] = {ACE: AceFramer, ACE2: AceFramer, BUS: BusFramer, SCREEN: ScreenFramer}.get(port, Framer)()
        self.next = None
        self.peer = None
        self.seen = 0.0
        self.early = {}

    def packet(self, peer, seq, flags, data, when):
        if flags & 0x02 or peer != self.peer:           # SYN or a new connection
            if not flags & 0x02 and self.peer and when - self.seen < 2:
                return                                  # leftovers of the connection before
            if self.peer is not None or flags & 0x02:
                self.decoder.connection(self.port, when, self.to_printer)
            self.peer, self.early = peer, {}
            self.framer.reset()
            self.next = seq + 1 & 0xffffffff if flags & 0x02 else seq
        self.seen = when
        if not data:
            return
        offset = (seq - self.next + 0x80000000 & 0xffffffff) - 0x80000000
        if offset < 0:
            if -offset >= len(data):
                if len(data) > 1:                       # one old byte is just a keepalive
                    self.decoder.repeated()
                return
            data = data[-offset:]
        elif offset > 0:
            self.early[seq] = (data, when)
            if len(self.early) < 25 and when - min(w for _, w in self.early.values()) < 0.5:
                return
            seq = min(self.early, key=lambda s: s - self.next & 0xffffffff)
            data, when = self.early.pop(seq)
            self.next = seq
            self.framer.reset()
            self.decoder.gap(self.port)
        self.deliver(data, when)
        while self.next in self.early:
            self.deliver(*self.early.pop(self.next))

    def deliver(self, data, when):
        self.next = self.next + len(data) & 0xffffffff
        for message in self.framer.feed(data):
            if self.port in (MAIN, NOZZLE):
                self.decoder.frame(self.port, self.to_printer, *message, when)
            else:
                self.decoder.text(self.port, self.to_printer, message, when)


class Sniffer:
    def __init__(self, decoder):
        self.decoder = decoder
        self.flows = {(p, d): Flow(decoder, p, d) for p in NAMES for d in (True, False)}
        self.errors = 0

    def ip(self, pkt, when):
        if len(pkt) < 40 or pkt[0] >> 4 != 4 or pkt[9] != 6:
            return
        head = (pkt[0] & 15) * 4
        if len(pkt) < head + 20:
            return
        total = int.from_bytes(pkt[2:4], "big") or len(pkt)     # 0 for very large packets
        src, dst, seq = struct.unpack_from("!HHI", pkt, head)
        body = pkt[head + (pkt[head + 12] >> 4) * 4:total]
        port, tx = (dst, True) if dst in NAMES else (src, False)
        if port not in NAMES:
            return
        with self.decoder.lock:
            if port in (MAIN, NOZZLE):
                self.decoder.last_packet = when
            self.decoder.rate.append((when, len(body)))
            self.flows[port, tx].packet((pkt[12:20], src, dst), seq, pkt[head + 13], body, when)
            self.decoder.stats.packet(port, tx, total, pkt[head + 13] & 0x05, when)

    def pcap(self, stream, pace=None):
        head = stream.read(24)
        if len(head) < 24:
            return False
        for order in "<>":
            magic = struct.unpack(order + "I", head[:4])[0]
            if magic in (0xa1b2c3d4, 0xa1b23c4d):
                break
        else:
            sys.exit("This is not a pcap file. Convert pcapng first: tcpdump -r old.pcapng -w new.pcap")
        unit = 1e-9 if magic == 0xa1b23c4d else 1e-6
        link = struct.unpack(order + "I", head[20:])[0] & 0xffff
        while True:
            head = stream.read(16)
            if len(head) < 16:
                return True
            sec, frac, size, _ = struct.unpack(order + "IIII", head)
            if size > 1000000:
                sys.exit("The recording is damaged.")
            pkt, when = stream.read(size), sec + frac * unit
            if pace:
                pace(when)
            if link == 1:
                at = 14
                kind = pkt[12:14]
                while kind in (b"\x81\x00", b"\x88\xa8"):
                    kind = pkt[at + 2:at + 4]
                    at += 4
            else:
                at = {113: 16, 276: 20, 101: 0, 12: 0}.get(link)
                if at is None:
                    sys.exit(f"Unknown link type {link} in the recording")
            try:
                self.ip(pkt[at:], when)
            except MemoryError:
                self.decoder.forget()
            except Exception:                   # one odd packet should not end it all
                self.errors += 1
                if self.errors <= 5:
                    traceback.print_exc()


# ----------------------------------------------------------------- Web server

class Page:
    """An open browser page. If it does not keep up, for example because the computer sleeps, it is
    let go. It connects again by itself and gets what it has missed."""

    MOST = 5000000          # bytes that wait to be sent

    def __init__(self, first):
        self.waiting, self.size, self.gone = collections.deque([first]), 0, False
        self.change = threading.Condition()

    def put(self, data):
        with self.change:
            self.size += len(data)
            if self.size > self.MOST:
                self.close()
            else:
                self.waiting.append(data)
                self.change.notify()

    def close(self):
        with self.change:
            self.gone = True
            self.waiting.clear()
            self.change.notify()

    def get(self, seconds):
        """The next message, None if there is none in this time."""
        with self.change:
            if not self.waiting and not self.gone:
                self.change.wait(seconds)
            if not self.waiting:
                return None
            data = self.waiting.popleft()
            self.size = sum(map(len, self.waiting))
            return data


class Hub:
    """Hands news to all open pages."""

    def __init__(self, decoder):
        self.decoder = decoder
        self.pages = set()
        self.lock = threading.Lock()
        self.status = "live"
        self.session = str(int(time.time() * 1000))     # tells the page if it is still the same path

    @staticmethod
    def pack(message):
        return f"data: {json.dumps(message, separators=(',', ':'))}\n\n".encode()

    @staticmethod
    def pack_path(points):
        return [n for point in points for n in POINT.unpack(point)]

    @staticmethod
    def pack_log(rows, first):
        """Number of the first row, its time in ms, and the rows with the time since then:
        time, way, text or time, way, motor, interval, count, add, direction."""
        start = round(rows[0][0] * 1000) if rows else 0
        return [first, start, [[round(row[0] * 1000) - start, *row[1:]] for row in rows]]

    def join(self):
        with self.lock, self.decoder.lock:
            if len(self.pages) >= MOST_PAGES:
                return None
            page = Page(self.pack({
                "session": self.session, "path": self.pack_path(self.decoder.last_layers()),
                "log": self.pack_log(*self.decoder.log.known()), "layers": [*self.decoder.layers],
                "history": [[*ring] for ring in self.decoder.stats.rings]}))
            self.pages.add(page)
            return page

    def leave(self, page):
        page.close()
        with self.lock:
            self.pages.discard(page)

    def tick(self, count):
        message = {}
        with self.lock:
            with self.decoder.lock:
                points, _ = self.decoder.path.news()
                rows, first = self.decoder.log.news()
                entries = self.decoder.stats.take()
                history = [[*ring] for ring in self.decoder.stats.rings] if self.decoder.stats.changed else None
                self.decoder.stats.changed = False
                layers = [*self.decoder.layers] if self.decoder.layers_new else None
                self.decoder.layers_new = False
            if not self.pages:
                return
            if points:
                message["path"] = self.pack_path(points)
            if rows:
                message["log"] = self.pack_log(rows, first)
            if history:
                message["history"] = history
            elif entries:
                message["entries"] = entries
            if layers is not None:
                message["layers"] = layers
            if count % 3 == 0:
                message["state"] = self.decoder.state()
                message["status"] = self.status
            if count % 10 == 0:
                message["totals"] = self.decoder.totals()
            if message:
                data = self.pack(message)       # one copy for all of them
                for page in self.pages:
                    page.put(data)


def handler(hub):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30            # seconds, for a browser that neither reads nor writes any more

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                body = PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)
            elif path == "/stream" and self.command == "GET":
                page = hub.join()
                if not page:
                    return self.send_error(429, "Too many open pages")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                try:
                    while not page.gone:
                        data = page.get(10) or b": still here\n\n"
                        for i in range(0, len(data), 1 << 16):  # "timeout" counts for each piece
                            self.wfile.write(data[i:i + (1 << 16)])
                except OSError:
                    pass
                finally:
                    hub.leave(page)
            else:
                self.send_error(404)

        def log_message(self, *args):
            pass

    return Handler


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Live view</title>
<link rel="icon" href="data:,">
<style>
/* The colours are those of the pages "ACE Pro" and "Setup" */
:root {
  color-scheme: dark;
  --page: #0f1216; --panel: #1a1f26; --raised: #1f242c; --map: #12161c;
  --line: #2c323c; --ink: #e6e9ed; --strong: #f0f2f5; --dim: #9ba4b1;
  --blue: #2563eb; --hot: #ff8a3d; --good: #3dd68c; --warn: #f7b955; --bad: #f6877b;
}
* { box-sizing: border-box; margin: 0; }
[hidden] { display: none !important; }
body {
  min-height: 100vh; padding: 20px; display: flex; flex-direction: column; gap: 14px;
  background: linear-gradient(145deg, #0f1216 0%, #1a1f25 50%, #0f1216 100%) fixed; color: var(--ink);
  font: 15px/1.45 -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
}
:focus-visible { outline: 2px solid #7cb0ff; outline-offset: 2px; }

header, .panel { border: 1px solid var(--line); border-radius: 12px; }
header { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 22px; padding: 11px 14px 11px 20px; background: var(--raised); }
h1 { font-size: 22px; line-height: 1.25; color: var(--strong); }
h2 { font-size: 15px; font-weight: 600; color: var(--strong); }
#status { margin-left: auto; display: flex; align-items: center; gap: 8px; padding: 6px 14px; border: 1px solid var(--line); border-radius: 99px; font-weight: 600; color: var(--dim); background: #1b1f26; }
#status::before { content: ''; width: 9px; height: 9px; border-radius: 50%; background: currentColor; }
#status.good { color: var(--good); background: #123524; border-color: #1f6f46; }
#status.bad { color: var(--bad); background: #2a1c1c; border-color: #7a2f2f; }
#alert { padding: 10px 20px; border: 1px solid #b93a3a; border-radius: 12px; background: #3a1414; }
button, .check { font-family: inherit; font-size: 13.5px; font-weight: 600; line-height: 1.2; color: var(--ink); background: #262d37; border: 1px solid #39424f; border-radius: 8px; min-height: 34px; padding: 0 12px; cursor: pointer; white-space: nowrap; }
button:hover, .check:hover { background: #303946; }
button[aria-pressed=true] { background: var(--blue); border-color: var(--blue); color: #fff; }

main { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(0, 1fr) 306px; grid-template-rows: minmax(200px, 1fr) 14px var(--list, 36%); column-gap: 14px; }
.panel { background: var(--panel); min-width: 0; min-height: 0; }

#stage { position: relative; overflow: hidden; background: var(--map); }
#map { position: absolute; inset: 0; width: 100%; height: 100%; touch-action: none; cursor: grab; border-radius: 11px; }
#map:focus-visible { outline-offset: -3px; }
#map.held { cursor: grabbing; }
.tools { position: absolute; inset: 12px 12px auto; display: flex; flex-wrap: wrap; gap: 8px; pointer-events: none; }
.tools > * { pointer-events: auto; }
.pair { display: flex; }
.pair button { border-radius: 0; }
.pair button + button { margin-left: -1px; }
.pair button:first-child { border-radius: 8px 0 0 8px; }
.pair button:last-child { border-radius: 0 8px 8px 0; }
.pair button[aria-pressed=true] { z-index: 1; }
.tools .zoom { margin-left: auto; }
.zoom button { width: 38px; padding: 0; font-size: 19px; line-height: 1; }
.check { display: flex; align-items: center; gap: 7px; }
.check input { width: 15px; height: 15px; accent-color: #3b82f6; }
.key { position: absolute; bottom: 8px; display: flex; align-items: center; gap: 7px; padding: 5px 9px; border-radius: 7px; background: #12161cd0; font-size: 13px; line-height: 1.2; color: #b9c1cc; pointer-events: none; }
#ruler { left: 8px; flex-direction: column; align-items: flex-start; gap: 3px; }
#ruler i { height: 6px; border: solid #b9c1cc; border-width: 0 1.5px 1.5px; }
#legend { right: 8px; }
#legend i { height: 8px; border-radius: 4px; }
#ramp { width: 110px; }
#lost { position: absolute; left: 0; top: 0; display: flex; align-items: center; gap: 7px; border-color: #a35a2a; background: #33231a; }
#lost:hover { background: #46301f; }
#lost i { width: 15px; height: 13px; background: var(--hot); clip-path: polygon(0 0, 100% 50%, 0 100%, 30% 50%); }
#tip { position: absolute; left: 0; top: 0; padding: 7px 11px; border: 1px solid #39424f; border-radius: 8px; background: #1f242cf2; font-size: 13px; line-height: 1.4; color: var(--dim); pointer-events: none; white-space: nowrap; font-variant-numeric: tabular-nums; }
#tip b { display: block; font-size: 15px; color: var(--strong); }
#empty { position: absolute; inset: 0; display: grid; place-content: center; padding: 70px 30px; text-align: center; color: var(--dim); pointer-events: none; }
#empty b { display: block; margin-bottom: 4px; font-size: 18px; color: var(--strong); }
#empty span { max-width: 44ch; }

main.numbers { grid-template-rows: minmax(0, 1fr); }
main.numbers #side { grid-row: 1; }
#stats { grid-column: 1; grid-row: 1; overflow: auto; padding: 14px 18px 18px; scrollbar-width: thin; scrollbar-color: #39424f transparent; }
#stats h2 { font-size: 17px; }
#stats h2 { margin-top: 18px; }
#stats .charts ~ h2 { margin-top: 28px; }
.bar { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; }
.charts { display: grid; grid-template-columns: repeat(auto-fill, minmax(max(min(100%, 285px), (100% - 56px) / 3), 1fr)); gap: 22px 28px; margin-top: 10px; }
.broad { grid-column: 1 / -1; }
figure { container-type: inline-size; min-width: 0; display: flex; flex-direction: column; justify-content: space-between; }
figcaption { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: baseline; column-gap: 14px; font-size: 13px; line-height: 1.5; color: var(--dim); }
figcaption b { font-size: 14px; font-weight: 600; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
figcaption div { display: flex; gap: 12px; white-space: nowrap; }
figcaption span { display: inline-flex; align-items: baseline; gap: 6px; font-variant-numeric: tabular-nums; }
figcaption span i { align-self: center; width: 12px; height: 3px; border-radius: 2px; }
figcaption span strong { font-weight: 600; color: var(--ink); }
figcaption em { font-style: normal; }
figcaption em:empty { display: none; }
figcaption p { grid-column: 1 / -1; }
@container (max-width: 300px) { figcaption { grid-template-columns: minmax(0, 1fr); } }
figure canvas { display: block; width: 100%; height: 132px; margin-top: 4px; touch-action: pan-y; }
.wide { margin-top: 18px; overflow-x: auto; scrollbar-width: thin; }
table { width: 100%; border-collapse: collapse; font-size: 14px; font-variant-numeric: tabular-nums; }
th, td { padding: 5px 0 5px 18px; text-align: right; font-weight: 400; white-space: nowrap; border-bottom: 1px solid #262d37; }
th:first-child { padding-left: 0; text-align: left; }
thead th, tbody th { color: var(--dim); }
#work thead th { white-space: normal; }
td { font-weight: 600; }
.two { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 330px), 1fr)); gap: 0 26px; }
#side { grid-row: 1 / 4; grid-column: 2; overflow: auto; scrollbar-width: thin; scrollbar-color: #39424f transparent; }
#side section { padding: 14px 18px; }
#side section + section { border-top: 1px solid var(--line); }
#side h2 { margin-bottom: 7px; }
.now { display: grid; grid-template-columns: 1fr 1fr; gap: 14px 10px; }
.now div { color: var(--dim); font-size: 13px; line-height: 1.35; }
.now b { display: block; font-size: 25px; font-weight: 650; line-height: 1.2; color: var(--strong); white-space: nowrap; }
.now b small { font-size: 14px; font-weight: 500; color: var(--dim); }
dl { display: grid; grid-template-columns: auto auto; gap: 4px 12px; font-size: 14px; }
dt { color: var(--dim); }
dd { text-align: right; font-weight: 600; font-variant-numeric: tabular-nums; }
dd.good::before { content: '✓ '; color: var(--good); }
dd.warn { color: var(--warn); }
dd.bad { color: var(--bad); }

#stage { grid-column: 1; grid-row: 1; }
#split { grid-column: 1; display: grid; place-items: center; cursor: row-resize; touch-action: none; border-radius: 6px; }
#split::before { content: ''; width: 46px; height: 4px; border-radius: 2px; background: #39424f; }
#split:hover::before { background: #5b6878; }
.spools { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; margin: 2px -6px 11px; }
.spools div { padding: 7px 2px 6px; border: 1px solid transparent; border-radius: 9px; text-align: center; font-size: 12.5px; line-height: 1.3; color: var(--dim); }
.spools .loaded { border-color: #3b82f6; background: #16243a; color: var(--ink); }
.spools b { display: block; font-weight: 600; color: var(--strong); }
.spools i { display: block; width: 42px; height: 42px; margin: 4px auto 5px; border-radius: 50%; background: radial-gradient(circle, var(--panel) 0 16%, #4a5563 17% 21%, #2a313b 22% 35%, #0000 36%), var(--colour); box-shadow: inset 0 0 0 1.5px #ffffff38; }
.spools .unknown i { --colour: repeating-linear-gradient(45deg, #39424f 0 4px, #2a313b 4px 8px); }
.spools .empty i { background: none; border: 1.5px dashed #4a5563; box-shadow: none; }
.spools span { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.title { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
.title span { font-size: 13px; font-weight: 600; color: var(--good); }
.title .off { color: var(--warn); }
#commands { grid-column: 1; display: flex; flex-direction: column; overflow: hidden; }
#commands > div:first-child { display: flex; align-items: center; gap: 8px; padding: 8px 10px 8px 18px; border-bottom: 1px solid var(--line); }
#commands p { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-left: 4px; font-size: 13px; color: var(--dim); font-variant-numeric: tabular-nums; }
#commands button, #filter { min-height: 30px; }
#filter { width: 190px; min-width: 60px; padding: 0 11px; font-family: inherit; font-size: 13.5px; color: var(--ink); background: #161b22; border: 1px solid #39424f; border-radius: 8px; }
#filter::placeholder { color: #8590a0; }
#pause { min-width: 104px; }
#scroll { flex: 1; min-height: 0; overflow: auto; overflow-anchor: none; scrollbar-width: thin; scrollbar-color: #39424f transparent; border-radius: 0 0 11px 11px; }
#rows { position: relative; overflow: hidden; font-size: 13px; line-height: 20px; font-variant-numeric: tabular-nums; }
#rows div { position: absolute; left: 0; right: 0; top: 0; height: 20px; padding: 0 18px; display: grid; grid-template-columns: 90px 78px minmax(0, 1fr); gap: 10px; color: var(--dim); }
#rows span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#rows span:last-child { color: var(--ink); }
#rows .from span:last-child { color: #b9c1cc; }
#rows .event span:last-child { color: var(--warn); font-weight: 600; }

/* Always a fixed height: without one, the list of commands and the map would grow for ever */
@media (min-width: 901px) { body { height: max(100vh, 640px); } }
@media (max-width: 900px) {
  body { padding: 12px; gap: 12px; }
  main { grid-template-columns: minmax(0, 1fr); grid-template-rows: max(340px, 58vh) auto 340px; gap: 12px; }
  #side { grid-row: 2; grid-column: 1; overflow: visible; }
  #split { display: none; }
  #stats { overflow: visible; }
  main.numbers { grid-template-rows: auto auto; }
  main.numbers #side { grid-row: 2; }
  .wide th, .wide td { padding-left: 12px; }
  .wide th:first-child { padding-left: 0; }
  #commands p { visibility: hidden; margin: 0; }
  #commands > div:first-child { padding-left: 14px; }
  #filter { flex: 1 1 90px; width: 90px; }
  #pause { min-width: 0; }
  #rows div { padding: 0 14px; grid-template-columns: 90px 74px minmax(0, 1fr); gap: 6px; }
}
@media (max-width: 560px) { header .pair { order: 1; } header { column-gap: 12px; } }
@media (max-width: 480px) { .check { padding: 0 9px; } #ramp { width: 80px; } }
</style>
</head>
<body>
<header>
  <h1>Live view</h1>
  <div class="pair" role="group" aria-label="View">
    <button id="to-map" aria-pressed="true">Map and commands</button><button id="to-stats" aria-pressed="false">Statistics</button>
  </div>
  <p id="status" role="status">Connecting</p>
</header>
<p id="alert" role="alert" hidden></p>

<main>
  <section id="stage" class="panel" aria-label="Path of the nozzle">
    <canvas id="map" tabindex="0" role="img" aria-label="Path of the nozzle seen from above. Drag to move, scroll to zoom. Keys: arrows, plus, minus, F to fit the layer, N to follow the nozzle."></canvas>
    <p id="empty"><b></b><span></span></p>
    <div class="tools">
      <div class="pair" role="group" aria-label="What the map shows">
        <button id="fit" title="Always show the whole layer (F)">Fit layer</button><button id="follow" title="Stay with the nozzle (N)">Follow nozzle</button>
      </div>
      <label class="check"><input type="checkbox" id="ghost">Layer below</label>
      <label class="check"><input type="checkbox" id="travel">Travel moves</label>
      <div class="pair zoom" role="group" aria-label="Zoom">
        <button id="in" aria-label="Zoom in">+</button><button id="out" aria-label="Zoom out">−</button>
      </div>
    </div>
    <div id="ruler" class="key"><span></span><i></i></div>
    <div id="legend" class="key"><span>0</span><i id="ramp"></i><span></span></div>
    <button id="lost" title="Follow the nozzle" hidden><i></i><span></span></button>
    <div id="tip" hidden><b></b><span></span></div>
  </section>

  <section id="stats" class="panel" aria-label="Statistics" hidden>
    <div class="bar">
      <div class="pair" id="ranges" role="group" aria-label="Period"><button>10 min</button><button>2 h</button><button>24 h</button></div>
      <button id="csv" title="Save the numbers of this period as a table">Save as CSV</button>
    </div>
    <h2>Network</h2>
    <div class="charts" id="network"></div>
    <div class="wide"><table id="traffic"><thead><tr><th>Connection</th><th>Open for</th><th>Opened</th><th>Messages</th><th>Packets</th><th>To the printer</th><th>From the printer</th><th>Now</th></tr></thead><tbody></tbody></table></div>
    <h2>Print</h2>
    <div class="charts" id="print"></div>
    <div class="two">
      <div class="wide"><table id="work"><thead><tr><th></th><th>This&nbsp;print</th><th>Since listening began</th></tr></thead><tbody></tbody></table></div>
      <div class="wide"><table id="turns"><thead><tr><th>Motor</th><th>Steps</th><th>Way</th></tr></thead><tbody></tbody></table></div>
    </div>
  </section>

  <aside id="side" class="panel" aria-label="Values">
    <section class="now">
      <div>Nozzle<b id="nozzle">–</b><span id="nozzle-heat"></span></div>
      <div>Bed<b id="bed">–</b><span id="bed-heat"></span></div>
      <div>Speed<b id="speed">–</b></div>
      <div>Flow<b id="flow">–</b></div>
    </section>
    <section id="ace0" hidden>
      <div class="title"><h2 id="ace-name0">ACE Pro</h2><span id="ace-state0"></span></div>
      <div id="spools0" class="spools" role="list" aria-label="Spools"></div>
      <dl id="ace-values0"></dl>
    </section>
    <section id="ace1" hidden>
      <div class="title"><h2 id="ace-name1">ACE Pro</h2><span id="ace-state1"></span></div>
      <div id="spools1" class="spools" role="list" aria-label="Spools of the second box"></div>
      <dl id="ace-values1"></dl>
    </section>
    <section><h2>Since listening began</h2><dl id="place"></dl></section>
    <section><h2>Tunnel</h2><dl id="tunnel"></dl></section>
    <section><h2>Motors and fans</h2><dl id="motors"></dl></section>
    <section><h2>Messages by type</h2><dl id="counts"></dl></section>
  </aside>

  <div id="split" role="separator" aria-orientation="horizontal" aria-label="Height of the list of commands" title="Drag to change the height" tabindex="0"></div>
  <section id="commands" class="panel" aria-label="Commands">
    <div>
      <h2>Commands</h2><p id="amount"></p>
      <input id="filter" type="search" placeholder="Filter, -word hides" aria-label="Filter the commands. A minus before a word hides what contains it." autocomplete="off" spellcheck="false">
      <button id="save" title="Save the list as a text file">Save</button><button id="pause">Pause</button>
    </div>
    <div id="scroll" tabindex="0" aria-label="List of all commands"><div id="rows"></div></div>
  </section>
</main>

<script>
'use strict';
const $ = id => document.getElementById(id);
const clamp = (v, low, high) => Math.min(high, Math.max(low, v));
const number = (v, digits = 0) => v === null || v === undefined ? '–'
  : v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits }).replace('-', '−');
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

let saved = {};
try { saved = JSON.parse(localStorage.getItem('kobra-live')) || {}; } catch { /* first visit, or not allowed */ }
function remember(values) {
  Object.assign(saved, values);
  try { localStorage.setItem('kobra-live', JSON.stringify(saved)); } catch { /* works without, too */ }
}

// ---------------------------------------------------------------- The path

// One entry per point in each list. Time in steps of 2 ms, position in mm.
let T = [], X = [], Y = [], Z = [], S = [];
let F = [];                 // flags: 1 = filament comes out, 2 = not connected to the point before
const PRINTED = 1, APART = 2;
let session = null;         // which run of the script the path belongs to
let play = null, over = 0;  // the moment that is shown, and for how long it has been the last one
let shown = 0;              // number of points up to there
let begin = 0, before = 0;  // first point of this layer, and of the one below
let box = null, boxBefore = null, fastest = 0, fastestBefore = 0, top_ = 0;

function add(list) {
  for (let i = 0; i < list.length; i += 6) {
    T.push(list[i]); X.push(list[i + 1] / 1000); Y.push(list[i + 2] / 1000); Z.push(list[i + 3] / 10000);
    F.push(list[i + 4]); S.push(list[i + 5]);
  }
  if (document.hidden) { play = T[T.length - 1]; reveal(); }  // nobody looks now, but do not pile up
  const cut = before > 20000 ? before : T.length > 250000 ? T.length - 200000 : 0;
  if (cut) {
    [T, X, Y, Z, F, S] = [T, X, Y, Z, F, S].map(values => values.slice(cut));
    [shown, begin, before] = [shown, begin, before].map(i => Math.max(0, i - cut));
    dirty = true;
  }
}

function reset(id) {
  const again = id === session;
  session = id;
  T = []; X = []; Y = []; Z = []; F = []; S = [];
  shown = begin = before = 0;
  box = boxBefore = goal = null;
  fastest = fastestBefore = 0;
  dirty = true;
  if (again) return;        // only the connection was lost, everything stays where it was
  play = view = null;
  if (saved.mode === 'free' && saved.session === id && saved.view) { view = { ...saved.view }; setMode('free'); }
  else setMode(saved.mode === 'follow' ? 'follow' : 'fit');
}

const speedAt = i => Math.hypot(X[i] - X[i - 1], Y[i] - Y[i - 1]) / (T[i] - T[i - 1]) * 500;

function reveal() {
  for (; shown < T.length && T[shown] <= play; shown++) {
    const i = shown;
    if (i && S[i] !== S[i - 1]) {
      before = begin; begin = i;
      boxBefore = box || boxBefore; box = null;
      fastestBefore = fastest; fastest = 0;
      dirty = true;
    }
    if (!i || F[i] !== PRINTED || X[i] === X[i - 1] && Y[i] === Y[i - 1]) continue;
    box = box || [X[i], Y[i], X[i], Y[i]];
    for (const k of [i - 1, i]) {
      box = [Math.min(box[0], X[k]), Math.min(box[1], Y[k]), Math.max(box[2], X[k]), Math.max(box[3], Y[k])];
    }
    if (T[i] - T[i - 1] >= 4) fastest = Math.max(fastest, speedAt(i));
  }
  const high = Math.max(fastest, fastestBefore);
  const scale = [50, 100, 150, 200, 250, 300, 400, 500, 600].find(v => v * 1.02 >= high) || 800;
  if (scale !== top_) {
    top_ = scale; dirty = true;
    put($('legend').lastElementChild, `${scale} mm/s`);
  }
}

function nozzle() {
  const a = shown - 1, b = shown;
  if (a < 0) return null;
  const f = b < T.length && !(F[b] & APART) ? clamp((play - T[a]) / (T[b] - T[a]), 0, 1) : 0;
  const between = V => f ? V[a] + (V[b] - V[a]) * f : V[a];
  return { x: between(X), y: between(Y), z: between(Z), part: f > 0, hot: (F[f ? b : a] & PRINTED) > 0 && over < 150 };
}

// ----------------------------------------------------------------- The view

const map = $('map'), g = map.getContext('2d');
let W = 0, H = 0, D = 1;    // size in pixels, and pixels per CSS pixel
let view = null;            // middle of the map in mm, and pixels per mm
let mode = 'fit';           // "fit" and "follow" move the view. In "free" only the user does
let goal = null, zoomTo = null;
let across = saved.across || 26;    // how many mm "follow" shows

function setMode(next) {
  if (mode !== next) { goal = null; zoomTo = null; }
  mode = next;
  for (const id of ['fit', 'follow']) $(id).setAttribute('aria-pressed', id === mode);
}
function keepView() {
  clearTimeout(keepView.timer);
  keepView.timer = setTimeout(() => remember({ mode, across, session, view: mode === 'free' ? view : null }), 300);
}
const limit = s => clamp(s, Math.min(W, H) / 1200, Math.min(W, H) / 0.7);
const mapX = px => view.x + (px - W / 2) / view.s, mapY = py => view.y - (py - H / 2) / view.s;
const seeX = x => (x - view.x) * view.s + W / 2, seeY = y => H / 2 - (y - view.y) * view.s;

function fitted(at) {
  const all = [box, boxBefore].filter(Boolean);
  const b = all.length ? [0, 1, 2, 3].map(k => Math[k < 2 ? 'min' : 'max'](...all.map(v => v[k]))) : [at.x, at.y, at.x, at.y];
  const up = 58 * D, down = 46 * D, side = 18 * D;            // room for the buttons and the legend
  const best = Math.min((W - 2 * side) / Math.max(8, b[2] - b[0]), (H - up - down) / Math.max(8, b[3] - b[1]));
  if (goal && goal.W === W && goal.H === H && goal.s > best * 0.6
      && (b[0] - goal.x) * goal.s > side - W / 2 && (b[2] - goal.x) * goal.s < W / 2 - side
      && (b[3] - goal.y) * goal.s < H / 2 - up && (b[1] - goal.y) * goal.s > down - H / 2) return goal;
  const s = limit(best * 0.9);          // with some air, so that it does not have to move for every line
  goal = { x: (b[0] + b[2]) / 2, y: (b[1] + b[3]) / 2 + (up - down) / 2 / s, s, W, H };
  return goal;
}

function moveView(dt, at) {
  if (view && mode === 'free') {
    if (!zoomTo) return;
    const { s, x, y, px, py } = zoomTo;
    view.s *= calm ? s / view.s : (s / view.s) ** (1 - Math.exp(-dt / 55));
    if (Math.abs(s / view.s - 1) < 0.002) { view.s = s; zoomTo = null; }
    view.x = x - (px - W / 2) / view.s; view.y = y + (py - H / 2) / view.s;
    return;
  }
  let to;
  if (mode === 'follow') {
    const s = limit(Math.min(W, H) / across), wide = W / s * 0.16, high = H / s * 0.16;
    to = { x: view ? clamp(view.x, at.x - wide, at.x + wide) : at.x, y: view ? clamp(view.y, at.y - high, at.y + high) : at.y, s };
  } else to = fitted(at);
  if (!view || calm) { view = { x: to.x, y: to.y, s: to.s }; return; }
  const e = 1 - Math.exp(-dt / 130);
  const near = Math.abs(to.s / view.s - 1) < 0.001 && Math.hypot(to.x - view.x, to.y - view.y) * view.s < 0.3;
  view.x += (to.x - view.x) * (near ? 1 : e); view.y += (to.y - view.y) * (near ? 1 : e);
  view.s *= (to.s / view.s) ** (near ? 1 : e);
}

function zoom(factor, px = W / 2, py = H / 2) {
  if (!view) return;
  if (mode === 'follow') across = clamp(across / factor, 1.5, 900);
  else {
    const s = limit((zoomTo ? zoomTo.s : view.s) * factor);
    setMode('free');
    zoomTo = { s, x: mapX(px), y: mapY(py), px, py };
  }
  keepView();
}
function pan(px, py) {
  if (!view) return;
  setMode('free');
  zoomTo = null;
  view.x += px / view.s; view.y -= py / view.s;
  keepView();
}

// Drag with one finger or the mouse, zoom with two. The points of the map stay under the fingers.
const fingers = new Map();
let dragged = false, hover = null;
const place = e => { const r = map.getBoundingClientRect(); return [(e.clientX - r.left) * D, (e.clientY - r.top) * D]; };
const grab = () => { for (const f of fingers.values()) { f.mx = mapX(f.x); f.my = mapY(f.y); } };

map.addEventListener('pointerdown', e => {
  if (!view || e.button > 1) return;
  const [x, y] = place(e);
  if (!fingers.size) dragged = false;
  fingers.set(e.pointerId, { x, y, x0: x, y0: y });
  map.setPointerCapture(e.pointerId);
  zoomTo = null; hover = null;
  grab();
});
map.addEventListener('pointermove', e => {
  const [x, y] = place(e), f = fingers.get(e.pointerId);
  if (!f) { hover = e.pointerType === 'mouse' ? [x, y] : null; return; }
  f.x = x; f.y = y;
  const [a, b] = fingers.values();
  if (!b) {
    if (!dragged && Math.hypot(x - a.x0, y - a.y0) < 4 * D) return;
    dragged = true;
    map.classList.add('held');
    setMode('free');
    view.x = a.mx - (x - W / 2) / view.s; view.y = a.my + (y - H / 2) / view.s;
    return;
  }
  dragged = true;
  const s = limit(Math.hypot(a.x - b.x, a.y - b.y) / Math.max(1e-6, Math.hypot(a.mx - b.mx, a.my - b.my)));
  if (mode === 'follow') { across = Math.min(W, H) / s; view.s = s; return; }
  setMode('free');
  view.s = s;
  view.x = (a.mx + b.mx) / 2 - ((a.x + b.x) / 2 - W / 2) / s;
  view.y = (a.my + b.my) / 2 + ((a.y + b.y) / 2 - H / 2) / s;
});
for (const type of ['pointerup', 'pointercancel']) map.addEventListener(type, e => {
  const f = fingers.get(e.pointerId);
  if (!f) return;
  fingers.delete(e.pointerId);
  if (fingers.size) return grab();
  map.classList.remove('held');
  if (dragged) keepView(); else hover = [f.x, f.y];           // a tap shows what is there
});
map.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') hover = null; });
map.addEventListener('wheel', e => {
  e.preventDefault();
  const lines = [0.0016, 0.05, 0.6][e.deltaMode];
  zoom(clamp(Math.exp(-e.deltaY * lines * (e.ctrlKey ? 5 : 1)), 0.4, 2.5), ...place(e));
}, { passive: false });
map.addEventListener('mousedown', e => { if (e.button === 1) e.preventDefault(); });      // no scrolling with the wheel button
map.addEventListener('dblclick', e => zoom(2, ...place(e)));
map.addEventListener('keydown', e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const step = Math.min(W, H) * 0.15;
  const act = {
    ArrowLeft: () => pan(-step, 0), ArrowRight: () => pan(step, 0), ArrowUp: () => pan(0, -step), ArrowDown: () => pan(0, step),
    '+': () => zoom(1.5), '=': () => zoom(1.5), '-': () => zoom(1 / 1.5), f: () => $('fit').click(), n: () => $('follow').click()
  }[e.key.length > 1 ? e.key : e.key.toLowerCase()];
  if (act) { e.preventDefault(); act(); }
});
$('fit').onclick = () => { setMode('fit'); keepView(); };
$('follow').onclick = $('lost').onclick = () => { setMode('follow'); keepView(); };
$('in').onclick = () => zoom(1.6);
$('out').onclick = () => zoom(1 / 1.6);
$('ghost').checked = saved.ghost ?? true;
$('travel').checked = saved.travel ?? false;
for (const id of ['ghost', 'travel']) $(id).onchange = () => { remember({ [id]: $(id).checked }); dirty = true; };

// -------------------------------------------------------------- The drawing

// Slow to fast: blue, green, yellow, red. As hue, saturation, lightness
const STOPS = [[215, 0.70, 0.50], [155, 0.62, 0.42], [45, 0.88, 0.48], [12, 0.85, 0.52]];
const TONES = Array.from({ length: 24 }, (_, i) => {
  const at = i / 23 * (STOPS.length - 1), k = Math.min(STOPS.length - 2, Math.floor(at));
  const [hue, sat, light] = STOPS[k].map((v, c) => v + (STOPS[k + 1][c] - v) * (at - k));
  return [0, 8, 4].map(n => {
    const m = (n + hue / 30) % 12;
    return Math.round(255 * (light - sat * Math.min(light, 1 - light) * Math.max(-1, Math.min(m - 3, 9 - m, 1))));
  });
});
const RAMP = TONES.map(tone => `rgb(${tone})`);
$('ramp').style.background = `linear-gradient(90deg, ${RAMP.join()})`;
const COOLING = 450;        // so long, in steps of 2 ms, fresh lines are brighter

const sheet = document.createElement('canvas'), q = sheet.getContext('2d');   // lines that are finished
let at = null, drawn = 0;   // the view and the number of points it was drawn with
let dirty = true, cost = 0, drawnTime = 0, lastTime = 0, lastText = 0, asleep = false;

const wide = s => Math.max(1.3 * D, 0.34 * s);      // a bit thinner than real lines, to tell them apart
const toneAt = i => clamp(Math.floor(speedAt(i) / top_ * 24), 0, 23);

function lines(from, to, ghost) {
  const travel = $('travel').checked, s = at.s, left = W / 2 - at.x * s, base = H / 2 + at.y * s, m = wide(s);
  const paths = new Map();
  let pen = null;           // neighbours of the same colour become one line
  for (let i = Math.max(1, from); i < to; i++) {
    const printed = F[i] & PRINTED;
    if (F[i] & APART || !printed && (ghost || !travel)) { pen = null; continue; }
    const x0 = X[i - 1] * s + left, y0 = base - Y[i - 1] * s, x1 = X[i] * s + left, y1 = base - Y[i] * s;
    if (Math.max(x0, x1) < -m || Math.min(x0, x1) > W + m || Math.max(y0, y1) < -m || Math.min(y0, y1) > H + m) { pen = null; continue; }
    const colour = ghost ? '#2c3644' : printed ? RAMP[toneAt(i)] : '#77839a';
    if (!paths.has(colour)) paths.set(colour, new Path2D());
    const path = paths.get(colour);
    if (pen !== colour) path.moveTo(x0, y0);
    path.lineTo(x1, y1);
    pen = colour;
  }
  q.lineCap = q.lineJoin = 'round';
  for (const [colour, path] of paths) {
    const thin = colour === '#77839a';
    q.strokeStyle = colour;
    q.lineWidth = thin ? D : m;
    q.globalAlpha = thin ? 0.6 : 1;
    q.stroke(path);
  }
  q.globalAlpha = 1;
}

function drawSheet(now) {
  const start = performance.now();
  at = { ...view };
  q.clearRect(0, 0, W, H);
  if ($('ghost').checked) lines(before + 1, begin, true);
  lines(begin, shown, false);
  drawn = shown;
  dirty = false;
  cost = performance.now() - start;
  drawnTime = now;
}

function drawGrid() {
  const step = [1, 2, 5, 10, 20, 50, 100, 200, 500].find(mm => mm * view.s >= 24 * D) || 1000;
  for (const strong of [false, true]) {
    g.beginPath();
    for (let n = Math.ceil(mapX(0) / step); n * step < mapX(W); n++) if (!(n % 5) === strong) {
      const x = Math.round(seeX(n * step)) + 0.5; g.moveTo(x, 0); g.lineTo(x, H);
    }
    for (let n = Math.ceil(mapY(H) / step); n * step < mapY(0); n++) if (!(n % 5) === strong) {
      const y = Math.round(seeY(n * step)) + 0.5; g.moveTo(0, y); g.lineTo(W, y);
    }
    g.strokeStyle = strong ? '#242c37' : '#191f27';
    g.lineWidth = 1;
    g.stroke();
  }
  const ruler = $('ruler'), mm = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200].find(v => v * view.s >= 56 * D) || 500;
  put(ruler.firstElementChild, `${mm} mm`);
  ruler.lastElementChild.style.width = `${mm * view.s / D}px`;
}

// A bright tail behind the nozzle, which fades into the colour of the speed
const LEVELS = 16;
const GLOW = Array.from({ length: LEVELS }, (_, level) => TONES.map(tone => {
  const bright = 0.85 * (1 - level / LEVELS) ** 1.3;
  return `rgb(${tone.map(v => Math.round(255 * bright + v * (1 - bright)))})`;
}));
function drawGlow(head) {
  const now = play + over, paths = Array.from({ length: LEVELS }, () => new Map());
  let last = null;                                  // the path that ends at the point in question
  const piece = (level, tone, x0, y0, x1, y1) => {
    if (!paths[level].has(tone)) paths[level].set(tone, new Path2D());
    const path = paths[level].get(tone);
    if (last !== path) path.moveTo(seeX(x1), seeY(y1));
    path.lineTo(seeX(x0), seeY(y0));
    last = path;
  };
  if (head.part) {
    const a = shown - 1;
    if (F[shown] === PRINTED) piece(0, toneAt(shown), X[a], Y[a], head.x, head.y);
    else if ($('travel').checked) {
      g.strokeStyle = '#77839a99'; g.lineWidth = D;
      g.beginPath(); g.moveTo(seeX(X[a]), seeY(Y[a])); g.lineTo(seeX(head.x), seeY(head.y)); g.stroke();
    }
  }
  for (let i = shown - 1; i > begin && now - T[i] < COOLING; i--) {
    if (F[i] === PRINTED) piece(Math.floor((now - T[i]) / COOLING * LEVELS), toneAt(i), X[i - 1], Y[i - 1], X[i], Y[i]);
    else last = null;
  }
  g.lineCap = g.lineJoin = 'round';
  g.lineWidth = wide(view.s);
  for (let level = LEVELS - 1; level >= 0; level--) for (const [tone, path] of paths[level]) {
    g.strokeStyle = GLOW[level][tone];
    g.stroke(path);
  }
}

let lostAt = null, awayAt = 0;
function drawNozzle(head, dt) {
  const x = seeX(head.x), y = seeY(head.y), ring = (radius, width, colour) => {
    g.beginPath(); g.arc(x, y, radius * D, 0, 7); g.lineWidth = width * D; g.strokeStyle = colour; g.stroke();
  };
  ring(8, 5, '#12161ccc');
  ring(8, 2, '#f0f2f5');
  if (head.hot) { g.beginPath(); g.arc(x, y, 3.5 * D, 0, 7); g.fillStyle = '#ff8a3d'; g.fill(); }

  // Out of sight: say where it is. The button moves gently, and not at all under the pointer
  const lost = $('lost'), dx = x - W / 2, dy = y - H / 2, now = performance.now();
  const away = Math.max(Math.abs(dx) / (W / 2), Math.abs(dy) / (H / 2)) > 1, held = lost.matches(':hover');
  if (away) awayAt = now;
  const show = mode !== 'follow' && (away || !lost.hidden && (held || now - awayAt < 600));
  if (lost.hidden === show) lost.hidden = !show;
  if (!show) lostAt = null;
  if (!show || !away || held && lostAt) return;
  const mm = Math.hypot(head.x - view.x, head.y - view.y);
  put(lost.lastElementChild, `Nozzle, ${number(mm, mm < 10 ? 1 : 0)} mm`);
  const w = lost.offsetWidth, h = lost.offsetHeight, w2 = W / D / 2, h2 = H / D / 2;
  const k = Math.min((w2 - w / 2 - 12) / Math.max(1e-6, Math.abs(dx / D)), (h2 - h / 2 - 52) / Math.max(1e-6, Math.abs(dy / D)));
  const goal = { x: w2 + dx / D * k, y: h2 + dy / D * k }, part = 1 - Math.exp(-dt / 350);
  lostAt = lostAt ? { x: lostAt.x + (goal.x - lostAt.x) * part, y: lostAt.y + (goal.y - lostAt.y) * part } : goal;
  lost.style.transform = `translate(${lostAt.x - w / 2}px, ${lostAt.y - h / 2}px)`;
  lost.firstElementChild.style.transform = `rotate(${Math.atan2(y / D - lostAt.y, x / D - lostAt.x)}rad)`;
}

function drawTip() {
  const tip = $('tip');
  let best = -1, near = 14 * D, bx = 0, by = 0;
  if (hover && !fingers.size) {
    const travel = $('travel').checked;
    for (let i = begin + 1; i < shown; i++) {
      if (F[i] & APART || !(F[i] & PRINTED) && !travel) continue;
      const x0 = seeX(X[i - 1]), y0 = seeY(Y[i - 1]), dx = seeX(X[i]) - x0, dy = seeY(Y[i]) - y0;
      const f = clamp(((hover[0] - x0) * dx + (hover[1] - y0) * dy) / (dx * dx + dy * dy || 1), 0, 1);
      const x = x0 + dx * f, y = y0 + dy * f, far = Math.hypot(hover[0] - x, hover[1] - y);
      if (far < near) { near = far; best = i; bx = x; by = y; }
    }
  }
  if (tip.hidden === best >= 0) tip.hidden = best < 0;
  if (best < 0) return;
  g.beginPath(); g.arc(bx, by, 5 * D, 0, 7); g.lineWidth = 2 * D; g.strokeStyle = '#f0f2f5'; g.stroke();
  const ago = (play + over - T[best]) / 500;
  put(tip.firstElementChild, `${F[best] & PRINTED ? '' : 'Travel at '}${number(speedAt(best))} mm/s`);
  put(tip.lastElementChild, `X ${number(mapX(bx), 2)}  Y ${number(mapY(by), 2)}, ${ago < 90 ? `${number(ago)} s` : `${number(ago / 60)} min`} ago`);
  const w = tip.offsetWidth, h = tip.offsetHeight, x = bx / D, y = by / D;
  tip.style.transform = `translate(${clamp(x + 16, 8, W / D - w - 8)}px, ${y - h - 12 < 56 ? y + 16 : y - h - 12}px)`;
}

function frame(now) {
  requestAnimationFrame(frame);
  const dt = Math.min(200, now - (lastTime || now));
  lastTime = now;
  if (stale) { stale = false; drawLog(); }
  const box_ = map.getBoundingClientRect(), d = window.devicePixelRatio || 1;
  if (W !== Math.round(box_.width * d) || H !== Math.round(box_.height * d) || D !== d) {
    if (view) { view.s *= d / D; if (zoomTo) zoomTo = null; }
    D = d; W = map.width = sheet.width = Math.round(box_.width * d); H = map.height = sheet.height = Math.round(box_.height * d);
    dirty = true;
  }
  if (numbersStale && !$('stats').hidden) { numbersStale = false; drawNumbers(); }
  $('empty').hidden = T.length > 0;
  if (!T.length) {
    if (dirty && W && H) { view = view || { x: 0, y: 0, s: Math.min(W, H) / 60 }; g.clearRect(0, 0, W, H); drawGrid(); view = null; dirty = false; }
    return;
  }

  // The path comes in portions. Stay a little behind the newest point, to draw it evenly
  const end = T[T.length - 1];
  if (play === null || end - play > 4000) play = end - 350;
  // After a standstill, do not play the pause: it has already been waited through
  const i = shown;
  if (i && i < T.length && X[i] === X[i - 1] && Y[i] === Y[i - 1] && Z[i] === Z[i - 1]) {
    play = Math.max(play, Math.min(T[i], end - 350));
  }
  const late = (end - play) * 2;
  if (play < end) { play = Math.min(end, play + dt / 2 * (late > 1000 ? 1.3 : late < 400 ? 0.8 : 1)); over = 0; } else over += dt / 2;
  reveal();
  const head = nozzle();
  if (!head) return;
  if (now - lastText > 100) { lastText = now; showPlace(head); }
  if (!W || !H) return;                             // the statistics are open
  const old = view && { ...view };
  moveView(dt, head);
  const still = old && old.x === view.x && old.y === view.y && old.s === view.s;
  const quiet = still && !dirty && drawn === shown && over > COOLING && !hover && $('tip').hidden;
  if (quiet && asleep) return;                      // nothing changes, let the computer rest
  asleep = quiet;

  const moved = !at || at.x !== view.x || at.y !== view.y || at.s !== view.s;
  if (dirty || moved && (cost < 7 || now - drawnTime > cost * 5)) drawSheet(now);
  else if (drawn < shown) { lines(Math.max(begin, drawn), shown, false); drawn = shown; }
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.clearRect(0, 0, W, H);
  drawGrid();
  const k = view.s / at.s;                          // between two drawings, move the finished one along
  g.drawImage(sheet, W / 2 - W / 2 * k + (at.x - view.x) * view.s, H / 2 - H / 2 * k - (at.y - view.y) * view.s, W * k, H * k);
  drawGlow(head);
  drawNozzle(head, dt);
  drawTip();
}

// --------------------------------------------------------------- The values

let state = null, status_ = '';

// rows: [name, value, class]
function table(id, rows) {
  const list = $(id);
  while (list.children.length > rows.length * 2) list.lastElementChild.remove();
  rows.forEach(([name, value, kind = ''], i) => {
    if (!list.children[i * 2]) list.append(document.createElement('dt'), document.createElement('dd'));
    const [dt, dd] = [list.children[i * 2], list.children[i * 2 + 1]];
    put(dt, name); put(dd, value);
    if (dd.className !== kind) dd.className = kind;
  });
}
function value(id, v, digits, unit) {
  const node = $(id), text = number(v, digits);
  if (node.dataset.text === text) return;
  node.dataset.text = text;
  node.replaceChildren(text, ...v === null || v === undefined ? [] : [Object.assign(document.createElement('small'), { textContent: ` ${unit}` })]);
}
function showPlace(head) {
  table('place', [
    ['Layer', state?.layer ? number(state.layer) : '–'],
    ['Layer height', state?.height ? `${number(state.height, 2)} mm` : '–'],
    ['X', head ? `${number(head.x, 2)} mm` : '–'],
    ['Y', head ? `${number(head.y, 2)} mm` : '–'],
    ['Z', head ? `${number(head.z, 3)} mm` : '–'],
    ['Filament', state?.place.E === undefined ? '–' : `${number(state.place.E, 1)} mm`]
  ]);
}

// The ACE Pro, only if there is one
function time(seconds) {
  const minutes = Math.ceil(seconds / 60);
  return [minutes >= 60 && `${Math.floor(minutes / 60)} h`, (minutes % 60 || !minutes) && `${minutes % 60} min`].filter(Boolean).join(' ');
}
function showAce(ace, box) {
  $(`ace${box}`).hidden = !ace;
  if (!ace) return;
  const quiet = ace.silent > 6, { move, assist } = ace, tool = slot => `T${box * 4 + slot}`, state = $(`ace-state${box}`);
  put($(`ace-name${box}`), (ace.model?.includes('2') ? 'ACE 2 Pro' : 'ACE Pro') + (box ? ', second box' : ''));
  put(state, quiet ? 'No answer' : move ? `${move[1] === 'feeding' ? 'Feeding' : 'Unwinding'} ${tool(move[0])}` : ace.action ? ace.action[0].toUpperCase() + ace.action.slice(1)
    : ace.drying ? 'Drying' : ace.status === 'ready' ? 'Ready' : ace.status || '');
  state.className = quiet ? 'off' : '';
  const list = $(`spools${box}`);
  while (list.children.length > ace.slots.length) list.lastElementChild.remove();
  ace.slots.forEach((slot, i) => {
    if (!list.children[i]) {
      const node = document.createElement('div');
      node.setAttribute('role', 'listitem');
      node.append(...['b', 'i', 'span'].map(tag => document.createElement(tag)));
      list.append(node);
    }
    const node = list.children[i], empty = slot.status === 'empty', loaded = ace.loaded === slot.index;
    const kind = [empty ? 'empty' : slot.type ? '' : 'unknown', loaded && 'loaded'].filter(Boolean).join(' ');
    if (node.className !== kind) node.className = kind;
    put(node.children[0], tool(slot.index));
    const colour = !empty && slot.type && slot.color ? `linear-gradient(rgb(${slot.color}) 0 0)` : '';
    if (node.dataset.colour !== colour) { node.dataset.colour = colour; node.children[1].style.setProperty('--colour', colour); if (!colour) node.children[1].style.removeProperty('--colour'); }
    put(node.children[2], empty ? 'empty' : slot.type || 'unknown');
    const about = [tool(slot.index), empty ? 'empty' : slot.type || 'a spool without a chip, nobody has said what it is',
      !empty && slot.color && slot.type && `colour #${slot.color.map(v => v.toString(16).padStart(2, '0')).join('')}`,
      !empty && slot.chip && `read from its chip${slot.sku ? ` (${slot.sku})` : ''}`, !empty && !slot.chip && slot.type && 'set by hand',
      slot.hot && `nozzle ${slot.hot[0]} to ${slot.hot[1]} °C`, loaded && 'loaded',
      !['ready', 'empty'].includes(slot.status) && slot.status].filter(Boolean).join(', ');
    if (node.title !== about) node.title = about;
  });
  table(`ace-values${box}`, [
    ...move ? [['Motor', `${number(move[2])} mm at ${number(move[3])} mm/s`]] : assist !== null ? [['Motor', `${tool(assist)} follows the extruder`]] : [],
    ['Dryer', ace.drying ? `${number(ace.target)} °C, ${time(ace.left)} left` : 'off'],
    ['Temperature', ace.temp === null ? '–' : `${number(ace.temp)} °C`],
    ...ace.humidity ? [['Humidity', `${number(ace.humidity)}%`]] : [],
    ...ace.fan ? [['Fan', `${number(ace.fan)} rpm`]] : [],
    ['Answers after', ace.trip === null ? '–' : `${number(ace.trip, 1)} ms`]
  ]);
}

const FANS = { part_fan: 'Part fan', nozzle_fan: 'Hotend fan', board_fan: 'Board fan' };
const MOTORS = { X: 'X', Y: 'Y', Y1: 'Y, second motor', Z: 'Z', E: 'Extruder' };

function show(s) {
  state = s;
  const gone = s.silent > 3, count = v => [number(v), v ? 'warn' : ''];
  value('nozzle', gone ? null : s.temps.nozzle_temp, 1, '°C');
  value('bed', gone ? null : s.temps.bed_temp, 1, '°C');
  for (const [id, role] of [['nozzle-heat', 'nozzle_heat'], ['bed-heat', 'bed_heat']]) {
    put($(id), gone || s.heat[role] === undefined ? '' : `heater at ${number(s.heat[role] * 100)}%`);
  }
  value('speed', gone ? null : s.speed, 0, 'mm/s');
  value('flow', gone ? null : s.flow, 1, 'mm³/s');
  if (!T.length) showPlace(null);
  table('tunnel', [
    ['Round trip', s.rtt === null ? '–' : `${number(s.rtt, 1)} ms${s.rtt > 5 ? ', above 5' : ''}`, s.rtt === null ? '' : s.rtt > 5 ? 'warn' : 'good'],
    ['Slowest recently', s.slowest === null ? '–' : `${number(s.slowest, 1)} ms`],
    ['Data', `${number(s.kbs, 1)} kB/s`],
    ['Sent again', ...count(s.again)],
    ['Packets missed', ...count(s.missed)],
    ['Damaged messages', ...count(s.damaged)]
  ]);
  const motors = Object.keys(MOTORS).filter(axis => s.drivers[axis]).map(axis => {
    const { cs, faults } = s.drivers[axis];
    return [MOTORS[axis], faults.length ? faults.join(', ') : `current ${cs + 1} of 32`, faults.length ? 'bad' : 'good'];
  });
  const fans = Object.keys(FANS).filter(role => s.heat[role] !== undefined).map(role => [FANS[role], `${number(s.heat[role] * 100)}%`]);
  table('motors', motors.length + fans.length ? [...motors, ...fans] : [['No reports yet', '']]);
  table('counts', s.counts.map(([name, n]) => [name, number(n)]));

  for (const box of [0, 1]) showAce(s.aces.find(ace => ace.number === box), box);
  $('alert').hidden = !s.alert;
  if (s.alert) put($('alert'), `${s.alert[1]}, at ${clock(s.alert[0] * 1000).slice(0, 8)}`);
  put($('empty').firstElementChild, gone ? 'Waiting for Klipper' : 'Connected');
  put($('empty').lastElementChild, gone ? 'The path of the nozzle appears here once Klipper is connected to the printer and moves a motor.'
    : 'The path of the nozzle appears here as soon as a motor moves.');
  setStatus(...status_ === 'ended' ? ['End of the recording', ''] : s.alert ? ['Stopped', 'bad'] : gone ? ['No data from the printer', '']
    : s.still < 1.5 ? [s.printing ? 'Printing' : 'Moving', 'good'] : ['Connected, idle', 'good']);
}
function setStatus(text, kind) { put($('status'), text); $('status').className = kind; }

function clock(ms) {
  const d = new Date(ms), two = v => String(v).padStart(2, '0');
  return `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}.${String(d.getMilliseconds()).padStart(3, '0')}`;
}

// ------------------------------------------------------------ The commands

// Every single one, up to several thousand per second. A row is [time, way, text] or, for steps,
// [time, way, motor, interval, count, add, direction]. Only the rows in sight are in the document.
const WAYS = ['to main', 'from main', 'to nozzle', 'from nozzle', 'to ACE', 'from ACE', 'to screen', 'from screen', 'to 2nd ACE', 'from 2nd ACE', 'to ACE 2 Pro', 'from ACE 2 Pro', ''], EVENT = 12;
const AXES = ['X', 'Y', 'Y1', 'Z', 'E'], STEP = [32, 48, 48, 8, 4.604715].map(turn => turn / 3200);    // mm
const ROW = 20, MOST = 200000, HEAVIEST = 20e6;  // rows, and characters in them: older ones are forgotten
const scroll = $('scroll'), rows = $('rows');
let log = [], found = [], words = [], next = 0, load = 0;   // next: number of the row that comes next
let following = true, touched = 0, stale = false;
const rate = [];

function say(row) {
  if (row.length === 3) return row[2];
  const [, way, axis, first, count, add, sign] = row, freq = state ? state.freq[way >> 1] : 72e6;
  const mm = number(count * STEP[axis] * (sign || 1), 3), ms = (first * count + add * count * (count - 1) / 2) / freq * 1000;
  return `${AXES[axis]} ${sign > 0 ? '+' : ''}${mm} mm in ${number(ms, 2)} ms: ${count} ${count === 1 ? 'step' : 'steps'}, first after ${first} ticks`
    + (add ? `, then ${Math.abs(add)} ${add < 0 ? 'shorter' : 'longer'} each` : '');
}
function fits(row) {
  const text = `${WAYS[row[1]]} ${say(row)}`.toLowerCase();
  return words.every(word => word[0] === '-' && word[1] ? !text.includes(word.slice(1)) : text.includes(word));
}

function keep([first, start, list]) {
  if (next && first > next) list.unshift([0, EVENT, `${number(first - next)} commands are missing here, the connection to this page was lost`]);
  else list.splice(0, next - first);            // after a lost connection, some come twice
  next = first + (first > next && next ? list.length - 1 : list.length + Math.max(0, next - first));
  for (const row of list) {
    row[0] += start; log.push(row);
    if (row.length === 3) load += row[2].length;
    if (words.length && fits(row)) found.push(row);
  }
  rate.push([performance.now(), list.length]);
  // While someone is reading older ones, they may stay a bit longer
  const slack = following ? 1.1 : 1.5;
  if (log.length > MOST * slack || load > HEAVIEST * slack) {
    let cut = Math.max(0, log.length - MOST), weight = 0;
    for (let i = 0; i < cut || load - weight > HEAVIEST; i++) { if (log[i].length === 3) weight += log[i][2].length; cut = Math.max(cut, i + 1); }
    load -= weight;
    log = log.slice(cut);
    if (words.length) {
      const from = log.length ? found.findIndex(row => row[0] >= log[0][0]) : -1;
      cut = from < 0 ? found.length : from;
      found = found.slice(cut);
    }
    if (!following) scroll.scrollTop -= cut * ROW;
  }
  stale = true;
}

function drawLog() {
  const list = words.length ? found : log, high = scroll.clientHeight, height = `${list.length * ROW + 8}px`;
  if (rows.style.height !== height) rows.style.height = height;
  if (following) scroll.scrollTop = list.length * ROW + 8 - high;
  const first = clamp(Math.floor(scroll.scrollTop / ROW) - 3, 0, list.length), n = Math.min(list.length - first, Math.ceil(high / ROW) + 6);
  while (rows.children.length < n) {
    const row = document.createElement('div');
    row.append(...[0, 1, 2].map(() => document.createElement('span')));
    rows.append(row);
  }
  [...rows.children].forEach((node, i) => {
    node.hidden = i >= n;
    if (i >= n) return;
    const row = list[first + i], text = say(row);
    node.style.transform = `translateY(${(first + i) * ROW + 4}px)`;
    const kind = row[1] === EVENT ? 'event' : row[1] & 1 ? 'from' : '';
    if (node.className !== kind) node.className = kind;
    put(node.children[0], clock(row[0])); put(node.children[1], WAYS[row[1]]); put(node.children[2], text);
    const long = text.length > 100 ? text : '';
    if (node.title !== long) node.title = long;
  });
}
function follow(on) {
  following = on;
  put($('pause'), on ? 'Pause' : 'Go to newest');
  stale = true;
}

scroll.addEventListener('scroll', () => {
  if (!following && performance.now() - touched < 2000 && scroll.scrollTop + scroll.clientHeight > scroll.scrollHeight - ROW) follow(true);
  stale = true;
});
scroll.addEventListener('wheel', e => { touched = performance.now(); if (e.deltaY < 0 && following) follow(false); }, { passive: true });
scroll.addEventListener('touchstart', () => { touched = Infinity; if (following) follow(false); }, { passive: true });
scroll.addEventListener('touchend', () => { touched = performance.now(); });
scroll.addEventListener('pointerdown', e => {         // on the scroll bar
  if (e.offsetX < scroll.clientWidth || e.target !== scroll) return;
  touched = Infinity;
  if (following) follow(false);
  addEventListener('pointerup', () => { touched = performance.now(); }, { once: true });
});
scroll.addEventListener('keydown', e => {
  touched = performance.now();
  if (['ArrowUp', 'PageUp', 'Home'].includes(e.key) && following) follow(false);
});
$('pause').onclick = () => follow(!following);
$('filter').oninput = () => {
  clearTimeout(fits.timer);
  fits.timer = setTimeout(() => {
    words = $('filter').value.toLowerCase().split(/\s+/).filter(Boolean);
    found = words.length ? log.filter(fits) : [];
    follow(true);
  }, 150);
};
$('save').onclick = () => {
  const day = ms => new Date(ms).toLocaleDateString('sv');
  const text = (words.length ? found : log).map(row => `${day(row[0])} ${clock(row[0])}\t${WAYS[row[1]]}\t${say(row)}\n`);
  download('klipper-commands.txt', text.join(''));
};
function download(name, ...parts) {
  const link = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob(parts)), download: name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}
setInterval(() => {
  const now = performance.now();
  while (rate.length && rate[0][0] < now - 3000) rate.shift();
  const all = number(log.length), many = rate.reduce((sum, [, n]) => sum + n, 0) / 3;
  put($('amount'), !log.length ? '' : words.length ? `${number(found.length)} of ${all}` : `${all} here, ${number(many)} per second`);
}, 500);

// The bar between map and list
function split(height) {
  const main = $('split').parentElement;
  const px = height === null ? null : Math.round(clamp(height, 90, main.clientHeight - 214));
  main.style.setProperty('--list', px === null ? '36%' : `${px}px`);
  remember({ list: px });
  stale = true;
}
$('split').addEventListener('pointerdown', e => { $('split').setPointerCapture(e.pointerId); e.preventDefault(); $('split').focus({ focusVisible: false }); });
$('split').addEventListener('pointermove', e => {
  if ($('split').hasPointerCapture(e.pointerId)) split($('split').parentElement.getBoundingClientRect().bottom - e.clientY - 7);
});
$('split').addEventListener('dblclick', () => split(null));
$('split').addEventListener('keydown', e => {
  const by = { ArrowUp: 24, ArrowDown: -24 }[e.key];
  if (by) { e.preventDefault(); split($('commands').offsetHeight + by); }
});
if (saved.list) $('split').parentElement.style.setProperty('--list', `min(${saved.list}px, 100% - 214px)`);

// ---------------------------------------------------------- The statistics

// An entry: time, round trip (median, slowest), bytes to and from the printer, reserve, commands,
// motor steps, speed, flow, sent again, missed, damaged, longest silence
const PERIODS = [{ step: 1, most: 600 }, { step: 10, most: 720 }, { step: 120, most: 720 }];
const COLUMNS = ['time', 'round trip median ms', 'round trip slowest ms', 'bytes per second to printer', 'bytes per second from printer',
  'reserve ms', 'commands per second', 'motor steps per second', 'speed mm/s', 'flow mm3/s', 'sent again', 'packets missed', 'messages damaged', 'longest silence ms'];
const FIRST = '#338ced', SECOND = '#e76624';

// What the caption says about a whole period
const mean = v => v.reduce((a, b) => a + b, 0) / v.length;
const sum = v => v.reduce((a, b) => a + b, 0);
const most = v => v.reduce((a, b) => Math.max(a, b));
const lowest = v => v.reduce((a, b) => Math.min(a, b));
const median = v => [...v].sort((a, b) => a - b)[v.length >> 1];
const active = v => { const some = v.filter(n => n > 0); return some.length ? mean(some) : 0; };

// Series: name of one entry, its place in it, colour, name and function for the whole period
const CHARTS = [
  { place: 'network', title: 'Round trip', unit: 'ms', digits: 1, least: 6, cut: true, limit: 5,
    about: 'Time until the printer confirms a message. It should stay below 5\u00a0ms.',
    series: [['median', 1, FIRST, 'median', median], ['slowest', 2, SECOND, 'slowest', most]] },
  { place: 'network', title: 'All round trips', unit: '%', digits: 1, least: 100, kind: 'classes',
    about: 'Share of all messages since listening began, by their round trip in\u00a0ms.', series: [['', 1, FIRST]] },
  { place: 'network', title: 'Reserve', unit: 'ms', digits: 0, least: 500, none: 'Known after the next homing',
    about: 'How long it could go on printing if nothing more arrived. At\u00a00 it stops.',
    series: [['lowest', 5, FIRST, 'lowest', lowest]] },
  { place: 'network', title: 'Silence of the printer', unit: 'ms', digits: 0, least: 500, cut: true,
    about: 'It sends temperatures every 300\u00a0ms. A longer silence is an interruption.',
    series: [['', 13, FIRST, 'longest', most]] },
  { place: 'network', title: 'Data', unit: 'kB/s', digits: 1, least: 5, scale: 0.001,
    about: 'All packets to the printer and from it.',
    series: [['sent', 3, FIRST, 'sent', mean], ['received', 4, SECOND, 'received', mean]] },
  { place: 'network', title: 'Losses', unit: '', digits: 0, least: 5,
    about: 'Messages that had to be sent again, and packets that were missed here.',
    series: [['sent again', 10, FIRST, 'sent again', sum], ['missed', 11, SECOND, 'missed', sum]] },
  { place: 'print', title: 'Speed', unit: 'mm/s', digits: 0, least: 50,
    about: 'Way of the nozzle per second, with travel moves.', series: [['', 8, FIRST, 'while moving', active]] },
  { place: 'print', title: 'Flow', unit: 'mm³/s', digits: 1, least: 5,
    about: 'Filament that comes out per second.', series: [['', 9, FIRST, 'while printing', active]] },
  { place: 'print', title: 'Commands', unit: 'per second', digits: 0, least: 100,
    about: 'What Klipper sends to both controllers.', series: [['', 6, FIRST, 'on average', mean]] },
  { place: 'print', title: 'Time per layer', unit: 's', digits: 1, least: 5, kind: 'layers', none: 'No finished layer yet',
    about: 'Finished layers of this print, the last 300 at most.', series: [['', 1, FIRST, 'on average', mean]] }
];
const EDGES = [0.5, 1, 2, 3, 5, 10, 20, 50, 100];       // ms, the classes of the round trips
let history_ = [[], [], []], layers = [], trips = [], numbersStale = false, pointed = null;
let period = PERIODS[saved.period] ? saved.period : 0;

for (const chart of CHARTS) {
  const figure = document.createElement('figure'), caption = document.createElement('figcaption');
  const title = Object.assign(document.createElement('b'), { textContent: chart.title }), values = document.createElement('div');
  chart.canvas = document.createElement('canvas');
  chart.canvas.setAttribute('role', 'img');
  chart.canvas.setAttribute('aria-label', chart.title);
  chart.nodes = chart.series.map(([, , colour]) => {
    const node = document.createElement('span'), key = document.createElement('i'), name = document.createElement('em'), value = document.createElement('strong');
    key.style.background = colour;
    node.append(...chart.series.length > 1 ? [key] : [], name, value);
    values.append(node);
    return { all: node, name, value };
  });
  caption.append(title, values, Object.assign(document.createElement('p'), { textContent: chart.about }));
  figure.append(caption, chart.canvas);
  if (chart.kind === 'layers') figure.className = 'broad';
  $(chart.place).append(figure);
  const point = e => {
    const r = chart.canvas.getBoundingClientRect(), part = (e.clientX - r.left - chart.left) / (r.width - chart.left - 4);
    pointed = part < -0.02 || !chart.span ? null : { kind: chart.kind, at: chart.span[0] + clamp(part, 0, 0.9999) * (chart.span[1] - chart.span[0]) };
    numbersStale = true;
  };
  chart.canvas.addEventListener('pointermove', point);
  chart.canvas.addEventListener('pointerdown', point);
  chart.canvas.addEventListener('pointerleave', () => { pointed = null; numbersStale = true; });
}

function round(v) {         // up to a number that is easy to read
  const power = 10 ** Math.floor(Math.log10(v));
  return [1, 2, 2.5, 5, 10].find(k => k * power >= v * 0.999) * power;
}

function numbersOf(kind) {
  if (kind === 'layers') return layers;
  if (kind !== 'classes') return history_[period];
  const all = sum(trips);
  return all ? trips.map((n, i) => [i, n / all * 100, n]) : [];
}

function drawChart(chart) {
  const { canvas, series, kind, unit, digits, scale = 1 } = chart, c = canvas.getContext('2d'), d = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== Math.round(w * d) || canvas.height !== Math.round(h * d)) { canvas.width = Math.round(w * d); canvas.height = Math.round(h * d); }
  c.setTransform(d, 0, 0, d, 0, 0);
  c.clearRect(0, 0, w, h);

  const step = kind ? 1 : PERIODS[period].step, data = numbersOf(kind);
  const columns = series.map(([, i]) => data.map(e => e[i]).filter(v => v !== null).map(v => v * scale)), values = columns.flat();
  let top = Math.max(chart.least, values.length ? most(values) : 0);
  if (chart.cut && values.length > 20) {            // a single spike should not press everything else flat
    top = Math.max(chart.least, Math.min(top, [...values].sort((a, b) => a - b)[Math.floor(values.length * 0.97)] * 2));
  }
  top = round(top);

  // The scale at the left, the lines across
  c.font = '11.5px ' + getComputedStyle(document.body).fontFamily;
  c.textBaseline = 'middle'; c.lineWidth = 1;
  const label = v => number(v, v % 1 ? 1 : 0);
  const left = chart.left = Math.max(38, c.measureText(label(top)).width + 9), low = h - 19, high = 8;
  // Time ends at the right edge, layers begin at the left one. No bar gets wider than 24 pixels
  let begin = data.length ? data[0][0] : 0, last = data.length ? data[data.length - 1][0] + step : 1;
  if (!kind) begin = Math.min(begin, last - 60 * step);
  if (kind === 'layers') last = Math.max(last, begin + Math.floor((w - left - 4) / 26));
  const px = t => left + (t - begin) / (last - begin) * (w - left - 4), py = v => low - Math.min(1, v / top) * (low - high);
  for (const part of values.length ? [0, 0.5, 1] : [0]) {
    const y = Math.round(py(top * part)) + 0.5;
    c.strokeStyle = part ? '#262d37' : '#414b59';
    c.beginPath(); c.moveTo(left, y); c.lineTo(w, y); c.stroke();
    c.fillStyle = '#9ba4b1'; c.textAlign = 'right'; c.fillText(label(top * part), left - 6, y);
  }
  c.textAlign = 'center';
  chart.span = values.length ? [begin, last] : null;
  if (!values.length) {
    c.fillText(chart.none || 'No numbers yet', (left + w) / 2, (low + high) / 2);
    chart.nodes.forEach(node => { node.all.hidden = true; });
    return;
  }

  // The scale below, with as many numbers as fit
  if (kind === 'classes') EDGES.forEach((edge, i) => c.fillText(edge, px(i + 1), h - 8));
  else {
    const gap = (kind ? [1, 2, 5, 10, 20, 50, 100] : [15, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, 10800, 21600]).find(v => v / (last - begin) * (w - left) > (kind ? 30 : v < 60 ? 62 : 44)) || 1e9;
    const zone = kind ? 0 : new Date().getTimezoneOffset() * 60;
    for (let t = Math.ceil((begin - zone) / gap) * gap + zone; t < last; t += gap) {
      const x = px(kind ? t + 0.5 : t), name = kind ? t || '' : clock(t * 1000).slice(0, gap < 60 ? 8 : 5), half = c.measureText(name).width / 2;
      if (x - half > left - 9 && x + half <= w) c.fillText(name, x, h - 8);
    }
  }

  // The numbers
  const mine = pointed && pointed.kind === kind;
  const chosen = mine && data.reduce((best, e) => Math.abs(e[0] + step / 2 - pointed.at) < Math.abs(best[0] + step / 2 - pointed.at) ? e : best);
  for (const [, i, colour] of [...series].reverse()) {
    c.strokeStyle = c.fillStyle = colour;
    if (kind) {
      const slot = (w - left - 4) / (last - begin), wide = slot < 6 ? slot + 0.2 : slot - 2, corner = slot < 6 ? 0 : 3;
      for (const e of data) {
        const y = py(e[i]);
        c.globalAlpha = mine && e !== chosen ? 0.45 : 1;
        c.beginPath(); c.roundRect(px(e[0]) + (slot < 6 ? 0 : 1), y, wide, low - y, [corner, corner, 0, 0]); c.fill();
      }
      c.globalAlpha = 1;
      continue;
    }
    c.lineWidth = 1.7; c.lineJoin = 'round';
    c.beginPath();
    let before = null;
    for (const e of data) {
      if (e[i] === null) { before = null; continue; }
      const x = px(e[0] + step / 2), y = py(e[i] * scale);
      if (before !== null && e[0] - before < step * 1.5) c.lineTo(x, y); else { c.moveTo(x - 0.8, y); c.lineTo(x, y); }
      before = e[0];
    }
    c.stroke();
    for (const e of data) if (e[i] * scale > top) {         // more than fits: an arrow upwards
      const x = px(e[0] + step / 2); c.beginPath(); c.moveTo(x - 4, high + 4); c.lineTo(x + 4, high + 4); c.lineTo(x, high - 4); c.fill();
    }
  }
  if (chart.limit) {
    const y = Math.round(py(chart.limit)) + 0.5;
    c.strokeStyle = '#d5dae1'; c.lineWidth = 1; c.setLineDash([3, 5]); c.beginPath(); c.moveTo(left, y); c.lineTo(w, y); c.stroke(); c.setLineDash([]);
    if (Math.abs(y - py(top / 2)) > 13 && low - y > 13) { c.fillStyle = '#d5dae1'; c.textAlign = 'right'; c.fillText(chart.limit, left - 6, y); }
  }
  if (mine) {
    const x = px(chosen[0] + step / 2), n = chosen[0], edge = EDGES[n];
    const name = kind === 'classes' ? n === 0 ? `below ${edge} ms` : edge ? `${EDGES[n - 1]} to ${edge} ms` : `above ${EDGES[n - 1]} ms`
      : kind ? `layer ${n}: ${metres(chosen[2])}` : clock(n * 1000).slice(0, 8);
    const wide = c.measureText(name).width + 14, from = clamp(x - wide / 2, left, w - wide);
    c.fillStyle = '#39424f'; c.beginPath(); c.roundRect(from, h - 17, wide, 17, 4); c.fill();
    c.fillStyle = '#f0f2f5'; c.textAlign = 'center'; c.fillText(name, from + wide / 2, h - 8);
  }
  if (mine && !kind) {
    const x = px(chosen[0] + step / 2);
    c.strokeStyle = '#7d8796'; c.lineWidth = 1; c.beginPath(); c.moveTo(x, high); c.lineTo(x, low); c.stroke();
    for (const [, i, colour] of series) if (chosen[i] !== null) {
      c.beginPath(); c.arc(x, py(chosen[i] * scale), 4, 0, 7); c.fillStyle = colour; c.fill(); c.lineWidth = 2; c.strokeStyle = '#1a1f26'; c.stroke();
    }
  }

  // The caption: what is under the pointer, or the whole period
  const say = (k, name, v) => { chart.nodes[k].all.hidden = false; put(chart.nodes[k].name, name); put(chart.nodes[k].value, v); };
  if (kind === 'classes') {
    if (chosen) say(0, `${number(chosen[2])} messages`, chosen[2] && chosen[1] < 0.1 ? '< 0.1 %' : `${number(chosen[1], 1)} %`);
    else say(0, 'below 5 ms', `${number(Math.floor(sum(data.slice(0, 5).map(e => e[1])) * 10 + 1e-6) / 10, 1)} %`);
    return;
  }
  series.forEach(([name, i, , overall, whole], k) => {
    const v = chosen ? chosen[i] === null ? null : chosen[i] * scale : columns[k].length ? whole(columns[k]) : null;
    say(k, chosen ? name : overall, v === null ? '–' : `${number(v, digits)}${unit && k === series.length - 1 ? ` ${unit}` : ''}`);
  });
}

function drawNumbers() {
  [...$('ranges').children].forEach((node, i) => node.setAttribute('aria-pressed', i === period));
  CHARTS.forEach(drawChart);
}

const metres = mm => mm < 1000 ? `${number(mm)} mm` : mm < 1e6 ? `${number(mm / 1000, mm < 1e5 ? 2 : 1)} m` : `${number(mm / 1e6, 2)} km`;
const bytes = n => n < 1e6 ? `${number(n / 1000)} kB` : n < 1e9 ? `${number(n / 1e6, 1)} MB` : `${number(n / 1e9, 2)} GB`;
function lasting(seconds) {
  const s = Math.max(0, Math.round(seconds)), parts = [[Math.floor(s / 86400), 'd'], [Math.floor(s / 3600) % 24, 'h'], [Math.floor(s / 60) % 60, 'min'], [s % 60, 's']];
  const from = parts.findIndex(([n]) => n);
  return from < 0 ? '0 s' : parts.slice(from, from + 2).filter(([n]) => n).map(([n, name]) => `${n} ${name}`).join(' ');
}
function fill(id, rows) {
  const body = $(id).tBodies[0];
  while (body.rows.length > rows.length) body.deleteRow(-1);
  rows.forEach((cells, i) => {
    const row = body.rows[i] || body.insertRow();
    cells.forEach((text, k) => {
      if (!row.children[k]) row.append(document.createElement(k ? 'td' : 'th'));
      put(row.children[k], text);
    });
  });
}
let trafficBefore = null;
function showTotals({ job, all, motors, traffic, trips: classes }) {
  const both = make => [make(job), make(all)];
  fill('work', [
    ['Printed', ...both(t => metres(t[0]))],
    ['Travelled without printing', ...both(t => metres(t[1]))],
    ['Time printing', ...both(t => lasting(t[2]))],
    ['Time travelling', ...both(t => lasting(t[3]))],
    ['Time standing still in between', ...both(t => lasting(t[4]))],
    ['Filament', ...both(t => metres(Math.max(0, t[5])))],
    ['Weight, if it is PLA', ...both(t => `${number(Math.max(0, t[5]) * 2.405 * 0.00124, 1)} g`)],
    ['Retractions', ...both(t => number(t[6]))],
    ['Finished layers', ...both(t => number(t[7]))],
    ['Fastest line', ...both(t => `${number(t[8])} mm/s`)]
  ]);
  fill('turns', AXES.map(axis => [MOTORS[axis], number(motors[axis][0]), metres(motors[axis][1])]));
  const at = performance.now(), before = trafficBefore;
  trafficBefore = { at, traffic };
  fill('traffic', Object.entries(traffic).map(([name, now]) => {
    const [times, since, toPackets, toBytes, toMessages, packets, size, messages] = now, old = before && before.traffic[name];
    const rate = old ? Math.max(0, toBytes + size - old[3] - old[6]) / (at - before.at) : 0;
    return [name, lasting(since), times === 1 ? 'once' : `${number(times)} times`, number(toMessages + messages),
      number(toPackets + packets), bytes(toBytes), bytes(size), `${number(rate, 1)} kB/s`];
  }));
  $('traffic').parentElement.hidden = !Object.keys(traffic).length;
  trips = classes;
  numbersStale = true;
}

function setView(stats) {
  $('stats').hidden = !stats;
  $('stats').parentElement.classList.toggle('numbers', stats);
  for (const part of ['stage', 'split', 'commands']) $(part).hidden = stats;
  $('to-map').setAttribute('aria-pressed', !stats); $('to-stats').setAttribute('aria-pressed', stats);
  numbersStale = dirty = true;
}
$('to-map').onclick = () => { setView(false); remember({ view_: 'map' }); };
$('to-stats').onclick = () => { setView(true); remember({ view_: 'stats' }); };
[...$('ranges').children].forEach((node, i) => { node.onclick = () => { period = i; pointed = null; numbersStale = true; remember({ period }); }; });
$('csv').onclick = () => {
  const lines = history_[period].map(e => [new Date(e[0] * 1000).toISOString(), ...e.slice(1).map(v => v ?? '')].join());
  download('klipper-statistics.csv', [COLUMNS.join(), ...lines, ''].join('\n'));
};
new ResizeObserver(() => { numbersStale = true; }).observe($('stats'));

// --------------------------------------------------------------- The stream

function receive(message) {
  if (message.session) {
    if (message.session !== session) { log = []; found = []; next = load = 0; }
    reset(message.session);
  }
  if (message.path) add(message.path);
  if (message.log) keep(message.log);
  if (message.state) { status_ = message.status; show(message.state); }
  if (message.history) { history_ = message.history; numbersStale = true; }
  for (const [ring, entry] of message.entries || []) {
    const known = history_[ring], last = known[known.length - 1];
    if (last && entry[0] <= last[0]) continue;
    known.push(entry);
    if (known.length > PERIODS[ring].most) known.shift();
    if (ring === period) numbersStale = true;
  }
  if (message.layers) { layers = message.layers; numbersStale = true; }
  if (message.totals) showTotals(message.totals);
}

const EXPLAIN = {
  'Reconnecting': 'The script behind this page does not answer. It goes on by itself once the script runs again.',
  'This device may not see this page': 'Allow its address where the access to this server is set up.',
  'This page is open too often': 'Close it somewhere else, then it goes on here by itself.'
};
async function listen() {
  for (let wait = 500; ; wait = Math.min(wait * 1.6, 8000)) {
    let problem = 'Reconnecting';
    const abort = new AbortController();
    let timer;
    const alive = () => { clearTimeout(timer); timer = setTimeout(() => abort.abort(), 15000); };
    try {
      alive();
      const reply = await fetch('stream', { cache: 'no-store', signal: abort.signal });
      if (reply.status === 401 || reply.status === 403) problem = 'This device may not see this page';
      if (reply.status === 429) problem = 'This page is open too often';
      if (!reply.ok) throw new Error(reply.status);
      const reader = reply.body.pipeThrough(new TextDecoderStream()).getReader();
      for (let rest = '', part; !(part = await reader.read()).done;) {
        alive();
        const from = Math.max(0, rest.length - 1);
        rest += part.value;
        for (let stop = rest.indexOf('\n\n', from); stop >= 0; stop = rest.indexOf('\n\n')) {
          const block = rest.slice(0, stop);
          rest = rest.slice(stop + 2);
          if (block.startsWith('data: ')) { receive(JSON.parse(block.slice(6))); wait = 500; }
        }
      }
    } catch (error) { if (error instanceof SyntaxError || error instanceof TypeError && problem !== 'Reconnecting') console.error(error); }
    clearTimeout(timer);
    setStatus(problem, 'bad');
    if (!T.length) { put($('empty').firstElementChild, problem); put($('empty').lastElementChild, EXPLAIN[problem]); }
    await new Promise(done => setTimeout(done, wait));
  }
}
setMode('fit');
setView(location.hash ? location.hash === '#statistics' : saved.view_ === 'stats');
showPlace(null);
listen();
requestAnimationFrame(frame);
</script>
</body>
</html>
"""


# --------------------------------------------------------------------- Main

def find_interface():
    with open("/proc/net/route") as f:
        routes = [line.split() for line in f][1:]
    for route in routes:
        if route[1] == "00000000":
            return route[0]
    sys.exit("No default route, so please name the network card, for example -i ens18")


class Playback:
    """Plays a recording at the speed at which it was made."""

    def __init__(self):
        self.shift = None

    def wait(self, when):
        if self.shift is None:
            self.shift = time.time() - when
        wait = when + self.shift - time.time()
        if wait > 3:                            # do not sit through long pauses
            self.shift -= wait - 3
            wait = 3
        time.sleep(max(0, wait))

    def clock(self):
        return 0.0 if self.shift is None else time.time() - self.shift


def limit_memory():
    """Whoever asks for more gets a MemoryError. tcpdump is running already and not affected."""
    threading.stack_size(1 << 20)
    most = resource.getrlimit(resource.RLIMIT_DATA)[1]
    if most == resource.RLIM_INFINITY or most > MEMORY_LIMIT << 20:
        most = MEMORY_LIMIT << 20
    resource.setrlimit(resource.RLIMIT_DATA, (most, most))


def drop_root():
    """Only tcpdump needs root. The web server goes on as the user who called sudo."""
    uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
    if os.geteuid() == 0 and uid and gid and uid != "0":
        os.setgroups([])
        os.setgid(int(gid))
        os.setuid(int(uid))


def main():
    parser = argparse.ArgumentParser(description="Shows live in the browser what Klipper sends to the printer.")
    parser.add_argument("--host", help="address of the printer, if there are several (default: any)")
    parser.add_argument("-i", "--interface", help="network card (default: the one of the default route)")
    parser.add_argument("--port", type=int, default=8099, help="port of the web page (default: %(default)s)")
    parser.add_argument("--bind", default="0.0.0.0",
                        help="address of the web page, 127.0.0.1 = only this computer (default: all)")
    parser.add_argument("--data", metavar="FOLDER",
                        help="where to keep the command dictionary (default: beside the script)")
    parser.add_argument("--read", metavar="FILE", help="play back a pcap file instead of listening live")
    args = parser.parse_args()

    cache = os.path.join(args.data or os.path.dirname(os.path.abspath(__file__)), "kobra_live_dictionary.json")
    old = os.path.join(os.path.dirname(cache), "kobra_live_verzeichnis.json")
    if os.path.exists(old) and not os.path.exists(cache):
        os.rename(old, cache)                   # name in the first version of this script
    decoder = Decoder(cache)
    sniffer, hub = Sniffer(decoder), Hub(decoder)
    try:
        server = ThreadingHTTPServer((args.bind, args.port), handler(hub))
    except OSError as err:
        sys.exit(f"Cannot use port {args.port}: {err.strerror}. Choose another one with --port.")
    server.daemon_threads = True

    dump = playback = None
    if args.read:
        stream, playback = open(args.read, "rb"), Playback()
    else:
        if not shutil.which("tcpdump"):
            sys.exit("tcpdump is missing: sudo apt install tcpdump")
        if os.geteuid():
            print("Not root, so this only works if tcpdump may listen anyway. Otherwise: sudo python3 "
                  + " ".join(sys.argv), flush=True)
        card = args.interface or find_interface()
        # Without sudo, for example in a container, there may be no right to change the user
        keep = [] if os.environ.get("SUDO_UID") else ["-Z", "root"]
        dump = subprocess.Popen(
            ["tcpdump", "-i", card, "-nn", "-s", "0", "-U", "--immediate-mode", "-B", "8192", *keep, "-w", "-",
             f"tcp and ({' or '.join(f'port {port}' for port in NAMES)})"
             + (f" and host {args.host}" if args.host else "")],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stream = dump.stdout
    drop_root()
    limit_memory()
    clock = playback.clock if playback else time.time

    def ticker():
        count = 0
        while True:
            time.sleep(0.1)
            count += 1
            for work in (lambda: decoder.advance(clock()), lambda: hub.tick(count)):
                try:
                    work()
                except MemoryError:
                    decoder.forget()
                except Exception as err:        # the page should survive an error
                    print("Error:", repr(err), file=sys.stderr)

    def errors():
        for line in dump.stderr:
            print("tcpdump:", line.decode(errors="replace").strip(), flush=True)

    threading.Thread(target=ticker, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if dump:
        threading.Thread(target=errors, daemon=True).start()
    shown = args.bind if args.bind != "0.0.0.0" else "ADDRESS-OF-THIS-COMPUTER"
    print(f"Page: http://{shown}:{args.port}   Stop with Ctrl+C", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        sniffer.pcap(stream, playback.wait if playback else None)
        if dump:
            hub.status = "tcpdump stopped"
            time.sleep(0.5)
            sys.exit("tcpdump stopped, see its message above.")
        time.sleep(1)
        decoder.advance(clock(), final=True)
        hub.status = "ended"
        print("End of the recording, the page stays up.", flush=True)
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        print()
    finally:
        if dump and dump.poll() is None:
            try:
                dump.terminate()
            except PermissionError:             # root is already gone
                pass                            # tcpdump ends with the next packet


if __name__ == "__main__":
    main()
