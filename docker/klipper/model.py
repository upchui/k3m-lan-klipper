"""Which printer is it, and may Klipper use it?

  model.py check ADDRESS    before each connection to an MCU, see tunnel.sh
  model.py prepare          before Klipper starts, see entrypoint.sh. Prints the path of its config
  model.py name             the name of the printer for Mainsail

Each model has a data folder of its own: the Kobra 3 Max (K3M) the one that has always been there, the
Kobra 3 Max V2 (K3MV2) a folder of that name in it. In there are the config with everything that Klipper
stores, the print files, the logs, and what Moonraker and Mainsail keep, see docker/moonraker/prepare.py.
So nothing of one printer gets to the other one. "run" is there as well: what concerns the printer is in
the one of its own folder, what concerns the server in the one that has always been there.

Nobody has to choose. The printer says which one it is, and Klipper gets the MCUs only if its config
is the one for that model. Otherwise Klipper starts again with the right config first. If it is not clear
which model it is, Klipper gets nothing, and says why.

What counts is the "modelId" in Anycubic's own settings, see files.py in the printer's app. What Rinkhals
says does not: one that was made for the Kobra 3 Max may run on a V2.

An app from before 0.9.0 does not say the model, and did not run on anything but a Kobra 3 Max. So a
server that was in use before there was this program goes on with it, until its printer has said a
model once. Every other one wants a newer app.
"""
import contextlib
import fcntl
import json
import os
import pathlib
import re
import shutil
import sys
import time

import config_update

sys.path.append("/opt/setup/app")
import door    # noqa: E402

NAMES = {"K3M": "Kobra 3 Max", "K3MV2": "Kobra 3 Max V2"}
IDS = {"20026": "K3M", "20032": "K3MV2"}
DATA = pathlib.Path("/opt/printer_data")
DEFAULT = pathlib.Path("/opt/default-config")
EARLIER = pathlib.Path("/opt/earlier-config")
# The model of the last printer, and how that is known: "said" by the printer, "before" this
# program was there, or "assumed" on a new server
LAST = DATA / "run/printer-model"
RUN = pathlib.Path("/run/k3m")
ACTIVE = RUN / "model"          # the config that Klipper runs with, from entrypoint.sh
MESSAGE = RUN / "message"       # Klipper shows it while it waits, see wait-for-printer.patch
SEEN = RUN / "model-seen"       # the last answer
KEY = DATA / "run/tunnel.key"
FILES_PORT = 7021
# One answer is for both MCUs. No printer is replaced by another one within this time
SECONDS = 10


class Unclear(Exception):
    """The printer answers, but does not say a model that is known here."""


def replace(path, text):
    new = path.with_name("%s.%d.new" % (path.name, os.getpid()))
    new.write_text(text)
    new.replace(path)


def read(path):
    try:
        return path.read_text().split()
    except OSError:
        return []


def last():
    """(model, how that is known)"""
    found = read(LAST)
    return (found[0], found[1]) if len(found) == 2 and found[0] in NAMES else ("K3M", "assumed")


def problem():
    """Why Klipper does not use the printer that is there, or nothing."""
    try:
        return MESSAGE.read_text().strip()
    except OSError:
        return ""


def folder(model):
    return "" if model == "K3M" else model


def data(model):
    return DATA / folder(model)


def active():
    """The model that Klipper runs for."""
    return "".join(read(ACTIVE)) or "K3M"


def own(name):
    """A file or a folder of the printer that Klipper runs for."""
    return data(active()) / name


def identify(model_id, device_type=""):
    """The model, from the two places in the printer that name it."""
    model = IDS.get(model_id)
    if not model:
        raise Unclear("This printer is not a Kobra 3 Max or a Kobra 3 Max V2 (model id %s)."
                      % model_id if model_id else "The printer does not say which model it is.")
    # Only the name of the other one. A firmware that writes its own name in another way is no reason to stop
    if device_type in ("Anycubic " + name for other, name in NAMES.items() if other != model):
        raise Unclear("It is not clear which model this printer is: its id %s is the one of the %s, but its"
                      " own config is for \"%s\"." % (model_id, NAMES[model], device_type))
    return model


def ask(address):
    line = door.connect(address, FILES_PORT, KEY)
    line.settimeout(door.PATIENCE)
    with line, line.makefile("rwb") as file:
        file.write(b'{"do": "version"}\n')
        file.flush()
        answer = file.readline()
    if not answer:
        raise ConnectionError("the printer does not answer")
    if answer.startswith(door.MAGIC):   # and then random bytes, not a text
        raise PermissionError("the printer asks for a key, and this server has none")
    return json.loads(answer)


def model_of(answer):
    if "model" in answer:
        return identify(str(answer["model"]), str(answer.get("device_type", "")))
    if last()[1] == "before":
        return "K3M"
    raise Unclear("The app on the printer is too old to say which model it is. Install it again on the page \"Setup\".")


def end_connections():
    """Klipper and the lines to the printer. The loops of entrypoint.sh and tunnel.sh start them again."""
    for process in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            command = (process / "cmdline").read_bytes().decode().split("\0")
        except (OSError, ValueError):
            continue
        if command[0] == "socat" or "/opt/klipper/klippy/klippy.py" in command:
            with contextlib.suppress(ProcessLookupError):   # it has just ended by itself
                os.kill(int(process.name), 15)


def use(model, known="said"):
    """Makes it the model of this server. Returns whether Klipper has to start again for that."""
    if last() != (model, known):
        replace(LAST, "%s %s\n" % (model, known))
    if read(ACTIVE) == [model]:
        return False
    end_connections()
    return True


def check(address):
    """Ends normally if Klipper may have the MCUs of this printer, else with the reason."""
    with open(RUN / "model.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        seen = read(SEEN)
        if len(seen) == 3 and seen[0] == address and time.monotonic() - float(seen[2]) < SECONDS:
            model, known = seen[1], None
        else:
            try:
                answer = ask(address)
                model = model_of(answer)
            except Unclear as error:
                SEEN.unlink(missing_ok=True)
                replace(MESSAGE, "%s\nKlipper does not use this printer: nothing heats or moves.\n" % error)
                raise SystemExit(str(error)) from None
            except PermissionError as error:
                replace(MESSAGE, "The printer at this address has another key than this server.\n"
                                 "Is it another printer, or was this server set up anew? Then install the app again"
                                 " on the page \"Setup\".\n")
                raise SystemExit(str(error)) from None
            except (OSError, ValueError) as error:
                raise SystemExit(str(error)) from None
            known = "said" if "model" in answer else "before"
            replace(SEEN, "%s %s %f\n" % (address, model, time.monotonic()))
        MESSAGE.unlink(missing_ok=True)
        if use(model, known or last()[1]):
            raise SystemExit("Klipper starts again with the config for the %s" % NAMES[model])


def prepare(model):
    """Puts the default config into the owner's folder. Never overwrites a file, Klipper's SAVE_CONFIG
    and the owner's changes live there. What an update has changed in the default is put into them."""
    mine, default = data(model) / "config", DEFAULT / folder(model)
    new = not (mine / "ace_K3M.cfg").exists()
    for name in "config", "gcodes", "logs", "run":
        (data(model) / name).mkdir(parents=True, exist_ok=True)
    for path in default.glob("*.cfg"):
        if not (mine / path.name).exists():
            shutil.copyfile(path, mine / (path.name + ".new"))
            os.replace(mine / (path.name + ".new"), mine / path.name)
    # The default has the ACE switched off, the emulator starts with it switched on
    if new and os.environ.get("ACE_PRO_ON") == "1":
        path = mine / "ace_K3M.cfg"
        replace(path, re.sub(r"(^\[output_pin ACE_Pro\]\n(?:.+\n)*?value: )0", r"\g<1>1", path.read_text(), flags=re.M))
    try:
        config_update.main(mine, default, EARLIER / folder(model))
    except (OSError, ValueError) as error:
        print("config: %s" % error, file=sys.stderr)
    return mine / "printer.cfg"


def main():
    if sys.argv[1] == "check":
        return check(sys.argv[2])
    if sys.argv[1] == "name":
        return print(NAMES[active()].replace(" ", "-"))
    if not LAST.exists():
        replace(LAST, "K3M %s\n" % ("before" if (DATA / "config/printer.cfg").exists() else "assumed"))
    model = last()[0]
    path = prepare(model)
    # Which boxes it had last, so that Klipper need not restart for them each time
    new = RUN / "ace-count.new"
    new.unlink(missing_ok=True)
    new.symlink_to(data(model) / "run/ace-count")
    new.replace(RUN / "ace-count")
    replace(ACTIVE, model + "\n")
    print(path)


if __name__ == "__main__":
    main()
