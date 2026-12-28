"""Finds out which ACEs the printer has: none, one or two, ACE Pro or ACE 2 Pro.

Nobody has to set it. A line alone proves nothing: that of an ACE Pro is there for a moment also
when no box is behind it, and the cable of the ACE 2 Pro has a common chip. So a box counts when
it answers: to the driver, or, on a line that the driver does not use, to the question that is
asked here.

  more boxes than the driver knows    Klipper restarts with the new number
  fewer                               the same, but only after a while: a box may just be off
  the other generation                the same, when nothing of the one in use has been there for a while
  both generations                    the one in use stays, and the owner is told
  none                                the ACE is switched off, prints use the spool holder
  the first one again                 the ACE is switched on again, if it was switched off here

All of that waits until the printer has nothing to do. Who switches the ACE off by hand
with a box connected keeps it off.
"""
import concurrent.futures
import json
import os
import pathlib
import select
import struct
import termios
import time

import model
import reconnect

LINES = "/run/k3m/ace", "/run/k3m/ace2"     # an ACE Pro each
BUS = "/run/k3m/ace-bus"                    # one or two ACE 2 Pro
NAMES = {1: "ACE Pro", 2: "ACE 2 Pro"}
RUN = pathlib.Path("/opt/printer_data/run")
GONE = 60       # seconds without an answer
NOW = 12        # an ACE 2 Pro that is new is found by the driver every 10 seconds
IDLE = 5        # seconds without anything to do
ANSWER = 1.5    # seconds for the answer of a box
PAUSE = 2


def crc(data):
    value = 0xffff
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = value >> 1 ^ 0x8408 if value & 1 else value >> 1
    return value


def frame(head, payload):
    return b"\xff\xaa" + head + payload + struct.pack("<H", crc(head + payload)) + b"\xfe"


QUESTION = json.dumps({"id": 1, "method": "get_info"}).encode()
QUESTION = b"\xff\xaa" + struct.pack("<H", len(QUESTION)) + QUESTION + struct.pack("<H", crc(QUESTION)) + b"\xfe"
# To all ACE 2 Pro without an address: who are you? Command 0, without anything in it
WHO = frame(struct.pack("<BHBB", 0, 1, 0, 0), b"")


def ask(path, question):
    """What comes back in ANSWER seconds, bit by bit. Only for a line that the driver does not use."""
    try:
        line = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        termios.tcflush(line, termios.TCIFLUSH)
        os.write(line, question)
        data, end = b"", time.monotonic() + ANSWER
        while (left := end - time.monotonic()) > 0:
            if not select.select([line], [], [], left)[0]:
                break
            data += os.read(line, 4096)
            yield data
    except (OSError, termios.error):    # the line has ended
        pass
    finally:
        os.close(line)


def answers(path):
    """Whether an ACE Pro is behind this line."""
    for data in ask(path, QUESTION):
        start = data.find(b"\xff\xaa")
        if start >= 0 and b'"model"' in data[start:]:
            return True
    return False


def name(payload):
    """The three numbers of the chip in the answer, written as the driver does it in "bus_units"."""
    numbers, value, shift = [0] * 4, 0, 0
    field = None
    for byte in payload:
        value |= (byte & 0x7f) << shift
        shift += 7
        if byte & 0x80:
            continue
        if field is None:
            field = value >> 3
        else:
            numbers[field & 3], field = value, None
        value = shift = 0
    return "-".join("%08x" % number for number in numbers[1:])


def units(path):
    """The ACE 2 Pros behind this line, by the serial numbers of their chips."""
    data = b""
    for data in ask(path, WHO):
        pass
    found, at = set(), 0
    while (at := data.find(b"\xff\xaa", at)) >= 0:
        head, size = data[at + 2:at + 7], data[at + 6] if len(data) > at + 6 else 0
        payload = data[at + 7:at + 7 + size]
        if size and head[0] == 0x80 and head[3] == 0 and data[at:at + 10 + size] == frame(head, payload):
            found.add(name(payload))
        at += 2
    return found




def decide(present, count, on, auto_off, chosen):
    """What to do in peace: (number for the driver, switch the ACE to this or None).
    present: number of the last box that is there. auto_off: it was switched off here.
    chosen: somebody has switched the ACE before."""
    if not present:
        return 1, False if on else None
    return present, True if not on and (auto_off or not chosen) else None


class Watch:
    def __init__(self):
        self.seen = [None] * len(LINES)     # when each box has last answered
        self.units = {}                     # the same for the ACE 2 Pros
        self.both = False                   # the owner knows that two generations are connected
        self.known = set()                  # the lines that were there at the last look
        self.asking = concurrent.futures.ThreadPoolExecutor(len(LINES) + 1)
        self.model = None
        self.auto_off = False           # the ACE was switched off here
        self.restarted()

    def recall(self):
        if self.model != model.active():    # another printer, with other boxes
            self.model = model.active()
            self.seen, self.units, self.both = [None] * len(LINES), {}, False
        try:
            self.auto_off = bool(json.loads(model.own("run/ace-watch.json").read_text())["auto_off"])
        except (OSError, ValueError, KeyError, TypeError):
            self.auto_off = False

    def remember(self, auto_off):
        self.auto_off = auto_off
        model.own("run/ace-watch.json").write_text(json.dumps({"auto_off": auto_off}))

    def restarted(self):
        self.since = self.idle_since = self.lines = None

    def wait(self):
        """A box that nobody talks to is only there for seconds. So look at once when a line
        appears that has not answered lately, also when it did so during the last look."""
        def new():
            bus = max(self.units.values(), default=None)
            return {path for path, seen in zip((*LINES, BUS), (*self.seen, bus))
                    if os.path.exists(path) and not (seen and time.monotonic() - seen < GONE / 2)}
        end = time.monotonic() + PAUSE
        while (now := new()) <= self.known and time.monotonic() < end:
            self.known = now    # one that has gone is new when it is back
            time.sleep(0.2)
        self.known = now

    def look(self, klipper):
        if self.lines is None:      # large, and stays the same until Klipper restarts
            settings = klipper.call("objects/query", objects={"configfile": ["settings"]})
            self.lines = settings["status"]["configfile"]["settings"].get("ace", {}).get("virtual_port", "")
        status = klipper.call("objects/query", objects={
            "output_pin ACE_Pro": None, "save_variables": None,
            "print_stats": ["state"], "idle_timeout": ["state"], "heaters": None, "ace": None,
            **{"ace_instance_%d" % i: ["connection_state", "dryer_status", "silent_for", "bus_units"]
               for i in range(len(LINES))}})["status"]
        pin = status.get("output_pin ACE_Pro")
        # With a cable to the server, or without the driver, there is nothing to find out
        if pin is None or self.lines != LINES[0]:
            return
        now, on = time.monotonic(), pin["value"] > 0.5
        if self.since is None:      # Klipper has started, maybe for a printer of the other model
            self.since = now
            self.recall()
        # Klipper also answers for what it does not have, with empty values
        boxes = [box if box and box.get("connection_state") else None
                 for box in (status.get("ace_instance_%d" % i) for i in range(len(LINES)))]
        count = sum(box is not None for box in boxes)
        used = 2 if any(box and box.get("bus_units") is not None for box in boxes) else 1
        # All lines at once: a box would be gone again before its turn comes
        asked = {path: self.asking.submit(answers, path) for i, path in enumerate(LINES)
                 if not (on and boxes[i] and used == 1)}
        bus = None if on and used == 2 else self.asking.submit(units, BUS)
        for i, path in enumerate(LINES):
            if path not in asked:
                # Not "connected": that is what the driver says as soon as there is a line
                silent = boxes[i].get("silent_for")
                there = silent is not None and silent < 5
            else:
                there = asked[path].result()
            if there:
                self.seen[i] = now
                (RUN / (os.path.basename(path) + "-seen")).touch()     # for tunnel.sh
        if bus is None:
            for box in filter(None, boxes):
                self.units.update({unit: now - age for unit, age in (box["bus_units"] or {}).items()})
        else:
            self.units.update(dict.fromkeys(bus.result(), now))
        self.units = {unit: seen for unit, seen in self.units.items() if now - seen < GONE}
        last = {1: [seen for seen in self.seen if seen], 2: list(self.units.values())}
        if any(now - seen < PAUSE * 2 for seen in last[2]):
            (RUN / "ace-bus-seen").touch()

        number = {1: max((i + 1 for i, seen in enumerate(self.seen) if seen and now - seen < GONE), default=0),
                  2: min(len(self.units), len(LINES))}
        other = 3 - used
        both = all(any(now - seen < NOW for seen in last[kind]) for kind in last)
        if both and not self.both:
            self.say(klipper, "An ACE Pro and an ACE 2 Pro are connected. They do not work together, also not "
                     "with Anycubic's own software. The %s stays in use, please unplug one of them" % NAMES[used])
        self.both = both or self.both and all(number.values())
        # Not before the one in use is really gone: a box may just be off
        kind = other if number[other] and not number[used] else used
        present = number[kind]
        busy = (status["print_stats"]["state"] in ("printing", "paused")
                or status["idle_timeout"]["state"] == "Printing"
                or (status.get("ace") or {}).get("toolchange_in_progress")
                or any(box and box["connection_state"] == "connected"
                       and (box.get("dryer_status") or {}).get("status") == "drying" for box in boxes)
                or self.heating(klipper, status))
        self.idle_since = None if busy else self.idle_since or now
        if busy or now - self.idle_since < IDLE:
            return
        # It has not had the time to answer. One that is switched off is asked here
        if (present < count or kind != used and on) and now - self.since < GONE:
            return
        chosen = "ace_global_enabled" in (status.get("save_variables") or {}).get("variables", {})
        wanted, switch = decide(present, count, on, self.auto_off, chosen)
        if switch is not None and kind == used:
            self.remember(not switch)
            self.say(klipper, "An %s is connected, it is switched on now" % NAMES[kind] if switch else
                     "No ACE is connected, prints use the spool holder now")
            klipper.call("gcode/script", script="SET_PIN PIN=ACE_Pro VALUE=%d" % switch)
            self.idle_since = None      # the driver needs a moment to store it
            return
        if on and self.auto_off:        # by hand
            self.remember(False)
        if (wanted, kind) != (count, used):
            # For the driver: "2", or "2 ace2". model.py links it to where the driver looks
            model.own("run/ace-count").write_text("%d%s" % (wanted, " ace2" * (kind == 2)))
            self.say(klipper, ("An %s is connected, Klipper restarts for it" if wanted == 1 else
                      "Two %s are connected, Klipper restarts for them") % NAMES[kind]
                     if kind != used else
                     "A second %s is connected, Klipper restarts for it" % NAMES[kind] if wanted > count
                     else "The second %s is gone, Klipper restarts without it" % NAMES[kind])
            self.restarted()
            klipper.call("gcode/restart")

    @staticmethod
    def heating(klipper, status):
        names = status["heaters"]["available_heaters"]
        heaters = klipper.call("objects/query", objects={name: ["target"] for name in names})["status"]
        return any(heater.get("target") for heater in heaters.values())

    @staticmethod
    def say(klipper, text):
        print("ace: " + text, flush=True)
        # The driver has a dialog about a box that does not answer. That is settled now
        reconnect.respond(klipper, ("command", "action:prompt_end"), ("echo", text))


def main():
    watch, klipper = Watch(), None
    while True:
        watch.wait()
        try:
            klipper = klipper or reconnect.Klipper()
            if klipper.call("info")["state"] == "ready":
                watch.look(klipper)
            else:   # then nothing is known about the boxes, the printer may be off
                watch.restarted()
        except ValueError as e:
            print("ace: %s" % e, flush=True)
        except OSError:     # Klipper starts or restarts
            klipper = None
            watch.restarted()


if __name__ == "__main__":
    main()
