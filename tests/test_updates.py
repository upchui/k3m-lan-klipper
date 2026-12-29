"""Which update is offered, and when the server looks for one: without a printer and without Docker. And how
a package gets onto the printer, with small ones made here. The real ones are tried in the emulator, see matrix.py."""
import asyncio
import json
import pathlib
import sys
import tempfile
import time
import unittest
import urllib.request
from unittest import mock

import harness

sys.path.insert(0, str(harness.ROOT / "docker/klipper/setup"))
import access       # noqa: E402
import packages     # noqa: E402
import versions     # noqa: E402
import watch        # noqa: E402
from ssh import SetupError  # noqa: E402


def firmwares(*names):
    return [{"version": name} for name in names]


def release(name, *supported):
    return {"version": name, "supported": supported}


def names(update):
    return update and tuple(update[part] and update[part]["version"] for part in ("firmware", "rinkhals"))


class Decide(unittest.TestCase):
    def check(self, now, new, releases, stable=None, test=None, blocked=None, model="K3M"):
        firmware, rinkhals = now
        found = versions.decide(dict(model=model, firmware=firmware, rinkhals=rinkhals), firmwares(*new), releases)
        self.assertEqual((stable, test, blocked), (
            names(found["stable"]), names(found["test"]), found["blocked"] and found["blocked"]["version"]))

    def test_order(self):
        self.assertGreater(versions.firmware_key("2.5.10"), versions.firmware_key("2.5.9.9"))
        self.assertGreater(versions.rinkhals_key("20261214_01"), versions.rinkhals_key("20261214_01_test"))
        for name in "20261214_01_patcher_test", "", None, "main":
            self.assertEqual([], versions.rinkhals_key(name))

    def test_nothing_new(self):
        self.check(("2", "20260101_01"), [], [])    # not a version
        self.check(("2.1", "20260101_01"), ["2.0", "2.1"], [release("20260101_01", "2.0", "2.1")])

    def test_firmware_alone(self):
        self.check(("2.1", "20260101_01"), ["2.1", "2.2"], [release("20260101_01", "2.1", "2.2")], ("2.2", None))

    def test_firmware_with_rinkhals(self):
        self.check(("2.1", "20260101_01"), ["2.1", "2.2"],
                   [release("20260101_01", "2.1"), release("20260201_01", "2.1", "2.2")], ("2.2", "20260201_01"))

    def test_rinkhals_alone(self):
        self.check(("2.1", "20260101_01"), ["2.1"],
                   [release("20260101_01", "2.1"), release("20260201_01", "2.1")], (None, "20260201_01"))

    def test_only_with_a_test_release(self):
        """As on 2026-12-29"""
        self.check(("2.5.2.8", "20261203_01"), ["2.5.2.8", "2.5.3.4"],
                   [release("20261203_01", "2.5.2.8"), release("20261214_01_test", "2.5.2.8", "2.5.3.4")],
                   test=("2.5.3.4", "20261214_01_test"))

    def test_a_test_release_that_runs_already_is_still_one(self):
        self.check(("2.1", "20260101_01_test"), ["2.1", "2.2"],
                   [release("20260101_01_test", "2.1", "2.2")], test=("2.2", None))

    def test_both(self):
        self.check(("2.1", "20260101_01"), ["2.1", "2.2", "2.3"],
                   [release("20260101_01", "2.1", "2.2"), release("20260201_01_test", "2.1", "2.2", "2.3")],
                   ("2.2", None), ("2.3", "20260201_01_test"))

    def test_no_release_for_the_new_firmware(self):
        self.check(("2.1", "20260101_01"), ["2.1", "2.2"], [release("20260101_01", "2.1")], blocked="2.2")

    def test_no_release_for_both(self):
        """It would have to start with the old firmware first."""
        self.check(("2.1", "20260101_01"), ["2.1", "2.2"],
                   [release("20260101_01", "2.1"), release("20260201_01", "2.2")], blocked="2.2")

    def test_never_back(self):
        self.check(("2.1", "20260201_01"), ["2.0"],
                   [release("20260101_01", "2.1", "2.2"), release("20260201_01", "2.1")])

    def test_the_v2_gets_nothing(self):
        self.check(("2.1", "20260101_01"), ["2.2"], [release("20260101_01", "2.1", "2.2")], model="K3MV2")

    def test_comments_in_the_list(self):
        text = """{
            // "K3M": ["1"],
            "url": "https://example.org",
            "supported_models": {"K3M": ["2.1"]}}"""
        self.assertEqual(["2.1"], versions.supported(text, "K3M"))


class Look(unittest.TestCase):
    """The rules for the connection every few hours."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        folder = pathlib.Path(folder.name)
        for thing, name, value in (
                (access, "LOGIN", folder / "login"), (watch, "STATE", folder / "state"),
                (watch, "WANTED", folder / "wanted"), (watch, "LINE", folder / "mcu"),
                (watch, "own_software_prints", lambda host: self.own),
                (versions, "look", lambda *_: (firmwares("2.2"), [release("20260101_01", "2.1", "2.2")]))):
            patch = mock.patch.object(thing, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.own, self.klipper, self.connections = False, dict(state="startup", printing=None), 0
        self.answer = dict(model="K3M", model_name="", firmware="2.1", rinkhals="20260101_01", app="1.0")
        access.store("printer", 22, "root", "secret")
        watch.WANTED.write_text("1")
        self.watch = self.new()

    def new(self, app="1.0"):
        return watch.Watch(app, lambda: self.klipper, self.read)

    async def read(self, printer):
        self.assertEqual("secret", printer.password)
        self.connections += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def look(self, **how):
        asyncio.run(self.watch.look(**how))
        return (self.watch.state["error"] or {}).get("code")

    def test_a_good_look(self):
        self.assertTrue(self.watch.due(None))
        self.assertIsNone(self.look())
        self.assertEqual("2.2", self.watch.show()["offers"]["stable"]["firmware"]["version"])
        self.assertFalse(self.watch.due(None))
        self.assertFalse(self.new().due(None))      # nor after a restart
        self.assertTrue(self.new("1.1").due(None))  # but with a newer app
        with mock.patch.object(time, "time", return_value=time.time() + 6 * 3600 + 1):
            self.assertTrue(self.watch.due(6 * 3600))
        self.assertNotIn("secret", watch.STATE.read_text())

    def test_switched_off_or_no_login(self):
        watch.WANTED.write_text("0")
        self.assertFalse(self.watch.due(None))
        watch.WANTED.write_text("1")
        access.forget()
        self.assertFalse(self.watch.due(None))

    def test_no_connection_while_something_prints(self):
        self.klipper = dict(state="ready", printing="a.gcode")
        self.assertEqual("printing", self.look(asked=True))
        self.klipper, self.own = dict(state="startup", printing=None), True
        self.assertEqual("printing", self.look(asked=True))
        self.own = None     # nobody knows
        self.assertEqual("print_unknown", self.look())
        self.assertEqual(0, self.connections)
        self.assertIsNone(self.look(asked=True))
        self.assertEqual(1, self.connections)

    def test_it_stops_after_a_wrong_password_or_another_key(self):
        for code in "password", "default_password", "hostkey":
            self.answer = SetupError(code)
            self.assertEqual(code, self.look())
            self.assertFalse(self.watch.due(10 ** 6))
            self.assertFalse(self.new("2.0").due(None))

    def test_it_tries_again_when_the_printer_was_off(self):
        self.answer = SetupError("unreachable")
        self.assertEqual("unreachable", self.look())
        self.assertFalse(self.watch.due(60))
        self.assertTrue(self.watch.due(601))

    def test_without_internet(self):
        with mock.patch.object(versions, "look", side_effect=OSError):
            self.assertIsNone(self.look())
        self.assertEqual("OSError", self.watch.show()["lists_error"])
        self.assertTrue(self.watch.due(601))

    def test_packages_only_come_from_known_servers(self):
        packages.check_address("https://github.com/rinkhals-community/Rinkhals/a.swu")
        for url in ("http://github.com/a", "https://github.com.example.org/a", "https://example.org/a",
                    "https://github.com:8443/a", "https://github.com@example.org/a", "file:///etc/passwd"):
            with self.assertRaises(SetupError, msg=url):
                packages.check_address(url)


# As the one of Rinkhals does it. SECONDS: enough time to disturb it
UPDATE_RINKHALS = """#!/bin/sh
USB_PATH="/mnt/udisk"
new=/useremain/update_swu
version=$(cat $new/.version)
mkdir -p /useremain/rinkhals/$version
sleep SECONDS
cp -r $new/rinkhals/. /useremain/rinkhals/$version
cp $new/start.sh.patch /useremain/rinkhals/
echo $version > /useremain/rinkhals/$version/.version
echo $version > /useremain/rinkhals/.version
echo "rebooting..."
reboot
"""
# As the one of Anycubic: the start files lose Rinkhals' block, and it says nothing about what went wrong
UPDATE_FIRMWARE = """#!/bin/sh
new=/useremain/update_swu
gk=/userdata/app/gk
swu_path="/mnt/udisk/aGVscF9zb3Nf"
rk_ota() {
    echo "rk_ota $*"
    return OTA
}
rk_ota --misc=update --tar_path=$new/update_ota.tar --set_slot=enable
for file in FILES; do
    cp $new/app/$file $gk/$file
done
cp $new/version /useremain/dev/version
rm -rf $new
echo success
if [ -f ${swu_path}/update.swu ]; then
    reboot
fi
"""
PROGRAMS = "K3SysUi", "gkapi", "gklib", "gkcam"
BLOCK = b"# Rinkhals/begin\n# Rinkhals/end\n"
RINKHALS = "/useremain/rinkhals/"


class Install(unittest.TestCase):
    """One printer for all tests: each goes on from where the one before has stopped."""

    @classmethod
    def setUpClass(cls):
        cls.stack = harness.Stack("updates", 219, START_APP=0, KNOWN_PRINTER="", PRINTER_RESTART="always")
        cls.addClassCleanup(cls.stack.down)
        cls.stack.up("printer", "klipper", "moonraker", "mainsail")
        port = harness.run("docker", "port", cls.stack.project + "-mainsail-1", "80")
        cls.url = "http://" + port.split("\n")[0]
        cls.tools = cls.stack.exec("printer", "cat", RINKHALS + "test/tools.sh").encode()
        cls.stack.put_files("printer", "/userdata/app/gk", {"start.sh": BLOCK, "restart_k3c.sh": BLOCK})
        # An own password, which has to survive
        cls.stack.exec("printer", "sh", "-c", "echo root:my-own-7 | PATH=/usr/sbin:/usr/bin:/sbin:/bin chpasswd")
        cls.wait(lambda: "settings" in cls.ask(), "the page")
        login = dict(host=cls.stack.printer_ip, user="root", password="my-own-7", port=22)
        cls.run_job("save", **login)
        cls.run_job("install", options=dict(start=True, autostart=True, screen=False, ace=False), **login)

    @classmethod
    def wait(cls, condition, what, seconds=120):
        end = time.monotonic() + seconds
        while True:
            try:
                if found := condition():
                    return found
            except (OSError, ValueError, RuntimeError):    # it is starting
                pass
            if time.monotonic() > end:
                raise RuntimeError("this does not happen: %s\n%s" % (what, cls.stack.compose("logs", "--tail", "40", "klipper")))
            time.sleep(0.2)

    @classmethod
    def ask(cls, **request):
        request = urllib.request.Request(
            cls.url + "/server/k3m/setup", json.dumps(request).encode() if request else None,
            {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=60) as reply:
            return json.load(reply)["result"]

    @classmethod
    def end(cls):
        return cls.wait(lambda: (job := cls.ask()["job"]) and not job["running"] and job, "the end of the job", 200)

    @classmethod
    def run_job(cls, action, **request):
        reply = cls.ask(action=action, **request)
        if "error" in reply:
            return reply
        job = cls.end()
        if action != "update" and job["error"]:
            raise RuntimeError(job)
        return job

    def rinkhals(self, version, seconds=0, **changes):
        files = {"update.sh": UPDATE_RINKHALS.replace("SECONDS", str(seconds)).encode(), ".version": version.encode(),
                 "start.sh.patch": BLOCK, "rinkhals/tools.sh": self.tools,
                 "rinkhals/etc/shadow": b"root:from-the-package:1::::::\nbin:*:1::::::\n",
                 "rinkhals/usr/local/etc/dropbear/.keep": b""}
        return harness.swu(dict(files, **changes))

    def offer(self, version, package, test=False, firmwares=("2.5.3.4",)):
        """Rinkhals has released this one, and the server has seen it."""
        self.stack.lists({name: b"" for name in firmwares}, {version: (list(firmwares), package)})
        self.ask(action="look")
        updates = self.wait(lambda: not (now := self.ask()["updates"])["looking"] and now, "the end of the look")
        self.assertEqual((None, None), (updates["error"], updates["lists_error"]))
        self.assertEqual(version, updates["offers"]["test" if test else "stable"]["rinkhals"]["version"])

    def start(self, version, test=False):
        return self.ask(action="update", options=dict(parts=["rinkhals"], versions={"rinkhals": version}, test=test))

    def installed(self):
        return self.stack.printer(". %s.current/tools.sh; echo $RINKHALS_VERSION" % RINKHALS).strip()

    def files(self):
        return self.stack.printer("find /useremain /userdata -type f ! -path '*/.k3m-update/*' | sort | while read -r f;"
                                  " do md5sum \"$f\"; done")

    def step(self, name):
        """Waits until the update is there."""
        self.wait(lambda: self.ask()["job"]["steps"][-1]["name"] == name, name, 60)

    def test_1_rinkhals(self):
        self.offer("20270101_01", self.rinkhals("20270101_01"))
        self.assertEqual("changed_offer", self.error("20270102_01"))
        before = self.stack.printer("grep ^root: /etc/shadow")
        job = self.start("20270101_01")["job"]
        self.assertEqual("busy", self.ask(action="look")["error"]["code"])
        job = self.end()
        self.assertIsNone(job["error"], job)
        names = [step["name"] for step in job["steps"]]
        self.assertEqual(["connect", "load", "stop", "send"], names[:4])
        self.assertEqual(["verify", "tunnel", "klipper"], names[-3:])
        self.assertEqual("20270101_01", self.installed())
        self.assertEqual("20270101_01", self.ask()["updates"]["installed"]["rinkhals"])
        self.assertIsNone(self.ask()["updates"]["offers"]["stable"])
        # The password is still the printer's own one, and the others in the file are the package's
        self.assertEqual(before + "bin:*:1::::::\n", self.stack.printer("cat %s.current/etc/shadow" % RINKHALS))
        self.assertEqual("ready", self.stack.info()["state"])
        # Nothing is left of it
        self.assertEqual("", self.stack.printer("ls -d /useremain/.k3m-update /useremain/update_swu 2> /dev/null || true"))
        self.assertEqual("", self.stack.exec("klipper", "sh", "-c",
                                             "ls -d /opt/printer_data/run/packages /run/k3m/updating 2> /dev/null || true"))
        self.assertNotIn("my-own-7", self.stack.compose("logs"))

    def error(self, version, **how):
        reply = self.start(version, **how)
        return (reply.get("error") or self.end()["error"])["code"]

    def test_2_what_cannot_work_changes_nothing(self):
        version, good = "20270201_01_test", self.rinkhals("20270201_01_test")
        before = self.files()
        self.offer(version, good, test=True)
        # Another file than the one that was announced
        self.stack.put_files("klipper", "/tmp/lists/github.com", {version + ".swu": good[:-1] + b"x"})
        self.assertEqual("damaged", self.error(version, test=True))
        self.assertEqual("changed_offer", self.error(version))       # a test release needs to be named as one
        self.stack.put_files("klipper", "/tmp/lists/github.com", {version + ".swu": good})
        # Too little space
        self.stack.printer("cd /printer/bin; mv df df.real; printf '#!/bin/sh\\necho a; echo a 1 1 400000 1 /\\n' > df; chmod +x df")
        self.assertEqual("package_space", self.error(version, test=True))
        self.stack.printer("cd /printer/bin; mv df.real df")
        # A script that would restart the printer in the middle of it, another content, and no package at all
        for code, package in (
                ("package_script", self.rinkhals(version, **{"update.sh": b"#!/bin/sh\nsleep 1 && reboot\n"})),
                ("package_version", self.rinkhals("20270201_02")), ("package_unpack", b"nothing")):
            with self.subTest(code):
                self.offer(version, package, test=True)
                self.assertEqual(code, self.error(version, test=True))
                # The tunnel was closed for it, and is open again
                self.assertEqual("ready", self.stack.info()["state"])
        self.assertEqual(before, self.files())
        self.assertEqual("20270101_01", self.installed())

    def test_3_the_server_ends_and_the_network_is_gone(self):
        """The printer goes on alone, and so does the server when it is back."""
        self.offer("20270301_01", self.rinkhals("20270301_01", seconds=12))
        self.start("20270301_01")
        self.step("package_install")
        before = self.ask()["job"]["id"]
        self.stack.exec("printer", "sh", "-c", "/usr/sbin/ip link set eth0 down; (sleep 6; /usr/sbin/ip link set eth0 up) &")
        self.stack.compose("restart", "-t", "1", "klipper")
        job = self.end()
        self.assertEqual((None, before), (job["error"], job["id"]), job)
        self.assertEqual("20270301_01", self.installed())
        self.stack.wait_state("ready")

    def test_4_power_loss(self):
        """In the middle of the installation. The earlier release starts, and it is done once more."""
        self.offer("20270401_01", self.rinkhals("20270401_01", seconds=5))
        self.start("20270401_01")
        self.step("package_install")
        harness.run("docker", "kill", self.stack.project + "-printer-1")
        harness.run("docker", "start", self.stack.project + "-printer-1")
        self.assertEqual("20270301_01", self.installed())
        job = self.end()
        self.assertIsNone(job["error"], job)
        self.assertIn("again", [step["name"] for step in job["steps"]])
        self.assertEqual("20270401_01", self.installed())

    def firmware(self, version, ota=0, files=PROGRAMS + ("start.sh", "restart_k3c.sh"), **changes):
        """GoKlipper is the one of the simulated printer, so that it still starts."""
        script = UPDATE_FIRMWARE.replace("OTA", str(ota)).replace("FILES", " ".join(files))
        gklib = self.stack.exec("printer", "cat", "/userdata/app/gk/gklib").encode()
        return harness.swu({
            "update.sh": script.encode(), "version": version.encode() + b"\n", "app/start.sh": b"# Anycubic\n",
            "app/restart_k3c.sh": b"# Anycubic\n", **{"app/" + name: version.encode() for name in PROGRAMS},
            "app/gklib": gklib + b"# " + version.encode() + b"\n", **changes})

    def update_firmware(self, version, package, rinkhals="20270501_01"):
        """Rinkhals goes first if the installed one does not know the new firmware."""
        now = self.ask()["updates"]["installed"]
        self.stack.lists({now["firmware"]: b"", version: package},
                         {rinkhals: (["2.5.3.4", "2.5.4.0", "2.5.5.0", "2.5.6.0"], self.rinkhals(rinkhals))})
        self.ask(action="look")
        self.wait(lambda: not self.ask()["updates"]["looking"], "the end of the look")
        offer = self.ask()["updates"]["offers"]["stable"]
        versions = {part: offer[part]["version"] for part in ("rinkhals", "firmware") if offer[part]}
        reply = self.ask(action="update", options=dict(parts=list(versions), versions=versions))
        self.assertNotIn("error", reply)
        return list(versions), self.end()

    def test_5_firmware_with_rinkhals_before_it(self):
        parts, job = self.update_firmware("2.5.4.0", self.firmware("2.5.4.0"))
        self.assertEqual(["rinkhals", "firmware"], parts)
        self.assertIsNone(job["error"], job)
        self.assertEqual(["rinkhals", "firmware"], [step["detail"] for step in job["steps"] if step["name"] == "send"])
        self.assertEqual("20270501_01", self.installed())
        self.assertEqual("2.5.4.0", self.stack.printer("cat /useremain/dev/version").strip())
        for file in "start.sh", "restart_k3c.sh":
            self.assertEqual("# Anycubic\n" + BLOCK.decode(), self.stack.printer("cat /userdata/app/gk/" + file))
        self.assertEqual("ready", self.stack.info()["state"])

    def test_6_a_system_that_cannot_be_written(self):
        """The programs stay the old ones then, and all goes on as before."""
        before = self.files()
        parts, job = self.update_firmware("2.5.5.0", self.firmware("2.5.5.0", ota=1))
        self.assertEqual(["firmware"], parts)
        self.assertEqual("package_install", job["error"]["code"])
        self.assertEqual(before, self.files())
        self.stack.wait_state("ready")

    def test_7_a_firmware_that_is_only_there_in_part(self):
        """Not restarted: as long as it is on, somebody can still log in."""
        on = self.stack.exec("printer", "stat", "-c", "%Y", "/proc/1")
        parts, job = self.update_firmware("2.5.6.0", self.firmware("2.5.6.0", files=("start.sh", "gkapi")))
        self.assertEqual("package_incomplete", job["error"]["code"])
        self.assertEqual(on, self.stack.exec("printer", "stat", "-c", "%Y", "/proc/1"))
        self.assertIn("Rinkhals/begin", self.stack.printer("cat /userdata/app/gk/start.sh"))


if __name__ == "__main__":
    unittest.main()
