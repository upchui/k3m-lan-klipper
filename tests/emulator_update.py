#!/usr/bin/env python3
"""Updates an emulated Kobra 3 Max with the real packages, as somebody would with the dialog in Mainsail: from firmware
2.5.2.8 with Rinkhals 20261203_01 to the versions that are in versions.env. Nothing here is a real printer.

Not part of tests/run.sh: it takes about 20 minutes. It uses the project of emulator.py, so not both at the same time.

  tests/emulator_update.py          the tunnel app, Rinkhals and the firmware in one go. The network cable is pulled
                                    while a package is on its way, and while the printer installs it
  tests/emulator_update.py power    the same, and the printer loses its power while it installs the firmware
  --keep                            goes on with the printer that is there, and leaves it there

The packages are only downloaded for the test, and stay on this computer.
"""
import argparse
import hashlib
import os
import time
import urllib.request

# Before emulator.py: Compose needs them
os.environ.update(PRINTER_START="old", PRINTER_MODEL="K3M", K3M_TEST_LISTS="http://127.0.0.1:18099")
import emulator as emu      # noqa: E402
import harness              # noqa: E402
from matrix import SSH, the_printer, web    # noqa: E402

VERSIONS = dict(line.split("=", 1) for line in (harness.ROOT / "versions.env").read_text().split("\n")
                if line.startswith("EMULATOR_"))
OLD = VERSIONS["EMULATOR_OLD_FIRMWARE_VERSION"], VERSIONS["EMULATOR_OLD_RINKHALS_URL"].split("/")[-2]
NEW = VERSIONS["EMULATOR_FIRMWARE_VERSION"], VERSIONS["EMULATOR_RINKHALS_URL"].split("/")[-2]
PASSWORD = "my-own-7"
APP = "/useremain/home/rinkhals/apps/90-lan-tunnel-k3m"
start = time.monotonic()


def package(name):
    """From the folder of the emulator if it is there, see emulator/README.md, else from where every user gets it."""
    wanted = VERSIONS["EMULATOR_%s_SHA256" % name]
    for path in (harness.ROOT / "emulator/firmware").glob("*.swu"):
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() == wanted:
            return content
    request = urllib.request.Request(VERSIONS["EMULATOR_%s_URL" % name], headers={"User-Agent": "k3m-lan-klipper"})
    with urllib.request.urlopen(request, timeout=120) as reply:
        content = reply.read()
    assert hashlib.sha256(content).hexdigest() == wanted, name
    return content


def ssh(command, password=PASSWORD):
    return emu.python("klipper", SSH.replace("rockchip", password), "{ %s\n} 2>&1 | sed s/^/=/" % command).replace("\n=", "\n")[1:]


def setup(**request):
    return web("/server/k3m/setup", **request)


def step():
    return setup()["job"]["steps"][-1]["name"]


def job(action, seconds, **request):
    reply = setup(action=action, **request)
    assert reply and "error" not in reply, reply
    done = emu.wait(action, lambda: not (now := setup()["job"])["running"] and now, seconds)
    assert not done["error"], done
    return done


def printer():
    """What an update must not change, and what it has to."""
    said = ssh(""". /useremain/rinkhals/.current/tools.sh
        echo $KOBRA_VERSION; echo $RINKHALS_VERSION
        grep -c Rinkhals/begin /userdata/app/gk/start.sh; grep -c Rinkhals/begin /userdata/app/gk/restart_k3c.sh
        jq -r .version %s/app.json; is_app_enabled 90-lan-tunnel-k3m; cat %s.config; grep ^root: /etc/shadow
        md5sum /usr/local/etc/dropbear/dropbear_*_host_key /userdata/app/gk/config/device.ini\
""" % (APP, APP)).split("\n")
    return dict(versions=tuple(said[:2]), blocks=said[2:4], app=said[4], kept=[line for line in said[5:] if line.strip()])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("case", nargs="?", choices=["power"])
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    if not args.keep:
        emu.compose("down", "-v", "-t", "2")
    emu.compose("up", "-d", "--no-build", "--pull", "never")
    the_printer()
    emu.step("a printer with firmware %s and Rinkhals %s" % OLD, start)

    firmware, rinkhals = package("FIRMWARE"), package("RINKHALS")
    stack = harness.Stack.__new__(harness.Stack)
    stack.project = emu.PROJECT
    stack.lists({OLD[0]: b"", NEW[0]: firmware}, {OLD[1]: ([OLD[0]], b""), NEW[1]: (list({OLD[0], NEW[0]}), rinkhals)})
    emu.wait("SSH", lambda: ssh("(echo %s; echo %s) | passwd root" % (PASSWORD, PASSWORD), "rockchip"), 300)
    login = dict(host="printer", user="root", password=PASSWORD, port=22)
    job("save", 200, **login)
    job("install", 400, options=dict(start=True, autostart=True, screen=True, ace=True), **login)
    emu.step("the login is saved, and the tunnel is open", start)

    # As if the app was older than the one of this server
    ssh("""sed -i 's/"version": *"[^"]*"/"version": "0.1.0"/' %s/app.json; sync""" % APP)
    before = printer()
    assert before["versions"] == OLD, before
    setup(action="look")
    updates = emu.wait("the look at the versions", lambda: not (now := setup()["updates"])["looking"] and now, 200)
    offer = updates["offers"]["test" if NEW[1].endswith("test") else "stable"]
    assert (offer["firmware"]["version"], offer["rinkhals"]["version"]) == NEW, updates
    assert web("/server/k3m/updates")["app"]["update"]
    if NEW[1].endswith("test"):
        assert updates["offers"]["stable"] is None      # no reason for a pop-up
    emu.step("the update is found", start)

    reply = setup(action="update", options=dict(
        parts=["app", "rinkhals", "firmware"], test=NEW[1].endswith("test"), versions=dict(firmware=NEW[0], rinkhals=NEW[1])))
    assert "error" not in reply, reply
    emu.wait("the package on its way", lambda: step() == "send", 300)
    time.sleep(3)
    emu.control("cable", on=False)
    time.sleep(45)
    emu.control("cable", on=True)
    emu.step("the cable was pulled while a package was on its way", start)
    emu.wait("the installation of Rinkhals", lambda: step() == "package_install", 1200)
    emu.control("cable", on=False)
    time.sleep(20)
    emu.control("cable", on=True)
    emu.step("and while the printer installed Rinkhals", start)
    if args.case == "power":
        emu.wait("the installation of the firmware", lambda: (now := setup()["job"]["steps"][-1]) and (
            now["name"], now["detail"]) == ("package_install", "firmware"), 1500)
        time.sleep(15)
        emu.control("power_cycle")
        emu.step("the printer lost its power while it installed the firmware", start)
    done = emu.wait("the end of the update", lambda: not (now := setup()["job"])["running"] and now, 2400)
    print("       " + ", ".join(" ".join((one["name"], one["detail"])).strip() for one in done["steps"]))
    assert not done["error"], done["error"]
    assert ("again" in [one["name"] for one in done["steps"]]) == (args.case == "power")
    emu.step("the update is done", start)

    after = printer()
    assert after["versions"] == NEW, after
    assert after["blocks"] == ["1", "1"], after
    assert after["kept"] == before["kept"], (before, after)
    assert after["app"] == setup()["version"], after
    assert "starts from slot B" in harness.run("docker", "logs", emu.PROJECT + "-printer-1")
    emu.wait("Klipper", emu.ready, 60)
    try:
        emu.gcode("G28", 300)
    except RuntimeError as error:
        # "Timer too close" right after a start of the emulated printer. Seen without an update as well, in one of three
        # restarts, and never a minute later. So once more, but not without a word
        print("       homing again after: %s" % error)
        emu.wait("Klipper", emu.ready, 120)
        time.sleep(20)
        emu.gcode("G28", 300)
    assert not any(setup()["updates"]["offers"].values())
    assert PASSWORD not in harness.run("docker", "logs", emu.PROJECT + "-klipper-1")
    emu.step("firmware %s, Rinkhals %s, the app, the password and the settings are right, and Klipper homes" % NEW, start)
    if not args.keep:
        emu.compose("down", "-v", "-t", "2")


if __name__ == "__main__":
    main()
