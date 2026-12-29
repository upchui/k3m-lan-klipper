"""The filament box, an ACE Pro of the first generation, as a USB device.

A second one can be plugged into the first, and their tubes meet in front of the same head.

Box is what it does: four spools, feeding, drying, the answers to its commands.
UsbDevice puts a serial port (CDC ACM) on the printer's USB bus with QEMU's usb-redir
protocol, AcePro is the one of this box. The second generation is in ace2.py.

The commands are from PROTOCOL.md in the ACEPRO repo, observed there on a real
box. The lengths of the tubes are assumptions. But they are below 2 m: GoKlipper
feeds with 25 mm/s and gives up after 80 s.
"""
import asyncio
import json
import struct

# Way of the filament, in mm from the box. Every slot has its own tube to a hub in
# front of the head: only there two filaments can meet. In the head it reaches the
# sensor first, then the gears of the extruder.
HEAD = 1600
HUB = HEAD - 80
GEARS = HEAD + 10
NOZZLE = HEAD + 60
# Only the Kobra 3 Max V2 has a knife here, see mcu/devices.c. Below it is the least that Anycubic's software
# flushes for a new colour, flush_volume_min: 107 mm3 are 44.5 mm of filament
KNIFE = NOZZLE - 44.5
SPOOL = 330000

IDLE_LIMIT = 3.0      # without a complete request it leaves the USB bus
AWAY = 0.6            # and comes back

SLOTS = (("PLA", (30, 30, 34)), ("PLA", (236, 236, 230)),
         ("PLA", (214, 60, 40)), ("PETG", (38, 110, 200)))


def crc16_mcrf4xx(data):
    crc = 0xffff
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ 0x8408 if crc & 1 else crc >> 1
    return crc


class Slot:
    def __init__(self, kind, color):
        self.kind, self.color, self.empty = kind, list(color), False
        self.chip = True        # that says what it is
        self.tip = 0.0          # where the filament ends
        self.whole = False      # it was in the nozzle, and nothing has cut it since
        self.left = SPOOL       # on the spool
        self.tail = 0.0         # where the other end is, once it has left the spool


class Box:
    def __init__(self, world, clock, boxes):
        """boxes: all at this printer. This one adds itself."""
        self.world, self.clock, self.boxes = world, clock, boxes
        boxes.append(self)
        self.slots = [Slot(*s) for s in SLOTS]
        self.generation, self.plugged = 1, True     # the cable, for the viewer and the tests
        self.on_bus = False     # whether the printer can talk to it
        self.inserted = None    # slot with a new spool, for ace2.py
        self.move = None        # [slot, direction, mm to go, mm/s]
        self.assist = None      # slot that follows the extruder
        self.assists = 0
        self.rfid = 1
        self.fan = 0
        self.temp = 25.0
        self.dryer = None       # [target, minutes, end]
        self.extruder = world.axis[4].pos
        self.last = self.clock.now()
        self.cuts = getattr(world, "cuts", None)    # None: this printer has no knife here
        self.uncut = 0          # how often filament was pulled off the nozzle in one piece

    # Filament

    def push(self, slot, mm):
        """Move the filament of a slot. Returns how far it got."""
        if mm > 0:
            blocked = any(s is not slot and s.tip > HUB >= s.tail for s in self.all_slots())
            mm = min(mm, max(0, HUB - slot.tip) if blocked else mm)
            if self.world.nozzle.temp < 170:  # cannot leave through a cold nozzle
                mm = min(mm, max(0, NOZZLE - slot.tip))
        else:
            mm = max(mm, -slot.tip)
            if self.cuts is not None and slot.whole:
                if self.world.nozzle.temp < 170:    # it is solid down to the nozzle and holds on there
                    mm = 0
                if slot.tip + mm <= KNIFE:
                    self.uncut, slot.whole = self.uncut + 1, False
        slot.tip += mm
        slot.left -= mm
        if slot.left < 0:       # the end comes off the spool and follows
            slot.tail, slot.left = slot.tail - slot.left, 0.0
        return mm

    def all_slots(self):
        return [slot for box in self.boxes for slot in box.slots]

    def restore(self, view):
        """The spools as they were, from view()."""
        for slot, was in zip(self.slots, view["slots"]):
            slot.kind, slot.color, slot.empty = was["type"], was["color"], was["empty"]
            slot.tip, slot.left = was["tip"], was["left"] * SPOOL
            slot.whole = slot.tip > NOZZLE - 20     # further than that nothing pulls it back in a print
            slot.chip, slot.tail = was.get("chip", True), was.get("tail", 0.0)
        self.generation, self.plugged = view.get("generation", 1), view["plugged"]

    def new_spool(self, index):
        slot = self.slots[index]
        slot.tip, slot.tail, slot.left, slot.empty, slot.whole = 0.0, 0.0, SPOOL, False, False
        self.inserted = index

    def load(self, index):
        """By hand: pull everything out, then push one filament (or none) to the nozzle."""
        chosen = None if index is None else self.slots[index]
        for slot in self.all_slots():
            slot.tip, slot.whole = NOZZLE if slot is chosen and not slot.empty else 0.0, False

    def tick(self):
        now, extruder = self.clock.now(), self.world.axis[4].pos
        dt, pulled = now - self.last, extruder - self.extruder
        self.last, self.extruder = now, extruder
        if self.cuts is not None and self.cuts != self.world.cuts:
            self.cuts = self.world.cuts
            for slot in self.slots:     # what is below stays in the hotend, until the next filament pushes it out
                slot.tip, slot.whole = min(slot.tip, KNIFE), False
        # The extruder moves what is between its gears. When it pulls, the box can help.
        for i, slot in enumerate(self.slots):
            if slot.tip >= GEARS or i == self.assist and slot.tip >= HEAD and pulled > 0:
                self.push(slot, pulled)
        if self.move:
            index, direction, left, speed = self.move
            step = min(left, speed * dt)
            self.push(self.slots[index], direction * step)
            self.move[2] -= step
            if self.move[2] <= 0:
                self.move = None
        for slot in self.slots:
            # What went through the nozzle is gone
            slot.whole = slot.whole or slot.tip >= NOZZLE
            slot.tip = min(slot.tip, NOZZLE)
            slot.empty = slot.empty or slot.left <= 0
            if slot.tail >= GEARS:  # nothing holds the last piece any more
                slot.tip, slot.tail, slot.whole = 0.0, 0.0, False
        loaded = next((s for s in self.all_slots() if s.tip >= HEAD > s.tail), None)
        self.world.filament = loaded is not None
        if loaded:
            self.world.color = int.from_bytes(bytes(loaded.color))
        target = 25.0
        if self.dryer:
            target = self.dryer[0]
            if now > self.dryer[2]:
                self.dryer = None
        self.temp += max(-0.05 * dt, min(0.2 * dt, target - self.temp))

    # Commands

    def slot_status(self, index):
        slot = self.slots[index]
        known = bool(self.rfid) and slot.chip and not slot.empty
        return dict(index=index, status="empty" if slot.empty else "ready",
                    sku="EMULATED-%d" % index if known else "", brand="AC" if known else "",
                    type=slot.kind if known else "", color=slot.color if known else [0, 0, 0],
                    rfid=2 if known else 0)

    def status(self):
        now = self.clock.now()
        dryer = dict(status="stop", target_temp=0, duration=0, remain_time=0)
        if self.dryer:
            dryer = dict(status="drying", target_temp=self.dryer[0], duration=self.dryer[1],
                         remain_time=max(0, int(self.dryer[2] - now)))
        action = "" if not self.move else "feeding" if self.move[1] > 0 else "unwinding"
        return dict(status="busy" if self.move else "ready", action=action,
                    temp=round(self.temp), enable_rfid=self.rfid, fan_speed=self.fan,
                    feed_assist_count=self.assists, cont_assist_time=0.0, dryer_status=dryer,
                    slots=[self.slot_status(i) for i in range(len(self.slots))])

    def start_move(self, params, direction):
        if self.slots[params["index"]].empty:
            return "FORBIDDEN"
        self.move = [params["index"], direction, float(params["length"]),
                     float(params.get("speed", 25))]

    def stop_move(self):
        self.move = None

    def set_speed(self, params):
        if self.move:
            self.move[3] = float(params["speed"])

    def set_assist(self, index):
        self.assist = index
        self.assists += index is not None

    def set_dryer(self, params):
        self.dryer = params and [params["temp"], params["duration"],
                                 self.clock.now() + params["duration"] * 60]
        self.fan = params.get("fan_speed", 7000) if params else 0

    def set_rfid(self, on):
        self.rfid = on

    def filament_info(self, index):
        slot, status = self.slots[index], self.slot_status(index)
        hot = (220, 250) if slot.kind == "PETG" else (190, 230)
        return dict(status, colors=[status["color"] + [255]], icon_type=0, diameter=1.75,
                    extruder_temp=dict(min=hot[0], max=hot[1]),
                    hotbed_temp=dict(min=50, max=70), total=SPOOL // 1000, current=0)

    def execute(self, method, params):
        """Returns (result, message). A message means that it did not work."""
        actions = dict(
            feed_filament=lambda: self.start_move(params, 1),
            unwind_filament=lambda: self.start_move(params, -1),
            stop_feed_filament=self.stop_move, stop_unwind_filament=self.stop_move,
            update_feeding_speed=lambda: self.set_speed(params),
            update_unwinding_speed=lambda: self.set_speed(params),
            start_feed_assist=lambda: self.set_assist(params["index"]),
            stop_feed_assist=lambda: self.set_assist(None),
            drying=lambda: self.set_dryer(params), drying_stop=lambda: self.set_dryer(None),
            enable_rfid=lambda: self.set_rfid(1), disable_rfid=lambda: self.set_rfid(0),
            set_fan_speed=lambda: None)
        if method == "get_info":
            return dict(id=0, slots=4, model="Anycubic Color Engine Pro",
                        firmware="V1.3.863", boot_firmware="V1.0.1"), None
        if method == "get_status":
            return self.status(), None
        if method == "get_filament_info":
            return self.filament_info(params["index"]), None
        if method not in actions:
            return {}, "unknown method"
        return {}, actions[method]()

    def answer(self, payload):
        """The frame for the payload of a request."""
        request = json.loads(payload)
        self.tick()
        try:
            result, problem = self.execute(request["method"], request.get("params") or {})
        except (KeyError, IndexError, TypeError, ValueError) as e:
            result, problem = {}, "bad parameters: %r" % e
        reply = json.dumps(dict(id=request.get("id", 0), code=1 if problem else 0,
                                msg=problem or "success", result=result)).encode()
        return (b"\xff\xaa" + struct.pack("<H", len(reply)) + reply
                + struct.pack("<H", crc16_mcrf4xx(reply)) + b"\xfe")

    def view(self):
        """For the 3D view."""
        return dict(self.status(), generation=self.generation, plugged=self.plugged, on_bus=self.on_bus,
                    assist=self.assist, head=HEAD, hub=HUB,
                    **({} if self.cuts is None else dict(knife=KNIFE, uncut=self.uncut)), slots=[
            dict(type=s.kind, color=s.color, empty=s.empty, chip=s.chip, tip=round(s.tip, 1),
                 tail=round(s.tail, 1), left=round(s.left / SPOOL, 4)) for s in self.slots])


# usbredirproto.h
HELLO, CONNECT, DISCONNECT, RESET, INTERFACES, ENDPOINTS, SET_CONFIG, GET_CONFIG, \
    CONFIG_STATUS, SET_ALT, GET_ALT, ALT_STATUS = range(12)
START_INTERRUPT, STOP_INTERRUPT, INTERRUPT_STATUS = 15, 16, 17
CANCEL, DISCONNECT_ACK, CONTROL, BULK = 21, 24, 100, 101
OK, CANCELLED, STALL = 0, 1, 4
CAPABILITIES = 1 << 1 | 1 << 3 | 1 << 4 | 1 << 5 | 1 << 6  # what QEMU wants with an xHCI controller

INTERRUPT_IN, BULK_IN, BULK_OUT = 0x82, 0x81, 0x03


def descriptors(vendor, product, release, texts):
    """A serial port. texts: manufacturer, product and serial number, None if there is none."""
    numbers = [i if text else 0 for i, text in enumerate(texts, 1)]
    device = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x200, 2, 0, 0, 64,
                         vendor, product, release, *numbers, 1)
    body = (struct.pack("<9B", 9, 4, 0, 0, 1, 2, 2, 1, 0)
            + bytes((5, 0x24, 0, 0x10, 1, 5, 0x24, 1, 0, 1, 4, 0x24, 2, 2, 5, 0x24, 6, 0, 1))
            + struct.pack("<BBBBHB", 7, 5, INTERRUPT_IN, 3, 8, 10)
            + struct.pack("<9B", 9, 4, 1, 0, 2, 10, 0, 0, 0)
            + struct.pack("<BBBBHB", 7, 5, BULK_OUT, 2, 64, 0)
            + struct.pack("<BBBBHB", 7, 5, BULK_IN, 2, 64, 0))
    config = struct.pack("<BBHBBBBB", 9, 2, 9 + len(body), 2, 1, 0, 0x80, 50) + body
    result = {(1, 0): device, (2, 0): config, (3, 0): b"\x04\x03\x09\x04"}
    for i, text in enumerate(texts, 1):
        if text:
            data = text.encode("utf-16-le")
            result[3, i] = bytes((2 + len(data), 3)) + data
    return result


class UsbDevice:
    """Subclasses say what it is, whether its cable is plugged in, and what it does with data."""
    VENDOR = PRODUCT = RELEASE = 0
    TEXTS = None, None, None

    def __init__(self, clock, path, log):
        self.clock, self.path, self.log = clock, path, log
        self.descriptors = descriptors(self.VENDOR, self.PRODUCT, self.RELEASE, self.TEXTS)
        self.on_bus = False
        self.writer = None

    def plugged(self):
        raise NotImplementedError

    def handle(self, data):
        """Data from the printer. The answer goes to self.answer(), now or later."""
        raise NotImplementedError

    def tick(self):
        pass

    def wants_to_leave(self):
        """Why it leaves the USB bus by itself, to come back at once."""
        return None

    def arrived(self):
        pass

    def left(self, reason):
        self.log("the %s leaves the USB bus: %s" % (self.TEXTS[1], reason))

    def baud(self):
        return struct.unpack_from("<I", self.line_coding)[0]

    def answer(self, data):
        if self.on_bus:
            self.to_send += data
            self.deliver()

    def send(self, kind, body=b"", packet_id=0):
        header = "<III" if kind == HELLO else "<IIQ"
        self.writer.write(struct.pack(header, kind, len(body), packet_id) + body)

    def send_bulk(self, packet_id, endpoint, status, length, data=b"", stream=0):
        self.send(BULK, struct.pack("<BBHIH", endpoint, status, length & 0xffff, stream,
                                    length >> 16) + data, packet_id)

    # Coming and going

    def arrive(self):
        self.config, self.line_coding = 0, struct.pack("<IBBB", 115200, 0, 0, 8)
        self.to_send, self.readers = b"", []
        table = lambda default, **values: bytes(
            values.get("e%d" % i, default) for i in range(32))
        self.send(INTERFACES, struct.pack("<I", 2) + table(0, e1=1) + table(0, e0=2, e1=10)
                  + table(0, e0=2) + table(0, e0=1))
        # Endpoints: 0 to 15 are OUT, 16 to 31 IN
        sizes = {0: 64, 16: 64, 3: 64, 17: 64, 18: 8}
        self.send(ENDPOINTS, table(255, e0=0, e16=0, e3=2, e17=2, e18=3) + table(0, e18=10)
                  + table(0, e3=1, e17=1)
                  + struct.pack("<32H", *(sizes.get(i, 0) for i in range(32))))
        self.send(CONNECT, struct.pack("<BBBBHHH", 1, 2, 0, 0, self.VENDOR, self.PRODUCT, self.RELEASE))
        self.on_bus = True
        self.arrived()

    def leave(self, reason):
        self.send(DISCONNECT)
        self.on_bus = False
        self.left(reason)

    async def supervise(self):
        while True:
            if not self.on_bus and self.plugged():
                self.arrive()
            await asyncio.sleep(0.05)
            self.tick()
            if not self.on_bus:
                continue
            reason = self.wants_to_leave() if self.plugged() else "unplugged"
            if reason:
                self.leave(reason)
                await asyncio.sleep(AWAY)

    # Packets from QEMU

    def control(self, packet_id, body):
        endpoint, request, kind, _, value, index, length = struct.unpack("<BBBBHHH", body[:10])
        data, status = b"", OK
        if (kind, request) == (0x80, 6):
            data = self.descriptors.get((value >> 8, value & 0xff), None)
            if data is None:
                data, status = b"", STALL
        elif (kind, request) == (0xa1, 0x21):
            data = self.line_coding
        elif (kind, request) == (0x21, 0x20):
            self.line_coding = body[10:]
        elif kind & 0x80 and request == 0:
            data = b"\0\0"
        elif (kind, request) not in ((0x21, 0x22), (0x21, 0x23), (0x02, 1), (0x00, 1), (0x00, 3)):
            status = STALL
        data = data[:length]
        done = len(data) if kind & 0x80 else length if status == OK else 0
        self.send(CONTROL, struct.pack("<BBBBHHH", endpoint, request, kind, status,
                                       value, index, done) + data, packet_id)

    def bulk(self, packet_id, body):
        endpoint, _, length, stream, high = struct.unpack("<BBHIH", body[:10])
        length |= high << 16
        if endpoint == BULK_IN:
            self.readers.append((packet_id, length))
        else:
            self.send_bulk(packet_id, endpoint, OK, length, stream=stream)
            self.handle(body[10:])
        self.deliver()

    def deliver(self):
        while self.readers and self.to_send:
            packet_id, length = self.readers.pop(0)
            data, self.to_send = self.to_send[:length], self.to_send[length:]
            self.send_bulk(packet_id, BULK_IN, OK, len(data), data)

    def packet(self, kind, packet_id, body):
        if kind == CONTROL:
            self.control(packet_id, body)
        elif kind == BULK:
            self.bulk(packet_id, body)
        elif kind == SET_CONFIG:
            self.config = body[0]
            self.send(CONFIG_STATUS, bytes((OK, self.config)), packet_id)
        elif kind == GET_CONFIG:
            self.send(CONFIG_STATUS, bytes((OK, self.config)), packet_id)
        elif kind == SET_ALT:
            self.send(ALT_STATUS, bytes((OK, body[0], body[1])), packet_id)
        elif kind == GET_ALT:
            self.send(ALT_STATUS, bytes((OK, body[0], 0)), packet_id)
        elif kind in (START_INTERRUPT, STOP_INTERRUPT):
            self.send(INTERRUPT_STATUS, bytes((OK, body[0])), packet_id)
        elif kind == CANCEL:
            for reader in self.readers:
                if reader[0] == packet_id:
                    self.readers.remove(reader)
                    self.send_bulk(packet_id, BULK_IN, CANCELLED, 0)
                    break

    async def run(self):
        """Stays with QEMU, also when that starts again. A box has its own power."""
        while True:
            try:
                reader, self.writer = await asyncio.open_unix_connection(self.path)
            except (FileNotFoundError, ConnectionRefusedError):
                self.tick()
                await asyncio.sleep(0.2)
                continue
            supervisor = None
            try:
                self.send(HELLO, b"k3m emulator".ljust(64, b"\0")
                          + struct.pack("<I", CAPABILITIES))
                header = struct.Struct("<III")   # of the hello, later with long numbers
                while True:
                    kind, length, packet_id = header.unpack(
                        await reader.readexactly(header.size))
                    body = await reader.readexactly(length)
                    if kind == HELLO:
                        theirs, = struct.unpack_from("<I", body, 64)
                        if CAPABILITIES & ~theirs:
                            raise RuntimeError("this QEMU has an older usb-redir")
                        header = struct.Struct("<IIQ")
                        supervisor = asyncio.create_task(self.supervise())
                    elif self.on_bus:
                        self.packet(kind, packet_id, body)
            except (asyncio.IncompleteReadError, ConnectionError):
                pass
            finally:
                self.on_bus = False
                if supervisor:
                    supervisor.cancel()
                self.writer.close()


class AcePro(UsbDevice):
    """An ACE Pro has the USB port in it."""
    VENDOR, PRODUCT, RELEASE = 0x28e9, 0x018a, 0x100
    TEXTS = "ANYCUBIC", "ACE", "1"

    box = None

    def __init__(self, clock, path, log, serial="1"):
        """serial: GoKlipper finds the boxes in /dev/serial/by-id, where this number is in the name.
        Of two with the same one, it only sees one."""
        self.TEXTS = (*self.TEXTS[:2], serial)
        super().__init__(clock, path, log)
        self.ignored = False    # nobody asks, so it comes and goes

    def plugged(self):
        return self.box.plugged and self.box.generation == 1

    def tick(self):
        self.box.tick()         # also without the cable: its filament can still be in the head
        if self.box.generation == 1:
            self.box.on_bus = self.on_bus

    def wants_to_leave(self):
        return "no request" if self.clock.now() - self.last_request > IDLE_LIMIT else None

    def arrived(self):
        self.received, self.last_request = b"", self.clock.now()

    def left(self, reason):
        if not self.ignored:
            super().left(reason)
        self.ignored = reason == "no request"

    def handle(self, data):
        self.received += data
        while (start := self.received.find(b"\xff\xaa")) >= 0:
            if len(self.received) < start + 4:
                return
            end = start + 7 + struct.unpack_from("<H", self.received, start + 2)[0]
            if len(self.received) < end:
                return
            frame, self.received = self.received[start:end], self.received[end:]
            self.last_request = self.clock.now()
            if self.ignored:
                self.log("the ACE gets requests")
                self.ignored = False
            if crc16_mcrf4xx(frame[4:-3]) == struct.unpack("<H", frame[-3:-1])[0]:
                self.answer(self.box.answer(frame[4:-3]))
