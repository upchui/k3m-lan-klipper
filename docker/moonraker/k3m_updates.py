"""Moonraker component for the banner in Mainsail: is there something newer than what runs here?

Two things can be old. The images on this server: the newest ones that GitHub has built and
tested are compared with the commit that these were made from. And the app on the printer: the
container klipper writes down which version is there and which one it has, see
docker/klipper/screen/store.py.

GitHub is asked without a login, and gets nothing but the question. "check_for_updates: False"
below [k3m_updates] in moonraker-custom.conf turns that off.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import pathlib
import time

from tornado.httpclient import AsyncHTTPClient, HTTPClientError

IMAGE = "upchui/k3m-lan-klipper/moonraker"
REVISION = "org.opencontainers.image.revision"
INDEX = "application/vnd.oci.image.index.v1+json"
APP = pathlib.Path("/opt/printer_data/run/printer-app.json")
HOURS = 6


def older(version, than):
    def numbers(text):
        return [int(part) if part.isdigit() else 0 for part in str(text).split(".")]
    return numbers(version) < numbers(than)


class K3mUpdates:
    def __init__(self, config):
        self.server = config.get_server()
        self.wanted = config.getboolean("check_for_updates", True)
        self.now = os.environ.get("K3M_REVISION", "")   # empty in images that were built here
        self.newest, self.asked = None, None
        self.lock = asyncio.Lock()
        self.server.register_endpoint("/server/k3m/updates", ["GET"], self.answer)

    async def look(self):
        client = AsyncHTTPClient()

        async def get(url, **headers):
            reply = await client.fetch(url, headers=headers, request_timeout=10)
            return json.loads(reply.body)
        token = (await get("https://ghcr.io/token?scope=repository:%s:pull" % IMAGE))["token"]
        index = await get("https://ghcr.io/v2/%s/manifests/latest" % IMAGE,
                          Authorization="Bearer " + token, Accept=INDEX)
        return (index.get("annotations") or {}).get(REVISION)

    async def answer(self, web_request):
        async with self.lock:
            if self.wanted and self.now and (
                    self.asked is None or time.monotonic() - self.asked > HOURS * 3600):
                self.asked = time.monotonic()
                try:
                    self.newest = await self.look()
                except (HTTPClientError, OSError, ValueError, KeyError) as error:
                    logging.info("k3m_updates: GitHub does not answer: %s", error)
        try:
            app = json.loads(await asyncio.to_thread(APP.read_text))
            app = {"now": str(app["printer"]), "newest": str(app["here"])}
        except (OSError, ValueError, KeyError, TypeError):
            app = {"now": "", "newest": ""}
        return {
            "server": {"now": self.now[:7], "newest": (self.newest or "")[:7],
                       "update": bool(self.now and self.newest and self.now != self.newest)},
            "app": dict(app, update=bool(app["now"] and older(app["now"], app["newest"])))}


def load_component(config):
    return K3mUpdates(config)
