"""Finds out how many ACE Pros the printer has: none, one or two.

Nobody has to set it. A line alone proves nothing, it is there for a moment also when no
box is behind it. So a box counts when it answers: to the driver, or, on a line that the
driver does not use, to the question that is asked here.

  more boxes than the driver knows    Klipper restarts with the new number
  fewer                               the same, but only after a while: a box may just be off
  none                                the ACE is switched off, prints use the spool holder
  the first one again                 the ACE is switched on again, if it was switched off here

All of that waits until the printer has nothing to do. Who switches the ACE off by hand
with a box connected keeps it off.
"""
import json
import os
import pathlib
import select
import struct
import termios
import time

import reconnect

LINES = "/run/k3m/ace", "/run/k3m/ace2"
RUN = pathlib.Path("/opt/printer_data/run")
COUNT = RUN / "ace-count"   # for the driver, see entrypoint.sh
STATE = RUN / "ace-watch.json"
GONE = 60       # seconds without an answer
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


QUESTION = json.dumps({"id": 1, "method": "get_info"}).encode()
QUESTION = (b"\xff\xaa" + struct.pack("<H", len(QUESTION)) + QUESTION
            + struct.pack("<H", crc(QUESTION)) + b"\xfe")


def answers(path):
    """Whether a box is behind this line. Only for a line that the driver does not use."""
    try:
        line = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        termios.tcflush(line, termios.TCIFLUSH)
        os.write(line, QUESTION)
        data, end = b"", time.monotonic() + ANSWER
        while (left := end - time.monotonic()) > 0:
            if not select.select([line], [], [], left)[0]:
                break
            data += os.read(line, 4096)
            start = data.find(b"\xff\xaa")
            if start >= 0 and b'"model"' in data[start:]:
                return True
        return False
    except (OSError, termios.error):    # the line has ended
        return False
    finally:
        os.close(line)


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
        self.since = self.idle_since = self.lines = None
        try:
            self.auto_off = bool(json.loads(STATE.read_text())["auto_off"])
        except (OSError, ValueError, KeyError, TypeError):
            self.auto_off = False

    def remember(self, auto_off):
        self.auto_off = auto_off
        STATE.write_text(json.dumps({"auto_off": auto_off}))

    def restarted(self):
        self.since = self.idle_since = self.lines = None

    def wait(self):
        """A box that nobody talks to is only there for seconds. So look at once when a line
        appears that has not answered lately."""
        def new():
            return {path for path, seen in zip(LINES, self.seen)
                    if os.path.exists(path) and not (seen and time.monotonic() - seen < GONE / 2)}
        before, end = new(), time.monotonic() + PAUSE
        while time.monotonic() < end and not new() - before:
            time.sleep(0.2)

    def look(self, klipper):
        if self.lines is None:      # large, and stays the same until Klipper restarts
            settings = klipper.call("objects/query", objects={"configfile": ["settings"]})
            self.lines = settings["status"]["configfile"]["settings"].get("ace", {}).get("virtual_port", "")
        status = klipper.call("objects/query", objects={
            "output_pin ACE_Pro": None, "save_variables": None,
            "print_stats": ["state"], "idle_timeout": ["state"], "heaters": None, "ace": None,
            **{"ace_instance_%d" % i: ["connection_state", "dryer_status", "silent_for"]
               for i in range(len(LINES))}})["status"]
        pin = status.get("output_pin ACE_Pro")
        # With a cable to the server, or without the driver, there is nothing to find out
        if pin is None or self.lines != LINES[0]:
            return
        now, on = time.monotonic(), pin["value"] > 0.5
        self.since = self.since or now
        # Klipper also answers for what it does not have, with empty values
        boxes = [box if box and box.get("connection_state") else None
                 for box in (status.get("ace_instance_%d" % i) for i in range(len(LINES)))]
        count = sum(box is not None for box in boxes)
        for i, path in enumerate(LINES):
            if on and boxes[i]:
                # Not "connected": that is what the driver says as soon as there is a line
                silent = boxes[i].get("silent_for")
                there = silent is not None and silent < 5
            else:
                there = answers(path)
            if there:
                self.seen[i] = now
                (RUN / (os.path.basename(path) + "-seen")).touch()     # for tunnel.sh

        present = max((i + 1 for i, seen in enumerate(self.seen) if seen and now - seen < GONE), default=0)
        busy = (status["print_stats"]["state"] in ("printing", "paused")
                or status["idle_timeout"]["state"] == "Printing"
                or (status.get("ace") or {}).get("toolchange_in_progress")
                or any(box and box["connection_state"] == "connected"
                       and (box.get("dryer_status") or {}).get("status") == "drying" for box in boxes)
                or self.heating(klipper, status))
        self.idle_since = None if busy else self.idle_since or now
        if busy or now - self.idle_since < IDLE:
            return
        if present < count and now - self.since < GONE:     # it has not had the time to answer
            return
        chosen = "ace_global_enabled" in (status.get("save_variables") or {}).get("variables", {})
        wanted, switch = decide(present, count, on, self.auto_off, chosen)
        if switch is not None:
            self.remember(not switch)
            self.say(klipper, "An ACE Pro is connected, it is switched on now" if switch else
                     "No ACE Pro is connected, prints use the spool holder now")
            klipper.call("gcode/script", script="SET_PIN PIN=ACE_Pro VALUE=%d" % switch)
            self.idle_since = None      # the driver needs a moment to store it
            return
        if on and self.auto_off:        # by hand
            self.remember(False)
        if wanted != count:
            COUNT.write_text(str(wanted))
            self.say(klipper, "A second ACE Pro is connected, Klipper restarts for it" if wanted > count
                     else "The second ACE Pro is gone, Klipper restarts without it")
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
