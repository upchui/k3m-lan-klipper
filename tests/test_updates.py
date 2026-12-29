"""Which update is offered, and when the server looks for one. Without a printer and without Docker."""
import asyncio
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

import harness

sys.path.insert(0, str(harness.ROOT / "docker/klipper/setup"))
import access       # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
