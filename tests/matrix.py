#!/usr/bin/env python3
"""Runs an emulated printer, the Kobra 3 Max or the V2, with every combination of filament boxes: none, one or two ACE Pro,
one or two ACE 2 Pro. And what happens in between: "switch" goes from the ACE Pro to the ACE 2 Pro on a
running installation, "both" connects them at the same time, and "swap" puts the other printer at the
same address and back. Nothing here is a real printer or a real box.

Not part of tests/run.sh: each combination takes 15 to 25 minutes. It uses the project of
emulator.py, so not both at the same time.

  tests/matrix.py                     everything
  tests/matrix.py none ace-1 ace2-2   only these
  tests/matrix.py --model K3MV2       the same with the Kobra 3 Max V2
  tests/matrix.py --table *.json      runs nothing, prints the tables of these results

GitHub runs all of them at the same time, each on a machine of its own, see .github/workflows/ci.yml.
Only "both" is left out there: the two generations do not work together.

The results are added to a JSON file (--results), and printed as a table for a pull request.
"""
import argparse
import json
import os
import pathlib
import subprocess
import threading
import time
import traceback

import emulator as emu
from emulator import control, gcode, hardware, klipper, query, ready, wait

BOXES = {"none": (0, 1), "ace-1": (1, 1), "ace-2": (2, 1), "ace2-1": (1, 2), "ace2-2": (2, 2)}
TITLES = {"none": "no box", "ace-1": "1x ACE Pro", "ace-2": "2x ACE Pro", "ace2-1": "1x ACE 2 Pro",
          "ace2-2": "2x ACE 2 Pro", "switch": "ACE Pro, ACE 2 Pro and back", "both": "one of each",
          "swap": "V1, V2 and back"}
# What is different in Klipper's config, see config/profiles, and the name in Mainsail
MODELS = {"K3M": (-2000, 472.7, "Kobra 3 Max", "Kobra-3-Max"),
          "K3MV2": (-1200, 471.2, "Kobra 3 Max V2", "Kobra-3-Max-V2")}
# The V2 of the emulator has its own hardware, see docs/k3m-v2.md. This is what Anycubic's firmware for it says:
# the PID values of the nozzle, and where the knife is
PID_V2, KNIFE_V2 = {"pid_Kp": 19.792, "pid_Ki": 1.807, "pid_Kd": 54.179}, 471.2
# Runs on the printer, as its owner would do it over SSH
SSH = """
import asyncio, sys
sys.path.insert(0, "/opt/setup")
import ssh
def heard(key, value):
    print(key + "=" + value)
asyncio.run(ssh.Printer("printer", 22, "root", "rockchip").run(sys.argv[1], b"", heard))
"""
LOGS = """tail -n 15 /tmp/90-lan-tunnel-k3m/tunnel.log | sed 's/^/tunnel=/'
tail -n 15 /tmp/rinkhals/rinkhals.log | sed 's/^/rinkhals=/'"""
# What the printer's own software says about the boxes, over its own Moonraker
HUBS = """
import json, urllib.request
with urllib.request.urlopen("http://printer:7125/printer/objects/query?filament_hub", timeout=20) as reply:
    print(json.dumps(json.load(reply)["result"]["status"]["filament_hub"]))
"""

MESSAGE = """
import json, urllib.request
with urllib.request.urlopen("http://printer:7125/printer/info", timeout=20) as reply:
    print(json.load(reply)["result"]["state_message"])
"""

# What a browser gets from the server
WEB = """
import json, sys, urllib.request
request = urllib.request.Request("http://mainsail" + sys.argv[1], sys.argv[2].encode() or None,
                                 {"Content-Type": "application/json"})
with urllib.request.urlopen(request, timeout=20) as reply:
    print(json.dumps(json.load(reply)["result"]))
"""


def web(path, **data):
    try:
        return json.loads(emu.python("klipper", WEB, path, json.dumps(data) if data else ""))
    except (RuntimeError, ValueError):      # Moonraker starts, or there is no such thing
        return None


class Stalls(threading.Thread):
    """When this computer stood still. Klipper sends the next command for a heater only 0.1 to 0.3 s ahead. If it
    comes later, the emulated MCU stops with "Timer too close". That says nothing about a real printer."""

    def __init__(self):
        super().__init__(daemon=True)
        self.found = []

    def run(self):
        last = time.monotonic()
        while True:
            time.sleep(.01)
            now = time.monotonic()
            if now - last > .15:
                self.found.append((now - last, time.strftime("%H:%M:%S", time.gmtime())))
            last = now

    def __str__(self):
        worst = ", ".join("%.2f s until %s" % one for one in sorted(self.found, reverse=True)[:5])
        return "This computer stood still %d times for more than 0.15 s%s" % (len(self.found), worst and ": " + worst)


stalls = Stalls()


def slow_printer():
    """The same for the emulated printer alone, from printer/qemu/clock.c and mmc.c."""
    lines = emu.run("docker", "logs", "-t", emu.PROJECT + "-printer-1", check=False).split("\n")
    found = [line for line in lines if "stood still for" in line or " the storage" in line]
    return "\n".join(["The emulated printer stood still %d times" % len(found), *found[-20:]])


def explain(error):
    """All that is known about a failed step. Later it may be gone: the next one can start another printer."""
    print("::group::More about it\n%s\n%s" % (error, stalls))
    for look in (lambda: emu.run("docker", "logs", "-t", "--tail", "40", emu.PROJECT + "-printer-1"),
                 lambda: emu.python("klipper", SSH, LOGS)):
        try:
            print(look())
        except (RuntimeError, SystemExit, subprocess.SubprocessError) as why:
            print("cannot look: " + " ".join(str(why).split())[-300:])
    print("::endgroup::", flush=True)


def the_printer():
    """It has started. The file that says so may still be from before, so it also has to answer."""
    wait("the printer", lambda: hardware() and emu.printer()["booted"] and len(emu.printer()["installed"]) == 2, 900)


def tips():
    first = emu.box()
    return [slot["tip"] for one in (first, first["second"]) for slot in one["slots"]]


def printing(name, lines, start="G90\nM83\n"):
    emu.run("docker", "exec", "-i", emu.PROJECT + "-klipper-1", "sh", "-c",
            "cat > %s/gcodes/%s.gcode" % (emu.data(), name), input=start + "\n".join(lines) + "\n")
    gcode("SDCARD_PRINT_FILE FILENAME=%s.gcode" % name)


def state(wanted, timeout):
    wait("the print to be " + wanted, lambda: query("print_stats")["state"] == wanted, timeout)


def lines(count, extrude=2, speed=1200):
    return ["G1 X%d Y150 E%g F%d" % (200 if i % 2 else 100, extrude, speed) for i in range(count)]


def cut():
    """How often the emulated V2 has cut the filament, and how often it came out in one piece. The V1 has no knife."""
    first = emu.box()
    return hardware().get("cuts"), sum(one.get("uncut", 0) for one in (first, first["second"]))


class Combination:
    def __init__(self, name):
        self.count, self.generation = BOXES[name]

    def boxes(self):
        """What the driver should have."""
        return (1, self.count) if self.count else (0, 1)

    def set_up(self):
        control("ace", box=0, plugged=False)
        control("ace", box=1, plugged=False)
        for box in 0, 1:
            control("generation", box=box, value=self.generation)
            for index in range(4):
                control("slot", box=box, index=index, empty=False, left=330000, tail=0, chip=True)
        # The filament backup wants the same material and colour. Two boxes have the same four spools,
        # in a single one the second spool becomes the same as the first
        control("slot", index=1, color=[30, 30, 34] if self.count == 1 else [236, 236, 230])
        control("load", index=None)
        control("clear_bed")
        for box in range(self.count):
            control("ace", box=box, plugged=True)

    def install(self):
        emu.install(start=True, autostart=False, ace=True)

    def takeover(self):
        wait("Klipper", ready, 90)
        # Its other programs are still starting, on one core. Homing would often end with a timeout
        time.sleep(45)
        assert not hardware()["bed"]["on"] and not hardware()["nozzle"]["on"]
        self.right_config()

    def right_config(self):
        info = klipper("info")
        assert info["config_file"] == emu.data() + "/config/printer.cfg", info["config_file"]
        profile = query("gcode_macro _PRINTER_PROFILE")
        found = (query("configfile")["settings"]["cs1237"]["sensitivity"], profile["cutter_position"],
                 profile["name"], info["hostname"])
        assert found == MODELS[os.environ["PRINTER_MODEL"]], found
        wait("Mainsail for this printer", lambda: (web("/server/k3m/printer") or {}).get("model")
             == os.environ["PRINTER_MODEL"], 60)

    def detection(self):
        wait("the boxes", lambda: emu.boxes() == self.boxes() and ready(), 240)
        # Without one that was there before, Klipper starts again when it has had nothing to do for a while.
        # That would be in the middle of a later step
        wait("the number of boxes", lambda: emu.prepared() == max(self.count, 1) and ready(), 120)
        for i in range(self.count):
            box = query("ace_instance_%d" % i)
            assert box["protocol"] == {1: "ace1_json", 2: "ace2_proto"}[self.generation], box["protocol"]
            wait("the chips", lambda i=i: [slot["material"] for slot in query("ace_instance_%d" % i)["slots"]]
                 == ["PLA", "PLA", "PLA", "PETG"], 60)
        if self.count:
            wait("the box in Mainsail's menu", lambda: (web("/server/k3m/printer") or {}).get("page")
                 == {1: "/embed/ace-pro", 2: "/embed/ace-2-pro"}[self.generation], 20)

    def homing(self):
        gcode("G28", 200)
        assert query("toolhead")["homed_axes"] == "xyz"

    def bed_mesh(self):
        gcode("BED_MESH_CALIBRATE", 900)
        assert len(query("bed_mesh")["probed_matrix"]) >= 3
        return "the nozzle was pressed into the bed by at most %.3f mm" % hardware()["max_strain"]

    def heaters_of_the_v2(self):
        """Only the V2 has heaters that behave as those that Anycubic has measured."""
        gcode("M140 S60")
        gcode("G1 X100 Y100 Z50 F6000")
        gcode("PID_CALIBRATE HEATER=extruder TARGET=210", 900)
        found = query("configfile")["save_config_pending_items"]["extruder"]
        for name, right in PID_V2.items():
            assert abs(float(found[name]) / right - 1) < .25, (name, found[name], right)
        gcode("M109 S210", 300)
        held = []
        for _ in range(30):
            held.append(query("extruder")["temperature"])
            time.sleep(1)
        # A real one holds it within 0.4 degrees, but not yet right after it has got there
        assert 208.5 < min(held) and max(held) < 211.5, held
        return "nozzle: " + ", ".join("%s %s, Anycubic %s" % (name, found[name], right) for name, right in PID_V2.items())

    def knife_of_the_v2(self):
        """Its place is the one in Anycubic's firmware: a little before it nothing is cut."""
        gcode("G28 X\nG1 X445 F9600\nM400")
        before = hardware()["cuts"]
        gcode("G1 X%g F600\nM400" % (KNIFE_V2 - .5))
        assert hardware()["cuts"] == before, "cut too early"
        gcode("G1 X445 F9600\nCUT_TIP\nM400", 60)
        assert hardware()["cuts"] == before + 1, (before, hardware()["cuts"])

    def heating(self):
        gcode("M140 S50\nM104 S210\nMOVE_HEAT_POS\nM109 S210", 300)
        wait("the bed", lambda: hardware()["bed"]["temp"] > 30, 120)     # the nozzle may have been hot
        now = hardware()
        assert now["nozzle"]["temp"] > 200 and now["bed"]["temp"] > 30, now

    def small_print(self):
        if self.count:
            gcode("T0", 400)
        else:
            control("load", index=0)    # by hand, as from the spool holder
        before = hardware()["printed"]
        printing("small", ["G1 X100 Y150 Z0.3 F6000", *lines(12), "M400"])
        state("complete", 120)
        assert hardware()["printed"] > before

    def tool_change(self):
        tools, (cuts, uncut) = (2, 5, 1) if self.count == 2 else (2, 1), cut()
        for tool in tools:
            gcode("T%d" % tool, 400)
            now, head = tips(), emu.box()["head"]
            assert now[tool] >= head and sum(tip >= head for tip in now) == 1, now
        if cuts is not None:
            assert cut() == (cuts + len(tools), uncut), (cuts, uncut, cut())
            return "cut %d times" % len(tools)

    def multi_colour(self):
        tools = (0, 6, 3) if self.count == 2 else (0, 3)
        printing("colours", ["G1 X100 Y150 Z0.3 F6000", *(line for tool in tools for line in ("T%d" % tool, *lines(4))),
                             "M400"])
        state("complete", 900)
        assert tips()[tools[-1]] >= emu.box()["head"], tips()

    def dryer(self):
        last = self.count - 1
        gcode("ACE_START_DRYING INSTANCE=%d TEMP=45 DURATION=30" % last)

        def drying():
            box = emu.box()
            return (box["second"] if last else box)["dryer_status"]["status"]
        wait("the dryer", lambda: drying() == "drying" and
             query("ace_instance_%d" % last)["dryer_status"]["status"] == "drying", 20)
        gcode("ACE_STOP_DRYING INSTANCE=%d" % last)
        wait("the dryer's end", lambda: drying() == "stop", 20)

    def empty_spool(self):
        """The filament backup goes on with the spool that is the same: with two boxes, in the other one."""
        gcode("ACE_ENABLE_ENDLESS_SPOOL")
        gcode("T0", 400)
        printing("runout", ["G1 X100 Y150 Z0.3 F6000", *lines(40, 4), "M400"])     # noticed after 70 of 160 mm
        time.sleep(3)
        # The end is right behind the box, so it does not take the whole tube to notice it
        control("slot", index=0, left=0, tail=emu.box()["head"] - 60)
        twin = 4 if self.count == 2 else 1
        wait("the other spool", lambda: tips()[twin] >= emu.box()["head"], 600)
        state("complete", 600)
        control("new_spool", index=0)

    def unplugged_idle(self):
        gcode("TURN_OFF_HEATERS")
        control("ace", box=0, plugged=False)
        time.sleep(15)
        assert ready()
        control("ace", box=0, plugged=True)
        wait("the box again", lambda: emu.boxes() == self.boxes() and ready(), 90)

    def unplugged_printing(self):
        gcode("G28\nM104 S210\nMOVE_HEAT_POS\nM109 S210", 400)
        gcode("T1", 400)
        printing("unplugged", ["G1 X100 Y150 Z0.3 F6000", *lines(20), "M400"])     # 100 s
        time.sleep(5)
        control("ace", box=0, plugged=False)
        state("paused", 90)
        assert ready()
        # Without its box it stays paused. Seconds after the box is back, the program on the printer's
        # screen continues the print by itself
        time.sleep(20)
        assert query("print_stats")["state"] == "paused"
        control("ace", box=0, plugged=True)
        wait("the box again", lambda: emu.boxes() == self.boxes(), 90)
        state("printing", 120)
        # But not when a person has paused it, who may have a hand in the printer. Neither when the box was
        # already gone at that moment (an ACE 2 Pro pauses the print after 6 s), nor when it goes later
        control("ace", box=0, plugged=False)
        time.sleep(8 if self.generation == 1 else 3)
        gcode("PAUSE", 200)
        for moment in "before", "during":
            if moment == "during":
                control("ace", box=0, plugged=False)
                time.sleep(15)
            control("ace", box=0, plugged=True)
            wait("the box again", lambda: emu.boxes() == self.boxes(), 90)
            time.sleep(20)
            assert query("print_stats")["state"] == "paused", "it goes on by itself, the box went %s the pause" % moment
        gcode("M109 S210", 200)
        gcode("RESUME", 200)
        state("complete", 400)

    def without_filament(self):
        """Without a box: the print waits for new filament."""
        printing("runout", ["G1 X100 Y150 Z5 F6000", *lines(12, 4), "M400"])
        time.sleep(8)
        control("load", index=None)
        state("paused", 40)
        control("load", index=1)
        wait("the new filament to be pulled in", lambda: query("idle_timeout")["state"] == "Ready" and
             not query("gcode_macro _FILAMENT_INSERTED")["waiting"], 120)
        gcode("INSERT_RESUME_PRINT", 200)
        state("complete", 120)

    def cable_while_heating(self):
        # Well above what the step before has left, so that both are fully on
        warm = hardware()
        gcode("M140 S%d\nM104 S%d" % (min(warm["bed"]["temp"] + 30, 100), min(warm["nozzle"]["temp"] + 60, 280)))
        time.sleep(4)
        assert hardware()["bed"]["on"] and hardware()["nozzle"]["on"], "not both are heating"
        control("cable", on=False)
        pulled = hardware()["now"]
        time.sleep(12)
        after = hardware()
        self.off = {name: round(after[name]["last_on"] - pulled, 1) for name in ("bed", "nozzle")}
        assert all(seconds < 5 for seconds in self.off.values()), self.off
        assert not after["bed"]["on"] and not after["nozzle"]["on"]
        control("cable", on=True)
        wait("Klipper after the cable is back", ready, 90)
        time.sleep(5)
        assert not hardware()["bed"]["on"] and not hardware()["nozzle"]["on"], "it heats by itself"
        return "off after %s s (bed), %s s (nozzle)" % tuple(self.off.values())

    def own_software(self):
        """The tunnel is switched off: Anycubic's software takes over, and finds the boxes too."""
        wait("the tunnel's end", lambda: emu.python("viewer", emu.SWITCH % False) == "", 120)
        wait("GoKlipper", lambda: emu.python("viewer", emu.GOKLIPPER).strip() == "ready", 180)

        def models():
            hubs = json.loads(emu.python("viewer", HUBS)).get("filament_hubs") or []
            return [hub.get("filament_model", "") for hub in hubs]
        wait("the boxes in Anycubic's software", lambda: len(models()) == self.count, 120)
        assert all(("2.0" in model) == (self.generation == 2) for model in models()), models()

    def names(self):
        names = ["install", "takeover", "detection", "homing", "bed_mesh", "heating", "small_print"]
        names += ["tool_change", "multi_colour", "dryer", "empty_spool", "unplugged_idle",
                  "unplugged_printing"] if self.count else ["without_filament"]
        if not self.count and os.environ["PRINTER_MODEL"] == "K3MV2":
            names[4:4] = ["heaters_of_the_v2", "knife_of_the_v2"]
        return names + ["cable_while_heating", "own_software"]

    def run(self, note):
        names = self.names()
        self.set_up()
        for name in names:
            begun = time.monotonic()
            try:
                said = getattr(self, name)()
                result = "ok"
            except (RuntimeError, AssertionError, SystemExit, subprocess.SubprocessError) as error:
                said, result, failure = " ".join(str(error).split())[:300] or type(error).__name__, "FAILED", error
            seconds = round(time.monotonic() - begun)
            note(name, dict(result=result, seconds=seconds, note=said))
            print("%-6s %-20s %4d s  %s" % (result, name, seconds, said or ""), flush=True)
            if result != "ok":
                explain("".join(traceback.format_exception(failure)))
            if result != "ok" and name in ("install", "takeover", "detection", "homing"):
                break       # the rest would only fail too
            if result != "ok":
                recover()


class Switch(Combination):
    """From one ACE Pro to one ACE 2 Pro and back. Nobody sets or installs anything."""

    def __init__(self):
        super().__init__("ace-1")

    def names(self):
        return ["install", "takeover", "detection", "homing", "heating", "change_tool",
                "to_the_ace_2_pro", "change_tool_again", "back_to_the_ace_pro"]

    def change(self, generation):
        gcode("TURN_OFF_HEATERS")
        control("ace", box=0, plugged=False)
        control("load", index=None)
        time.sleep(5)
        self.generation = generation
        control("generation", box=0, value=generation)
        control("ace", box=0, plugged=True)
        self.detection()
        # Klipper has just started again for the other box. Homing at once can end with "Timer too close"
        time.sleep(20)

    def change_tool(self):
        gcode("T0", 400)
        assert tips()[0] >= emu.box()["head"], tips()

    def to_the_ace_2_pro(self):
        self.change(2)

    def change_tool_again(self):
        gcode("G28\nM104 S210\nMOVE_HEAT_POS\nM109 S210", 400)
        gcode("T2", 400)
        now, head = tips(), emu.box()["head"]
        assert now[2] >= head and sum(tip >= head for tip in now) == 1, now

    def back_to_the_ace_pro(self):
        self.change(1)


class Both(Combination):
    """An ACE Pro in use, and then an ACE 2 Pro beside it."""

    def __init__(self):
        super().__init__("ace-1")

    def names(self):
        return ["install", "takeover", "detection", "homing", "heating", "the_other_one_too", "still_works",
                "one_is_taken_away", "own_software_with_both"]

    def the_other_one_too(self):
        control("generation", box=1, value=2)
        control("ace", box=1, plugged=True)

        def told():
            lines = emu.run(
                "docker", "exec", emu.PROJECT + "-moonraker-1", "/opt/venv/bin/python", "-c",
                "import urllib.request as r; print(r.urlopen('http://127.0.0.1:7125/server/gcode_store').read().decode())",
                check=False)
            return "They do not work together" in lines
        wait("the message for the owner", told, 120)
        time.sleep(20)
        assert ready() and emu.boxes() == (1, 1), emu.boxes()
        assert query("ace_instance_0")["protocol"] == "ace1_json"

    def still_works(self):
        gcode("T1", 400)
        now, head = tips(), emu.box()["head"]
        assert now[1] >= head and sum(tip >= head for tip in now) == 1, now

    def one_is_taken_away(self):
        control("ace", box=1, plugged=False)
        time.sleep(30)
        assert ready() and emu.boxes() == (1, 1), emu.boxes()

    def own_software_with_both(self):
        """Anycubic's software stops with a message then. With one of them gone, it is Klipper's turn again."""
        control("ace", box=1, plugged=True)
        wait("the tunnel's end", lambda: emu.python("viewer", emu.SWITCH % False) == "", 120)
        wait("GoKlipper's message", lambda: "Mixed ACE1 and ACE2" in emu.python("viewer", MESSAGE), 180)
        control("ace", box=1, plugged=False)
        wait("the tunnel", lambda: emu.python("viewer", emu.SWITCH % True) == "", 120)
        wait("Klipper", ready, 120)
        return "Mixed ACE1 and ACE2 connection detected"


class Swap(Combination):
    """V1, V2, V1 at the same address: each gets its own config with its own calibration, its own Mainsail,
    and its own filament box: an ACE Pro and two ACE 2 Pro. The new printer is installed on the page
    "Setup", which makes a new key. Nobody says which model it is."""

    def __init__(self):
        super().__init__("ace-1")

    def names(self):
        return ["v1", "v2_in_its_place", "v2_with_a_rinkhals_for_the_v1", "v2_without_a_model", "v1_is_back"]

    def install(self):
        emu.install(new_key=True, start=True, autostart=False, ace=True)

    def set_up(self):
        self.model = os.environ["PRINTER_MODEL"]

    def becomes(self, model, boxes):
        # The other printer loses its power now. While Rinkhals starts, it has a file for the case that this
        # goes wrong. If it is still there at the next start, only Anycubic's software runs, without SSH
        wait("the end of Rinkhals' start", lambda: "rinkhals=through" in self.on_the_printer(
            "[ -e /useremain/rinkhals/.disable-rinkhals ] || { sync; echo rinkhals=through; }"), 300)
        os.environ["PRINTER_MODEL"] = model
        emu.compose("up", "-d", "--no-build", "--pull", "never")
        the_printer()
        self.count, self.generation = BOXES[boxes]
        super().set_up()
        self.install()
        self.takeover()
        self.detection()

    def name(self, new=None):
        """The one that the owner gives the printer in Mainsail"""
        item = "/server/database/item"
        if new:
            web(item, namespace="mainsail", key="general.printername", value=new)
        return (web(item + "?namespace=mainsail&key=general.printername") or {}).get("value")

    def calibration(self, value=None):
        """As SAVE_CONFIG and the driver store it"""
        if value:
            gcode("SAVE_VARIABLE VARIABLE=of_this_printer VALUE=%d" % value)
        return query("save_variables")["variables"].get("of_this_printer")

    def v1(self):
        self.becomes("K3M", "ace-1")
        self.homing()
        self.calibration(11)
        assert self.name("The first one") == "The first one"

    def v2_in_its_place(self):
        self.becomes("K3MV2", "ace2-2")
        assert self.calibration() != 11 and self.name() != "The first one"
        self.homing()
        self.calibration(22)
        assert self.name("The second one") == "The second one"

    def on_the_printer(self, script):
        return emu.python("klipper", SSH, script)

    def v2_with_a_rinkhals_for_the_v1(self):
        tools = "/useremain/rinkhals/.current/tools.sh"
        self.on_the_printer("sed -i 's/KOBRA_MODEL_CODE=K3MV2/KOBRA_MODEL_CODE=K3M/' %s; sync" % tools)
        assert "code=K3M\n" in self.on_the_printer(". %s > /dev/null; echo code=$KOBRA_MODEL_CODE" % tools) + "\n"
        self.install()
        self.takeover()
        assert self.calibration() == 22
        self.on_the_printer("sed -i 's/KOBRA_MODEL_CODE=K3M$/KOBRA_MODEL_CODE=K3MV2/' %s; sync" % tools)

    def v2_without_a_model(self):
        """The id is gone while the tunnel is open. At the next connection Klipper gets nothing."""
        api = "/userdata/app/gk/config/api.cfg"
        self.on_the_printer("sed -i 's/\"modelId\"/\"modelXX\"/' " + api)
        try:
            control("cable", on=False)
            time.sleep(15)
            control("cable", on=True)
            wait("the message", lambda: "does not say which model" in klipper("info")["state_message"], 90)
            time.sleep(15)
            assert klipper("info")["state"] == "startup" and not hardware()["bed"]["on"]
        finally:
            self.on_the_printer("sed -i 's/\"modelXX\"/\"modelId\"/' %s; sync" % api)
        wait("Klipper", ready, 90)
        self.right_config()

    def v1_is_back(self):
        self.becomes("K3M", "ace-1")
        assert self.calibration() == 11 and self.name() == "The first one"
        self.homing()
        os.environ["PRINTER_MODEL"] = self.model


MORE = {"switch": Switch, "both": Both, "swap": Swap}


def recover():
    """After a failed step, the next ones start from an idle printer."""
    try:
        try:
            wait("Klipper", ready, 60)      # after most faults it is back by itself, see reconnect.py
        except SystemExit:
            klipper("gcode/firmware_restart")
            wait("Klipper", ready, 60)
        if query("print_stats")["state"] in ("printing", "paused"):
            gcode("CANCEL_PRINT", 200)
        gcode("G28\nM104 S210\nMOVE_HEAT_POS\nM109 S210", 400)
    except (RuntimeError, SystemExit) as error:
        print("       cannot recover: %s" % str(error)[:200], flush=True)


def table(results):
    columns = [name for name in [*BOXES, *MORE] if results.get(name)]
    if set(columns) & set(MORE) and set(columns) - set(MORE):
        return "\n\n".join(table({name: results[name] for name in columns if (name in MORE) == more})
                           for more in (False, True))
    steps = list(dict.fromkeys(step for name in columns for step in results[name]))
    rows = ["| | %s |" % " | ".join(TITLES[name] for name in columns), "|---|%s" % ("---|" * len(columns))]
    for step in steps:
        cells = [results[name].get(step) for name in columns]
        rows.append("| %s | %s |" % (step.replace("_", " "), " | ".join(
            "–" if not cell else cell["result"] for cell in cells)))
    return "\n".join(rows)


def tables(files):
    """Of one or more result files, with the reasons of what has failed."""
    everything = {}
    for file in files:
        for model, results in json.loads(file.read_text()).items():
            everything.setdefault(model, {}).update(results)
    for model, results in sorted(everything.items()):
        print("## %s\n\n%s\n" % (MODELS[model][-1], table(results)))
        for name, steps in results.items():
            for step, cell in steps.items():
                if cell["result"] != "ok":
                    print("- %s, %s: %s" % (TITLES[name], step.replace("_", " "), cell["note"]))
        print()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("combination", nargs="*", help=", ".join([*BOXES, *MORE]))
    parser.add_argument("--model", choices=MODELS, default="K3M")
    parser.add_argument("--results", type=pathlib.Path, default=emu.ROOT / "tests/output/matrix.json")
    parser.add_argument("--table", type=pathlib.Path, nargs="+", help="result files")
    args = parser.parse_args()
    if args.table:
        return tables(args.table)
    os.environ["PRINTER_MODEL"] = args.model
    stalls.start()
    args.results.parent.mkdir(exist_ok=True)
    stored = json.loads(args.results.read_text()) if args.results.exists() else {}
    results = stored.setdefault(args.model, {})
    for name in args.combination or [*BOXES, *MORE]:
        print("== %s, %s" % (args.model, name), flush=True)
        results[name] = {}
        # Each time: "swap" leaves the other printer behind
        emu.compose("up", "-d", "--no-build", "--pull", "never")
        the_printer()

        def note(step, result, name=name):
            results[name][step] = result
            args.results.write_text(json.dumps(stored, indent=1))
        (MORE[name]() if name in MORE else Combination(name)).run(note)
    print("%s\n%s\n%s" % (table(results), stalls, slow_printer()))
    raise SystemExit(any(cell["result"] != "ok" for one in results.values() for cell in one.values()))


if __name__ == "__main__":
    main()
