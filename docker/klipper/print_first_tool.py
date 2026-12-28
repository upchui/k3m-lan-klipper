"""printer.print_first_tool.tool: the tool that the file being printed starts with.

The start G-code of Anycubic's slicer does not name it, but the macro G9111 loads
its filament before the file's first T command. A file with one colour has none:
then it is the filament that is in the nozzle, or T0. -1: no file is loaded.
material() is the filament this tool has in the slicer, None if the file does not say it.
"""
import os
import re

TOOL = re.compile(rb"^T(\d+)", re.M)
MATERIAL = re.compile(rb"^; *filament_type *[=:] *(.+)$", re.M)
# The preview pictures come first. More would keep Klipper waiting.
BYTES = 2 * 1024 * 1024


class PrintFirstTool:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.sdcard = self.printer.load_object(config, "virtual_sdcard")
        self.file = self.tool = None

    def material(self):
        path = self.sdcard.file_path()
        if path is None:
            return None
        with open(path, "rb") as handle:
            text = handle.read(BYTES)
            found = MATERIAL.search(text)
            if not found:       # the slicer's settings are at the end
                handle.seek(max(0, os.stat(path).st_size - BYTES))
                found = MATERIAL.search(handle.read())
        if not found:
            return None
        materials = found[1].decode("utf-8", "replace").replace(",", ";").split(";")
        first = TOOL.search(text)
        tool = int(first[1]) if first else 0
        return materials[tool if tool < len(materials) else 0].strip().strip('"') or None

    def get_status(self, eventtime):
        path = self.sdcard.file_path()
        if path is None:
            return {"tool": -1}
        # Mainsail asks for the status of all objects again and again
        file = path, os.stat(path).st_mtime_ns
        if file != self.file:
            with open(path, "rb") as handle:
                found = TOOL.search(handle.read(BYTES))
            self.file, self.tool = file, int(found.group(1)) if found else None
        if self.tool is not None:
            return {"tool": self.tool}
        ace = self.printer.lookup_object("ace", None)
        tool = ace.get_status(eventtime)["current_index"] if ace else 0
        # The driver may remember a spool of a second box that is gone now
        there = tool >= 0 and self.printer.lookup_object("ace_instance_%d" % (tool // 4), None)
        return {"tool": tool if there else 0}


def load_config(config):
    return PrintFirstTool(config)
