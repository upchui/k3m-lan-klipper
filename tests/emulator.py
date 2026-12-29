#!/usr/bin/env python3
"""Runs the emulated printer of emulator/ from the first start to its reset.

Not part of tests/run.sh: it downloads Anycubic's firmware, once, and takes some
minutes. It uses a project of its own, so a running emulator is left alone. With
--keep, the containers stay for a look.
"""
import argparse
import json
import os
import re
import subprocess
import time

from harness import API, ROOT, run

# EMULATOR_SUFFIX: for a second one at the same time. Never the project of an emulator in use
PROJECT = "k3mtest-emulator" + os.environ.get("EMULATOR_SUFFIX", "")


def data():
    """The server's folder with everything of the emulated printer, see docker/klipper/model.py."""
    return "/opt/printer_data" + ("" if os.environ.get("PRINTER_MODEL", "K3M") == "K3M" else "/" + os.environ["PRINTER_MODEL"])

# Runs in the container with the world file: what the hardware does right now
WORLD = """
import json, pathlib, sys, time
sys.path.insert(0, "/emulator")
import world
w = world.attach(pathlib.Path("/run/k3m/world"))
printed = sum(w.path[i][3] > 0 for i in range(min(w.path_head, world.PATH_POINTS)))
print(json.dumps(dict(world.plain(w), now=time.monotonic(), printed=printed)))
"""
SWITCH = """
import asyncio, sys
sys.path.insert(0, "/viewer")
import server
asyncio.run(server.tunnel.switch(%r))
"""
APP = """
import asyncio, json, sys
sys.path.insert(0, "/viewer")
import server
print(json.dumps(asyncio.run(server.tunnel.call("GET"))))
"""
# Upload a file to the printer's own Moonraker, or read it there
FILE = """
import asyncio, sys
from aiohttp import ClientSession, FormData
async def main():
    async with ClientSession("http://printer:7125") as session:
        if sys.argv[1] == "write":
            form = FormData()
            form.add_field("file", b"; a line\\n" * 500000, filename="kept.gcode")
            reply = await session.post("/server/files/upload", data=form)
        else:
            reply = await session.get("/server/files/gcodes/kept.gcode")
            assert await reply.read() == b"; a line\\n" * 500000, "the file is damaged"
        reply.raise_for_status()
asyncio.run(main())
"""
# To the USB stick, as the web page does it. Rinkhals copies this file when it starts.
STICK = """
import asyncio, sys
from aiohttp import ClientSession
async def main():
    url = "http://127.0.0.1:8090"
    async with ClientSession(raise_for_status=True) as session:
        if sys.argv[1] == "write":
            reply = await session.put(url + "/upload", data=b"# from the stick\\n",
                                      headers={"Origin": url})
            print(await reply.json())
        else:
            reply = await session.get("http://printer:7125/server/files/config/printer.custom.cfg")
            assert await reply.read() == b"# from the stick\\n"
asyncio.run(main())
"""
# What the printer's own Moonraker says about GoKlipper
GOKLIPPER = """
import json, urllib.request
with urllib.request.urlopen("http://printer:7125/printer/info", timeout=20) as reply:
    print(json.load(reply)["result"]["state"])
"""
# Dots of the touchscreen, which is 480 x 272 and stands upright: X, Y and the last X.
# Over VNC, as the web page
SCREEN = """
import socket, struct, sys
s = socket.socket(socket.AF_UNIX)
s.connect("/run/k3m/screen.sock")
s = s.makefile("rwb", 0)
def read(size):
    data = b""
    while len(data) < size:
        data += s.read(size - len(data))
    return data
def send(data, size):
    s.write(data)
    return read(size)
send(read(12), 0)
send(b"\\1", read(1)[0] + 4)
width, height, _, name = struct.unpack(">HH16sI", send(b"\\1", 24))
read(name)
"""
DOT = SCREEN + """
s.write(struct.pack(">BBHi", 2, 0, 1, 0))
s.write(struct.pack(">BBHHHH", 3, 0, 0, 0, width, height))
u, v, last = map(int, (sys.argv + sys.argv[1:2])[1:4])
left = width * height
while left:
    for _ in range(struct.unpack(">2xH", read(4))[0]):
        x, y, w, h, _ = struct.unpack(">HHHHi", read(12))
        part = read(w * h * 4)
        left -= w * h
        for row in range(height - 1 - last, height - u):
            if x <= v < x + w and y <= row < y + h:
                print(*part[((row - y) * w + v - x) * 4:][2::-1])
"""

# A finger on X, Y
TAP = SCREEN + """
import time
u, v = map(int, sys.argv[1:])
s.write(struct.pack(">BBHi", 2, 0, 1, 0))   # the printer only feels a finger of somebody who looks
s.write(struct.pack(">BBHHHH", 3, 0, 0, 0, width, height))
for down in 1, 0:
    s.write(struct.pack(">BBHH", 5, down, v, height - 1 - u))
    time.sleep(0.25)
"""
# Long enough to look at the screen. First the preparation, then two layers
PRINT = """; estimated printing time (normal mode) = 1m 0s
G1 X100 Y100 Z20 F9000
G4 P20000
;LAYER_CHANGE
G1 X120
G4 P15000
;LAYER_CHANGE
G1 X100
"""
CONTROL = """
import socket, sys
s = socket.socket(socket.AF_UNIX)
s.connect("/run/k3m/control.sock")
s.sendall(sys.argv[1].encode() + b"\\n")
print(s.makefile().readline())
"""
# What the page "Setup" sends, or {}: how far it is
SETUP = """
import socket, sys
s = socket.socket(socket.AF_UNIX)
s.connect("/opt/printer_data/run/setup.sock")
s.sendall(sys.argv[1].encode() + b"\\n")
print(s.makefile().readline())
"""
# Someone who wants to get into the tunnel, and sends 100 bytes to the port
STRANGER = """
import socket, sys
with socket.create_connection((sys.argv[1], int(sys.argv[2])), 10) as line:
    line.settimeout(10)
    said = b""
    try:
        line.sendall(bytes(100))
        while part := line.recv(1000):
            said += part
    except ConnectionError:
        pass
print(said[:4].decode(), len(said))
"""


def compose(*args):
    # Port 0: any free one
    return run("docker", "compose", "--progress", "quiet", "-p", PROJECT,
               "-f", str(ROOT / "emulator/compose.yaml"), *args,
               env={"EMULATOR_PORT": "0", "WEB_PORT": "0", **os.environ})


def python(service, code, *args):
    return run("docker", "exec", "%s-%s-1" % (PROJECT, service), "python3", "-c", code, *args)


def printer():
    return json.loads(run("docker", "exec", PROJECT + "-printer-1", "cat", "/run/k3m/printer.json"))


def hardware():
    return json.loads(python("printer", WORLD))


def control(command, **arguments):
    reply = json.loads(python("printer", CONTROL, json.dumps(dict(arguments, command=command))))
    assert reply["ok"], reply


def klipper(method, timeout=90, **params):
    reply = json.loads(python("klipper", API, json.dumps(
        dict(id=1, method=method, params=params)), str(timeout)))
    if "error" in reply:
        raise RuntimeError(" / ".join(reply["error"]["message"].split("\n")[:4]))
    return reply["result"]


def gcode(script, timeout=90):
    klipper("gcode/script", timeout, script=script)


def query(name):
    return klipper("objects/query", objects={name: None})["status"][name]


def settings():
    return {p["key"]: p["value"] for p in json.loads(python("viewer", APP))["properties"]}


def box():
    return json.loads(run("docker", "exec", PROJECT + "-printer-1", "cat", "/run/k3m/ace.json"))


def boxes():
    """(whether the ACE is switched on, how many boxes answer the driver). Switched off, it
    asks none, then it is the number of those that it is prepared for."""
    known = [name for name in klipper("objects/list")["objects"] if name.startswith("ace_instance_")]
    on = query("output_pin ACE_Pro")["value"]
    silent = [query(name)["silent_for"] for name in known]
    return on, sum(s is not None and s < 5 for s in silent) if on else len(known)


def prepared():
    """For how many boxes the driver is prepared, whether they answer or not."""
    return sum(name.startswith("ace_instance_") for name in klipper("objects/list")["objects"])


def wait(what, condition, timeout):
    start = time.monotonic()
    while True:
        try:
            result = condition()
            if result:
                return result
        except (RuntimeError, ValueError):
            pass  # not there yet
        if time.monotonic() - start > timeout:
            raise SystemExit("FAILED  %s: not within %d s" % (what, timeout))
        time.sleep(1)


def step(text, start):
    print("ok  %4d s  %s" % (time.monotonic() - start, text), flush=True)


def server():
    """The addresses that Docker has given to Klipper."""
    return run("docker", "inspect", PROJECT + "-klipper-1", "--format",
               "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}").split()


def install(new_key=False, **options):
    """With the page "Setup". new_key: with the button for another printer at the same address."""
    def ask(**request):
        return json.loads(python("klipper", SETUP, json.dumps(request)))

    def done():
        job = ask()["job"]
        return not job["running"] and job
    wait("the page \"Setup\"", ask, 60)
    # After power-on the printer needs a while until it has a network
    wait("the printer's SSH", lambda: python(
        "klipper", "import socket; print(socket.create_connection(('printer', 22), 5).recv(3))"), 120)
    reply = ask(action="install", host="printer", user="root", password="rockchip", new_key=new_key,
                options=dict(options, screen=True))
    assert "error" not in reply, reply
    job = wait("the page \"Setup\"", done, 300)
    assert not job["error"], job


def stranger(network, port):
    return run("docker", "run", "--rm", "--network", network, "--entrypoint", "python",
               "ghcr.io/upchui/k3m-lan-klipper/klipper:" + os.environ.get("IMAGE_TAG", "latest"), "-c", STRANGER, printer()["address"], str(port)).strip()


def stop_button():
    red, green, blue = map(int, python("viewer", DOT, "160", "447").split())
    return red > 200 and green < 100 and blue < 100


def pause_button():
    """It is dark while it is locked."""
    return stop_button() and int(python("viewer", DOT, "40", "447").split()[2]) > 200


def bridge():
    """The tunnel app's symbol in the bar on top. Its place depends on the other symbols, which
    are white or grey. Behind a message, as at the end of a print, everything is darker."""
    for dot in python("viewer", DOT, "172", "13", "271").splitlines():
        red, green, blue = map(int, dot.split())
        for name, colour in ("green", (70, 215, 110)), ("orange", (255, 150, 30)):
            light = max(red, green, blue) / max(colour)
            if light > 0.1 and all(abs(now - c * light) < 4 for now, c in zip((red, green, blue), colour)):
                return name
    return None


def ready():
    return klipper("info")["state"] == "ready"


def main():
    start = time.monotonic()
    compose("up", "-d", "--build")
    step("everything is built and started", start)

    wait("the printer starts", lambda: printer()["booted"], 180)
    step("Anycubic's software talks to both MCU boards", start)
    wait("the address", lambda: printer()["address"], 60)
    assert not printer()["installed"], "only the original software may run here"
    step("it has asked for an address on the wired network, without Rinkhals", start)
    wait("the installation", lambda: len(printer()["installed"]) == 2, 420)
    step("Rinkhals and the tunnel app are installed from the USB stick", start)
    assert "the ACE gets requests" in run("docker", "logs", PROJECT + "-printer-1")
    step("it talks to the filament box", start)

    wait("the server's address in the app", lambda: settings()["allowed_client"] in server(), 240)
    step("the tunnel app knows the server's address", start)
    wait("Rinkhals' web page", lambda: python("viewer", SWITCH % True) == "", 180)
    wait("Klipper", ready, 60)
    version = re.search(r"Loaded MCU 'mcu' \d+ commands \((\S+)", run(
        "docker", "exec", PROJECT + "-klipper-1", "cat", data() + "/logs/klippy.log"))[1]
    wait("the symbol of the bridge", lambda: bridge() == "green", 5)
    step("Klipper on the server has taken over, MCU firmware %s" % version, start)

    gcode("G28")
    gcode("G1 X100 Y120 Z20 F9000\nM400")
    axis = [a["pos"] for a in hardware()["axis"]]
    assert all(abs(a - b) < 0.5 for a, b in zip(axis, (100, 120, 120, 20))), axis
    step("homed, and the motors have moved to where Klipper wants them", start)

    run("docker", "exec", "-i", PROJECT + "-klipper-1", "sh", "-c",
        "cat > %s/gcodes/screen.gcode" % data(), input=PRINT)
    # The red button that stops a print. Without a print, this is the bar with the pages
    assert not stop_button(), "the screen shows a print"
    gcode("SDCARD_PRINT_FILE FILENAME=screen.gcode")
    wait("the page of the print on the printer's own screen", stop_button, 25)
    wait("the button for a pause", pause_button, 30)
    wait("the end of the print", lambda: query("print_stats")["state"] == "complete", 60)
    step("the printer's own screen shows a print that was started on the server", start)

    gcode("M140 S50\nM104 S210")
    wait("the filament box", lambda: query("ace_instance_0")["status"] == "ready", 30)
    wait("the nozzle to get hot", lambda: hardware()["nozzle"]["temp"] > 200, 120)
    gcode("T2", 240)
    tips = [slot["tip"] for slot in box()["slots"]]
    assert tips[2] >= box()["head"] and not any(tips[:2] + tips[3:]), tips
    step("the third spool is loaded from the box, through the tunnel", start)

    gcode("G1 X100 Y100 Z0.2 F9000\nM83\n" + "".join(
        "G1 X%d Y%d E3 F3000\n" % p for p in ((160, 100), (160, 160), (100, 160), (100, 100)))
        + "M400")
    before = hardware()
    assert before["bed"]["temp"] > 30 and before["printed"] > 3, before
    step("printed a square", start)

    # The model of the filament has a right value for the pressure advance
    for softness in .05, .02:
        control("softness", seconds=softness)
        gcode("MOVE_FLUSH_POS\nFLOW_CALIBRATE MATERIAL=PETG", 120)
        found = query("extruder")["pressure_advance"]
        assert abs(found - softness) < .004, (found, softness)
    step("the flow calibration has found the pressure advance of two filaments", start)

    gcode("TURN_OFF_HEATERS")
    control("ace", box=1, plugged=True)
    wait("a second filament box", lambda: boxes() == (1, 2) and ready(), 90)
    gcode("G28\nM104 S210\nMOVE_HEAT_POS\nM109 S210", 300)
    gcode("T5", 300)
    tips = [slot["tip"] for slot in box()["slots"] + box()["second"]["slots"]]
    assert tips[5] >= box()["head"] and sum(tip > box()["hub"] for tip in tips) == 1, tips
    step("a second box was found, and its second spool has replaced the one of the first", start)

    gcode("TURN_OFF_HEATERS")
    control("ace", box=1, plugged=False)
    control("ace", plugged=False)
    wait("printing without a box", lambda: boxes() == (0, 1) and ready(), 150)
    control("load", index=0)    # by hand, as from the spool holder
    gcode("G28\nM104 S210\nMOVE_HEAT_POS\nM109 S210", 300)
    run("docker", "exec", "-i", PROJECT + "-klipper-1", "sh", "-c",
        "cat > %s/gcodes/runout.gcode" % data(), input="G90\nM83\nG1 X100 Y100 Z5 F6000\n" + "".join(
            "G1 X%d E4 F1200\n" % x for x in (200, 100) * 6) + "M400\n")
    gcode("SDCARD_PRINT_FILE FILENAME=runout.gcode")
    time.sleep(12)
    assert query("print_stats")["state"] == "printing"
    control("load", index=None)
    wait("the pause without filament", lambda: query("print_stats")["state"] == "paused", 20)
    printed = query("virtual_sdcard")["file_position"]
    control("load", index=1)    # while the head still moves to the side
    wait("the new filament to be pulled in", lambda: not query("gcode_macro _FILAMENT_INSERTED")["waiting"]
         and query("idle_timeout")["state"] == "Ready", 90)
    assert query("virtual_sdcard")["file_position"] == printed
    gcode("INSERT_RESUME_PRINT", 120)
    wait("the end of the print", lambda: query("print_stats")["state"] == "complete", 120)
    step("without a box: paused when the filament ended, new one pulled in, printed to the end", start)
    gcode("TURN_OFF_HEATERS")
    control("load", index=2)
    control("ace", plugged=True)
    wait("the box again", lambda: boxes() == (1, 1) and ready(), 90)
    gcode("M140 S50\nM109 S210", 200)
    # The printer's messages about the filament and the end of the print darken the symbol
    for dot in ("138", "333"), ("133", "386"):
        python("viewer", TAP, *dot)
        time.sleep(2.5)
    wait("the symbol of the bridge", lambda: bridge() == "green", 30)

    control("cable", on=False)
    pulled = hardware()["now"]
    time.sleep(12)
    assert klipper("info")["state"] == "startup", klipper("info")
    assert bridge() == "orange"
    after = hardware()
    seconds = {name: after[name]["last_on"] - pulled for name in ("bed", "nozzle")}
    assert all(s < 5 for s in seconds.values()) and not (
        after["bed"]["on"] or after["nozzle"]["on"]), after
    step("cable pulled: heaters off after %.1f s (bed) and %.1f s (nozzle)" % (
        seconds["bed"], seconds["nozzle"]), start)

    control("cable", on=True)
    wait("Klipper after the cable is back", ready, 60)
    assert not hardware()["bed"]["on"] and not hardware()["nozzle"]["on"]
    step("Klipper has connected again by itself, with the heaters off", start)

    wait("the tunnel's end", lambda: python("viewer", SWITCH % False) == "", 120)
    assert bridge() is None
    wait("GoKlipper without a power cycle",
         lambda: python("viewer", GOKLIPPER).strip() == "ready", 180)
    step("the tunnel is switched off: the printer's own software is back", start)

    control("power_cycle")
    wait("the printer after the power cycle", lambda: printer()["booted"], 180)
    received = hardware()["mcu"][0]["rx_bytes"]
    wait("GoKlipper", lambda: hardware()["mcu"][0]["rx_bytes"] > received + 1000, 180)
    step("after a power cycle the printer runs GoKlipper again", start)

    install(start=True, autostart=True)
    assert ready()
    # The power goes at once: everything has to be stored already
    control("power_cycle")
    wait("the end of the connection", lambda: not ready(), 60)
    wait("Klipper after a power cycle, by itself", ready, 240)
    wait("the symbol of the bridge", lambda: bridge() == "green", 30)
    now = hardware()
    assert not now["bed"]["on"] and not now["nozzle"]["on"], now
    step("with the tunnel at every start: after a power cycle Klipper is ready by itself", start)

    # The ACE is not connected here, so its port is free
    for port in 7010, 7021:
        assert stranger(PROJECT + "_lan", port) == "0", port
    said = stranger("container:%s-klipper-1" % PROJECT, 7010)
    assert said == "K3M1 36", said      # the question for the key, and nothing after it
    # Klipper is ready while the printer still starts its other programs, on one core. Homing then
    # mostly ends with a timeout (5 of 6 times, none of 3 after this pause)
    time.sleep(45)
    gcode("G28")
    assert query("toolhead")["homed_axes"] == "xyz"
    # Anycubic's firmware is older than Klipper, and Mainsail would show a warning for each MCU
    assert query("configfile")["warnings"] == [], query("configfile")["warnings"]
    step("nobody else gets into the tunnel, not even with the server's address", start)

    install(start=False, autostart=False)
    wait("GoKlipper", lambda: python("viewer", GOKLIPPER).strip() == "ready", 180)
    wait("the printer's Moonraker", lambda: python("viewer", FILE, "write") == "", 240)
    time.sleep(45)  # until Linux has written it to the storage
    kept, spools, before = settings(), box()["slots"], hardware()
    assert kept["allowed_client"] and spools[2]["tip"] and spools[2]["left"] < 1, (kept, spools)
    name = "printer.custom.cfg"
    control("usb_add", files=[dict(file=python("viewer", STICK, "write").strip(), name=name)])
    assert printer()["usb"] and printer()["files"] == [name], printer()
    compose("down")
    compose("up", "-d", "--pull", "never")
    wait("the printer after the containers were removed", lambda: printer()["booted"], 180)
    after = hardware()
    assert box()["slots"] == spools and after["printed"] == before["printed"], (box(), after)
    assert all(abs(after["axis"][i]["pos"] - before["axis"][i]["pos"]) < 0.01 for i in range(4))
    wait("the file in the printer", lambda: python("viewer", FILE, "read") == "", 240)
    # Docker has given out new addresses, and the emulator enters the server's
    wait("the server's new address", lambda: settings()["allowed_client"] in server(), 60)
    assert dict(settings(), allowed_client="") == dict(kept, allowed_client=""), settings()
    step("\"down\" and \"up\": files, settings, spools and the print on the bed are still there",
         start)
    wait("the file from the USB stick", lambda: python("viewer", STICK, "read") == "", 60)
    control("usb_remove", name=name)
    assert printer()["usb"] and not printer()["files"], printer()
    step("the USB stick was still plugged in, and the printer has read it", start)

    control("clear_bed")
    assert not hardware()["printed"]
    control("reset")
    assert not printer()["installed"] and not any(slot["tip"] for slot in box()["slots"])
    wait("the printer after the reset", lambda: printer()["booted"], 180)
    time.sleep(20)  # Rinkhals would be there by now
    try:
        settings()
    except RuntimeError:
        pass
    else:
        raise AssertionError("the printer still has Rinkhals")
    step("after a reset it is a new printer", start)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", choices=("K3M", "K3MV2"), default="K3M", help="which printer")
    parser.add_argument("--keep", action="store_true", help="do not remove the containers")
    args = parser.parse_args()
    os.environ["PRINTER_MODEL"] = args.model
    clean = ["%s_%s" % (PROJECT, name) for name in
             ("state", "state-k3mv2", "hardware", "config", "gcodes", "logs", "run", "database", "k3mv2")]
    compose("down")
    run("docker", "volume", "rm", "-f", *clean)  # the download stays
    try:
        main()
    except (RuntimeError, subprocess.SubprocessError, AssertionError):
        print(run("docker", "logs", "--tail", "20", PROJECT + "-printer-1", check=False))
        print(run("docker", "exec", PROJECT + "-klipper-1", "sh", "-c",
                  "grep -v Stats %s/logs/klippy.log | tail -n 60" % data(), check=False))
        raise
    finally:
        if not args.keep:
            compose("down")
            run("docker", "volume", "rm", "-f", *clean)
