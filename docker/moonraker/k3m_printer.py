"""Moonraker component for what depends on the printer and its boxes.

Moonraker runs with the data of one model, see prepare.py. When the printer says that it is the other
one, this ends Moonraker. Docker starts it again, then with the data of that one. The pages in the browser
ask here which printer it is, see docker/mainsail/k3m/printer.js.

The entry for the filament box in Mainsail's menu has the name of the generation that is in use. A menu
that the owner has changed stays as it is.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import pathlib
import re
import signal

DATA = pathlib.Path("/opt/printer_data")
MODEL = DATA / "run/printer-model"      # from docker/klipper/model.py
DEFAULT = pathlib.Path("/opt/default-config/navi.json")
# Earlier defaults are replaced: the ones from before there was "Setup", and "LIVE VIEW"
EARLIER = "16aa8b042323cc6496489d5a68d366df", "cca3e3f26c98fa8699e6c0e658ffb17c"
BOXES = "ACE Pro", "ACE 2 Pro"
SECONDS = 2


def read(path):
    try:
        return path.read_text()
    except (OSError, ValueError):
        return None


def folder(model):
    return DATA if model == "K3M" else DATA / model


class K3mPrinter:
    def __init__(self, config):
        self.server = config.get_server()
        self.data = pathlib.Path(self.server.get_app_args()["data_path"])
        self.model = "K3M" if self.data == DATA else self.data.name
        self.menu(new=True)
        self.timer = self.server.get_event_loop().register_timer(self.look)
        # Also without a login: Mainsail's own is not known to the script that asks
        self.server.register_endpoint("/server/k3m/printer", ["GET"], self.answer, auth_required=False)

    async def component_init(self):
        self.timer.start(SECONDS)

    def box(self):
        """From docker/klipper/ace_watch.py: "2 ace2" for two ACE 2 Pro. Without a box, the last one."""
        return BOXES["ace2" in (read(self.data / "run/ace-count") or "").split()]

    def menu(self, new=False):
        path, default = self.data / "config/.theme/navi.json", DEFAULT.read_text()
        ours = {name: default.replace('"%s"' % BOXES[0], '"%s"' % name) for name in BOXES}
        now, wanted = read(path), ours[self.box()]
        if now == wanted or now is None and not new:
            return
        if now is None or now in ours.values() or hashlib.md5(now.encode()).hexdigest() in EARLIER:
            path.parent.mkdir(exist_ok=True)
            path.with_name("navi.json.new").write_text(wanted)
            path.with_name("navi.json.new").replace(path)

    def look(self, eventtime):
        there = (read(MODEL) or self.model).split()[0]
        if there != self.model and folder(there).is_dir():
            logging.info("k3m_printer: the printer is a %s, Moonraker starts again with its data", there)
            os.kill(os.getpid(), signal.SIGTERM)
            return eventtime + 60
        try:
            self.menu()
        except OSError as error:
            logging.info("k3m_printer: %s", error)
        return eventtime + SECONDS

    def page(self):
        """The address of the box's page in Mainsail, which makes it from the title in the menu."""
        try:
            title = next(entry["title"] for entry in json.loads(read(self.data / "config/.theme/navi.json") or "[]")
                         if entry.get("href") == "/ace/ace.html" and entry.get("target") == "embed")
            return "/embed/" + re.sub("[^a-z0-9]+", "-", title.lower()).strip("-")
        except (ValueError, LookupError, StopIteration, TypeError, AttributeError):
            return None

    async def answer(self, _web_request):
        return {"model": self.model, "page": self.page()}


def load_component(config):
    return K3mPrinter(config)
