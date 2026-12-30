"""Lets the printer's own screen show and control this Klipper.

On the printer, Anycubic's screen program talks to gkapi, and gkapi to
GoKlipper through a socket. GoKlipper does not run while the tunnel is open.
So the app leads that socket here, and this program answers in GoKlipper's
place: it passes on what is pressed, and reports what Klipper does.

It is one more client of Klipper, beside Moonraker. Prints run without it.
"""
import asyncio
import contextlib
import json
import os
import re
import sys
import time

import boxes
import gcode
import kept
import link
import spools
import status
import store
import words

sys.path.append("/usr/local/bin")
import model    # noqa: E402

SOCKET = "/opt/printer_data/run/klippy.sock"
SCREEN_PORT, FILES_PORT = 7020, 7021
OBJECTS = ("webhooks", "print_stats", "virtual_sdcard", "gcode_move", "toolhead", "extruder",
           "heater_bed", "fan", "exclude_object")
# Klipper would otherwise only report the fields that are there at the time of the question,
# and the driver has most of these when a box has answered for the first time
BOX = ["connection_state", "dryer_status", "firmware", "humidity", "model", "silent_for", "slots", "status", "temp"]
FIELDS = {status.SENSOR: ["filament_detected"]}     # it also counts pulses
EVERY = .25         # seconds between two reports, as GoKlipper does it
# The three steps of "Auto-leveling", with the macros and temperatures of G9111 in the
# K3M config. The mesh is of the whole bed, so print_calibration.py keeps it
LEVELING = {
    "LEVIQ_AUTO_ZOFFSET_ON_OFF": (),
    "LEVIQ_PREHEATING": ("M140 S60", "M104 S140", "M106 S255", "TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=142",
                         "M106 S0", "G28", "M104 S170", "MOVE_HEAT_POS", "M109 S170", "M190 S60"),
    "LEVIQ_WIPING": ("NOZZLE_WIPE_SEQUENCE", "MOVE_HEAT_POS", "M104 S140", "M106 S255",
                     "TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=142", "M106 S0", "G90", "G28 Z"),
    "LEVIQ_PROBE": ("BED_MESH_CALIBRATE PROFILE=screen", "M104 S0", "M140 S0", "MOVE_HEAT_POS"),
    "G9113": ()}        # the end. It does nothing in GoKlipper either
# What the ACE driver writes when it pauses a print itself, because a box does not answer
BOX_PAUSE = "ACE: Pausing print due to connection issue"
AWAY = {"webhooks": {"state": "startup", "state_message": "Klipper is not running"}}


def log(text):
    print("screen: %s" % text, flush=True)


class KlipperError(RuntimeError):
    pass


class Klipper:
    """Keeps a connection to Klipper and a copy of its status."""

    def __init__(self):
        self.link = None
        self.status, self.instances, self.nozzle, self.commands = dict(AWAY), [], 0.4, {}
        self.listener = lambda line: None       # gets the lines of the console
        self.box_pause = False      # the print is paused because of a filament box, not by a person
        self.kept = kept.Kept(self)

    def receive(self, message):
        if message.get("method") == "status":
            before = self.printing()
            for name, fields in message["params"]["status"].items():
                self.status[name] = {**self.status.get(name, {}), **fields}
            if self.printing() != before and self.printing() != "paused":
                self.box_pause = False
        elif message.get("method") == "console":
            if BOX_PAUSE in message["params"]["response"]:      # comes before "paused"
                self.box_pause = True
            self.listener(message["params"]["response"])

    def printing(self):
        return (self.status.get("print_stats") or {}).get("state")

    async def call(self, method, params=None):
        if not self.link:
            raise KlipperError("Klipper is not running")
        try:
            answer = await self.link.call(method, params)
        except ConnectionError as error:
            raise KlipperError(str(error)) from None
        if "error" in answer:
            raise KlipperError(answer["error"].get("message") or "Klipper refused %s" % method)
        return answer["result"]

    async def run(self, *commands):
        """Returns when they are done."""
        await self.call("gcode/script", {"script": "\n".join(commands)})

    async def has(self, command):
        """The list may be older than Klipper's last start, so it is not enough for a no."""
        if command not in self.commands:
            gcode = await self.call("objects/query", {"objects": {"gcode": ["commands"]}})
            self.commands = gcode["status"]["gcode"]["commands"]
        return command in self.commands

    async def subscribe(self):
        there = (await self.call("objects/list"))["objects"]
        self.instances = sorted(int(name[13:]) for name in there if re.fullmatch(r"ace_instance_\d+", name))
        wanted = [name for name in there
                  if name in OBJECTS or name == "ace" or name in FIELDS or name.startswith("ace_instance_")]
        self.commands = {}
        answer = await self.call("objects/subscribe", {
            "objects": {name: BOX if name.startswith("ace_instance_") else FIELDS.get(name) for name in wanted},
            "response_template": {"method": "status"}})
        self.status = answer["status"]
        await self.call("gcode/subscribe_output", {"response_template": {"method": "console"}})

    async def watch(self):
        """Its objects are only there when it has read its config."""
        known = None
        while True:
            try:
                state = (await self.call("info"))["state"]
                if state != known:
                    await self.subscribe()
            except KlipperError as error:   # without this, the screen would show old values for good
                log("cannot ask Klipper: %s" % error)
                known = None
                await asyncio.sleep(1)
                continue
            if state != known:
                known = state
                if state == "ready":
                    try:
                        await self.kept.restore()
                    except (KlipperError, LookupError, TypeError) as error:
                        log("cannot read the size of the nozzle: %s" % error)
            await asyncio.sleep(1)

    async def stay_connected(self):
        while True:
            watch = None
            try:
                reader, writer = await asyncio.open_unix_connection(SOCKET, limit=1 << 24)
                self.link = link.Link(reader, writer, self.receive)
                watch = asyncio.create_task(self.watch())
                await self.link.read()
            except OSError:
                pass
            finally:
                if self.link:
                    self.link.close()
                self.link, self.status, self.instances, self.box_pause = None, dict(AWAY), [], False
                if watch:
                    watch.cancel()
                    await asyncio.gather(watch, return_exceptions=True)
            await asyncio.sleep(1)


class Print:
    """The file that Klipper prints, and what the screen calls it."""

    def __init__(self):
        self.name, self.time, self.file, self.path = None, None, None, ""

    async def follow(self, name):
        """The slicer may have sent another file with the same name since the last print."""
        path = store.gcodes() / (name or "")
        try:
            time = path.stat().st_mtime_ns if name else None
        except OSError:     # deleted. What was read is still right
            time = self.time if name == self.name else None
        if (name, time) == (self.name, self.time):
            return
        self.name, self.time, self.file, self.path = name, time, None, ""
        if not name:
            return
        try:
            self.file = await asyncio.to_thread(gcode.PrintFile, path)
        except (OSError, ValueError) as error:
            log("cannot read %s: %s" % (name, error))
        self.path = self.file and self.file.origin or store.ON_PRINTER + name


class Screen:
    def __init__(self, klipper, files, box):
        self.klipper, self.files, self.spools, self.link = klipper, files, box, None
        self.print = Print()
        self.requests = {name: method.__get__(self) for name, method in self.methods.items()}
        self.requests.update(boxes.Boxes(klipper).methods)
        self.wanted, self.sent = {}, {}
        self.hub = None     # the filament boxes as the screen has seen them last in this print
        self.active = self.known = False    # there is a print, the screen knows its file
        self.named = asyncio.Event()        # the screen has the name of a print from Mainsail
        self.over = None        # how the last print ended, if that was before a new connection
        self.calibration = {}   # what is chosen on the page of a file, for the next print

    # What GoKlipper would do for each request of gkapi

    async def info(self, params):
        state = self.klipper.status["webhooks"]
        return {"config_file": "printer.cfg", "cpu_info": "", "device_type": "Anycubic " + model.NAMES[model.last()[0]],
                "group_id": 0, "hostname": "Rockchip", "klipper_path": "/userdata/app/gk",
                "log_file": "/tmp/gklib.log", "print_size": "420*420*500mm", "process_id": os.getpid(),
                "python_path": "", "software_version": "", "state": state["state"],
                "state_message": state["state_message"], "user_id": 0}

    async def query(self, params):
        now = self.now()
        wanted = {name: now[name] for name in params["objects"] if name in now}
        return {"eventtime": time.monotonic(), "status": wanted}

    async def subscribe(self, params):
        # gkapi does not pass this answer on if it had asked before. So everything
        # is sent once more as a change, or the screen keeps what GoKlipper had said
        self.wanted, self.sent = params["objects"], {}
        state = (self.klipper.status.get("print_stats") or {}).get("state")
        self.over = state if state in status.FINISHED else None
        return await self.query(params)

    async def nothing(self, params):
        return {}

    async def script(self, params):
        script = params["script"]
        name = script.split(maxsplit=1)[0].upper() if script.strip() else ""
        if name in self.commands:
            await self.commands[name](self, script)
            return {}
        if name in LEVELING:
            if LEVELING[name]:
                await self.klipper.run(*LEVELING[name])
            return {}
        # Klipper does not call an unknown command an error, and the screen would wait
        for command in (line.split()[0].upper() for line in script.splitlines() if line.strip()):
            if not await self.klipper.has(command):
                raise KlipperError("%s is not possible with Klipper on the server" % command)
        await self.run(script)
        return {}

    async def run(self, *commands):
        try:
            await self.klipper.run(*commands)
        except KlipperError:
            if re.search(r"^G91\b", "\n".join(commands), re.M):  # its last lines did not run
                await self.klipper.run("G90")
            raise

    # Commands that only GoKlipper has, or that mean something else there

    async def print_file(self, line):
        path = re.search(r'FILENAME="?([^"\n]*)', line)[1]
        if "/./" in path:   # Klipper prints it already, see files.py
            asyncio.get_running_loop().call_soon(self.named.set)    # when this is answered
            return
        box = self.now()["filament_hub"]["filament_hubs"]
        name = await self.files.prepare(path, bool(box))
        self.known = True
        commands = ['SDCARD_PRINT_FILE FILENAME="%s"' % name]
        # An older config does not have it
        if self.calibration and await self.klipper.has("NEXT_PRINT_CALIBRATION"):
            commands.insert(0, "NEXT_PRINT_CALIBRATION " + " ".join(
                "%s=%d" % choice for choice in self.calibration.items()))
        self.calibration = {}
        try:
            await self.klipper.run(*commands)
        except KlipperError:
            self.known = False
            raise

    async def load(self, line):
        box, spool = (int(re.search(r"\b%s=(\d+)" % name, line)[1]) for name in ("ID", "INDEX"))
        await self.klipper.run("ACE_CHANGE_TOOL TOOL=%d" % (box * 4 + spool))

    async def unload(self, line):
        now = self.now()["filament_hub"]
        there = now["filament_present"] or now["current_filament"]
        await self.klipper.run(*(await self.before_the_cut() if there else []), "ACE_CHANGE_TOOL TOOL=-1")

    async def cut_and_unload(self, script):
        """From the page for moving the axes. The rest of the script pulls the filament out."""
        now = self.now()["filament_hub"]
        if now["current_filament"]:
            await self.unload(script)
            return
        commands = script.splitlines()[1:]
        if now["filament_present"]:
            commands[:0] = await self.before_the_cut() + ["CUT_TIP"]
        await self.run(*commands)

    async def before_the_cut(self):
        """CUT_TIP homes X itself, and nothing else is needed: the nozzle must not touch the bed for it.
        One that the owner has changed may be from before that, and wants all axes."""
        homing = self.home_first()
        if homing:
            answer = await self.klipper.call("objects/query", {"objects": {"configfile": ["config"]}})
            macro = answer["status"]["configfile"]["config"].get("gcode_macro CUT_TIP") or {}
            if re.search(r"^\s*G28 X\b", macro.get("gcode", ""), re.M):
                return []
        return homing

    def home_first(self):
        homed = (self.klipper.status.get("toolhead") or {}).get("homed_axes", "")
        if set("xyz") <= set(homed):
            return []
        if self.active:     # the nozzle would go down onto the part
            raise KlipperError("Must home axis first, not possible during a print")
        return ["G28"]

    async def resonances(self, line):
        """X goes out as Klipper's command, Y as one of GoKlipper. print_calibration.py keeps
        the result, so it needs no SAVE_CONFIG."""
        if self.active:
            raise KlipperError("Not possible during a print")
        axis = re.search(r"\bAXIS=([XY])", line, re.I)[1].upper()
        await self.klipper.run(*self.home_first(), "SHAPER_CALIBRATE AXIS=" + axis)

    async def sleep(self, line):
        """The screen sends this when nobody has touched it for a while. It does not see
        what is started in Mainsail, so that goes on."""
        answer = await self.klipper.call("objects/query", {"objects": {"idle_timeout": ["state"]}})
        if not self.active and answer["status"]["idle_timeout"]["state"] != "Printing":
            await self.klipper.run("M84", "TURN_OFF_HEATERS", "M106 S0")

    async def home_xy(self, line):
        await self.klipper.run("G28 X Y")

    async def home_y(self, line):
        await self.klipper.run("G28 Y")

    async def save(self, line):
        """Klipper would restart, even while it prints."""

    commands = {"SDCARD_PRINT_FILE": print_file, "FEED_FILAMENT": load, "UNWIND_FILAMENT": unload,
                "UNWIND_CUT_FILAMENT": cut_and_unload, "HOME_XY": home_xy, "HOME_Y": home_y,
                "SAVE_CONFIG": save, "SHAPER_CALIBRATE": resonances,
                "SPECIALIZED_TEST_RESONANCES": resonances, "SLEEP_MODE": sleep}

    async def choose_leveling(self, params):
        """The button "Leveling". The screen also sends "on" when it opens the page of a file,
        because the button is always on at first. Nobody has asked for that, so the switch in
        Mainsail decides then. Only who switches the button off and on again wants it measured."""
        wish = int(bool(params.get("S")))
        if not wish or "BED_MESH" in self.calibration:
            self.calibration["BED_MESH"] = wish
        return {}

    async def choose_flow(self, params):
        """This button is off at first, and the screen only sends it when somebody presses it."""
        self.calibration["FLOW"] = int(bool(params.get("S")))
        return {}

    async def choose_resonance(self, params):
        self.calibration["RESONANCE"] = int(bool(params.get("S")))
        return {}

    async def resume_after_power_loss(self, params):
        return {"hasResume": 0, "gcode": "", "gcodePath": "", "reason": "Print record does not exist",
                "fanSpeed": 0, "filamentSwitch": 0, "printSpeedMode": 0, "progress": 0, "printTime": 0,
                "zOffset": 0, "total_time": 0, "total_layer": 0, "current_layer": 0}

    async def set_velocity(self, params):
        await self.klipper.run("M220 S%d" % params["speed"])
        return {}

    async def extruder_temperature(self, params):
        await self.klipper.run("M104 S%d" % params["temp"])
        return {}

    async def bed_temperature(self, params):
        await self.klipper.run("M140 S%d" % params["temp"])
        return {}

    async def set_fan(self, params):
        await self.klipper.run("M106 S%d" % round(params["speed"] * 2.55))
        return {}

    async def set_nozzle(self, params):
        await self.klipper.kept.save(float(params["S"]))
        return {}

    async def objects_of_the_print(self, params):
        now = self.klipper.status.get("exclude_object") or {}
        excluded = now.get("excluded_objects") or []
        return {"objects": now.get("objects") or [], "excluded_objects": excluded, "exclude_objects": excluded,
                "current_object": now.get("current_object") or ""}

    async def exclude(self, params):
        for name in params["exclude_objects"]:
            await self.klipper.run('EXCLUDE_OBJECT NAME="%s"' % name)
        return {}

    async def emergency_stop(self, params):
        return await self.klipper.call("emergency_stop")

    async def pause(self, params):
        return await self.klipper.call("pause_resume/pause")

    async def resume(self, params):
        return await self.klipper.call("pause_resume/resume")

    async def cancel(self, params):
        return await self.klipper.call("pause_resume/cancel")

    methods = {
        "info": info, "objects/query": query, "objects/subscribe": subscribe,
        "gcode/subscribe_output": nothing, "gcode/script": script,
        "pause_resume/pause": pause, "pause_resume/resume": resume, "pause_resume/cancel": cancel,
        "print/query_resume_print": resume_after_power_loss, "move/set_velocity": set_velocity,
        "temp/extruder_temp": extruder_temperature, "temp/heaterbed_temp": bed_temperature,
        "fan/set_fan": set_fan, "level/auto_level": choose_leveling, "flow/flow_cali": choose_flow,
        "reson/resonance_detect": choose_resonance, "config/save_config": nothing,
        "exclude_object/get_objects": objects_of_the_print, "exclude_object/set_objects": exclude,
        "emergency_stop": emergency_stop, "print/set_extru_diameter": set_nozzle,
        "led/set_led": nothing,     # it has no such light
    }

    async def handle(self, request):
        method = request["method"]
        answer = {"id": request.get("id")}
        try:
            if method not in self.requests:
                raise KlipperError("%s is not possible with Klipper on the server" % method)
            answer["result"] = await self.requests[method](request.get("params") or {})
        except (KlipperError, store.PrinterError, OSError, ValueError, TimeoutError, LookupError,
                TypeError, AttributeError) as error:    # the last three: a request in an unknown form
            text = str(error) or type(error).__name__
            command = json.dumps(request.get("params"))[:200]
            log("%s %s: %s" % (method, command, text))
            text = words.answer(command, text)
            if text.startswith("No trigger on") and self.link:  # the screen reads most of these in the console
                self.link.send({"method": "process_gcode_response", "params": {"response": "!! " + text}})
            answer["error"] = {"error": "WebRequestError", "message": text}
        if self.link:
            self.link.send(answer)

    def now(self):
        now = status.translate(self.klipper.status, self.print.file, self.print.path,
                               self.klipper.instances, self.klipper.nozzle)
        if now["print_stats"]["state"] != self.over:
            self.over = None
        else:       # or the screen would open the window of its end again
            now["print_stats"]["state"] = "standby"
        if self.klipper.printing() not in ("printing", "paused"):
            self.hub = None
        else:
            if self.hub and not (self.klipper.box_pause and self.klipper.printing() == "paused"):
                now["filament_hub"] = status.same_boxes(now["filament_hub"], self.hub)
            self.hub = now["filament_hub"]
        return now

    async def report(self):
        while True:
            await asyncio.sleep(EVERY)
            stats = self.klipper.status.get("print_stats") or {}
            await self.print.follow(stats.get("filename"))
            before, self.active = self.active, stats.get("state") in ("printing", "paused")
            shown = False
            if before and not self.active:
                self.known, self.calibration = False, {}    # the screen's buttons are as at first again
            elif self.active and not self.known and self.wanted:
                self.known = True       # and before it hears that a print has started
                self.named.clear()
                await self.files.show(self.print.path)
                # That took another connection, which may be faster than the answer on this one
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.named.wait(), 2)
                shown = True
            now = self.now()
            # The page of the print opens at "leveling", which locks its buttons until "heating"
            if shown:
                now["print_stats"]["state"] = "leveling"
            elif (self.sent.get("print_stats", {}).get("state") == "leveling"
                  and now["print_stats"]["state"] in ("printing", "paused")):
                now["print_stats"]["state"] = "heating"
            # An update of a filament box, even one of 0 %, opens a window on the screen
            now = {name: now[name] for name in self.wanted if name in now and name != "ota_filament_hub"}
            new = status.changes(self.sent, now)
            if new and self.link:
                self.link.send({"method": "process_status_update", "params": {
                    "eventtime": time.monotonic(), "status": new}})
                self.sent = now

    async def stay_connected(self, address):
        last = None
        while True:
            tasks = set()
            try:
                reader, writer = await link.connect(address, SCREEN_PORT)

                def receive(request):
                    task = asyncio.create_task(self.handle(request))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
                self.link = link.Link(reader, writer, receive)
                self.wanted, self.sent, self.files.there, self.known = {}, {}, None, False
                self.spools.printer = None      # GoKlipper may have been running
                tasks.add(asyncio.create_task(self.report()))
                message = "connected"
                if message != last:
                    log(message)
                last = message
                await self.link.read()
                message = "the connection has ended"
            except (OSError, TimeoutError) as error:
                message = str(error) or "the printer does not answer"
            finally:
                if self.link:
                    self.link.close()
                self.link = None
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            if message != last:     # once per change, not every second
                log(message)
            last = message
            await asyncio.sleep(1)


async def main(address):
    klipper = Klipper()
    files = store.Store(address, FILES_PORT)
    box = spools.Spools(klipper, files)
    screen = Screen(klipper, files, box)
    await asyncio.gather(klipper.stay_connected(), files.stay_synced(), box.stay_synced(),
                         screen.stay_connected(address))


if __name__ == "__main__":
    asyncio.run(main(os.environ["PRINTER_IP"]))
