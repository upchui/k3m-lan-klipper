"""Behind the page "Setup" in Mainsail: puts the tunnel app on the printer over SSH, sets both
sides, and takes the app off again.

Nothing here changes the printer by itself. Every connection comes from a button on that page and uses the
password that was typed there, else the one that was saved, else Rinkhals' default. A typed one is kept in
the memory until the job ends. "Save" stores it, see access.py. Only then watch.py looks for updates.

Moonraker decides who may ask, see docker/moonraker/k3m_setup.py. The work is done here
because the printer has to accept the very address that the tunnel comes from: at the SSH
connection from this container it sees that address.
"""
import asyncio
import contextlib
import hashlib
import io
import json
import os
import pathlib
import re
import secrets
import shlex
import sys
import tarfile
import time

import access
import ssh
import watch
from ssh import SetupError

sys.path += "/usr/local/bin", "/opt/screen"
import model        # noqa: E402
import reconnect    # noqa: E402
import update       # noqa: E402
from boxes import temperature    # noqa: E402

DATA = pathlib.Path("/opt/printer_data")
SOCKET = DATA / "run/setup.sock"
VERSIONS = DATA / "run/printer-app.json"    # as in screen/store.py
# Not among the config files, which Mainsail shows. As in tunnel.sh and screen/link.py
KEY = DATA / "run/tunnel.key"
# As in settings.sh
SETTINGS = DATA / "config/printer-connection.conf"
DEFAULTS = {"PRINTER_IP": "", "ACE_TUNNEL": "1", "SCREEN": "1"}
APP = "90-lan-tunnel-k3m"
APP_FILES = ssh.HERE / "app"
TESTED = {  # in emulation
    "K3M": {"rinkhals": "20261214_01_test", "firmware": "2.5.3.4"},
    "K3MV2": {"rinkhals": "20261214_01_test", "firmware": "1.0.5.2"}}
NAME = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,250}[A-Za-z0-9])?")
ADDRESS = re.compile(r"\d{1,3}(\.\d{1,3}){3}")
HEATERS = "extruder", "heater_bed"
# GoKlipper has more states than Klipper while it prepares a print, for example "heating".
# So every other one counts as a print. Empty: it does not answer, or the tunnel is on
IDLE = "", "standby", "complete", "cancelled", "error"


# The server's side

def read_settings():
    settings = {name: os.environ.get(name) or default for name, default in DEFAULTS.items()}
    try:
        lines = SETTINGS.read_text().split("\n")
    except OSError:
        return settings
    settings.update(line.split("=", 1) for line in lines if line.split("=")[0] in DEFAULTS)
    return settings


def write_settings(**changes):
    settings = dict(read_settings(), **changes)
    access.replace(SETTINGS, "# Written by the page \"Setup\". These go before the ones in .env.\n"
                   + "".join("%s=%s\n" % setting for setting in settings.items()))


def key_sum():
    """As check.sh gets it from the printer's one."""
    try:
        return hashlib.md5(KEY.read_bytes().strip()).hexdigest()
    except OSError:
        return "none"


def renew_lines():
    """Ends the lines to the printer. The loops that keep them up read the settings again."""
    for process in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            command = (process / "cmdline").read_bytes().decode().split("\0")
        except (OSError, ValueError):
            continue
        if command[0] == "socat" or "/opt/screen" in command:
            with contextlib.suppress(ProcessLookupError):   # it has just ended by itself
                os.kill(int(process.name), 15)


def config_text(which):
    """The owner's config for this model, or the default if there was no such printer yet."""
    for path in model.data(which) / "config", model.DEFAULT / model.folder(which):
        if (path / "printer.cfg").exists():
            return (path / "printer.cfg").read_text()
    return ""


def pid_values(text):
    """The K3M config has them in the part that Klipper writes itself."""
    found = {}
    for heater in HEATERS:
        part = re.search(r"^#\*# \[%s\]\n(?:#\*# (?!\[).*\n?)*" % heater, text, re.M)
        values = part and dict(re.findall(r"^#\*# pid_k([pid]) = ([\d.]+)", part[0], re.M))
        if values and len(values) == 3:
            found[heater] = [values[name] for name in "pid"]
    return found


def with_pid_values(text, heater, values):
    def change(part):
        return re.sub(r"^(#\*# pid_k([pid]) = ).*", lambda line: line[1] + values["pid".index(line[2])],
                      part[0], flags=re.M)
    return re.sub(r"^#\*# \[%s\]\n(?:#\*# (?!\[).*\n?)*" % heater, change, text, count=1, flags=re.M)


def recognised():
    """The name of the last printer that has said what it is. Not one that is only assumed."""
    last, known = model.last()
    return "" if known == "assumed" or model.problem() else "Anycubic " + model.NAMES[last]


def klipper(method, **params):
    line = reconnect.Klipper()
    try:
        return line.call(method, **params)
    finally:
        line.socket.close()


def klipper_state():
    try:
        info = klipper("info")
        printing = reconnect.printing(reconnect.Klipper()) if info["state"] == "ready" else None
        return {"state": info["state"], "message": info["state_message"], "printing": printing}
    except (OSError, ValueError) as error:
        return {"state": "startup", "message": str(error), "printing": None}


# The printer's side

def script(name):
    return b"".join((ssh.HERE / part).read_bytes() for part in ("common.sh", name))


def app_version():
    return json.loads((APP_FILES / "app.json").read_text())["version"]


def app_package():
    package = io.BytesIO()
    with tarfile.open(fileobj=package, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for path in sorted(APP_FILES.iterdir()):
            if path.is_file():
                info = tarfile.TarInfo(path.name)
                info.size, info.mtime = path.stat().st_size, int(time.time())
                info.mode = 0o755 if path.suffix in (".sh", ".py") else 0o644
                with path.open("rb") as file:
                    tar.addfile(info, file)
    return package.getvalue()


def problems(info):
    """What speaks against an installation, as codes with a detail."""
    if not info["model"]:
        return [("model", info["model_name"])]
    found = [("missing", name) for name in info["missing"]]
    found += [("no_device", name) for name in info["no_device"]]
    found += [("port_user", name) for name in info["port_user"]]
    if not info["wired"]:
        found.append(("no_wired", ""))
    found += [("same_network", name) for name in info["same_network"]]
    if int(info.get("free_kb") or 0) < 1024:
        found.append(("space", info.get("free_kb", "")))
    if info.get("print_state", "") not in IDLE:
        found.append(("printing", ""))
    return found


async def on_the_printer(printer, name, *arguments, before=b"", step=lambda name: None):
    """Runs one of the scripts on the printer and returns what it says."""
    said = {}

    def heard(key, value):
        if key == "step":
            step(value)
        else:
            said.setdefault(key, []).append(value)
    await printer.run(" ".join(["sh", "-s", *map(shlex.quote, arguments)]), before + script(name), heard)
    if "error" in said:
        raise SetupError(*said["error"][0].partition(" ")[::2])
    if "end" not in said:
        raise SetupError("script", name)
    return said


def add_model(info):
    """The printer decides, nobody has to choose."""
    try:
        info["model"] = model.identify(info.get("model_id", ""), info.get("device_type", ""))
        info["model_name"] = "Anycubic " + model.NAMES[info["model"]]
    except model.Unclear:
        info["model"] = ""
        info["model_name"] = " ".join([info.get("model_id") or "?", info.get("device_type", "")]).strip()


async def read_versions(printer):
    """For watch.py"""
    info = {name: values[0] for name, values in (await on_the_printer(printer, "versions.sh")).items()}
    add_model(info)
    app_is(info.get("app"))
    return info


def app_is(version):
    """For the banner, see k3m_updates.py. While the tunnel is open, screen/store.py does it."""
    if version:
        access.replace(VERSIONS, json.dumps({"printer": version, "here": app_version()}))


class Job:
    offers = None       # what watch.py has found, for update.py

    def __init__(self, action, printer, options, lock, seen):
        self.action, self.printer, self.options, self.lock, self.seen = action, printer, options, lock, seen
        self.saved = bool(printer and access.password_for(printer.host, printer.port, printer.user))
        self.steps, self.info, self.error, self.running = [], None, None, True
        self.id = secrets.token_hex(4)      # so that a browser tells the result of a job only once
        self.memory = {}                    # for update.py

    def show(self):
        return {"id": self.id, "action": self.action, "steps": self.steps, "info": self.info, "error": self.error,
                "parts": self.options.get("parts", []) if self.action == "update" else [], "running": self.running}

    def step(self, name, detail=""):
        if self.steps:
            self.steps[-1]["done"] = True
        self.steps.append({"name": name, "detail": detail, "done": False, "notes": []})

    def progress(self, percent):
        self.steps[-1]["percent"] = percent

    def note(self, code, detail=""):
        """Something that is not as it should be, but does not stop the job."""
        self.steps[-1]["notes"].append({"code": code, "detail": detail})

    async def run(self):
        try:
            async with self.lock:       # watch.py may be connected right now
                await getattr(self, self.action)()
            self.steps[-1]["done"] = True
        except SetupError as error:
            self.error = {"code": error.code, "detail": error.detail}
        except Exception as error:
            print("setup: %s: %r" % (self.action, error), flush=True)
            self.error = {"code": "internal", "detail": "%s: %s" % (type(error).__name__, error)}
        finally:
            self.printer, self.running = None, False    # nobody needs the password any more

    async def remote(self, name, *arguments, before=b"", quiet=False):
        return await on_the_printer(self.printer, name, *arguments, before=before,
                                    step=(lambda name: None) if quiet else self.step)

    async def look(self):
        """Fills self.info."""
        said = await self.remote("check.sh")
        many = "wired", "same_network", "missing", "no_device", "port_user"
        info = {name: values[0] for name, values in said.items() if name not in many}
        info.update({name: said.get(name, []) for name in many})
        add_model(info)
        ours = pid_values(config_text(info["model"])) if info["model"] else {}
        info["pid"] = {heater: {"printer": info["pid_" + heater].split(), "server": ours[heater]}
                       for heater in HEATERS if "pid_" + heater in info and heater in ours}
        # The ones in the default config are not from this printer. Others may be from a calibration here
        info["pid_foreign"] = bool(ours) and ours == pid_values(
            (model.DEFAULT / model.folder(info["model"]) / "printer.cfg").read_text())
        info["ours"] = info.pop("key_sum", "") == key_sum()     # connected with this server
        info["spools"] = json.loads(info.get("spools", "{}"))
        info["problems"] = problems(info)
        info["untested"] = {name: version for name, version in TESTED.get(info["model"], {}).items()
                            if info.get(name) != version}
        self.info = info

    # The buttons

    async def check(self):
        self.step("connect")
        await self.look()

    async def save(self):
        """Only a login that has just worked."""
        self.step("connect")
        await self.look()
        self.step("save")
        access.store(self.printer.host, self.printer.port, self.printer.user, self.printer.password)
        self.seen(self.info)

    # For update.py
    settings, script = staticmethod(read_settings), staticmethod(script)

    async def versions(self):
        self.seen(await read_versions(self.printer))

    async def install(self):
        self.step("connect")
        await self.look()
        await self.put_app()

    async def update(self):
        await update.run(self, klipper_state, self.offers)

    async def put_app(self):
        """After look()"""
        address = self.options.get("address") or ""
        if not address and len(self.info["wired"]) > 1:
            if self.info["reached"] not in self.info["wired"]:
                raise SetupError("several_wired", " ".join(self.info["wired"]))
            address = self.info["reached"]
        address = address or "".join(self.info["wired"][:1])
        if self.info["problems"]:
            raise SetupError("problems")
        if address not in self.info["wired"]:
            raise SetupError("address", address)
        name = self.printer.host
        if self.info["reached"] != address:
            # The tunnel takes the cable. Does it work, and which address has the server there?
            self.step("cable")
            name = self.printer.host = address
            await self.look()
        if not ADDRESS.fullmatch(self.info["server"]):
            raise SetupError("server_address", self.info["server"])

        # A new one each time, so an old copy of it is worth nothing
        key = secrets.token_hex(32)
        self.step("copy")
        new = shlex.quote("/useremain/home/rinkhals/.%s.new" % APP)
        if await self.printer.run("rm -rf %s && mkdir -p %s && tar -x -f - -C %s" % (new, new, new),
                                  app_package()):
            raise SetupError("copy")
        await self.remote("install.sh", self.info["server"], address if self.options.get("bind") or len(self.info["wired"]) > 1 else "",
                          "01"[bool(self.options.get("autostart"))], "01"[bool(self.options.get("start"))],
                          before=b"key=%s\n" % key.encode())

        self.step("server")
        access.replace(KEY, key + "\n", 0o600)
        if self.options.get("keep_address"):
            name = read_settings()["PRINTER_IP"] or name
        write_settings(PRINTER_IP=name, ACE_TUNNEL="01"[bool(self.options.get("ace"))],
                       SCREEN="01"[bool(self.options.get("screen", True))])
        model.prepare(self.info["model"])
        if self.options.get("pid"):
            self.take_pid_values()
        # Tells the loops below too, so that they need not find it out
        restarted = model.use(self.info["model"])
        # At once, not only when the printer is asked the next time: the banner has to go
        app_is(app_version())
        self.now_has(app_version())
        renew_lines()
        if not restarted:
            await self.restart_klipper()
        if self.options.get("start"):
            self.step("klipper")
            await self.wait_for_klipper()
            if self.options.get("ace") and self.options.get("spools"):
                self.step("spools")
                await asyncio.to_thread(self.take_spools)

    async def remove(self):
        self.step("connect")
        await self.look()
        if self.info.get("print_state", "") not in IDLE:
            raise SetupError("printing")
        said = await self.remote("remove.sh")
        if "goklipper" not in said:
            self.note("goklipper")
        self.step("server")
        self.now_has("")
        self.disconnect()

    async def forget(self):
        """Only here, for a printer that is not there any more. The saved login goes too."""
        self.step("server")
        access.forget()
        ssh.KNOWN_HOSTS.unlink(missing_ok=True)
        self.seen(None)
        self.disconnect()

    def now_has(self, app):
        """What is shown as installed belongs to the printer with the saved login."""
        if self.saved:
            self.seen(dict(self.info, app=app))

    @staticmethod
    def disconnect():
        write_settings(PRINTER_IP="")
        KEY.unlink(missing_ok=True)
        model.MESSAGE.unlink(missing_ok=True)       # it was about that printer
        renew_lines()

    def take_pid_values(self):
        path = model.data(self.info["model"]) / "config/printer.cfg"
        old = text = path.read_text()
        for heater, values in self.info["pid"].items():
            text = with_pid_values(text, heater, values["printer"])
        if text != old:
            # The same name that Klipper gives to its copies
            (path.with_name(time.strftime("printer-%Y%m%d_%H%M%S.cfg"))).write_text(old)
            access.replace(path, text)

    def take_spools(self):
        """The ones that are stored here may be from another printer. The driver reads the
        spools with a chip by itself."""
        lines = ["ACE_RESET_PERSISTENT_INVENTORY INSTANCE=0"]
        for slot, spool in self.info["spools"].items():
            material = re.sub(r"[^\w+. -]", "", spool["type"])
            lines.append('ACE_SET_SLOT INSTANCE=0 INDEX=%d COLOR=%d,%d,%d MATERIAL="%s" TEMP=%d' % (
                int(slot), *spool["color"], material, temperature(material)))
        try:
            klipper("gcode/script", script="\n".join(lines))
        except (OSError, ValueError) as error:
            self.note("spools", str(error))

    async def restart_klipper(self):
        """It may be starting right now, because the line to the printer has just ended. Then
        nobody listens or answers for a moment, and it may have read the old config."""
        end = time.monotonic() + 30
        while True:
            try:
                return await asyncio.to_thread(klipper, "gcode/restart")
            except OSError:
                if time.monotonic() > end:
                    raise
            await asyncio.sleep(0.5)

    async def wait_for_klipper(self):
        end = time.monotonic() + 180
        while True:
            await asyncio.sleep(1)
            state = await asyncio.to_thread(klipper_state)
            if state["state"] == "ready":
                return
            if time.monotonic() > end:
                raise SetupError("klipper", state["message"].strip().split("\n")[0])


class Setup:
    def __init__(self):
        self.job = None
        self.watch = watch.Watch(app_version(), klipper_state, read_versions, update.PARTS)

    def seen(self, info):
        """What a job knows about the printer with the saved login. None: there is none any more."""
        if info is None:
            self.watch.forget()
        else:
            self.watch.seen(info)
            self.lists = asyncio.create_task(self.watch.lists())

    async def answer(self, request):
        action = request.get("action")
        if not action:
            return {"settings": read_settings(), "version": app_version(), "model": recognised(),
                    "problem": model.problem(),
                    "klipper": await asyncio.to_thread(klipper_state), "job": self.job and self.job.show(),
                    "login": access.show(), "updates": self.watch.show()}
        if action == "skip":
            self.watch.skip(request.get("versions"))
            return {"updates": self.watch.show()}
        if action not in ("check", "save", "install", "remove", "forget", "look", "update"):
            raise SetupError("internal", "action")
        if self.job and self.job.running:
            raise SetupError("busy")
        # Also for a check: the printer has one slow processor, and a print does not wait
        if (await asyncio.to_thread(klipper_state))["printing"]:
            raise SetupError("printing")
        if action == "look":
            if not access.load():
                raise SetupError("no_login")
            if not self.watch.looking:
                self.watch.looking = True   # not only when the task has begun
                self.look = asyncio.create_task(self.watch.look(asked=True))
            return {"updates": self.watch.show()}
        printer = None
        if action == "update":
            login = access.load()
            if not login:
                raise SetupError("no_login")
            printer = ssh.Printer(**login)
        elif action != "forget":
            host, user = str(request.get("host", "")).strip(), str(request.get("user", "")).strip()
            port, password = str(request.get("port") or 22), str(request.get("password") or "")
            if not NAME.fullmatch(host):
                raise SetupError("host")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,31}", user):
                raise SetupError("user")
            if not port.isdecimal() or not 0 < int(port) < 65536:
                raise SetupError("port")
            if request.get("new_key"):
                ssh.KNOWN_HOSTS.unlink(missing_ok=True)
            password = password or access.password_for(host, int(port), user)
            printer = ssh.Printer(host, int(port), user, password)
        self.job = Job(action, printer, request.get("options") or {}, self.watch.lock, self.seen)
        self.job.offers = self.watch.state["offers"]
        self.task = asyncio.create_task(self.job.run())
        return {"job": self.job.show()}

    def go_on(self):
        """With an update that this program did not finish before it was ended."""
        login, before = access.load(), update.interrupted()
        if login and before:
            self.job = Job("update", ssh.Printer(**login), before["options"], self.watch.lock, self.seen)
            self.job.id, self.job.memory, self.job.steps = before["id"], before["memory"], before["steps"]
            self.task = asyncio.create_task(self.job.run())

    async def serve(self, reader, writer):
        try:
            try:
                reply = await self.answer(json.loads(await reader.readline()))
            except SetupError as error:
                reply = {"error": {"code": error.code, "detail": error.detail}}
            except (ValueError, TypeError, AttributeError) as error:
                reply = {"error": {"code": "internal", "detail": type(error).__name__}}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()


async def main():
    SOCKET.unlink(missing_ok=True)
    update.LOCK.unlink(missing_ok=True)     # of a job that ended with the program
    with contextlib.suppress(OSError, ValueError, KeyError):
        app_is(json.loads(VERSIONS.read_text())["printer"])     # this image may have a newer app
    setup = Setup()
    setup.go_on()
    server = await asyncio.start_unix_server(setup.serve, SOCKET)
    await asyncio.gather(server.serve_forever(), setup.watch.run())


if __name__ == "__main__":
    asyncio.run(main())
