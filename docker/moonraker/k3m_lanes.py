"""Moonraker component for the filament sync of OrcaSlicer: it reads the spools from the
namespace "lane_data" in Moonraker's database. The ACE driver has them in Klipper's status in
just that form. It could write them itself, but is in another container, without a login here."""
from __future__ import annotations

import asyncio

NAMESPACE = "lane_data"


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
        lanes = {"lane%d" % (int(lane["lane"]) + 1): lane for lane in self.ace["lanes"]}
        stored = await self.database.get_item(NAMESPACE, None, {})
        for key in stored.keys() - lanes.keys():
            await self.database.delete_item(NAMESPACE, key)
        for key, lane in lanes.items():
            if stored.get(key) != lane:
                await self.database.insert_item(NAMESPACE, key, lane)


def load_component(config):
    return K3mLanes(config)
