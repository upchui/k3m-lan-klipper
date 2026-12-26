"""printer.print_first_tool.tool: the tool that the file being printed starts with.

The start G-code of Anycubic's slicer does not name it, but the macro G9111 loads
its filament before the file's first T command. -1: there is no such command near
the file's beginning.
"""
import os
import re

TOOL = re.compile(rb"^T(\d+)", re.M)
# The preview pictures come first. More would keep Klipper waiting.
BYTES = 2 * 1024 * 1024


class PrintFirstTool:
    def __init__(self, config):
        self.sdcard = config.get_printer().load_object(config, "virtual_sdcard")
        self.file = self.tool = None

    def get_status(self, eventtime):
        path = self.sdcard.file_path()
        if path is None:
            return {"tool": -1}
        # Mainsail asks for the status of all objects again and again
        file = path, os.stat(path).st_mtime_ns
        if file != self.file:
            with open(path, "rb") as handle:
                found = TOOL.search(handle.read(BYTES))
            self.file, self.tool = file, int(found.group(1)) if found else -1
        return {"tool": self.tool}


def load_config(config):
    return PrintFirstTool(config)
