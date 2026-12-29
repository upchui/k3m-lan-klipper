"""Keeps the spools without a chip the same in Klipper and in the printer's own memory.

GoKlipper has a file of its own for what was set on the printer's screen, and nobody else
tells it about a change: the filament box only knows what a chip says. So what was set while
GoKlipper was running comes to Klipper with the next connection, and every change from Mainsail
or from the screen goes back into that file, where GoKlipper finds it when it starts again.
"""
import asyncio
import json

import store
from boxes import temperature
from store import model

# What both sides had when they were last the same, to see which one has changed since
LAST = "run/printer-spools.json"
BOX = 0     # GoKlipper's file has the spools of one box only
SECONDS = 1


def on_printer(entry):
    """(material, color) from an entry of GoKlipper's file, None if it says nothing."""
    try:
        color = [min(255, max(0, int(part))) for part in entry["color"][:3]]
        material = "".join(c for c in entry["type"] if c.isalnum() or c in "+-_. ").strip()
        return (material, color) if material and len(color) == 3 else None
    except (KeyError, TypeError, ValueError):
        return None


def in_klipper(slot):
    """The driver forgets a spool that is taken out and calls the next one "Unknown"."""
    material = slot.get("material") or ""
    return None if material in ("", "Unknown") else (material, list(slot.get("color") or (0, 0, 0))[:3])


def compare(slots, printer, last):
    """Returns what Klipper has to take over and what the printer has to, by slot. printer: what
    its file says. last: the same when both were last equal, None if that is not known, and
    then what is set in Klipper counts."""
    take, give = {}, {}
    for number, slot in enumerate(slots):
        # A chip speaks for itself, and an empty slot has no spool
        if slot.get("rfid") or slot.get("status", "empty") == "empty":
            continue
        here, there = in_klipper(slot), printer.get(number)
        changed = last is not None and there != last.get(number)
        if there and there != here and (not here or changed):
            take[number] = there
        elif here and here != there:
            give[number] = here
    return take, give


class Spools:
    def __init__(self, klipper, files):
        self.klipper, self.files = klipper, files
        self.printer = None     # what its file says, None: it has to be read

    def last(self):
        try:
            saved = json.loads(model.own(LAST).read_text())
            if saved["printer"] == self.files.address:
                return {int(number): (material, color) for number, (material, color) in saved["spools"].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return None

    def remember(self):
        last = model.own(LAST)
        new = last.with_name(last.name + ".new")
        new.write_text(json.dumps({"printer": self.files.address, "spools": self.printer}))
        new.replace(last)

    @staticmethod
    def slots(status):
        """None while they cannot be trusted. During a change of filament, slots are shown as
        empty that are not."""
        box = status.get("ace_instance_%d" % BOX) or {}
        if (status["webhooks"]["state"] != "ready" or box.get("connection_state") != "connected"
                or (status.get("ace") or {}).get("toolchange_in_progress")):
            return None
        return box.get("slots")

    async def sync(self):
        slots = self.slots(self.klipper.status)
        if not slots:
            return
        printer = last = self.printer
        if printer is None:
            async with self.files.lock:
                entries = (await self.files.ask({"do": "spools"}))["spools"]
            printer = {int(number): spool for number, entry in entries.items()
                       if number.isdigit() and (spool := on_printer(entry))}
            last = self.last()
        take, give = compare(slots, printer, last)
        if take or give:
            # The copy of the status may be older than the last command
            answer = await self.klipper.call("objects/query", {"objects": {
                "webhooks": None, "ace": None, "ace_instance_%d" % BOX: None}})
            take, give = compare(self.slots(answer["status"]) or (), printer, last)
        if take:
            await self.klipper.run(*(
                'ACE_SET_SLOT INSTANCE=%d INDEX=%d COLOR=%d,%d,%d MATERIAL="%s" TEMP=%d' % (
                    BOX, number, *color, material, temperature(material))
                for number, (material, color) in take.items()))
        if give:
            async with self.files.lock:
                await self.files.ask({"do": "set_spools", "spools": {
                    number: {"type": material, "color": color, "colors": [color + [255]], "icon_type": 0}
                    for number, (material, color) in give.items()}})
        for name, spools in ("from", take), ("to", give):
            if spools:
                print("screen: spools %s the printer: %s" % (name, ", ".join(
                    "%d %s #%02X%02X%02X" % (number + 1, material, *color)
                    for number, (material, color) in spools.items())), flush=True)
        if self.printer is None or give:
            self.printer = {**printer, **give}
            self.remember()

    async def stay_synced(self):
        said = None
        while True:
            message = None
            try:
                await self.sync()
            except (OSError, store.PrinterError, ValueError, KeyError, RuntimeError) as error:
                message = str(error) or type(error).__name__
                self.printer = None
            if message and message != said:
                print("screen: spools: %s" % message, flush=True)
            said = message
            # An older app on the printer does not know them: no need to ask it every second
            await asyncio.sleep(30 if message else SECONDS)
