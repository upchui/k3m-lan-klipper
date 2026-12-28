"""The ACE 2 Pro: up to two boxes on one RS-485 bus, behind Anycubic's USB adapter.

The spools and motors are the ones of ace.Box. Here is what the second generation does in
another way: protobuf in frames, addresses, preloading, two kinds of assist.

The messages are the ones that Anycubic's own GoKlipper has (package ace_com in gklib 2.5.3.4).
How a box behaves was measured and read from its firmware 1.1.31 by
https://github.com/Simon-CR/ace2-pro-firmware-research (docs 05, 07 and 08). When it has which
address was measured with several boxes on one line for https://github.com/decay71/multiACE
(klipper/extras/ace_bus_v2.py). The way of the filament is an assumption, as in ace.py.

A frame, in both directions: ff aa, address, number (2), command, size, protobuf, CRC (2), fe.
An answer has bit 7 of the address set.
"""
import asyncio
import random
import struct

from ace import SPOOL, UsbDevice, crc16_mcrf4xx

BAUD = 230400
UNITS = (0x0036002f, 0x32335116, 0x37363438), (0x00410024, 0x32335116, 0x37363438)   # made up
VERSION, BOOT_VERSION = "V1.1.31", "V1.0.2"
DISCOVER, ASSIGN, VERSION_OF_BOOT, STATUS, INFO, MOVE, STOP, SPEED, DRY = 0, 1, 5, 6, 7, 8, 9, 10, 11
DRY_TEMP, FILAMENT, RFID, FEED_CHECK, TEMPS, IDENTIFY, KEYS, FEED_INFO = 12, 13, 14, 19, 64, 68, 73, 76
SUCCESS, PARAM_ERROR, FORBIDDEN, UNSUPPORTED = 0, 1, 2, 400
FEED, ROLLBACK, ASSIST, ROLLBACK_ASSIST = range(4)     # modes of MOVE. A slot's state is one more
PRELOADING = 5
PARKED = 400            # mm: a new spool is pulled in this far by the box itself
PRELOAD_SPEED = 50      # mm/s
FORGETS = 3.5           # seconds without a request until a box gives its address up
DELAY, BACK_OFF = .005, .04     # seconds until an answer, and at most until the one to DISCOVER


def varint(value):
    value &= (1 << 64) - 1
    data = b""
    while value > 0x7f:
        data, value = data + bytes((value & 0x7f | 0x80,)), value >> 7
    return data + bytes((value,))


def message(*fields):
    """From values for the fields 1, 2, ... Lists are repeated fields. Zeros are left out, as
    protobuf does it, but not in a list."""
    data = b""
    for number, value in enumerate(fields, 1):
        for one in value if isinstance(value, list) else [value] if value else []:
            if isinstance(one, float):
                data += varint(number << 3 | 5) + struct.pack("<f", one)
            elif isinstance(one, (str, bytes)):
                one = one.encode() if isinstance(one, str) else one
                data += varint(number << 3 | 2) + varint(len(one)) + one
            else:
                data += varint(number << 3) + varint(int(one))
    return data


def numbers(data, count):
    """The fields 1 to count of a request: they are all numbers."""
    values, position = [0] * count, 0

    def read():
        nonlocal position
        value = shift = 0
        while True:
            byte = data[position]
            position += 1
            value |= (byte & 0x7f) << shift
            shift += 7
            if not byte & 0x80:
                return value
    while position < len(data):
        tag = read()
        if tag & 7:
            raise ValueError("not a number")
        value = read()
        if 1 <= tag >> 3 <= count:
            values[(tag >> 3) - 1] = value
    return values


def frame(address, number, command, payload):
    body = struct.pack("<BHBB", address, number, command, len(payload)) + payload
    return b"\xff\xaa" + body + struct.pack("<H", crc16_mcrf4xx(body)) + b"\xfe"


class Unit:
    """A Box as one of the second generation."""

    def __init__(self, box, uid):
        self.box, self.uid = box, uid
        self.address = 0        # until somebody assigns one, and again without requests
        self.asked = 0.0        # when the last request came
        self.mode = None        # of the assist, while there is one
        self.preloading = None  # slot
        self.pulled = 0.0       # when the extruder has last moved
        self.extruder = box.extruder
        self.moved = [0.0] * 4  # mm of the last move of each slot
        self.readers = [True, True]

    def tick(self):
        box, now = self.box, self.box.clock.now()
        if box.extruder != self.extruder:
            self.extruder, self.pulled = box.extruder, now
        if box.assist is None:
            self.mode = None
        if self.preloading is not None and (not box.move or box.move[0] != self.preloading):
            self.preloading = None
        if box.inserted is not None:
            # It does not wait for the printer, and an assist of another slot ends
            self.preloading, box.inserted, box.assist = box.inserted, None, None
            box.move = [self.preloading, 1, PARKED, PRELOAD_SPEED]

    def slot_state(self, index):
        box = self.box
        if index == self.preloading:
            return PRELOADING
        if box.move and box.move[0] == index:
            return (FEED if box.move[1] > 0 else ROLLBACK) + 1
        # While nothing pulls, the slot is "ready", although the assist goes on
        if box.assist == index and box.clock.now() - self.pulled < .5:
            return (self.mode or ASSIST) + 1
        return 0

    def known(self, index):
        slot = self.box.slots[index]
        return slot.chip and not slot.empty and self.readers[index // 2]

    def status(self):
        box, dryer = self.box, b""
        if box.dryer:
            left = max(0, int(box.dryer[2] - box.clock.now()))
            # Asked for in minutes, answered in seconds
            dryer = message(2 if box.temp > box.dryer[0] - 2 else 1, box.dryer[0], box.dryer[1] * 60, left)
        slots = [message(self.slot_state(i), 0 if slot.empty else 3 if i == self.preloading
                         else 2 if self.known(i) else 1) for i, slot in enumerate(box.slots)]
        busy = box.move or box.assist is not None
        return message(2 if busy else 1, dryer, round(box.temp), 38, *self.readers, box.assists, 0, slots)

    def filament(self, index):
        if index > 3:
            return message(index, 0, "", "", [], b"", b"", 0, 0, 0, 0, PARAM_ERROR)
        if not self.known(index):
            return message(index)
        info = self.box.filament_info(index)
        heat, bed = info["extruder_temp"], info["hotbed_temp"]
        return message(index, 1, info["sku"], info["type"],
                       [message(int.from_bytes(bytes(color))) for color in info["colors"]],
                       message(heat["min"], heat["max"], 50, 300), message(bed["min"], bed["max"]),
                       175, SPOOL // 1000, 0, round(self.box.slots[index].left / 1000))

    def move(self, index, speed, length, mode):
        box = self.box
        if index > 3 or speed > 100 or mode > 3:
            return PARAM_ERROR
        state = self.slot_state(index)
        assisting = box.assist == index and (self.mode or ASSIST)
        if box.slots[index].empty or box.move or state == PRELOADING:
            return FORBIDDEN
        if assisting is not False and not (mode, assisting) in ((FEED, ASSIST), (ROLLBACK, ROLLBACK_ASSIST)):
            return FORBIDDEN
        if mode in (ASSIST, ROLLBACK_ASSIST):       # speed and length do not count
            box.set_assist(index)
            self.mode = mode
        else:
            self.moved[index] = length * (1 if mode == FEED else -1)
            box.move = [index, 1 if mode == FEED else -1, float(length), float(speed)]
        return SUCCESS

    def stop(self, index):
        if index > 3:
            return PARAM_ERROR
        if self.box.move and self.box.move[0] == index:
            self.box.stop_move()
        if self.box.assist == index:
            self.box.set_assist(None)
        return SUCCESS

    def set_speed(self, index, speed):
        if index > 3 or speed > 100:
            return PARAM_ERROR
        self.box.set_speed(dict(speed=speed))
        return SUCCESS

    def dry(self, temp, minutes, _roll):
        self.box.set_dryer(dict(temp=temp, duration=minutes) if temp and minutes else None)
        return SUCCESS

    def set_reader(self, index, on):
        if index > 3:
            return PARAM_ERROR
        self.readers[index // 2] = bool(on)
        return SUCCESS

    def answer(self, address, command, payload):
        """Address and payload of the answer, or None: then it says nothing."""
        now = self.box.clock.now()
        if now - self.asked > FORGETS:
            self.address = 0
        if address != self.address:
            return None
        if address:
            self.asked = now
        if command == DISCOVER:
            return address, message(*self.uid)      # to 0: only the boxes without an address
        if command == ASSIGN:
            *uid, new = numbers(payload, 4)
            if tuple(uid) != self.uid:
                return None
            self.address, self.asked = new & 0x7f, now
            return address, message(SUCCESS)        # still from the old one
        self.box.tick()
        self.tick()
        actions = {MOVE: (self.move, 4), STOP: (self.stop, 1), SPEED: (self.set_speed, 2),
                   DRY: (self.dry, 3), RFID: (self.set_reader, 2),
                   DRY_TEMP: (lambda temp: SUCCESS, 1),
                   FEED_CHECK: (lambda check, error: SUCCESS if 3 <= error <= check < 255 else PARAM_ERROR, 2)}
        if command in (INFO, VERSION_OF_BOOT):
            result = message(VERSION, BOOT_VERSION)
        elif command == STATUS:
            result = self.status()
        elif command in (FILAMENT, IDENTIFY):
            result = self.filament(*numbers(payload, 1))
        elif command == TEMPS:
            result = message(0.0, 0.0, *[float(self.box.temp)] * 5)
        elif command == KEYS:
            result = message(sum(1 << 4 * i for i, slot in enumerate(self.box.slots) if not slot.empty))
        elif command == FEED_INFO:
            result = message([message(round(abs(mm) * 12.34855), round(abs(mm)), round(mm)) for mm in self.moved])
        elif command in actions:
            action, count = actions[command]
            result = message(action(*numbers(payload, count)))
        else:
            result = message(UNSUPPORTED)
        return address, result


class Adapter(UsbDevice):
    """USB to RS-485. The boxes share the line behind it: when two of them talk at the same
    time, nobody understands anything. It is a common chip, so it can also be there without
    any box."""
    VENDOR, PRODUCT, RELEASE = 0x1a86, 0x55d3, 0x0444
    TEXTS = None, "USB Single Serial", "5A2B000001"

    def __init__(self, *args):
        super().__init__(*args)
        self.units = []
        self.alone = False      # plugged in without a box
        self.received, self.talked = b"", False

    def connect(self, boxes):
        self.units = [Unit(box, uid) for box, uid in zip(boxes, UNITS)]

    def present(self):
        return [unit for unit in self.units if unit.box.generation == 2 and unit.box.plugged]

    def plugged(self):
        return self.alone or bool(self.present())

    def tick(self):
        for unit in self.units:
            if unit.box.generation == 2:
                unit.box.on_bus = self.on_bus and unit.box.plugged
                unit.tick()
            else:
                unit.address, unit.box.inserted = 0, None

    def arrived(self):
        self.received, self.talked = b"", False

    def handle(self, data):
        if self.baud() != BAUD:
            return      # noise for the boxes
        self.received += data
        while (start := self.received.find(b"\xff\xaa")) >= 0:
            if len(self.received) < start + 7:
                return
            end = start + 10 + self.received[start + 6]
            if len(self.received) < end:
                return
            request, self.received = self.received[start:end], self.received[end:]
            if crc16_mcrf4xx(request[2:-3]) == struct.unpack("<H", request[-3:-1])[0]:
                if not self.talked:
                    self.talked = True
                    self.log("the ACE 2 bus gets requests")
                self.request(request)

    def request(self, request):
        address, number, command = struct.unpack_from("<BHB", request, 2)
        answers = []
        for unit in self.present():
            try:
                reply = unit.answer(address, command, request[7:-3])
            except (ValueError, IndexError):
                reply = address, message(PARAM_ERROR)
            if reply:
                data = frame(0x80 | reply[0], number, command, reply[1])
                when = random.uniform(0, BACK_OFF) if command == DISCOVER else DELAY
                answers.append((when, when + len(data) * 10 / BAUD, data))
        answers.sort()
        if len(answers) == 2 and answers[1][0] < answers[0][1]:
            answers = [(answers[0][0], answers[1][1], bytes(random.randbytes(len(answers[0][2]))))]
        for _, end, data in answers:
            self.later(end, data)

    def later(self, seconds, data):
        asyncio.get_running_loop().call_later(seconds, self.answer, data)
