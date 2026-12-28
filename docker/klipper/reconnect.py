"""Bring Klipper back by itself after the connection to the printer was lost.

Klipper leaves "shutdown" and "error" only when a person restarts it. That is
right for a fault of the printer. But here a network is part of the line, and
when that is back, nothing is left to repair.

So only the messages below lead to a restart. An emergency stop, a fault of a
heater or a sensor, and an error in the config stay until a person acts. After
a restart Klipper is cold, not homed, and prints nothing.
"""
import json
import os
import re
import socket
import time

SOCKET = "/opt/printer_data/run/klippy.sock"
# An MCU does not answer. Which one comes first depends on what Klipper has just asked: the
# check of the motor drivers, every second, may give up before the one of the connection
GONE = ("Lost communication with MCU", "Timeout on wait for ", "Unable to obtain ",
        "Serial connection closed")
# The same from the MCU's side: moves or the permission to heat came too late
# The last one: a Klipper that starts within 3 seconds after the one before finds the heater still on
LATE = "Timer too close", "Missed scheduling of next ", " will exceed max_duration"
# Klipper could not connect. The first is the end of every message from mcu.py: after
# a lost connection the MCUs are often in shutdown and need one more reset
CONNECT = "Error configuring printer", "Internal error during connect"
# If the first tries do not help, slow down, so that the reason can be read
FAST_TRIES = 5
PAUSE = 60  # seconds
# If a line ends while Klipper connects, Klipper waits forever for the answer to its
# last question. So restart it when the lines are back and stay
SETTLED = 3  # seconds
# Without such an end, Klipper itself gives up after 90 seconds
HANGS = 100  # seconds


class Klipper:
    def __init__(self):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.settimeout(10)
        end = time.monotonic() + 10
        while True:
            try:
                self.socket.connect(SOCKET)
                break
            except BlockingIOError:     # others are waiting already, Klipper is busy
                if time.monotonic() > end:
                    raise
                time.sleep(0.1)
        self.data = b""

    def call(self, method, **params):
        request = {"id": 1, "method": method, "params": params}
        self.socket.sendall(json.dumps(request).encode() + b"\x03")
        while b"\x03" not in self.data:
            chunk = self.socket.recv(65536)
            if not chunk:
                raise ConnectionError("Klipper closed the connection")
            self.data += chunk
        reply, self.data = self.data.split(b"\x03", 1)
        reply = json.loads(reply)
        if "error" in reply:
            raise ValueError(reply["error"].get("message"))
        return reply["result"]


def restart_for(state, message):
    """Returns the kind of restart that this state needs, or None."""
    first = message.strip().split("\n")[0]
    if state == "shutdown" and any(gone in first for gone in GONE):
        # Nobody is there to be reset. If the MCUs need it, the next one does it
        return "restart"
    if state == "shutdown" and any(late in first for late in LATE):
        return "firmware_restart"
    if state == "error" and any(connect in message for connect in CONNECT):
        return "firmware_restart"
    return None


def lines():
    """Returns since when each line is there, None if it is not."""
    since = []
    for name in "mcu", "nozzle_mcu":
        try:
            since.append(os.lstat("/run/k3m/" + name).st_mtime_ns)
        except FileNotFoundError:
            since.append(None)
    return since


def printing(klipper):
    """Returns the name of the file that is being printed, or None."""
    reply = klipper.call("objects/query", objects={"print_stats": None})
    stats = reply["status"].get("print_stats", {})
    return stats["filename"] if stats.get("state") in ("printing", "paused") else None


def respond(klipper, *output):
    try:
        klipper.call("gcode/script", script="\n".join(
            'RESPOND TYPE=%s MSG="%s"' % (kind, re.sub(r'["\\\n]', "_", text))
            for kind, text in output))
    except ValueError as e:  # The owner's config may be without [respond]
        print("reconnect: %s" % e, flush=True)


def tell(klipper, reason, filename):
    """A line in the console, and a dialog if a print was lost."""
    output = [("echo", "The connection to the printer was interrupted (%s)."
                       " Klipper has reconnected. Home before moving." % reason)]
    if filename:
        output += [("command", "action:prompt_" + text) for text in (
            "begin Print interrupted",
            "text The connection to the printer was lost while printing %s."
            " This print cannot be continued. The heaters are off."
            " Clear the bed before you start again." % filename,
            "footer_button OK|RESPOND TYPE=command MSG=action:prompt_end|primary",
            "show")]
    respond(klipper, *output)


def main():
    klipper = reason = filename = None
    tries = next_try = 0
    seen, seen_since, broken = lines(), time.monotonic(), False
    while True:
        time.sleep(1)
        try:
            klipper = klipper or Klipper()
            info = klipper.call("info")
            state, message = info["state"], info["state_message"]
            first = message.strip().split("\n")[0]
            if state == "ready":
                tries = next_try = 0
                if reason:
                    done, reason = (reason, filename), None
                    print("reconnect: ready again" + (
                        ", printing %s was lost" % filename if filename else ""), flush=True)
                    tell(klipper, *done)
                filename = printing(klipper)
                continue
            now = lines()
            if state != "startup":
                broken = False
            elif any(old and new != old for old, new in zip(seen, now)):
                broken = True
            if now != seen:
                tries = next_try = 0
            if state != "startup" or now != seen:
                seen, seen_since = now, time.monotonic()
            kind = restart_for(state, message)
            if None not in seen and time.monotonic() - seen_since > (
                    SETTLED if broken else HANGS):
                kind, first = "restart", "The connection ended while Klipper was connecting"
            if not kind or time.monotonic() < next_try:
                continue
            if state == "shutdown":
                reason = first
                # The ACE's driver reports the loss in a dialog of its own, and
                # a dialog outlives the restart
                respond(klipper, ("command", "action:prompt_end"))
            elif state == "error":
                tries += 1
                if tries >= FAST_TRIES:
                    next_try = time.monotonic() + PAUSE
            print("reconnect: %s: %s" % (first, kind), flush=True)
            seen, seen_since, broken = lines(), time.monotonic(), False
            klipper.call("gcode/" + kind)
        except ValueError as e:
            print("reconnect: %s" % e, flush=True)
        except OSError:  # Klipper starts or restarts
            klipper = None


if __name__ == "__main__":
    main()
