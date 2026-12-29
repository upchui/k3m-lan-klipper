"""Moonraker component for the banner in Mainsail: is there something newer than what runs here?

Two things are compared here. The images on this server: the newest ones that GitHub has built and
tested with the commit that these were made from. And the app on the printer: the
container klipper writes down which version is there and which one it has, see
docker/klipper/screen/store.py. It also says when an update could not put its new parts into the
owner's config, see docker/klipper/config_update.py.

The firmware of the printer and Rinkhals are looked up by the container klipper, see
docker/klipper/setup/watch.py. This passes on what it has found.

GitHub is asked without a login, and gets nothing but the question. "check_for_updates: False"
below [k3m_updates] in moonraker-custom.conf turns all of that off.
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
# A list with an image for each processor, and one image. Docker has names of its own for both
LIST = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json"
IMAGE_TYPE = "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"
APP = pathlib.Path("/opt/printer_data/run/printer-app.json")
CONFIG = pathlib.Path("/opt/printer_data/run/config-update.json")   # from config_update.py
PRINTER = pathlib.Path("/opt/printer_data/run/updates.json")        # from watch.py
WANTED = pathlib.Path("/opt/printer_data/run/check-for-updates")    # for watch.py
HOURS = 6
AGAIN = 600     # seconds, after no answer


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
        WANTED.write_text("01"[self.wanted] + "\n")

    async def look(self):
        """The commit that the newest image was made from. It is in the settings of the image, as
        K3M_REVISION, the same as in this one."""
        client = AsyncHTTPClient()

        async def get(url, **headers):
            try:
                reply = await client.fetch(url, headers=headers, request_timeout=10, follow_redirects=False)
            except HTTPClientError as error:
                if error.code not in (301, 302, 307, 308) or error.response is None:
                    raise
                # The address where the file really is. The login is not for that server
                reply = await client.fetch(error.response.headers["Location"], request_timeout=10)
            return json.loads(reply.body)
        token = (await get("https://ghcr.io/token?scope=repository:%s:pull" % IMAGE))["token"]
        login, url = "Bearer " + token, "https://ghcr.io/v2/%s/" % IMAGE
        images = await get(url + "manifests/latest", Authorization=login, Accept=LIST)
        image = await get(url + "manifests/" + images["manifests"][0]["digest"],
                          Authorization=login, Accept=IMAGE_TYPE)
        settings = await get(url + "blobs/" + image["config"]["digest"], Authorization=login)
        return dict(line.split("=", 1) for line in settings["config"]["Env"]).get("K3M_REVISION")

    async def answer(self, web_request):
        async with self.lock:
            if self.wanted and self.now and (
                    self.asked is None or time.monotonic() - self.asked > HOURS * 3600):
                self.asked = time.monotonic()
                try:
                    self.newest = await self.look()
                except (HTTPClientError, OSError, ValueError, LookupError, TypeError) as error:
                    self.asked -= HOURS * 3600 - AGAIN      # maybe the internet was not there yet
                    logging.info("k3m_updates: GitHub does not answer: %s", error)
        try:
            app = json.loads(await asyncio.to_thread(APP.read_text))
            app = {"now": str(app["printer"]), "newest": str(app["here"])}
        except (OSError, ValueError, KeyError, TypeError):
            app = {"now": "", "newest": ""}
        try:
            config = json.loads(await asyncio.to_thread(CONFIG.read_text))
        except (OSError, ValueError):
            config = {}
        try:
            found = json.loads(await asyncio.to_thread(PRINTER.read_text))
            printer = {name: found[name] for name in ("installed", "checked", "error", "offers", "skipped", "saved", "parts")}
        except (OSError, ValueError, KeyError, TypeError):
            printer = None
        return {
            "config": config,       # {file: lines that do not fit}
            "printer": printer,
            "server": {"now": self.now[:7], "newest": (self.newest or "")[:7],
                       "update": bool(self.now and self.newest and self.now != self.newest)},
            "app": dict(app, update=bool(app["now"] and older(app["now"], app["newest"])))}


def load_component(config):
    return K3mUpdates(config)
