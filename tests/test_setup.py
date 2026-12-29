"""The page "Setup": from a printer without the app to one that Klipper uses, and back."""
import json
import time
import unittest
import urllib.error
import urllib.request

import harness

SOURCE = harness.ROOT / "printer-app/90-lan-tunnel-k3m"
APPS = "/useremain/home/rinkhals/apps/"
APP = APPS + SOURCE.name
CONFIG = "/opt/printer_data/config/"
PASSWORD = "rockchip"   # the default of Rinkhals, see tests/sim/printer/install.sh


class Setup(unittest.TestCase):
    """One printer for all tests: each goes on from where the one before has stopped."""

    @classmethod
    def setUpClass(cls):
        cls.stack = harness.Stack("setup", 227, START_APP=0, KNOWN_PRINTER="")
        cls.addClassCleanup(cls.stack.down)
        cls.stack.up("printer", "klipper", "moonraker", "mainsail")
        cls.stack.printer("rm -r %s*" % APP)
        cls.before = cls.files()
        port = harness.run("docker", "port", cls.stack.project + "-mainsail-1", "80")
        cls.url = "http://" + port.split("\n")[0]
        for _ in range(120):
            try:
                if "settings" in cls.ask():
                    return
            except (OSError, ValueError) as error:     # they are still starting
                if isinstance(error, urllib.error.HTTPError):
                    error.close()
            time.sleep(0.5)
        raise RuntimeError("the page has no answers")

    @classmethod
    def files(cls):
        """What is stored on the printer."""
        return cls.stack.printer("find /useremain /userdata | sort;"
                                 " find /useremain /userdata -type f | sort | while read -r f; do md5sum \"$f\"; done")

    @classmethod
    def ask(cls, **request):
        request = urllib.request.Request(
            cls.url + "/server/k3m/setup", json.dumps(request).encode() if request else None,
            {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=60) as reply:
            return json.load(reply)["result"]

    def do(self, action, **changes):
        """Presses a button and waits for the end of the job."""
        reply = self.ask(**dict(dict(action=action, host=self.stack.printer_ip, user="root",
                                     password=PASSWORD, port=22), **changes))
        if "error" in reply:
            return reply
        end = time.monotonic() + 200
        while (job := self.ask()["job"])["running"]:
            self.assertLess(time.monotonic(), end, job)
            time.sleep(0.3)
        self.assertNotIn(PASSWORD, json.dumps(job))
        return job

    def assertDone(self, job, *steps):
        self.assertIsNone(job["error"], job)
        self.assertEqual(list(steps), [step["name"] for step in job["steps"]])
        self.assertEqual([], [note for step in job["steps"] for note in step["notes"]])

    def enabled(self):
        """Does Rinkhals start the app when the printer is switched on?"""
        return self.stack.printer(". /useremain/rinkhals/.current/tools.sh; is_app_enabled " + SOURCE.name).strip()

    def server(self, script):
        return self.stack.exec("klipper", "sh", "-c", script)

    def lists(self):
        """What Anycubic and Rinkhals have released, in this test."""
        files = {
            "raw.githubusercontent.com/rinkhals-community/Rinkhals.Firmwares/refs/heads/main/manifests-anycubic/"
            "manifest-k3m.json": {"firmwares": [
                {"version": version, "changes": "better", "md5": "0" * 32, "url": "https://example.org/a.swu",
                 "supported_models": ["K3M"]} for version in ("2.5.3.4", "2.5.4.0")]},
            "api.github.com/repos/rinkhals-community/Rinkhals/releases": [
                {"tag_name": tag, "draft": False, "prerelease": tag.endswith("test"), "body": "new",
                 "assets": [{"name": "update-k3m.swu", "size": 9, "digest": "sha256:" + "1" * 64,
                             "browser_download_url": "https://example.org/r.swu"}]}
                for tag in ("20270101_01_test", "20261214_01_test")]}
        for tag, firmwares in {"20270101_01_test": ["2.5.3.4", "2.5.4.0"], "20261214_01_test": ["2.5.3.4"]}.items():
            files["raw.githubusercontent.com/rinkhals-community/Rinkhals/%s/files/3-rinkhals/manifest.json" % tag] = {
                "supported_models": {"K3M": firmwares}}
        for name, content in files.items():
            self.stack.exec("klipper", "python", "-c", "import pathlib, sys; p = pathlib.Path(sys.argv[1]);"
                            " p.parent.mkdir(parents=True, exist_ok=True); p.write_text(sys.argv[2])",
                            "/tmp/lists/" + name, json.dumps(content))
        self.stack.exec("klipper", "sh", "-c",
                        "python -m http.server -b 127.0.0.1 -d /tmp/lists 18099 > /dev/null 2>&1 &")

    def updates(self):
        """What the server knows, once it does not look any more."""
        for _ in range(200):
            state = self.ask()
            if not state["updates"]["looking"]:
                return state["updates"]
            time.sleep(0.3)
        self.fail("it does not stop looking")

    def test_1_nothing_is_set_up(self):
        state = self.ask()
        self.assertEqual("", state["settings"]["PRINTER_IP"])
        self.assertEqual("startup", state["klipper"]["state"])
        self.assertIn("no printer is set up", self.stack.compose("logs", "klipper"))

    def test_2_a_check_finds_the_printer_and_changes_nothing(self):
        job = self.do("check", password="")     # Nobody has to enter the default
        self.assertDone(job, "connect")
        info = job["info"]
        self.assertEqual(
            dict(server=self.server("hostname -i").strip(), wired=[self.stack.printer_ip],
                 reached=self.stack.printer_ip, print_state="standby", problems=[], untested={}, pid_foreign=True),
            {name: info[name] for name in ("server", "wired", "reached", "print_state", "problems",
                                           "untested", "pid_foreign")})
        self.assertNotIn("app", info)
        # The printer's own calibration goes before Anycubic's values
        self.assertEqual(["21.5", "1.9", "55.25"], info["pid"]["extruder"]["printer"])
        self.assertEqual(["53.444", "0.563", "1268.631"], info["pid"]["heater_bed"]["printer"])
        self.assertEqual(self.before, self.files())

    def test_2a_an_own_password_has_to_be_entered(self):
        def change(password):
            self.stack.exec("printer", "sh", "-c", "echo root:%s | PATH=/usr/sbin:/usr/bin:/sbin:/bin chpasswd" % password)
        change("my-own")
        try:
            self.assertEqual("default_password", self.do("check", password="")["error"]["code"])
            self.assertDone(self.do("check", password="my-own"), "connect")
        finally:
            change(PASSWORD)

    def test_2b_a_saved_login(self):
        own = "my-own-7"

        def change(password):
            self.stack.exec("printer", "sh", "-c", "echo root:%s | PATH=/usr/sbin:/usr/bin:/sbin:/bin chpasswd" % password)

        def found():
            return self.server("grep -rl %s /opt/printer_data /tmp || true" % own).split()
        self.lists()
        self.assertIsNone(self.ask()["login"])
        self.assertEqual("no_login", self.do("look")["error"]["code"])
        change(own)
        try:
            # Only one that works
            self.assertEqual("password", self.do("save", password="wrong")["error"]["code"])
            self.assertIsNone(self.ask()["login"])
            self.assertDone(self.do("save", password=own), "connect", "save")
            self.assertEqual(dict(host=self.stack.printer_ip, port=22, user="root"), self.ask()["login"])
            self.assertEqual(["/opt/printer_data/run/printer-login.json"], found())
            self.assertEqual("600", self.server("stat -c %a /opt/printer_data/run/printer-login.json").strip())
            self.assertDone(self.do("check", password=""), "connect")
            # The password is not for another login
            self.assertEqual("default_password", self.do("check", password="", user="other")["error"]["code"])

            # The new firmware needs a test release, so it is no reason to ask
            self.ask(action="look")
            updates = self.updates()
            self.assertEqual((None, None), (updates["error"], updates["lists_error"]), self.stack.compose("logs", "klipper"))
            self.assertEqual(["2.5.3.4", "20261214_01_test", ""],
                             [updates["installed"][name] for name in ("firmware", "rinkhals", "app")])
            self.assertIsNone(updates["offers"]["stable"])
            self.assertIsNone(updates["offers"]["blocked"])
            self.assertEqual(["2.5.4.0", "20270101_01_test"],
                             [updates["offers"]["test"][name]["version"] for name in ("firmware", "rinkhals")])
            with urllib.request.urlopen(self.url + "/server/k3m/updates", timeout=60) as reply:
                self.assertEqual(updates["offers"], json.load(reply)["result"]["printer"]["offers"])

            # A new password: it says so and does not try again
            change(own + "-new")
            self.ask(action="look")
            self.assertEqual("password", self.updates()["error"]["code"])
            change(own)
            self.assertDone(self.do("save", password=own), "connect", "save")
            self.assertIsNone(self.updates()["error"])

            # Nobody else learns the password
            for text in (json.dumps(self.ask()), self.stack.compose("logs"),
                         self.stack.exec("moonraker", "sh", "-c", "cat /opt/printer_data/logs/*")):
                self.assertNotIn(own, text)
            self.assertEqual(["/opt/printer_data/run/printer-login.json"], found())
            self.assertDone(self.do("forget"), "server")
            self.assertEqual([], found())
            self.assertEqual((None, None), (self.ask()["login"], self.updates()["installed"]))
        finally:
            change(PASSWORD)
        self.assertEqual(self.before, self.files())

    def test_3_what_cannot_work_changes_nothing(self):
        for code, changes in (("password", dict(password="wrong")), ("refused", dict(port=23)),
                              ("unreachable", dict(host="no-such-printer"))):
            with self.subTest(code):
                self.assertEqual(code, self.do("install", **changes)["error"]["code"])
        # "heating" is what GoKlipper says while it prepares a print
        for state in "printing", "paused", "heating":
            with self.subTest(state):
                self.stack.printer("echo %s > /tmp/gklib.state" % state)
                self.assertEqual([["printing", ""]], self.do("check")["info"]["problems"])
                self.assertEqual("problems", self.do("install")["error"]["code"])
                self.assertEqual("printing", self.do("remove")["error"]["code"])
        self.stack.printer("rm /tmp/gklib.state; sed -i s/20026/20025/ /userdata/app/gk/config/api.cfg")
        self.assertEqual("model", self.do("check")["info"]["problems"][0][0])
        self.assertEqual("problems", self.do("install")["error"]["code"])
        # A V2, also if this Rinkhals does not know it. Nobody chooses
        self.stack.printer("sed -i s/20025/20032/ /userdata/app/gk/config/api.cfg")
        info = self.do("check")["info"]
        self.assertEqual(("K3MV2", "Anycubic Kobra 3 Max V2", [], {"firmware": "1.0.5.2"}, True),
                         tuple(info[name] for name in ("model", "model_name", "problems", "untested", "pid_foreign")))
        self.stack.printer("sed -i s/20032/20026/ /userdata/app/gk/config/api.cfg")
        self.assertEqual("", self.ask()["model"])
        self.assertEqual(self.before, self.files())
        self.assertEqual("", self.ask()["settings"]["PRINTER_IP"])

    def test_3a_it_sees_the_app_at_work(self):
        """In the background, "stop" gives the printer back to GoKlipper. Its files are needed until then."""
        said = self.stack.printer((harness.ROOT / "docker/klipper/setup/common.sh").read_text() + """
            app=/tmp/useremain/home/rinkhals/apps/$APP
            mkdir -p $app
            printf '#!/bin/sh\\nsleep 2\\n' > $app/app.sh
            chmod +x $app/app.sh
            $app/app.sh restore &
            sleep 1
            working && say while yes
            wait
            working || say after no
            rm -r /tmp/useremain""")
        self.assertEqual(["while=yes", "after=no"], said.split())

    def test_3b_it_waits_until_rinkhals_has_started(self):
        """SSH is there before that. At the end of its start, Rinkhals would stop the tunnel again."""
        self.stack.printer("touch /useremain/rinkhals/.disable-rinkhals;"
                           " (sleep 4; rm /useremain/rinkhals/.disable-rinkhals) > /dev/null 2>&1 &")
        self.assertDone(self.do("check"), "connect", "rinkhals")
        self.assertEqual("", self.stack.printer("ls /useremain/rinkhals/.disable-rinkhals 2> /dev/null || true"))
        self.assertDone(self.do("check"), "connect")

    def test_4_install(self):
        job = self.do("install", options=dict(start=True, screen=True, pid=True))
        self.assertDone(job, "connect", "copy", "files", "settings", "start", "server", "klipper")
        self.assertEqual("ready", self.stack.info()["state"])
        self.assertEqual(self.stack.printer_ip, self.ask()["settings"]["PRINTER_IP"])
        self.assertEqual(("Anycubic Kobra 3 Max", ""), (self.ask()["model"], self.ask()["problem"]))
        self.assertEqual(dict(allowed_client=job["info"]["server"], bind_address=""),
                         json.loads(self.stack.printer("cat %s.config" % APP)))
        self.assertEqual(sorted(path.name for path in SOURCE.iterdir() if path.is_file()),
                         sorted(self.stack.printer("ls " + APP).split()))
        self.assertEqual("0", self.enabled())
        # Both have the same key, and nobody else can read it
        key = self.server("cat /opt/printer_data/run/tunnel.key")
        self.assertRegex(key, "^[0-9a-f]{64}\n$")
        self.assertEqual(key, self.stack.printer("cat %s.key" % APP))
        self.assertIn("-rw-------", self.stack.printer("ls -l %s.key" % APP))
        self.assertEqual("600", self.server("stat -c %a /opt/printer_data/run/tunnel.key").strip())
        self.assertNotIn(key.strip(), json.dumps(self.ask()))
        # The heaters' values are the printer's, and nothing else in the config is different
        settings = self.stack.query("configfile")["settings"]
        self.assertEqual([21.5, 1.9, 55.25], [settings["extruder"]["pid_k" + part] for part in "pid"])
        self.assertEqual(1268.631, settings["heater_bed"]["pid_kd"])
        changes = self.server("cd %s; diff printer-*_*.cfg printer.cfg || true" % CONFIG).split("\n")
        self.assertEqual(6, len([line for line in changes if line.startswith("> #*# pid_k")]))
        self.assertEqual(6, len([line for line in changes if line.startswith(">")]))
        # The password is nowhere
        self.assertEqual("", self.server("grep -rl %s /opt/printer_data /tmp || true" % PASSWORD))

    def test_5_not_while_the_server_prints(self):
        self.server("yes 'G4 P500' | head -n 200 > /opt/printer_data/gcodes/wait.gcode")
        self.stack.gcode("SDCARD_PRINT_FILE FILENAME=wait.gcode")
        for action in "check", "save", "install", "remove", "forget", "look":
            self.assertEqual("printing", self.do(action)["error"]["code"])
        self.assertEqual("printing", self.stack.query("print_stats")["state"])
        self.stack.gcode("CANCEL_PRINT")

    def test_6_install_again_with_other_settings(self):
        job = self.do("install", options=dict(start=True, autostart=True, screen=False, ace=True))
        self.assertDone(job, "connect", "copy", "stop", "files", "settings", "start", "server", "klipper")
        self.assertEqual("1", self.enabled())

        def assertSet():
            for _ in range(100):
                if "ace" in self.server("ls /run/k3m").split():
                    break
                time.sleep(0.1)
            else:
                self.fail("the ACE is not connected")
            self.assertNotIn("/opt/screen", self.server("cat /proc/[0-9]*/cmdline | tr '\\0' ' '"))
        assertSet()
        # They are kept, although .env says something else
        self.stack.compose("restart", "klipper")
        self.stack.wait_state("ready")
        assertSet()

        # "Setup" waits until the printer has its own software back, and only then takes the files away
        self.assertDone(self.do("install", options=dict(screen=False, ace=True)),
                        "connect", "copy", "stop", "files", "settings", "server")
        self.assertEqual(["tunnel.log"], self.stack.printer("ls /tmp/%s" % APP.rsplit("/")[-1]).split())
        self.assertIn("gklib", self.stack.printer("ps"))
        self.assertDone(self.do("install", options=dict(start=True, autostart=True, screen=False, ace=True)),
                        "connect", "copy", "files", "settings", "start", "server", "klipper")
        assertSet()

    def test_6a_two_wired_addresses(self):
        """With a second adapter. The tunnel takes the one that the page has reached, or the one it is told."""
        self.stack.exec("printer", "sh", "-c", "ip link add eth9 type dummy && ip addr add 192.0.2.77/24 dev eth9"
                                               " && ip link set eth9 up")
        try:
            info = self.do("check")["info"]
            self.assertEqual({self.stack.printer_ip, "192.0.2.77"}, set(info["wired"]))
            self.assertEqual([], info["problems"])
            # The server does not get there, so all stays as it is
            job = self.do("install", options=dict(start=True, address="192.0.2.77"))
            self.assertEqual("unreachable", job["error"]["code"])
            self.assertEqual("ready", self.stack.info()["state"])
            self.assertDone(self.do("install", options=dict(start=True, screen=False, ace=True)),
                            "connect", "copy", "stop", "files", "settings", "start", "server", "klipper")
            self.assertEqual(self.stack.printer_ip,
                             json.loads(self.stack.printer("cat %s.config" % APP))["bind_address"])
        finally:
            self.stack.exec("printer", "ip", "link", "del", "eth9")

    def test_6b_update_the_app(self):
        """One click, with the saved login. Everything stays as it is, with the tunnel on or off."""
        def settings():
            printer = self.stack.printer("cat %s.config; ls %s.enabled 2> /dev/null || true" % (APP, APP))
            return json.loads(printer.split("}")[0] + "}"), self.enabled(), self.ask()["settings"], self.server(
                "md5sum %sprinter.cfg" % CONFIG)

        def outdated():
            self.stack.printer("""cd %s; sed -i 's/"version": *"[^"]*"/"version": "0.1.0"/' app.json""" % APP)
            self.ask(action="look")
            updates = self.updates()
            self.assertEqual("0.1.0", updates["app"]["now"], updates)
            with urllib.request.urlopen(self.url + "/server/k3m/updates", timeout=60) as reply:
                self.assertTrue(json.load(reply)["result"]["app"]["update"])

        def update(**changes):
            return self.do("update", options=dict(parts=["app"]), **changes)
        self.assertEqual("no_login", update()["error"]["code"])
        self.assertDone(self.do("save"), "connect", "save")
        # Things that only this printer has
        self.stack.printer(". /useremain/rinkhals/.current/tools.sh;"
                           " set_app_property %s main_device /dev/ttyS3" % SOURCE.name)
        before = settings()
        key = self.server("cat /opt/printer_data/run/tunnel.key")
        outdated()
        job = update()
        self.assertDone(job, "connect", "copy", "stop", "files", "settings", "start", "server", "klipper")
        self.assertEqual(before, settings())
        self.assertNotIn(key.strip(), json.dumps(job))
        self.assertEqual("ready", self.stack.info()["state"])
        self.assertEqual(self.ask()["version"], self.updates()["app"]["now"])

        # The tunnel is off: it is found all the same, and stays off
        self.assertDone(self.do("install", options=dict(screen=False, ace=True, autostart=True)),
                        "connect", "copy", "stop", "files", "settings", "server")
        before = settings()
        outdated()
        # Not while GoKlipper prints or heats
        self.stack.printer("echo printing > /tmp/gklib.state")
        self.assertEqual("printing", update()["error"]["code"])
        self.stack.printer("rm /tmp/gklib.state; echo 60 > /tmp/gklib.target")
        self.assertEqual("heating", update()["error"]["code"])
        self.stack.printer("rm /tmp/gklib.target")
        self.assertDone(update(), "connect", "copy", "files", "settings", "server")
        self.assertEqual(before, settings())
        self.assertIn("gklib", self.stack.printer("ps"))

        # A version that nobody wants to hear of
        self.ask(action="skip", versions={"app": "0.9.9", "other": 1})
        self.assertEqual({"app": "0.9.9"}, self.ask()["updates"]["skipped"])
        self.assertDone(self.do("install", options=dict(start=True, autostart=True, screen=False, ace=True)),
                        "connect", "copy", "files", "settings", "start", "server", "klipper")

    def test_6c_nothing_prints_during_an_update(self):
        self.server("touch /run/k3m/updating")
        with self.assertRaisesRegex(RuntimeError, "gets an update"):
            self.stack.gcode("SDCARD_PRINT_FILE FILENAME=wait.gcode")
        self.server("rm /run/k3m/updating")
        self.stack.gcode("SDCARD_PRINT_FILE FILENAME=wait.gcode")
        self.assertEqual("printing", self.do("update", options=dict(parts=["app"]))["error"]["code"])
        self.stack.gcode("CANCEL_PRINT")

    def test_7_another_key(self):
        """As after a new installation of Rinkhals, or because another device has the address."""
        self.stack.exec("printer", "bash", "-c",
                        "rm /sim/ssh_key; dropbearkey -t ed25519 -f /sim/ssh_key; kill $(cat /run/dropbear.pid)")
        self.stack.exec("printer", "dropbear", "-r", "/sim/ssh_key")
        self.assertEqual("hostkey", self.do("check")["error"]["code"])
        self.assertIsNone(self.do("check", new_key=True)["error"])
        self.assertIsNone(self.do("check")["error"])

    def test_8_remove(self):
        self.assertDone(self.do("remove"), "connect", "stop", "goklipper", "delete", "server")
        self.assertEqual("", self.ask()["settings"]["PRINTER_IP"])
        running = self.stack.printer("ps")
        self.assertIn("gklib", running)
        self.assertNotIn("socat", running)
        self.assertEqual(self.before, self.files())
        self.stack.wait_state("startup", stays=2)
        # No lines to the printer. The number of boxes is kept for the driver, and the model for the next start
        self.assertEqual(["ace-count", "model", "model-seen", "model.lock"], self.server("ls /run/k3m").split())


if __name__ == "__main__":
    unittest.main()
