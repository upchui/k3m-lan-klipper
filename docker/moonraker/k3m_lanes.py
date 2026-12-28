"""Moonraker component for the filament sync of OrcaSlicer: it reads the spools from the
namespace "lane_data" in Moonraker's database. The ACE driver has them in Klipper's status in
just that form. It could write them itself, but is in another container, without a login here.

OrcaSlicer finds a preset by its "filament_id", which is added here. Without one, or if no preset
for the nozzle has it, OrcaSlicer takes a "Generic" one for the material."""
from __future__ import annotations

import asyncio
import pathlib
import re

NAMESPACE = "lane_data"
# Anycubic's presets for the Kobra 3 Max in OrcaSlicer 2.5.4, the same in 2.5.5
PRESETS = {
    "PLA": "OFmjN2bc", "PLA+": "OFnmp6rt", "PLA High Speed": "OFjVOWfJ", "PLA Matte": "OFIE3vOf",
    "PLA Silk": "OFFwJWea", "PLA Luminous": "OFIgbDHq", "PETG": "OFo6n2pB", "ABS": "OF223rZv",
    "ASA": "OF0yFLkY",      # not for the 0.4 nozzle
    "TPU": "OFMsDGbs", "PEBA": "OFUaHEO9"}
# The Kobra 3 Max V2 has the same ones, but for this. See docs/k3m-v2.md
PRESETS_V2 = dict(PRESETS, **{"PLA Luminous": "OF5PtjTp"})
MODEL = pathlib.Path("/opt/printer_data/run/printer-model")     # from docker/klipper/model.py
# What a name says beside "PLA"
KINDS = (("PLA High Speed", ("HIGH SPEED", "HIGHSPEED", "HS", "RAPID")), ("PLA Matte", ("MATTE", "MATT")),
         ("PLA Silk", ("SILK",)), ("PLA Luminous", ("LUMINOUS", "GLOW")), ("PLA+", ("PLUS", "PRO")))
# With fibres or foam it is another material, which prints with other settings
OTHERS = {"CF", "GF", "AERO", "LW", "WOOD", "METAL"}


def preset(material, presets=PRESETS):
    """The filament_id for a name as "PLA", "pla-hs" or "PLA Silk", or None."""
    name = re.sub(r"[^A-Z0-9+]+", " ", material.upper()).strip()
    words = name.replace("+", " + ").split()
    if not words or OTHERS & set(words):
        return None
    if "PLA" not in words:
        family = re.match(r"[A-Z]*", name)[0]
        return presets.get(family)
    if "+" in words:
        return presets["PLA+"]
    for kind, signs in KINDS:
        if any(" %s " % sign in " %s " % " ".join(words) for sign in signs):
            return presets[kind]
    return presets["PLA"]


def presets():
    try:
        return PRESETS_V2 if MODEL.read_text().startswith("K3MV2") else PRESETS
    except OSError:
        return PRESETS


def with_preset(lane):
    found = preset(lane.get("material") or "", presets())
    return dict(lane, filament_id=found) if found else lane


class K3mLanes:
    def __init__(self, config):
        self.server = config.get_server()
        self.database = self.server.lookup_component("database")
        self.ace = {}
        self.writing = asyncio.Lock()
        self.server.register_event_handler("server:klippy_ready", self.start)

    async def start(self):
        # Without an ACE in Klipper's config there is nothing to read, and no error either
        fields = {"ace": ["lanes", "toolchange_in_progress"]}
        klippy = self.server.lookup_component("klippy_apis")
        self.ace = {}
        await self.update(await klippy.subscribe_objects(fields, self.update, {}))

    async def update(self, status, _eventtime=0.):
        if not status.get("ace"):
            return
        self.ace.update(status["ace"])
        async with self.writing:
            await self.write()

    async def write(self):
        # During a change of filament, slots are shown as empty that are not
        if self.ace.get("toolchange_in_progress") or not self.ace.get("lanes"):
            return
        lanes = {"lane%d" % (int(lane["lane"]) + 1): with_preset(lane) for lane in self.ace["lanes"]}
        stored = await self.database.get_item(NAMESPACE, None, {})
        for key in stored.keys() - lanes.keys():
            await self.database.delete_item(NAMESPACE, key)
        for key, lane in lanes.items():
            if stored.get(key) != lane:
                await self.database.insert_item(NAMESPACE, key, lane)


def load_component(config):
    return K3mLanes(config)
