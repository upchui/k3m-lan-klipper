"""Looks every few hours which versions the printer has, and whether there are newer ones.

Only with a login that was saved on the page "Setup", and only if Moonraker's "check_for_updates" is on, see
docker/moonraker/k3m_updates.py. Nothing is ever installed from here.

The printer has one slow processor. So there is no SSH connection while something prints, no matter
whether this server or the printer's own software does. A wrong password or another key of the printer ends the
looking until its owner has saved the login again: more tries would not help, and could be for another device.
"""
import asyncio
import copy
import json
import pathlib
import time
import urllib.error
import urllib.request

import access
import ssh
import versions
from ssh import SetupError

RUN = pathlib.Path("/opt/printer_data/run")
STATE = RUN / "updates.json"            # also for k3m_updates.py. Nothing secret in it
WANTED = RUN / "check-for-updates"      # "1" or "0", from there
LINE = pathlib.Path("/run/k3m/mcu")     # exists while Klipper has the printer
HOURS = 6
AGAIN = 600         # seconds, after no answer
PRINTING = 300      # and while something prints
HALTS = "password", "default_password", "hostkey"
# As in __main__.py
IDLE = "", "standby", "complete", "cancelled", "error"
EMPTY = dict(
    installed=None,     # what the printer has,
    checked=None,       # when that was seen,
    error=None,         # and why the last look did not work
    lists_error=None, firmwares=[], releases=[], supported={},      # see versions.py
    skipped={},         # {"app" or "printer": the versions that its owner does not want to hear of}
    here=None)          # the version of the tunnel app in the image that has written this


def wanted():
    try:
        return WANTED.read_text().strip() == "1"
    except OSError:
        return False    # Moonraker has not said it yet


def own_software_prints(host):
    """Asks the printer's Moonraker, which needs no login and hardly any time. None: it does not say."""
    try:
        with urllib.request.urlopen("http://%s:7125/printer/objects/query?print_stats" % host, timeout=8) as reply:
            return json.load(reply)["result"]["status"]["print_stats"]["state"] not in IDLE
    except (OSError, ValueError, KeyError, TypeError):
        return None


class Watch:
    def __init__(self, app, klipper_state, read_versions, parts=("app",)):
        """app: the version of the tunnel app in this image. parts: as in update.py. The others are functions of
        __main__.py."""
        self.parts = parts
        self.app, self.klipper_state, self.read_versions = app, klipper_state, read_versions
        self.lock = asyncio.Lock()      # one connection to the printer at a time, also for the jobs
        self.looking = False
        try:
            stored = json.loads(STATE.read_text())
        except (OSError, ValueError):
            stored = {}
        self.state = {name: stored.get(name, copy.copy(default)) for name, default in EMPTY.items()}
        self.server_is_new = self.state["here"] not in (None, app)
        self.keep()

    def keep(self):
        installed = self.state["installed"] or {}
        self.state["here"] = self.app
        self.state["app"] = {"now": installed.get("app", ""), "newest": self.app}
        self.state["parts"] = self.parts        # what the dialog may start
        self.state["saved"] = bool(access.load())
        self.state["offers"] = versions.decide(installed, self.state["firmwares"], self.state["releases"])
        access.replace(STATE, json.dumps(self.state))

    def show(self):
        names = "installed", "checked", "error", "lists_error", "app", "offers", "skipped", "saved"
        return dict({name: self.state[name] for name in names}, looking=self.looking, parts=self.parts)

    def forget(self):
        self.state.update(installed=None, checked=None, error=None)
        self.keep()

    def skip(self, versions):
        """No pop-up for these any more, in no browser. The page "Setup" still shows them."""
        if not isinstance(versions, dict):
            raise SetupError("internal", "versions")
        self.state["skipped"] = dict(self.state["skipped"], **{
            what: str(versions[what])[:100] for what in ("app", "printer") if what in versions})
        self.keep()

    def seen(self, info):
        """What a connection has found out, also one of a job."""
        self.state.update(checked=time.time(), error=None, installed={
            name: info.get(name, "") for name in ("model", "model_name", "firmware", "rinkhals", "app")})
        self.keep()

    async def prints(self, host):
        state = await asyncio.to_thread(self.klipper_state)
        if state["printing"]:
            return True
        # Klipper has the printer, whatever state it is in. The printer's own software is stopped then
        if state["state"] == "ready" or LINE.is_symlink():
            return False
        return await asyncio.to_thread(own_software_prints, host)

    async def read(self, asked):
        login = access.load()
        if not login:
            return
        prints = await self.prints(login["host"])
        if prints:
            raise SetupError("printing")
        # Then only for somebody who presses the button
        if prints is None and not asked:
            raise SetupError("print_unknown")
        self.seen(await self.read_versions(ssh.Printer(**login)))

    async def lists(self):
        installed = self.state["installed"] or {}
        try:
            firmwares, releases = await asyncio.to_thread(
                versions.look, installed.get("model"), installed.get("rinkhals", ""), self.state["supported"])
            self.state.update(firmwares=firmwares, releases=releases, lists_error=None)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            print("updates: the lists cannot be read: %s" % error, flush=True)
            self.state["lists_error"] = type(error).__name__
        self.keep()

    async def look(self, asked=False):
        """Once. What went wrong is in the state then."""
        self.looking = True
        try:
            async with self.lock:
                try:
                    await self.read(asked)
                except SetupError as error:
                    self.state["error"] = {"code": error.code, "detail": error.detail}
                    self.keep()
            if self.state["installed"]:
                await self.lists()
        finally:
            self.looking = False

    def due(self, tried):
        """Is it time for another look? tried: seconds since the last one, None before the first."""
        error = (self.state["error"] or {}).get("code")
        if not access.load() or not wanted() or error in HALTS:
            return False
        if self.server_is_new:      # maybe with a newer app for the printer
            return True
        if error or self.state["lists_error"]:
            return tried is None or tried >= (PRINTING if error == "printing" else AGAIN)
        # Never longer than that, also if the clock of the server was wrong
        return not 0 <= time.time() - (self.state["checked"] or 0) < HOURS * 3600

    async def run(self):
        await asyncio.sleep(20)     # Klipper and Moonraker start at the same time
        last = None
        while True:
            if self.due(last and time.monotonic() - last):
                self.server_is_new = False
                try:
                    await self.look()
                except Exception as error:  # this has to go on
                    print("updates: %r" % error, flush=True)
                    self.state["error"] = {"code": "internal", "detail": type(error).__name__}
                last = time.monotonic()
            await asyncio.sleep(30)
