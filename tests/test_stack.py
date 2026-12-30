"""The whole stack against the simulated printer: tunnel, Klipper with the K3M
config, Moonraker, Mainsail, ACE, and what happens when the connection breaks."""
import itertools
import json
import re
import time
import unittest
import urllib.error
import urllib.request

import harness
import network_limits


class EndToEnd(unittest.TestCase):
    """From a browser or slicer on the server through to the simulated MCUs."""

    @classmethod
    def setUpClass(cls):
        cls.stack = harness.Stack("e2e", 220)
        cls.addClassCleanup(cls.stack.down)
        cls.stack.up("printer", "klipper", "moonraker", "mainsail", "servernet")
        cls.stack.wait_state("ready")
        port = harness.run("docker", "port", cls.stack.project + "-mainsail-1", "80")
        cls.url = "http://" + port.split("\n")[0]
        for _ in range(60):
            try:
                if cls.http("/server/info")["klippy_state"] == "ready":
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.5)
        raise RuntimeError("Moonraker is not connected to Klipper")

    @classmethod
    def http(cls, path, data=None, **headers):
        request = urllib.request.Request(cls.url + path, data, headers)
        with urllib.request.urlopen(request, timeout=60) as reply:
            return json.load(reply)["result"]

    def test_1_klipper_uses_both_mcus_through_the_tunnel(self):
        for name in "mcu", "mcu nozzle_mcu":
            self.assertEqual("linux", self.stack.query(name)["mcu_constants"]["MCU"])
        config = self.stack.query("configfile")["settings"]
        self.assertEqual("/run/k3m/mcu", config["mcu"]["serial"])
        self.assertEqual("/run/k3m/nozzle_mcu", config["mcu nozzle_mcu"]["serial"])

    def test_2_home_and_print_an_uploaded_file(self):
        self.http("/printer/gcode/script?script=G28", b"")
        self.assertEqual("xyz", self.stack.query("toolhead")["homed_axes"])
        body = (b'--x\r\nContent-Disposition: form-data; name="file"; filename="t.gcode"\r\n\r\n'
                b"G90\nG1 X100 Y100 F9000\nG1 X200 Y200\nG1 X100 Y100\n\r\n--x--\r\n")
        request = urllib.request.Request(self.url + "/server/files/upload", body, {
            "Content-Type": "multipart/form-data; boundary=x"})
        urllib.request.urlopen(request).close()
        self.http("/printer/print/start?filename=t.gcode", b"")
        for _ in range(60):
            state = self.stack.query("print_stats")["state"]
            if state != "printing":
                break
            time.sleep(0.5)
        self.assertEqual("complete", state)

    def test_3_mainsail_and_the_pages_in_its_menu_are_served(self):
        for path, content in (("/", "<html"), ("/ace/ace.html", "switchBackup("),
                              ("/ace/k3m.js", "switchBackup("), ("/ace/k3m.css", ".k3m-presets"),
                              ("/ace/ace.html", "k3m-picker"), ("/ace/k3m.js", "openColorPicker("),
                              ("/setup/", "setup.js"), ("/setup/setup.js", "/server/k3m/setup"),
                              ("/", "/k3m/updates.js"), ("/k3m/updates.js", "/server/k3m/updates"),
                              ("/server/files/config/.theme/navi.json", "/ace/ace.html"),
                              ("/server/files/config/.theme/navi.json", "/setup/index.html"),
                              ("/server/files/config/.theme/navi.json", "/live/"), ("/live/", "<title>Live view")):
            with urllib.request.urlopen(self.url + path) as reply:
                self.assertIn(content, reply.read().decode())
        self.assertEqual([], self.http("/server/info")["failed_components"])
        self.assertEqual([], self.http("/server/info")["warnings"])
        # The name at the top of Mainsail, not the number of a container
        self.assertEqual("Kobra-3-Max", self.http("/printer/info")["hostname"])

    def test_3b_something_newer(self):
        """What the banner in Mainsail shows. GitHub is only asked for images that know their commit."""
        version = json.loads((harness.ROOT / "printer-app/90-lan-tunnel-k3m/app.json").read_text())["version"]
        for _ in range(20):
            updates = self.http("/server/k3m/updates")
            if updates["app"]["now"]:
                break
            time.sleep(1)
        self.assertEqual({"now": version, "newest": version, "update": False}, updates["app"])
        # On GitHub, the images know their commit, and the published ones are from another
        server = updates["server"]
        self.assertEqual(bool(server["now"] and server["newest"] and server["now"] != server["newest"]),
                         server["update"], server)
        for old, update in ("0", True), ("0.6.0", True), ("0.10.0", False), (version, False):
            self.stack.exec("klipper", "sh", "-c", "echo '%s' > /opt/printer_data/run/printer-app.json" % json.dumps(
                {"printer": old, "here": version}))
            self.assertEqual(update, self.http("/server/k3m/updates")["app"]["update"], old)

    def test_3c_a_config_that_an_update_could_not_change(self):
        self.assertEqual({}, self.http("/server/k3m/updates")["config"])
        path = "/opt/printer_data/run/config-update.json"
        self.stack.exec("klipper", "sh", "-c", "echo '{\"printer.cfg\": [\"PAUSE\"]}' > " + path)
        self.assertEqual({"printer.cfg": ["PAUSE"]}, self.http("/server/k3m/updates")["config"])
        self.stack.exec("klipper", "rm", path)

    def test_4_only_the_web_port_is_published(self):
        for service in "klipper", "moonraker", "printer":
            self.assertEqual("", harness.run(
                "docker", "port", "%s-%s-1" % (self.stack.project, service)))

    def setup_page(self, **request):
        return self.http("/server/k3m/setup", json.dumps(request).encode() if request else None,
                         **{"Content-Type": "application/json"})

    def test_5_the_setup_page_refuses_wrong_input_and_busy_printers(self):
        """Without SSH, so nothing here reaches the printer."""
        shown = self.setup_page()
        self.assertEqual((self.stack.printer_ip, "ready"), (shown["settings"]["PRINTER_IP"], shown["klipper"]["state"]))
        good = {"action": "check", "host": "printer", "user": "root", "password": "x", "port": 22}
        for wrong in ({"host": ""}, {"host": "-oProxyCommand=x"}, {"host": "a b"}, {"user": "-l"},
                      {"user": "root;x"}, {"port": "22 -v"}, {"port": 70000}):
            self.assertEqual({"code": next(iter(wrong)), "detail": ""},
                             self.setup_page(**dict(good, **wrong))["error"], wrong)
        self.assertIsNone(self.setup_page()["job"])

        # What the page makes of the states of GoKlipper, which has more of them than Klipper
        states = "", "standby", "complete", "cancelled", "printing", "paused", "heating", "leveling"
        code = """import json, runpy, sys
problems = runpy.run_path("/opt/setup", run_name="setup")["problems"]
info = dict.fromkeys(("missing", "no_device", "port_user", "same_network"), ())
print(json.dumps([problems(dict(info, model="K3M", wired=["192.0.2.10"], free_kb="9999", print_state=state))
                  for state in sys.argv[1:]]))"""
        found = json.loads(self.stack.exec("klipper", "/opt/venv/bin/python", "-c", code, *states))
        self.assertEqual([[]] * 4 + [[["printing", ""]]] * 4, found)

    def test_6_spools_for_orcaslicer(self):
        """What OrcaSlicer reads, also after a change of a spool. By the filament_id it picks
        Anycubic's preset, and without one a generic one."""
        def lanes():
            return self.http("/server/database/item?namespace=lane_data")["value"]

        self.assertEqual({"lane%d" % n: str(n - 1) for n in (1, 2, 3, 4)},
                         {key: lane["lane"] for key, lane in lanes().items()})
        for color, material, expected, preset in (
                ("255,128,0", "PETG", "#FF8000", "OFo6n2pB"), ("0,0,254", "PLA+", "#0000FE", "OFnmp6rt"),
                ("0,255,0", "PLA-HS", "#00FF00", "OFjVOWfJ"), ("9,9,9", "PLA-CF", "#090909", None),
                ("0,0,255", "PLA", "#0000FF", "OFmjN2bc")):
            self.stack.gcode('ACE_SET_SLOT INSTANCE=0 INDEX=2 COLOR=%s MATERIAL="%s" TEMP=230' % (color, material))
            for _ in range(20):
                lane = lanes()["lane3"]
                if lane["color"] == expected:
                    break
                time.sleep(0.25)
            self.assertEqual((material, expected, 230), (lane["material"], lane["color"], lane["nozzle_temp"]))
            self.assertEqual(preset, lane.get("filament_id"))
        self.assertNotIn("lane sync unavailable", self.stack.klippy_log())
        # One of the presets for the V2 is another one
        self.assertEqual("OFIgbDHq OF5PtjTp OFmjN2bc", self.stack.exec("moonraker", "/opt/venv/bin/python", "-c", """
import pathlib, sys
sys.path.insert(0, "/opt/moonraker")
from moonraker.components import k3m_lanes as lanes
print(lanes.with_preset({"material": "PLA Glow"})["filament_id"], end=" ")
lanes.MODEL = pathlib.Path("/tmp/printer-model")
lanes.MODEL.write_text("K3MV2 said")
print(*(lanes.with_preset({"material": name})["filament_id"] for name in ("PLA Glow", "PLA")))""").strip())

    def test_6b_a_reset_that_reaches_nobody_does_not_count(self):
        """Not while Klipper still connects, if the first MCU stops before the second is known.
        Klipper would not reset it again and stay in "error"."""
        code = """import sys, types
sys.path.insert(0, "/opt/klipper/klippy")
import mcu
helper = mcu.MCURestartHelper.__new__(mcu.MCURestartHelper)
helper._name, helper._reset_cmd, helper._config_reset_cmd = "x", None, None
helper._clocksync = types.SimpleNamespace(is_active=lambda: True)
for helper._is_identified in False, True:
    print(helper._restart_via_command())"""
        said = self.stack.exec("klipper", "/opt/venv/bin/python", "-c", code)
        self.assertEqual("False\nTrue", said.strip())

    def test_7_names_of_the_home_network_work_and_others_do_not(self):
        """Another website could point its name to the server, and then control the printer."""
        for name in "3d.lan", "3d", "server.fritz.box", "3d.lan:8080", "3d:8080":
            origin = {"Host": name, "Origin": "http://" + name}
            for headers in {"Host": name}, origin:
                self.assertEqual("ready", self.http("/server/info", **headers)["klippy_state"], name)
        for name in "example.com", "3d.lan.example.com", "lan.example.com:80":
            for headers in {"Host": name}, {"Host": name, "Origin": "http://" + name}:
                with self.assertRaises(urllib.error.HTTPError) as refused:
                    self.http("/server/info", **headers)
                refused.exception.close()
                self.assertEqual(401, refused.exception.code, name)

    def test_8_only_a_lost_connection_restarts_klipper(self):
        """All that Klipper can stop with. A person has to look at the others."""
        states = {
            "Lost communication with MCU 'mcu'": "restart",
            "Timeout on wait for 'tmcuart_response' response": "restart",
            "Unable to obtain 'tmcuart_response' response": "restart",
            "mcu 'nozzle_mcu': Serial connection closed": "restart",
            "MCU 'mcu' shutdown: Timer too close": "firmware_restart",
            "MCU 'mcu' shutdown: Missed scheduling of next digital out event": "firmware_restart",
            "MCU 'mcu' shutdown: Scheduled digital out event will exceed max_duration": "firmware_restart",
            "MCU 'mcu' shutdown: ADC out of range": None,
            "MCU 'mcu' shutdown: Command request": None,
            "Heater heater_bed not heating at expected rate": None,
            "TMC 'stepper_x' reports error: DRV_STATUS: 00000001 ot=1(OvertempError!)": None,
            "Unable to read tmc uart 'stepper_x' register IFCNT": None,
            "Shutdown due to webhooks request": None,
            "Shutdown due to M112 command": None}
        code = """
import json, sys
sys.path.insert(0, "/usr/local/bin")
from reconnect import restart_for
print(json.dumps([restart_for("shutdown", m + "\\nOnce the underlying issue is corrected") for m in sys.argv[1:]]))"""
        found = json.loads(self.stack.exec("klipper", "/opt/venv/bin/python", "-c", code, *states))
        self.assertEqual(states, dict(zip(states, found)))

    def test_9_untrusted_clients_are_refused(self):
        self.stack.configure(TRUSTED_CLIENTS="203.0.113.0/24")
        self.stack.compose("up", "-d", "--no-build", "--pull", "never", "moonraker")
        # A client cannot talk its way in by claiming a trusted address
        forged = {}, {"X-Real-IP": "203.0.113.9"}, {"X-Forwarded-For": "203.0.113.9"}
        for path, headers in itertools.product(("/printer/gcode/script?script=M117", "/server/k3m/setup",
                                                "/live/", "/live/stream"), forged):
            for _ in range(60):
                try:
                    self.http(path, b"", **headers)
                    self.fail("got in with %s" % headers)
                except urllib.error.HTTPError as e:
                    code = e.code
                    e.close()
                if code not in (500, 502):  # Moonraker is still starting
                    break
                time.sleep(0.5)
            self.assertEqual(401, code)


# Which one it is depends on what Klipper has just asked
NO_ANSWER = "^Lost communication with MCU|^Timeout on wait for |^Unable to obtain |Serial connection closed"


class Recovery(unittest.TestCase):
    """What the two classes below share."""
    subnet = None

    @classmethod
    def setUpClass(cls):
        cls.stack = harness.Stack(cls.__name__.lower(), cls.subnet)
        cls.addClassCleanup(cls.stack.down)
        cls.stack.up()
        cls.stack.wait_state("ready")

    def heat(self):
        """Bed heater on at full power, so that a cut finds it switched on."""
        self.stack.gcode("SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=100")
        time.sleep(3)
        self.assertEqual(1, self.stack.query("heater_bed")["power"])
        self.assertEqual(1, self.stack.mcu()["heater"])

    def assertHeaterOff(self, cut):
        """The MCU switched the heater off by itself, soon after the cut."""
        for _ in range(100):
            state = self.stack.mcu()
            if state["shutdown"]:
                break
            time.sleep(0.2)
        self.assertEqual((1, 0), (state["shutdown"], state["heater"]))
        self.assertLess(state["last_on"] - cut, 6)
        time.sleep(2)
        self.assertEqual(state["last_on"], self.stack.mcu()["last_on"])

    def reconnects(self):
        return re.findall("reconnect: (.*)", self.stack.compose("logs", "klipper"))

    def assertWaits(self):
        """Klipper notices the loss and waits for the printer, without an error."""
        started = time.monotonic()
        self.stack.wait_state("startup", timeout=15)
        self.assertLess(time.monotonic() - started, 12)
        self.assertIn("Waiting for the printer", self.stack.info()["state_message"])
        self.assertRegex(self.reconnects()[-1], NO_ANSWER)

    def assertRecovers(self):
        """Without a person, Klipper gets ready, cold and idle."""
        self.stack.wait_state("ready", timeout=60)
        self.assertEqual("standby", self.stack.query("print_stats")["state"])
        for heater in "heater_bed", "extruder":
            self.assertEqual(0, self.stack.query(heater)["target"])
        self.assertEqual("", self.stack.query("toolhead")["homed_axes"])
        self.assertEqual(0, self.stack.mcu()["heater"])
        # And it works, for longer than a moment
        self.stack.gcode("G28 X")
        time.sleep(5)
        self.assertEqual("ready", self.stack.info()["state"])
        # Mainsail has shown no error on the way
        for line in self.reconnects():
            if not re.search(NO_ANSWER + "|^MCU '.*' shutdown: |^ready again"
                             "|^The connection ended while Klipper was connecting", line):
                # Once on GitHub ("config as it is shutdown"), cause not found: so what Klipper has done before
                self.fail("%s\n%s" % (line, "\n".join(re.findall(
                    "^(?:Start printer|Attempting|Unable to|MCU '|Transition|Configured|Can not|Loaded MCU).*",
                    self.stack.klippy_log(), re.M)[-80:])))


class Interruption(Recovery):
    """The tunnel breaks while Klipper heats and moves."""
    subnet = 221

    def test_1_cable_pulled(self):
        """Packets vanish without a word, the hardest case for TCP."""
        self.heat()
        cut = time.monotonic()
        self.stack.netem("loss 100%")
        self.assertWaits()
        self.assertHeaterOff(cut)
        # Both ends have to give up the dead connection, then it is plugged in
        time.sleep(10)
        self.assertEqual("startup", self.stack.info()["state"])
        self.stack.netem(None)
        self.assertRecovers()

    def test_2_cable_loose_for_a_moment(self):
        """The connection survives, but the MCUs have stopped."""
        for seconds in 4, 6:
            self.heat()
            before = len(self.reconnects())
            self.stack.netem("loss 100%")
            time.sleep(seconds)
            self.stack.netem(None)
            for _ in range(60):
                if any("ready again" in line for line in self.reconnects()[before:]):
                    break
                time.sleep(0.5)
            self.assertGreater(len(self.reconnects()), before)
            self.assertRecovers()

    def test_3_tunnel_dies_on_the_printer(self):
        self.heat()
        cut = time.monotonic()
        self.stack.printer("kill -9 $(ps | grep '[T]CP4-LISTEN' | awk '{print $1}')")
        self.assertWaits()
        self.assertHeaterOff(cut)
        self.stack.printer("cd /useremain/home/rinkhals/apps/90-lan-tunnel-k3m;"
                           " sleep 6; ./app.sh start")
        self.assertRecovers()

    def test_4_app_stopped_during_a_print(self):
        """GoKlipper gets the ports back, and Klipper waits until it may use them."""
        self.stack.gcode("G28 X Y\nSET_KINEMATIC_POSITION Z=10")
        self.stack.exec("klipper", "sh", "-c",
                        "for i in 1 2 3 4 5 6 7 8 9; do echo G1 X100 F3000; echo G1 X200; done"
                        " > /opt/printer_data/gcodes/long.gcode")
        self.stack.gcode("SDCARD_PRINT_FILE FILENAME=long.gcode")
        time.sleep(2)
        app = "cd /useremain/home/rinkhals/apps/90-lan-tunnel-k3m; ./app.sh "
        self.stack.printer(app + "stop")
        self.assertWaits()
        self.assertRegex(self.stack.printer("ps"), "gklib -a /tmp/unix_uds1")
        # While GoKlipper runs, a restart must not get anywhere
        self.stack.gcode("FIRMWARE_RESTART")
        time.sleep(5)
        self.assertEqual("startup", self.stack.info()["state"])
        self.stack.printer(app + "start")
        self.assertRecovers()
        self.assertIn("ready again, printing long.gcode was lost", self.reconnects())

    def test_5_breaks_again_while_klipper_connects(self):
        """Klipper itself would wait forever for an answer."""
        app = "cd /useremain/home/rinkhals/apps/90-lan-tunnel-k3m; ./app.sh "
        self.stack.printer(app + "stop")
        for seconds in 0.3, 1, 1.7:
            self.stack.wait_state("startup", timeout=15)
            self.stack.printer(app + "start")
            self.stack.wait_line()
            time.sleep(seconds)
            # At once, "stop" alone takes longer than Klipper needs to connect
            self.stack.printer("kill -9 $(ps | grep '[T]CP4-LISTEN' | awk '{print $1}')\n"
                               + app + "stop")
        self.stack.printer(app + "start")
        # It may have been ready just before that, and needs a moment to notice
        self.stack.wait_state("ready", stays=8)
        self.assertRecovers()
        self.assertTrue(any("while Klipper was connecting" in r for r in self.reconnects()))

    def test_6_connects_and_ends_all_the_time(self):
        """What a server sees whose address is not the one in the app."""
        app = "cd /useremain/home/rinkhals/apps/90-lan-tunnel-k3m; ./app.sh "
        self.stack.printer(app + "stop")
        self.stack.wait_state("startup", timeout=15)
        before = len(self.reconnects())
        self.stack.printer("""
            for port in 7003 7005; do
                socat TCP4-LISTEN:$port,reuseaddr,fork /dev/null > /dev/null 2>&1 &
                pids="$pids $!"
            done
            sleep 20
            kill $pids""")
        self.assertEqual("startup", self.stack.info()["state"])
        self.assertLessEqual(len(self.reconnects()) - before, 2)
        self.stack.printer(app + "start")
        self.assertRecovers()


class Restart(Recovery):
    """One end was off, or a person has stopped the printer."""
    subnet = 224

    def test_1_klipper_container_restarted(self):
        self.heat()
        cut = time.monotonic()
        self.stack.restart_klipper()
        while self.stack.mcu()["heater"]:
            self.assertLess(time.monotonic() - cut, 10)
        self.assertRecovers()

    def test_2_printer_off_when_klipper_starts(self):
        """Klipper waits for the devices and connects when the printer is on.
        Unchanged, it would give up after 90 seconds."""
        self.stack.compose("stop", "-t", "1", "printer")
        time.sleep(1)
        # As it can be left over from before: now this is Klipper's own console
        self.stack.exec("klipper", "ln", "-sfn", "/dev/pts/0", "/run/k3m/mcu")
        self.stack.restart_klipper()
        time.sleep(100)
        self.assertEqual("startup", self.stack.info()["state"])
        self.stack.compose("start", "printer")
        self.assertRecovers()

    def test_3_emergency_stop_stays(self):
        """Only a lost connection is repaired without a person."""
        self.heat()
        self.stack.api("emergency_stop")
        time.sleep(8)
        info = self.stack.info()
        self.assertEqual("shutdown", info["state"])
        self.assertIn("Shutdown due to webhooks request", info["state_message"])
        self.assertEqual(0, self.stack.mcu()["heater"])
        self.stack.firmware_restart()
        self.assertRecovers()


class Boxes(unittest.TestCase):
    """A stack with filament boxes. Without a test of its own."""

    @classmethod
    def setUpClass(cls):
        cls.stack = harness.Stack(cls.NAME, cls.SUBNET, ACE_TUNNEL=1)
        cls.addClassCleanup(cls.stack.down)
        cls.stack.up()
        cls.stack.wait_state("ready")

    def ace_log(self):
        return self.stack.exec("printer", "cat", "/tmp/ace.log").strip().split("\n")

    def connected(self):
        return self.stack.query("ace_instance_0")["status"] == "ready" and bool(
            re.search(r"leave|arrive", self.ace_log()[-1])) and "arrive" in self.ace_log()[-1]

    def wait_stays(self, seconds=5, timeout=40):
        """Wait until the ACE has been served without a break for a while: it
        leaves after 3 seconds without a request."""
        end = time.monotonic() + timeout
        last, since = None, time.monotonic()
        while True:
            now = self.ace_log()[-1]
            if now != last:
                last, since = now, time.monotonic()
            elif "arrive" in now and time.monotonic() - since > seconds:
                return
            self.assertLess(time.monotonic(), end, "the ACE is not served")
            time.sleep(0.3)

    def mode(self, name, text=None):
        """Replaces the file in one go: an empty one says that no box is switched on, and both forget their address."""
        file = "/tmp/%s.mode" % name
        self.stack.exec("printer", "sh", "-c", "rm -f " + file if text is None else
                        "echo '%s' > %s.new && mv %s.new %s" % (text, file, file, file))

    def boxes(self):
        """(whether the ACE is switched on, the state of each box that the driver knows)"""
        names = [name for name in self.stack.api("objects/list")["objects"]
                 if name.startswith("ace_instance_")]
        return (self.stack.query("output_pin ACE_Pro")["value"] > 0.5,
                [self.stack.query(name)["connection_state"] for name in sorted(names)])

    def wait_boxes(self, on, states, timeout):
        end = time.monotonic() + timeout
        while True:
            try:
                now = self.boxes()
            except (RuntimeError, ValueError, KeyError):
                now = "Klipper restarts"
            if now == (on, states):
                return
            self.assertLess(time.monotonic(), end, now)
            time.sleep(1)


class Ace(Boxes):
    """The ACE driver with its virtual port, and an ACE that comes and goes."""
    NAME, SUBNET = "ace", 222

    def test_1_one_box_is_found(self):
        self.wait_boxes(True, ["connected"], 60)
        # The line of a second box is there all the time, but this driver has no business with it
        self.assertNotIn("found: /run/k3m/ace2", self.stack.klippy_log())

    def test_2_survives_drops_every_few_seconds(self):
        self.wait_stays()
        slots = self.stack.query("ace_instance_0")["slots"]
        self.assertEqual(["ready"] * 4, [s["status"] for s in slots])

        # Klipper has to keep moving while the ACE drops off all the time
        self.stack.gcode("G28 X Y\nSET_KINEMATIC_POSITION Z=10")
        before = len(self.ace_log())
        self.stack.exec("printer", "sh", "-c", "echo 3.6 > /tmp/ace.mode")
        for _ in range(12):
            self.stack.gcode("G1 X100 Y100 F9000\nG1 X200 Y200\nM400")
        drops = sum("forced" in line for line in self.ace_log()[before:])
        self.assertGreater(drops, 3)
        self.assertEqual("ready", self.stack.info()["state"])

        self.stack.exec("printer", "rm", "/tmp/ace.mode")
        self.wait_stays()

    def test_3_first_tool_of_a_file(self):
        # Without one it is T0, as nothing is loaded
        for tool, text in (2, "; T1\\nG28\\nT2\\nT0\\n"), (0, "G28\\n"):
            self.stack.exec("klipper", "sh", "-c",
                            "printf '%s' > /opt/printer_data/gcodes/t%d.gcode" % (text, tool))
            self.stack.gcode("M23 t%d.gcode" % tool)
            self.assertEqual({"tool": tool}, self.stack.query("print_first_tool"))

    def test_5_a_second_box_and_none(self):
        self.mode("ace2")
        self.wait_boxes(True, ["connected"] * 2, 60)
        self.assertIn("T7", self.stack.query("gcode")["commands"])
        time.sleep(5)   # it was away while Klipper started
        # The second one alone is not taken for the first
        self.mode("ace", "gone")
        for _ in range(8):
            time.sleep(1)
            self.assertEqual("connected", self.boxes()[1][1])
        self.assertIn("arrive", self.stack.exec("printer", "tail", "-n", "1", "/tmp/ace2.log"))
        self.mode("ace2", "gone")
        self.wait_boxes(False, ["disabled"], 120)
        # Both at once
        self.mode("ace")
        self.mode("ace2")
        self.wait_boxes(True, ["connected"] * 2, 60)
        self.mode("ace2", "gone")
        self.wait_boxes(True, ["connected"], 120)

    def test_6_switched_off_by_hand_it_stays_off(self):
        self.stack.gcode("SET_PIN PIN=ACE_Pro VALUE=0")
        time.sleep(15)
        self.assertEqual((False, ["disabled"]), self.boxes())

    def test_4_ace_unplugged_for_a_moment(self):
        self.stack.exec("printer", "sh", "-c", "echo gone > /tmp/ace.mode")
        time.sleep(8)
        self.assertEqual("ready", self.stack.info()["state"])
        self.stack.exec("printer", "rm", "/tmp/ace.mode")
        self.wait_stays()
        self.stack.gcode("G28 X")
        self.assertEqual("ready", self.stack.info()["state"])


class Ace2(Boxes):
    """The ACE 2 Pro: one or two boxes on one line, in place of the ACE Pro and beside it."""
    NAME, SUBNET = "ace2", 229

    def bus(self, *boxes):
        """Which boxes are switched on. Without the cable: None."""
        self.mode("ace-bus", "gone" if boxes == (None,) else " ".join(map(str, boxes)))

    def tips(self):
        return json.loads(self.stack.exec("printer", "cat", "/tmp/ace-bus.json"))

    def count(self):
        return self.stack.exec("klipper", "cat", "/opt/printer_data/run/ace-count")

    def said(self, text):
        return harness.run("docker", "logs", "k3mtest-%s-klipper-1" % self.NAME).count(text)

    def bindings(self):
        return self.stack.query("save_variables")["variables"].get("ace2_bus_bindings_0_1")

    def test_a_the_cable_alone_is_no_box(self):
        self.wait_boxes(True, ["connected"], 60)
        self.mode("ace", "gone")
        self.bus()
        self.wait_boxes(False, ["disabled"], 120)
        self.assertEqual("ace1_json", self.stack.query("ace_instance_0")["protocol"])

    def test_b_one_box_is_found(self):
        self.bus(0)
        self.wait_boxes(True, ["connected"], 60)
        box = self.stack.query("ace_instance_0")
        self.assertEqual(("ace2_proto", "Anycubic Color Engine Pro 2.0", 38),
                         (box["protocol"], box["model"], box["humidity"]))
        self.assertEqual("1 ace2", self.count())
        self.assertEqual(["ready"] * 4, [slot["status"] for slot in box["slots"]])

    def test_b_then_klipper_dies_while_it_assists(self):
        """Such a box is busy until the assist ends, and nobody knows of it any more."""
        def state():
            box = self.stack.query("ace_instance_0")
            return box["status"], box["feed_assist_slot"], self.tips()[0]["assist"]
        self.stack.gcode("ACE_ENABLE_FEED_ASSIST INSTANCE=0 INDEX=1")
        time.sleep(3)
        self.assertEqual(("busy", 1, 1), state())
        self.stack.exec("klipper", "sh", "-c", "kill -9 $(grep -lz klippy[.]py /proc/[0-9]*/cmdline | cut -d/ -f3)")
        time.sleep(3)
        self.stack.compose("restart", "-t", "1", "servernet")   # its network was the one of the container that ended
        self.wait_boxes(True, ["connected"], 60)
        time.sleep(8)
        self.assertEqual(("ready", -1, None), state())
        # One that the driver knows goes on
        self.stack.gcode("ACE_ENABLE_FEED_ASSIST INSTANCE=0 INDEX=2")
        time.sleep(8)
        self.assertEqual(("busy", 2, 2), state())
        self.stack.gcode("ACE_DISABLE_FEED_ASSIST INSTANCE=0 INDEX=2")

    def test_c_both_generations(self):
        """Anycubic's own software does not allow it either."""
        before = self.stack.info()
        self.mode("ace")
        end = time.monotonic() + 60
        while not self.said("An ACE Pro and an ACE 2 Pro are connected"):
            self.assertLess(time.monotonic(), end)
            time.sleep(1)
        time.sleep(10)
        self.assertEqual((True, ["connected"]), self.boxes())
        self.assertEqual("1 ace2", self.count())
        self.assertEqual(before["state"], self.stack.info()["state"])
        self.assertEqual(1, self.said("An ACE Pro and an ACE 2 Pro are connected"))
        self.mode("ace", "gone")

    def test_d_a_second_box(self):
        self.bus(0, 1)
        self.wait_boxes(True, ["connected"] * 2, 60)
        self.assertIn("T7", self.stack.query("gcode")["commands"])
        self.assertEqual({1, 2}, {box["address"] for box in self.tips()})
        self.assertEqual(2, len(set(map(tuple, self.bindings().values()))))

    def test_e_one_of_two_is_switched_off_for_a_moment(self):
        for gone, other in (0, 1), (1, 0):
            self.bus(other)
            end = time.monotonic() + 20
            while self.boxes()[1][gone] == "connected":
                self.assertLess(time.monotonic(), end)
                time.sleep(.5)
            self.assertEqual("connected", self.boxes()[1][other])   # goes on alone
            self.bus(0, 1)
            self.wait_boxes(True, ["connected"] * 2, 30)
            self.assertEqual(gone + 1, self.tips()[gone]["address"])

    def test_f_commands_reach_the_right_box(self):
        self.stack.gcode("ACE_START_DRYING INSTANCE=1 TEMP=45 DURATION=60")
        time.sleep(3)
        self.assertEqual(["stop", "drying"], [box["dryer_status"]["status"] for box in self.tips()])
        self.assertEqual("drying", self.stack.query("ace_instance_1")["dryer_status"]["status"])
        self.stack.gcode("ACE_STOP_DRYING INSTANCE=1")
        self.stack.gcode("ACE_FEED INSTANCE=1 INDEX=2 LENGTH=50 SPEED=25")
        time.sleep(4)
        self.assertEqual([0, 0, 50, 0], [slot["tip"] for slot in self.tips()[1]["slots"]])
        self.assertEqual([0] * 4, [slot["tip"] for slot in self.tips()[0]["slots"]])

    def test_g_a_slow_network(self):
        """The one that the README allows."""
        self.stack.netem("delay 2.5ms 1ms loss 0.1%")
        self.addCleanup(self.stack.netem, None)
        for _ in range(20):
            self.assertEqual((True, ["connected"] * 2), self.boxes())
            time.sleep(1)

    def test_h_the_first_one_is_gone_for_good(self):
        known = self.bindings()
        self.bus(1)
        self.wait_boxes(True, ["connected"], 120)
        self.assertEqual("1 ace2", self.count())
        # Its number is only lent, both have the old ones again when the first one is back
        self.assertEqual(known, self.bindings())
        self.bus(0, 1)
        self.wait_boxes(True, ["connected"] * 2, 60)
        self.assertEqual(known, self.bindings())
        self.assertEqual([1, 2], [box["address"] for box in self.tips()])

    def test_i_back_to_the_ace_pro(self):
        self.bus(None)
        self.mode("ace")
        self.wait_boxes(True, ["connected"], 120)
        self.assertEqual("ace1_json", self.stack.query("ace_instance_0")["protocol"])
        self.assertEqual("1", self.count())


class Network(unittest.TestCase):
    """The network requirement in the README. The full measurement is
    tests/network_limits.py."""

    @classmethod
    def setUpClass(cls):
        cls.stack = harness.Stack("network", 223)
        cls.addClassCleanup(cls.stack.down)
        network_limits.prepare(cls.stack)

    def test_1_print_within_the_requirement(self):
        # 5 ms round trip with jitter, and some loss
        result = network_limits.measure(self.stack, "infill", "delay 2.5ms 1ms loss 0.1%")
        self.assertTrue(result["ok"], result)

    def test_2_homing_within_the_requirement(self):
        result = network_limits.measure_homing(self.stack, "delay 2.5ms 1ms loss 0.1%")
        self.assertTrue(result["ok"], result)

    def test_3_short_interruption(self):
        self.assertTrue(network_limits.measure(self.stack, "infill", outage=0.1)["ok"])

    def test_4_too_slow_a_network_is_noticed(self):
        """If this passed, the tests above would prove nothing."""
        result = network_limits.measure(self.stack, "infill", "delay 100ms")
        self.assertFalse(result["ok"], result)
        self.assertIn("Timer too close", result["message"])

    def test_5_the_heaters_are_ahead_of_an_interruption(self):
        """send-earlier.patch. Without it this is less than 0.1 s."""
        self.assertGreater(network_limits.lead(self.stack), 0.2)


if __name__ == "__main__":
    unittest.main()
