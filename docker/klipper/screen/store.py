"""The print files, on both sides of the tunnel.

The screen lists the files that the printer has. So every G-code file of the
server gets a short form there, which moves nothing. And what is only on the
printer is copied into a folder of the server before Klipper prints it.
"""
import asyncio
import contextlib
import json
import os
import pathlib
import sys
import tempfile
import time

import gcode
import link

sys.path.append("/usr/local/bin")
import model    # noqa: E402

FROM_PRINTER = "from-printer"
# Where the printer's app shows the server's files, see app.sh
ON_PRINTER = "/useremain/app/gk/gcodes/Mainsail/"
NEWEST = 100        # so many files, because they take the printer's memory
VERSIONS = pathlib.Path("/opt/printer_data/run/printer-app.json")   # for k3m_updates.py
APP = pathlib.Path("/opt/setup/app/app.json")
LONGEST = 256 << 10     # bytes of a short form
SECONDS = 5         # between two looks into the server's folder


NO_ANSWER = "the printer does not answer"


class PrinterError(Exception):
    pass


def gcodes():
    return model.own("gcodes")


class Store:
    def __init__(self, address, port):
        self.address, self.port = address, port
        self.there = None       # {name: time} of the short forms, None: ask the printer
        self.written = {}       # the same, but only what this program has put there
        self.lock = asyncio.Lock()

    async def ask(self, request, content=b"", target=None):
        """One request to files.py on the printer."""
        reader, writer = await link.connect(self.address, self.port)
        try:
            writer.write(json.dumps(request).encode() + b"\n" + content)
            async with asyncio.timeout(20):
                await writer.drain()
                line = await reader.readline()
            if not line:
                raise PrinterError(NO_ANSWER)
            link.refuse_greeting(line)
            answer = json.loads(line)
            if "error" in answer:
                raise PrinterError(answer["error"])
            if target:
                left = answer["size"]
                while left:
                    async with asyncio.timeout(30):
                        data = await reader.read(1 << 16)
                    if not data:
                        raise PrinterError("the connection ended within the file")
                    target.write(data)
                    left -= len(data)
            return answer
        finally:
            writer.close()

    def here(self):
        found, own = {}, gcodes()
        for place, folders, names in os.walk(own):
            folders[:] = [f for f in folders if not f.startswith(".") and f != FROM_PRINTER]
            for name in names:
                path = pathlib.Path(place, name)
                if name.endswith(".gcode") and not name.startswith("."):
                    with contextlib.suppress(OSError):  # a link to nowhere, or just deleted
                        found[str(path.relative_to(own))] = int(path.stat().st_mtime)
        newest = sorted(found, key=found.get, reverse=True)[:NEWEST]
        return {name: found[name] for name in newest}

    async def put(self, name, time):
        content = await asyncio.to_thread(gcode.short_form, gcodes() / name)
        if len(content) > LONGEST:
            return
        await self.ask({"do": "put", "name": name, "size": len(content), "time": time}, content)

    async def refuse_another(self):
        """After a swap of the printer, it takes some seconds until Klipper has the config for the new one.
        Until then, the files here are the ones of the printer before."""
        try:
            said = str((await self.ask({"do": "version"})).get("model"))
        except PrinterError as error:
            if str(error) == NO_ANSWER:
                raise
            return      # before 0.7.0 it did not know this question
        if model.IDS.get(said, model.active()) != model.active():
            raise PrinterError("it is another printer")

    async def sync(self):
        """Makes the printer's folder look like the server's."""
        async with self.lock:
            if self.there is None:
                await self.refuse_another()
            here = await asyncio.to_thread(self.here)
            if self.there is None:
                files = (await self.ask({"do": "list"}))["files"]
                # An older version of this program may have made other short forms
                self.there = {name: time if self.written.get(name) == time else None
                              for name, (_, time) in files.items() if not name.endswith(".acm")}
            for name in set(self.there) - set(here):
                await self.ask({"do": "delete", "name": name})
                del self.there[name]
            for name, time in here.items():
                if self.there.get(name) != time:
                    await self.put(name, time)
                    self.there[name] = self.written[name] = time

    async def compare_versions(self):
        """Writes down which version of the app the printer has, and which one this server."""
        async with self.lock:
            try:
                printer = (await self.ask({"do": "version"}))["version"]
            except PrinterError as error:
                if str(error) == NO_ANSWER:
                    raise
                printer = "0"       # before 0.7.0 it did not know this question
        new = VERSIONS.with_name(VERSIONS.name + ".new")
        new.write_text(json.dumps({"printer": printer, "here": json.loads(APP.read_text())["version"]}))
        new.replace(VERSIONS)

    async def show(self, path):
        """Lets the screen open the page of this print, which it has not started."""
        try:
            async with asyncio.timeout(15):
                if path.startswith(ON_PRINTER):
                    await self.sync()       # it looks for the preview at once
                await self.ask({"do": "show", "path": path})
        except (OSError, PrinterError, ValueError, TimeoutError) as error:
            print("screen: %s: %s" % (path, str(error) or "no answer"), flush=True)

    async def stay_synced(self):
        last = asked = None
        while True:
            message = None
            try:
                await self.sync()
                if asked is None or time.monotonic() - asked > 600:
                    await self.compare_versions()
                    asked = time.monotonic()
            except (OSError, PrinterError, ValueError, TimeoutError) as error:
                message = str(error) or type(error).__name__
                self.there = asked = None
            if message and message != last:
                print("screen: files: %s" % message, flush=True)
            last = message
            await asyncio.sleep(SECONDS)

    async def spools(self, path):
        """Which spool the screen chose for each colour: {tool in the file: tool of
        Klipper}. The screen writes that beside the file."""
        with tempfile.TemporaryFile() as file:
            try:
                await self.ask({"do": "get", "path": os.path.splitext(path)[0] + ".acm"}, target=file)
            except PrinterError:
                return {}
            file.seek(0)
            chosen = json.load(file).get("ams_box_mapping") or []
        return {entry["paint_index"]: entry["ams_index"] for entry in chosen
                if entry.get("ams_index", -1) >= 0}

    async def prepare(self, path, with_box):
        """Returns the server's name of the file that the screen wants to print."""
        spools = await self.spools(path) if with_box else {}
        name = path.removeprefix(ON_PRINTER)
        source = gcodes() / name if name != path else None
        if source:
            if not source.is_file():
                raise PrinterError("%s is not on the server any more" % name)
            if all(tool == spool for tool, spool in spools.items()):
                return name
        folder = gcodes() / FROM_PRINTER
        folder.mkdir(exist_ok=True)
        target = folder / os.path.basename(path)
        with tempfile.TemporaryDirectory(dir=folder, prefix=".") as parts:
            if not source:
                source = pathlib.Path(parts, "original")
                with open(source, "wb") as file:
                    await self.ask({"do": "get", "path": path}, target=file)
            await asyncio.to_thread(gcode.with_spools, source, pathlib.Path(parts, "new"), spools, path)
            pathlib.Path(parts, "new").replace(target)
        return str(target.relative_to(gcodes()))
