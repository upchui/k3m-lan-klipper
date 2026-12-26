"""Moonraker component for the page "Setup": decides who may ask, as for everything else in
Moonraker, and passes the request on to docker/klipper/setup, which does the work."""
from __future__ import annotations

import asyncio
import json

SOCKET = "/opt/printer_data/run/setup.sock"


class K3mSetup:
    def __init__(self, config):
        self.server = config.get_server()
        # Not over the websocket or MQTT: a request can contain a password
        self.server.register_endpoint("/server/k3m/setup", ["GET", "POST"], self.ask, transports=["http"])

    async def ask(self, web_request):
        request = web_request.get_args() if web_request.get_action() == "POST" else {}
        try:
            async with asyncio.timeout(30):
                reader, writer = await asyncio.open_unix_connection(SOCKET)
                try:
                    writer.write(json.dumps(request).encode() + b"\n")
                    await writer.drain()
                    return json.loads(await reader.readline())
                finally:
                    writer.close()
        except (OSError, ValueError, TimeoutError):
            raise self.server.error("The container klipper does not answer", 503) from None


def load_component(config):
    return K3mSetup(config)
