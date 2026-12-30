#!/usr/bin/env python3
"""Shows the emulated printer in the browser: server.py [PORT]

  /state   websocket: JSON with the state ten times per second, and the printed
           path as binary messages. Takes commands for the printer as JSON.
  /screen  websocket: the printer's screen, VNC
  /upload  takes a file for the USB stick and answers with a name for the command
           usb_add
Everything else are the files in web/. What it reads is described in
printer/start.py and mcu/world.h.
"""
import asyncio
import base64
import json
import os
import pathlib
import socket
import struct
import sys
import time
import uuid

from aiohttp import ClientError, ClientSession, ClientTimeout, WSMsgType, web

import world

RUN = pathlib.Path(os.environ.get("RUN_DIR", "/run/k3m"))
WEB = pathlib.Path(__file__).parent / "web"
MAINSAIL_PORT = os.environ.get("MAINSAIL_PORT", "")
# As in emulator/printer/firmware.py
MODEL = os.environ.get("PRINTER_MODEL") or "K3M"
START = os.environ.get("PRINTER_START") or ""
LOGIN = pathlib.Path("/firmware" if MODEL == "K3M" else "/firmware-" + MODEL.lower()) / START / "rinkhals.login"
APP = "http://printer:8090/api/apps/90-lan-tunnel-k3m"  # on the web page of Rinkhals
POINTS = 8192  # of the path in one message


def read_json(name):
    try:
        return json.loads((RUN / name).read_text())
    except (FileNotFoundError, ValueError):
        return None


class Source:
    """The world file. The printer's container makes a new one when it starts."""

    def __init__(self):
        self.world, self.inode = None, None

    def get(self):
        try:
            inode = (RUN / "world").stat().st_ino
            if inode != self.inode:
                self.world, self.inode = world.attach(RUN / "world"), inode
        except (FileNotFoundError, ValueError, RuntimeError):
            self.world = self.inode = None
        return self.world


source = Source()


class Tunnel:
    """The app of this repo in the printer. Rinkhals' web page switches it, the way its
    owner would do it."""

    def __init__(self):
        self.running = None     # not known
        self.browsers = 0
        self.asked = None       # when, while there is no answer yet
        self.right = None       # start of the printer for which the addresses are right

    async def call(self, method, path="", **values):
        login = "Basic " + base64.b64encode(LOGIN.read_bytes()).decode()
        async with ClientSession(timeout=ClientTimeout(total=60)) as session:
            async with session.request(method, APP + path, json=values or None,
                                       headers={"Authorization": login}) as reply:
                reply.raise_for_status()
                answer = await reply.json()
        if not answer.get("success", True):
            raise ValueError(answer["output"].strip()[-300:])
        return answer

    async def switch(self, on):
        if on:
            await self.set_addresses(await self.call("GET"))
        await self.call("POST", "/action", action="start" if on else "stop")
        await self.look(self.right)
        if on and not self.running:
            raise ValueError("the tunnel does not start")

    async def set_addresses(self, app):
        """Docker can give both containers other addresses at every start. Without
        bind_address, the app finds the printer's own."""
        try:
            printer, server = [socket.gethostbyname(name) for name in ("printer", "server")]
        except socket.gaierror:
            raise ValueError("the container of the printer or of Klipper is not running")
        now = {p["key"]: p["value"] for p in app["properties"]}
        if now["allowed_client"] == server and now["bind_address"] in ("", printer):
            return
        if app["running"]:
            await self.call("POST", "/action", action="stop")
        await self.call("PUT", "/config", bind_address="", allowed_client=server)
        if app["running"]:      # not otherwise: it would stop GoKlipper, maybe in a print
            await self.call("POST", "/action", action="start")

    async def look(self, started):
        self.asked = time.monotonic()
        try:
            app = await self.call("GET")
            if self.right != started:
                try:
                    await self.set_addresses(app)
                except ValueError as e:
                    print("the addresses for the tunnel: %s" % e, flush=True)
                self.right = started
                app = await self.call("GET")
            self.running = app["running"]
        except (ClientError, OSError, asyncio.TimeoutError):
            self.running = None     # the printer is off or still starting
        finally:
            self.asked = None

    def busy(self):
        """Rinkhals is there, but the printer has too much to do for an answer."""
        return self.running is None and self.asked and time.monotonic() - self.asked > 3

    async def watch(self, app):
        """Asks the printer once after its start, then only while somebody looks."""
        async def loop():
            while True:
                printer = read_json("printer.json") or {}
                if printer.get("address") and (self.browsers or self.right != printer["started"]):
                    await self.look(printer["started"])
                elif not printer.get("address"):
                    self.running = None
                await asyncio.sleep(10 if self.running is not None else 3)
        task = asyncio.create_task(loop())
        yield
        task.cancel()


tunnel = Tunnel()


def state():
    now = time.monotonic()
    current = source.get()
    result = dict(world=None, printer=read_json("printer.json"), ace=read_json("ace.json"),
                  mainsail=MAINSAIL_PORT, tunnel=tunnel.running, busy=bool(tunnel.busy()))
    if current:
        result["world"] = world.plain(current)
        for name in "bed", "nozzle":
            heater = result["world"][name]
            heater["off_for"] = round(now - heater["last_on"], 2) if heater["last_on"] else None
    return result


def path_message(current, sent):
    """Points from number `sent` on, with that number in front."""
    head = current.path_head
    if head < sent:
        sent = 0  # a new path
    start = max(sent, head - world.PATH_POINTS + POINTS)
    count = min(head - start, POINTS)
    first = start % world.PATH_POINTS
    parts = [bytes(memoryview(current.path).cast("B")[a * 16:b * 16]) for a, b in (
        (first, min(first + count, world.PATH_POINTS)),
        (0, max(0, first + count - world.PATH_POINTS)))]
    return struct.pack("<I", start) + b"".join(parts), start + count


def same_origin(request):
    """Other web pages must not control the printer through this browser."""
    origin = request.headers.get("Origin", "")
    return origin.split("://")[-1] == request.host


async def command(text):
    request = json.loads(text)
    if request.get("command") == "tunnel":
        await tunnel.switch(bool(request["on"]))
        return '{"ok": true}'
    reader, writer = await asyncio.open_unix_connection(RUN / "control.sock")
    try:
        writer.write(json.dumps(request).encode() + b"\n")
        return (await asyncio.wait_for(reader.readline(), 60)).decode()
    finally:
        writer.close()


async def state_socket(request):
    if not same_origin(request):
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)

    async def send():
        sent, last = 0, None
        while not ws.closed:
            current = state()
            if current != last:
                await ws.send_json(current)
                last = current
            # The last point still moves while the head travels: send it again
            if source.world and source.world.path_head != sent:
                while True:
                    message, sent = path_message(source.world, max(0, sent - 1))
                    await ws.send_bytes(message)
                    if sent >= source.world.path_head:
                        break
            await asyncio.sleep(0.1)

    task = asyncio.create_task(send())
    tunnel.browsers += 1
    try:
        async for message in ws:
            if message.type == WSMsgType.TEXT:
                try:
                    reply = await command(message.data)
                except (ClientError, OSError, ValueError, asyncio.TimeoutError) as e:
                    reply = json.dumps(dict(ok=False, error=str(e) or "no answer"))
                await ws.send_str(json.dumps(dict(reply=json.loads(reply or "{}"))))
    finally:
        tunnel.browsers -= 1
        task.cancel()
    return ws


async def screen_socket(request):
    if not same_origin(request):
        raise web.HTTPForbidden()
    try:
        reader, writer = await asyncio.open_unix_connection(RUN / "screen.sock")
    except OSError:
        raise web.HTTPServiceUnavailable()
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)

    async def send():
        while data := await reader.read(65536):
            await ws.send_bytes(data)
        await ws.close()

    task = asyncio.create_task(send())
    try:
        async for message in ws:
            if message.type == WSMsgType.BINARY:
                writer.write(message.data)
    finally:
        task.cancel()
        writer.close()
    return ws


async def upload(request):
    if not same_origin(request):
        raise web.HTTPForbidden()
    path = RUN / "upload" / uuid.uuid4().hex
    path.parent.mkdir(exist_ok=True)
    try:
        with open(path, "wb") as f:
            async for data in request.content.iter_chunked(1 << 16):
                f.write(data)
    except BaseException:       # also when the browser has gone
        path.unlink()
        raise
    return web.json_response(path.name)


async def index(request):
    return web.FileResponse(WEB / "index.html")


def main():
    app = web.Application()
    app.cleanup_ctx.append(tunnel.watch)
    app.add_routes([web.get("/", index), web.get("/state", state_socket),
                    web.get("/screen", screen_socket),
                    web.put("/upload", upload), web.static("/", WEB)])
    web.run_app(app, port=int(sys.argv[1]) if len(sys.argv) > 1 else 8090, access_log=None)


if __name__ == "__main__":
    main()
