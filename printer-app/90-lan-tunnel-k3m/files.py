#!/usr/bin/env python3
"""files.py DIRECTORY: answers one request of the server, for the printer's screen.

The screen only shows and prints files that the printer has. So the server
puts a short form of its own files into DIRECTORY (previews and comments, nothing
that moves or heats), and fetches a file of the printer when it is to be printed.

A request is one line of JSON, and so is the answer. The content of a file
follows directly after the line that has its "size":

  {"do": "list"}                               what DIRECTORY has: {"files": {name: [size, time]}}
  {"do": "put", "name": ..., "size": ..., "time": ...}
  {"do": "delete", "name": ...}
  {"do": "get", "path": ...}                   a print file of the printer or of its USB stick
  {"do": "show", "path": ...}                  Klipper has started to print this file
  {"do": "spools"}                             what GoKlipper knows of the filament box: {"spools": {slot: spool}}
  {"do": "version"}                            of this app, and which printer it is:
                                               {"version": ..., "model": "20026", "device_type": ...}
  {"do": "set_spools", "spools": {slot: spool}}   only while GoKlipper does not run, it would overwrite them
"""
import json
import os
import re
import shutil
import socket
import sys

READABLE = "/useremain/", "/mnt/udisk/"
KINDS = ".gcode", ".acm"        # .acm: which spool the screen chose for each colour

# GoKlipper keeps the spools without a chip in here, beside other settings
SPOOLS = "/userdata/app/gk/config/ams_config.cfg"

# Where Anycubic's software has the model of the printer. Rinkhals may be made for another one
API, PRINTER = "/userdata/app/gk/config/api.cfg", "/userdata/app/gk/printer.cfg"
MODEL_ID = r'"modelId"\s*:\s*"?(\w+)'
DEVICE_TYPE = r"^device_type\s*[:=][ \t]*(.*?)[ \t\r]*(?:#.*)?$"

GKAPI = "127.0.0.1", 18086      # where the screen asks for everything


def show(path):
    """The screen opens the page of a print by itself. But it only knows the name and
    the picture if gkapi was asked for this print, as the screen would do it. gkapi
    passes that on to the server, which knows from the /./ that it must not print."""
    script = 'SDCARD_PRINT_FILE FILENAME="%s/./%s"' % os.path.split(path)
    request = {"id": 1, "method": "Printer/StartPrint", "params": {"script": script}}
    with socket.create_connection(GKAPI, 5) as line:
        line.sendall(json.dumps(request).encode() + b"\3")
        data = b""
        while b"\3" not in data:
            part = line.recv(4096)
            if not part:
                raise ValueError("gkapi does not answer")
            data += part


def read_spools():
    """All settings of the file. Without it, or if it is damaged, GoKlipper starts with its own."""
    try:
        with open(SPOOLS) as file:
            settings = json.load(file)
        if isinstance(settings, dict):
            if not isinstance(settings.get("filaments"), dict):
                settings["filaments"] = {}
            return settings
    except (FileNotFoundError, ValueError):
        pass
    return None


def write_spools(spools):
    settings = read_spools()
    if settings is None:
        raise ValueError("%s is not readable" % SPOOLS)
    for slot, spool in spools.items():
        if slot not in ("0", "1", "2", "3"):
            raise ValueError("not a slot: %s" % slot)
        settings["filaments"][slot] = spool
    part = SPOOLS + ".part"
    with open(part, "w") as file:
        json.dump(settings, file, separators=(",", ":"))
        file.flush()
        os.fsync(file.fileno())     # the power may go at any time
    os.chmod(part, os.stat(SPOOLS).st_mode & 0o777)
    os.replace(part, SPOOLS)


def said_in(path, pattern):
    """What the file says there, or nothing if it does not say it, or says different things."""
    try:
        with open(path, errors="replace") as file:
            found = set(re.findall(pattern, file.read(), re.M))
    except OSError:
        return ""
    return found.pop() if len(found) == 1 else ""


def inside(directory, name):
    path = os.path.realpath(os.path.join(directory, name))
    if not path.startswith(directory + os.sep) or not path.endswith(KINDS):
        raise ValueError("not a print file: %s" % name)
    return path


def answer(request, directory, source, target):
    do = request["do"]
    if do == "list":
        files = {}
        for place, _, names in os.walk(directory):
            for path in (os.path.join(place, name) for name in names if name.endswith(KINDS)):
                stat = os.stat(path)
                files[os.path.relpath(path, directory)] = [stat.st_size, int(stat.st_mtime)]
        return {"files": files}
    if do == "get":
        path = os.path.realpath(request["path"])
        if not path.startswith((directory + os.sep, *READABLE)) or not path.endswith(KINDS):
            raise ValueError("not a print file: %s" % path)
        with open(path, "rb") as file:
            size = os.fstat(file.fileno()).st_size
            target.write(json.dumps({"size": size}).encode() + b"\n")
            shutil.copyfileobj(file, target, 1 << 16)
        return None
    if do == "show":
        show(request["path"])
        return {}
    if do == "version":
        with open(os.path.join(os.path.dirname(os.path.realpath(__file__)), "app.json")) as file:
            return {"version": json.load(file)["version"], "model": said_in(API, MODEL_ID),
                    "device_type": said_in(PRINTER, DEVICE_TYPE)}
    if do == "spools":
        return {"spools": (read_spools() or {}).get("filaments", {})}
    if do == "set_spools":
        write_spools(request["spools"])
        return {}
    path = inside(directory, request["name"])
    if do == "delete":
        os.unlink(path)
        while os.path.dirname(path) != directory:
            path = os.path.dirname(path)
            if os.listdir(path):
                break
            os.rmdir(path)
    elif do == "put":
        os.makedirs(os.path.dirname(path), exist_ok=True)
        part = directory + ".part"
        left = request["size"]
        with open(part, "wb") as file:
            while left:
                data = source.read(min(left, 1 << 16))
                if not data:
                    raise ValueError("the connection ended within a file")
                file.write(data)
                left -= len(data)
        os.utime(part, (request["time"], request["time"]))
        os.replace(part, path)
    else:
        raise ValueError("unknown request: %s" % do)
    return {}


def main():
    source, target = sys.stdin.buffer, sys.stdout.buffer
    line = source.readline()
    if not line:
        return
    try:
        result = answer(json.loads(line), os.path.realpath(sys.argv[1]), source, target)
    except (OSError, ValueError, KeyError) as error:
        result = {"error": str(error)}
    if result is not None:
        target.write(json.dumps(result).encode() + b"\n")
    target.flush()


if __name__ == "__main__":
    main()
