"""Which printer is it? The server finds out by itself, and Klipper only gets the MCUs of a printer
that its config is for."""
import json
import time
import unittest
import urllib.error
import urllib.request

import harness

API = "/userdata/app/gk/config/api.cfg"
PRINTER = "/userdata/app/gk/printer.cfg"
APP = "/useremain/home/rinkhals/apps/90-lan-tunnel-k3m/"
DATA = "/opt/printer_data/"
CONFIG = DATA + "config/"
CONFIG_V2 = DATA + "K3MV2/config/"
V1, V2 = "20026", "20032"
# ace_watch.py with a Klipper and a clock of its own. Prints for each printer whether the ACE is on in the end
SWAP = """
import pathlib, sys, tempfile, types
sys.path.insert(0, "/usr/local/bin")
import ace_watch, model
folder = pathlib.Path(tempfile.mkdtemp())
ace_watch.RUN, model.ACTIVE, model.DATA = folder, folder / "model", folder
for name in "run", "K3MV2/run":
    (folder / name).mkdir(parents=True)
clock = [1000]
ace_watch.time = types.SimpleNamespace(monotonic=lambda: clock[0])
ace_watch.reconnect = types.SimpleNamespace(respond=lambda *_: None)
ace_watch.units = lambda path: set()
ace_watch.Watch.say = lambda *_: None
switch = {"K3M": 1, "K3MV2": 1}     # Klipper stores one for each

class Klipper:
    def call(self, method, objects=(), script=""):
        if script:
            switch[printer] = int(script[-1])
        if "configfile" in objects:
            return {"status": {"configfile": {"settings": {"ace": {"virtual_port": ace_watch.LINES[0]}}}}}
        return {"status": {
            "output_pin ACE_Pro": {"value": switch[printer]}, "print_stats": {"state": "standby"},
            "idle_timeout": {"state": "Idle"}, "heaters": {"available_heaters": []},
            "save_variables": {"variables": {"ace_global_enabled": bool(switch[printer])}},
            "ace_instance_0": {"connection_state": "connected", "silent_for": 1 if box else None}}}

watch = ace_watch.Watch()
for printer, box in ("K3MV2", False), ("K3M", True), ("K3MV2", True):
    model.ACTIVE.write_text(printer)
    watch.restarted()
    ace_watch.answers = lambda path: box and path == ace_watch.LINES[0]
    for _ in range(3):
        clock[0] += ace_watch.GONE + 1
        watch.look(Klipper())
    print(printer, switch[printer])
"""

# The files for the printer's screen, with a V2 that is there while Klipper still has the config of the V1
FILES = """
import asyncio, pathlib, sys, tempfile
sys.path.insert(0, "/opt/screen")
import store
from store import model
folder = pathlib.Path(tempfile.mkdtemp())
model.ACTIVE, model.DATA = folder / "model", folder
for name in "gcodes/old.gcode", "K3MV2/gcodes/new.gcode":
    (folder / name).parent.mkdir(parents=True)
    (folder / name).write_text("G28\\n")

class Printer(store.Store):
    async def ask(self, request, content=b"", target=None):
        if request["do"] == "put":
            print(request["name"])
        return {"version": "0.9.0", "model": "20032", "files": {}}

async def main():
    printer = Printer("", 0)
    for active in "K3M", "K3MV2":
        model.ACTIVE.write_text(active)
        try:
            await printer.sync()
        except store.PrinterError as error:
            print(error)
asyncio.run(main())
"""


class Swaps:
    """Another printer at the same address. Each test goes on with the server of the one before."""

    @classmethod
    def setUpClass(cls):
        cls.stack = harness.Stack(cls.NAME, cls.SUBNET)
        cls.addClassCleanup(cls.stack.down)
        cls.stack.up(*cls.SERVICES)
        cls.stack.wait_state("ready", timeout=90)

    def become(self, model_id, device_type=None):
        """Another printer at the same address: its settings, and new connections."""
        self.away()
        # A test can be faster than the 10 seconds for which the server knows a printer, see model.py. Whoever
        # changes the printer cannot
        self.server("rm -f /run/k3m/model-seen")
        self.stack.printer("""
            echo '{"cloud": {"modelId" : "%s"}}' > %s
            rm -f %s; %s""" % (model_id, API, PRINTER, "printf 'max_e_accel:1\\ndevice_type: %s\\n' > %s" % (
                device_type, PRINTER) if device_type else ""))
        self.back()

    def away(self):
        self.stack.printer(APP + "app.sh stop")
        self.stack.wait_state("startup", timeout=40)

    def back(self):
        # As a printer that lost its power: its MCUs know no config, and its app is on
        self.stack.printer("until [ ! -e /tmp/90-lan-tunnel-k3m/restore ]; do sleep 1; done; %sapp.sh start" % APP)

    def server(self, script, **kwargs):
        return self.stack.exec("klipper", "sh", "-c", script, **kwargs)


class Model(Swaps, unittest.TestCase):
    NAME, SUBNET, SERVICES = "model", 228, ("printer", "klipper")

    def config(self):
        """The one that Klipper runs with, and what is different in it for the two models."""
        settings = self.stack.query("configfile")["settings"]
        return self.stack.api("info")["config_file"][len(DATA):], settings["cs1237"]["sensitivity"]

    def assertWaits(self, reason, seconds=20):
        """Klipper says why it does not use this printer, and its MCUs hear nothing."""
        end = time.monotonic() + seconds
        while reason not in self.stack.info()["state_message"]:
            self.assertLess(time.monotonic(), end, self.stack.info())
            time.sleep(0.3)
        time.sleep(5)
        info = self.stack.info()
        self.assertEqual("startup", info["state"])
        self.assertIn(reason, info["state_message"])
        self.assertIn("nothing heats or moves", info["state_message"])
        self.assertNotIn("mcu", self.server("ls /run/k3m").split())
        listeners = self.stack.printer("ls -l /proc/[0-9]*/fd/* 2> /dev/null | grep -c ttyS3 || true").strip()
        self.assertEqual("0", listeners, "somebody has opened the main MCU's port")

    def test_1_a_kobra_3_max(self):
        self.assertEqual(("config/printer.cfg", -2000), self.config())
        self.assertEqual("K3M said", self.server("cat /opt/printer_data/run/printer-model").strip())
        self.assertEqual("", self.server("ls " + DATA + "K3MV2"))

    def test_2_a_v2_at_the_same_address_and_back(self):
        """Each has its own config, with its own calibrations."""
        def calibrate(value):
            self.stack.gcode("SET_GCODE_OFFSET Z=0\nSAVE_VARIABLE VARIABLE=of_this_printer VALUE=%d" % value)
            path = self.stack.api("info")["config_file"]
            self.server("sed -i 's/^#\\*# pid_kp = .*/#*# pid_kp = %d.5/' %s" % (value, path))

        def calibrated():
            path = self.stack.api("info")["config_file"]
            return (self.stack.query("save_variables")["variables"].get("of_this_printer"),
                    self.server("grep -c '^#\\*# pid_kp = %s' %s || true" % ("[0-9]*\\.5$", path)).strip() != "0")
        calibrate(11)
        first = self.server("cd %s; cat *.cfg | md5sum" % CONFIG)
        self.become(V2, "Anycubic Kobra 3 Max V2")
        self.stack.wait_state("ready", timeout=90)
        self.assertEqual(("K3MV2/config/printer.cfg", -1200), self.config())
        profile = self.stack.query("gcode_macro _PRINTER_PROFILE")
        self.assertEqual(("Kobra 3 Max V2", 471.2), (profile["name"], profile["cutter_position"]))
        self.assertEqual((None, False), calibrated())
        calibrate(22)
        second = self.server("cd %s; cat *.cfg | md5sum" % CONFIG_V2)
        self.assertEqual(first, self.server("cd %s; cat *.cfg | md5sum" % CONFIG))

        self.become(V1, "Anycubic Kobra 3 Max")
        self.stack.wait_state("ready", timeout=90)
        self.assertEqual(("config/printer.cfg", -2000), self.config())
        self.assertEqual((11, True), calibrated())
        self.assertEqual(second, self.server("cd %s; cat *.cfg | md5sum" % CONFIG_V2))

        self.become(V2)
        self.stack.wait_state("ready", timeout=90)
        self.assertEqual((22, True), calibrated())

    def test_3_the_right_config_also_after_a_restart_of_the_server(self):
        self.stack.compose("restart", "-t", "1", "klipper")
        self.stack.wait_state("ready", timeout=90)
        self.assertEqual(("K3MV2/config/printer.cfg", -1200), self.config())

    def test_4_rinkhals_takes_the_v2_for_a_kobra_3_max(self):
        """As one that was made for the K3M, with the V2's number added to it"""
        tools = "/useremain/rinkhals/.current/tools.sh"
        self.stack.printer("cp {0} {0}.old; printf '\\nexport KOBRA_MODEL_CODE=K3M KOBRA_MODEL=\"Anycubic Kobra 3 Max\"\\n'"
                           " >> {0}".format(tools))
        self.addCleanup(self.stack.printer, "mv {0}.old {0}".format(tools))
        self.become(V2, "Anycubic Kobra 3 Max V2")
        self.stack.wait_state("ready", timeout=90)
        self.assertEqual(("K3MV2/config/printer.cfg", -1200), self.config())

    def test_5_not_clear_which_one(self):
        """While the tunnel is open, for example after an update of the printer's software"""
        for reason, change in (
                ("does not say which model", "mv {0} {0}.away".format(API)),
                ("model id 20029", "echo '\"modelId\": \"20029\"' > " + API),
                ("not clear which model", "echo '\"modelId\": \"%s\"' > %s;"
                                          " echo 'device_type: Anycubic Kobra 3 Max V2' > %s" % (V1, API, PRINTER))):
            with self.subTest(reason):
                self.become(V1)
                self.stack.wait_state("ready", timeout=90)
                self.stack.printer(change)
                time.sleep(11)      # one answer is for the lines to both MCUs, see model.py
                self.assertEqual("ready", self.stack.info()["state"])
                self.server("kill $(grep -lz '^socat' /proc/[0-9]*/cmdline | cut -d/ -f3)")
                self.assertWaits(reason)
        self.become(V1)
        self.stack.wait_state("ready", timeout=90)

    def test_6_an_app_that_does_not_say_the_model(self):
        """It goes on with a server that used it before, and with no other one."""
        def old_app():
            self.stack.printer("sed -i 's/, \"model\": said_in(API, MODEL_ID),/}/; /\"device_type\": said_in/d' %sfiles.py" % APP)
        self.stack.printer("cp %sfiles.py /tmp/files.py" % APP)
        self.away()
        old_app()
        self.back()
        self.assertWaits("too old to say which model")
        # What entrypoint.sh finds after the update of a server that was in use
        self.server("rm /opt/printer_data/run/printer-model")
        self.stack.compose("restart", "-t", "1", "klipper")
        self.stack.wait_state("ready", timeout=90)
        self.assertEqual("K3M before", self.server("cat /opt/printer_data/run/printer-model").strip())
        self.assertEqual(("config/printer.cfg", -2000), self.config())
        # With the new app, the server knows it, and does not go back
        self.away()
        self.stack.printer("cp /tmp/files.py %sfiles.py" % APP)
        self.back()
        self.stack.wait_state("ready", timeout=90)
        self.assertEqual("K3M said", self.server("cat /opt/printer_data/run/printer-model").strip())

    def test_6b_the_filament_box_after_a_swap(self):
        """It was switched off for a V2 without a box. After a V1 with one, the V2 has got one too."""
        self.assertEqual("K3MV2 0\nK3M 1\nK3MV2 1\n", self.stack.exec("klipper", "/opt/venv/bin/python", "-c", SWAP))

    def test_6c_the_files_on_the_screen_after_a_swap(self):
        self.assertEqual("it is another printer\nnew.gcode\n",
                         self.stack.exec("klipper", "/opt/venv/bin/python", "-c", FILES))

    def test_7_another_key(self):
        """A printer in place of the one that was set up on the page "Setup" """
        self.server("printf %064d 1 > /opt/printer_data/run/tunnel.key")
        self.away()
        self.stack.printer("printf %064d 2 > /useremain/home/rinkhals/apps/90-lan-tunnel-k3m.key")
        self.back()
        end = time.monotonic() + 30
        while "another key" not in self.stack.info()["state_message"]:
            self.assertLess(time.monotonic(), end, self.stack.info())
            time.sleep(0.3)
        self.stack.printer("printf %064d 1 > /useremain/home/rinkhals/apps/90-lan-tunnel-k3m.key")
        self.stack.wait_state("ready", timeout=90)
        # A server that has none at all
        self.server("rm /opt/printer_data/run/tunnel.key")
        time.sleep(11)      # as in test 5
        self.server("kill $(grep -lz '^socat' /proc/[0-9]*/cmdline | cut -d/ -f3)")
        end = time.monotonic() + 40
        while "another key" not in self.stack.info()["state_message"]:
            self.assertLess(time.monotonic(), end, self.stack.info())
            time.sleep(0.3)
        self.assertNotIn("codec", harness.run("docker", "logs", "k3mtest-model-klipper-1"))


class Mainsail(Swaps, unittest.TestCase):
    NAME, SUBNET, SERVICES = "mainsail", 225, ("printer", "klipper", "moonraker", "mainsail")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.url = "http://" + harness.run("docker", "port", "k3mtest-mainsail-mainsail-1", "80").split("\n")[0]

    @classmethod
    def http(cls, path, body=None, headers=(), **data):
        body = body or (json.dumps(data).encode() if data else None)
        request = urllib.request.Request(cls.url + path, body, dict(headers) or {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=60) as reply:
            return json.load(reply).get("result")

    def wait_moonraker(self, model):
        """Until Moonraker runs with the data of this printer, and has it connected."""
        end = time.monotonic() + 60
        while True:
            try:
                if (self.http("/server/k3m/printer")["model"] == model
                        and self.http("/server/info")["klippy_state"] == "ready"):
                    return
            except (OSError, ValueError):
                pass
            self.assertLess(time.monotonic(), end, "Moonraker does not run for the " + model)
            time.sleep(0.5)

    def mainsail(self):
        """What it shows: the printer's name, the one that the owner has given it, print files, and past prints."""
        try:
            own = self.http("/server/database/item?namespace=mainsail")["value"]["general"]["printername"]
        except urllib.error.HTTPError as error:
            error.close()
            own = None
        files = [file["path"] for file in self.http("/server/files/list?root=gcodes")]
        return self.http("/printer/info")["hostname"], own, files, self.http("/server/history/list")["count"]

    def upload(self, root, name, text):
        self.http("/server/files/upload", (
            '--x\r\nContent-Disposition: form-data; name="root"\r\n\r\n%s\r\n--x\r\nContent-Disposition: form-data;'
            ' name="file"; filename="%s"\r\n\r\n%s\r\n--x--\r\n' % (root, name, text)).encode(),
            {"Content-Type": "multipart/form-data; boundary=x"})

    def login(self, name):
        self.assertEqual(name, self.http("/access/login", username=name, password="only-for-this-test")["username"])

    def test_1_it_shows_the_printer_that_is_there(self):
        """Its name, settings, files and prints. Only who may log in and Moonraker's own settings are the server's."""
        self.wait_moonraker("K3M")
        self.assertEqual(("Kobra-3-Max", None, [], 0), self.mainsail())
        self.http("/server/database/item", namespace="mainsail", key="general.printername", value="My old one")
        self.http("/access/user", username="first", password="only-for-this-test")
        key = self.http("/access/api_key")
        self.upload("config", "moonraker-custom.conf", "# by the owner")
        self.upload("gcodes", "old.gcode", "G4 P500\n" * 10)
        # Moonraker says "ready" while its parts still subscribe to Klipper's state one after the other, which
        # takes about 1.3 s. It loses a print that starts meanwhile. The last but one is the one for the temperatures
        while not self.http("/server/temperature_store"):
            time.sleep(0.2)
        time.sleep(2)
        self.http("/printer/print/start?filename=old.gcode", b" ")
        for _ in range(60):     # Moonraker hears of it some seconds later
            if self.http("/server/history/list")["count"] and self.stack.query("print_stats")["state"] == "complete":
                break
            time.sleep(0.5)
        first = "Kobra-3-Max", "My old one", ["old.gcode"], 1
        self.assertEqual(first, self.mainsail())
        self.assertNotIn("K3MV2", str(self.http("/server/files/list?root=config")))

        self.become(V2)
        self.stack.wait_state("ready", timeout=90)
        self.wait_moonraker("K3MV2")
        self.assertEqual(("Kobra-3-Max-V2", None, [], 0), self.mainsail())
        self.assertEqual([], self.http("/server/info")["failed_components"])
        self.assertEqual([], self.http("/server/info")["warnings"])
        self.assertEqual(key, self.http("/access/api_key"))
        self.login("first")
        config = [file["path"] for file in self.http("/server/files/list?root=config")]
        self.assertIn("printer.cfg", config)
        self.assertIn("moonraker-custom.conf", config)
        custom = "cat %smoonraker-custom.conf" % CONFIG
        self.assertEqual("# by the owner", self.server(custom))
        self.upload("config", "moonraker-custom.conf", "# with the V2")
        self.assertEqual("# with the V2", self.server(custom))
        self.upload("gcodes", "new.gcode", "G4 P200")
        self.assertIn("new.gcode", self.server("ls %sK3MV2/gcodes" % DATA))
        self.http("/server/database/item", namespace="mainsail", key="general.printername", value="My new one")
        self.http("/access/user", username="second", password="only-for-this-test")

        self.become(V1)
        self.stack.wait_state("ready", timeout=90)
        self.wait_moonraker("K3M")
        self.assertEqual(first, self.mainsail())
        self.login("second")

        self.become(V2)
        self.stack.wait_state("ready", timeout=90)
        self.wait_moonraker("K3MV2")
        self.assertEqual(("Kobra-3-Max-V2", "My new one", ["new.gcode"], 0), self.mainsail())

    def test_2_the_menu_names_the_filament_box(self):
        def page(wanted):
            for _ in range(20):
                if self.http("/server/k3m/printer")["page"] == wanted:
                    break
                time.sleep(0.5)
            self.assertEqual(wanted, self.http("/server/k3m/printer")["page"])
            return [entry["title"] for entry in json.loads(self.server("cat %s.theme/navi.json" % CONFIG_V2))]
        count = DATA + "K3MV2/run/ace-count"        # from ace_watch.py
        self.assertEqual(["ACE Pro", "LIVE VIEW", "Setup"], page("/embed/ace-pro"))
        self.server("echo 1 ace2 > " + count)
        self.assertEqual(["ACE 2 Pro", "LIVE VIEW", "Setup"], page("/embed/ace-2-pro"))
        self.server("echo 1 > " + count)
        self.assertEqual("ACE Pro", page("/embed/ace-pro")[0])
        # The owner's own menu stays
        self.server("cd %s.theme; sed -i 's/ACE Pro/My Box/' navi.json; echo 1 ace2 > %s" % (CONFIG_V2, count))
        self.assertEqual("My Box", page("/embed/my-box")[0])
        time.sleep(4)
        self.assertEqual("My Box", page("/embed/my-box")[0])
        self.server("rm %s %s.theme/navi.json" % (count, CONFIG_V2))


if __name__ == "__main__":
    unittest.main()
