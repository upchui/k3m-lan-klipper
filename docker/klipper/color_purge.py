"""[color_purge]: purge only as much as a change of color needs.

After loading a spool the ACE driver purges the same length for every change. Anycubic's
slicer and the printer's own software calculate it for each pair of colors, because dark
filament covers light filament soon, but not the other way round. This is the same formula. It gives
exactly the "flush_volumes_matrix" that the slicer writes into its files, without the 107 mm³
that the slicer adds for the filament between the cutter and the tip of the nozzle: loading
has pushed that out already.

  COLOR_PURGE USUAL=<mm> SPEED=<mm/min> ALREADY_PURGED=<mm> MAX_CHUNK=<mm>

USUAL is for a spool whose color is not known. The color in the nozzle is kept in a file, so that
the next print knows it too.
"""
import json
import logging
import math
import os

AREA = math.pi * 1.75 ** 2 / 4      # mm²
MOST = 800 / AREA                   # mm, Anycubic's flush_volume_max


def brightness(color):
    return sum(weight * part / 255 for weight, part in zip((.3, .59, .11), color))


def hue_point(color):
    """Where the color is on the color wheel, further out if it is brighter and more intense."""
    red, green, blue = (part / 255 for part in color)
    most, least = max(red, green, blue), min(red, green, blue)
    span = most - least
    if span < .001:
        return 0, 0
    if most == red:
        angle = (green - blue) / span
    elif most == green:
        angle = (blue - red) / span + 2
    else:
        angle = (red - green) / span + 4
    return span * math.cos(angle * math.pi / 3), span * math.sin(angle * math.pi / 3)


def volume(old, new):
    """mm³ until nothing is seen of the old color."""
    hue = min(1.2, math.dist(hue_point(old), hue_point(new)))
    step = brightness(new) - brightness(old)
    if step >= 0:
        light = step ** .7 * 560
    else:
        light = step * -80
        hue = min(hue, .67 * max(new) / 255 + .33 * max(old) / 255)
    hue *= 230
    return max(60, math.sqrt(hue * hue + light * light + hue * light))


class ColorPurge:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.path = os.path.expanduser(config.get("file"))
        self.multiplier = config.getfloat("multiplier", 1., minval=0., maxval=3.)
        self.same_color = config.getfloat("same_color_length", 10., above=0.)
        try:
            with open(self.path) as f:
                self.nozzle = json.load(f)
        except (OSError, ValueError):
            self.nozzle = None
        self.gcode.register_command("COLOR_PURGE", self.cmd_COLOR_PURGE)

    def loaded(self):
        """What the driver has just loaded: material and color, None if that is not known."""
        now = self.printer.get_reactor().monotonic()
        tool = self.printer.lookup_object("ace").get_status(now)["current_index"]
        for name, ace in self.printer.lookup_objects():
            for slot in ace.get_status(now)["slots"] if name.startswith("ace_instance_") else ():
                if slot["tool"] == tool and slot.get("material") and slot.get("color"):
                    return {"material": slot["material"], "color": list(slot["color"][:3])}
        return None

    def length(self, new, usual):
        old = self.nozzle
        if not old or not new:
            return usual
        if old == new:
            return self.same_color
        length = max(self.same_color, min(MOST, volume(old["color"], new["color"]) / AREA) * self.multiplier)
        # The formula only knows colors
        return length if old["material"] == new["material"] else max(length, usual)

    def cmd_COLOR_PURGE(self, gcmd):
        new = self.loaded()
        length = self.length(new, gcmd.get_float("USUAL"))
        gcmd.respond_info("Purging %.0f mm for %s -> %s" % (length, *(
            "%s #%02X%02X%02X" % (spool["material"], *spool["color"]) if spool else "unknown"
            for spool in (self.nozzle, new))))
        self.gcode.run_script_from_command(
            "PURGE_IN_CHUNKS PURGELENGTH=%.1f PURGESPEED=%s ALREADY_PURGED=%s PURGE_MAX_CHUNK_LENGTH=%s" % (
                length, gcmd.get("SPEED"), gcmd.get("ALREADY_PURGED"), gcmd.get("MAX_CHUNK")))
        self.nozzle = new
        try:
            with open(self.path + ".new", "w") as f:
                json.dump(new, f)
            os.replace(self.path + ".new", self.path)
        except OSError:
            logging.exception("color_purge: %s cannot be written", self.path)


def load_config(config):
    return ColorPurge(config)
