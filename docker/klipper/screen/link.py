"""JSON messages that end with the byte 3: Klipper's and GoKlipper's API."""
import asyncio
import hmac
import json
import pathlib
import socket
import sys

sys.path.append("/opt/setup/app")
import door    # noqa: E402

END = b"\x03"
KEY = "/opt/printer_data/run/tunnel.key"       # as in tunnel.sh
# The printer that is there is not one for this server, see model.py. Then nothing is sent to it
REFUSED = pathlib.Path("/run/k3m/message")


def refuse_greeting(data):
    """The printer asks for a key first, see door.py. What it sends then is not JSON"""
    if data.startswith(door.MAGIC):
        raise ConnectionError("the printer asks for a key, and this server has none")


class Link:
    """Sends requests and messages, and gives everything else to receive()."""

    def __init__(self, reader, writer, receive):
        self.reader, self.writer, self.receive = reader, writer, receive
        self.waiting, self.number = {}, 0

    async def read(self):
        data = b""
        while chunk := await self.reader.read(1 << 16):
            data += chunk
            refuse_greeting(data)
            *messages, data = data.split(END)
            for message in map(json.loads, messages):
                future = self.waiting.pop(message.get("id"), None) if "method" not in message else None
                if not future:
                    self.receive(message)
                elif not future.done():
                    future.set_result(message)
                    # Who waits for it goes first: the next message may be a change of what it says
                    await asyncio.sleep(0)

    def send(self, message):
        self.writer.write(json.dumps(message, ensure_ascii=False).encode() + END)

    async def call(self, method, params=None):
        """Returns the whole answer, with "result" or "error"."""
        self.number += 1
        future = self.waiting[self.number] = asyncio.get_running_loop().create_future()
        self.send({"id": self.number, "method": method, "params": params or {}})
        return await future

    def close(self):
        self.writer.close()
        for future in self.waiting.values():
            if not future.done():
                future.set_exception(ConnectionError("the connection has ended"))
        self.waiting.clear()


async def connect(address, port):
    """To the printer. As in tunnel.sh: one that is gone is noticed after 8 seconds."""
    if REFUSED.exists():
        raise ConnectionError("this printer is not used, see the message in Mainsail")
    async with asyncio.timeout(5):
        reader, writer = await asyncio.open_connection(address, port, limit=1 << 20)
    line = writer.get_extra_info("socket")
    for level, option, value in (
            (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1), (socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 5),
            (socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 1), (socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3),
            (socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 8000)):
        line.setsockopt(level, option, value)
    try:
        if key := door.read_key(KEY):
            async with asyncio.timeout(door.PATIENCE):
                answer, expected = door.reply(key, port, await reader.readexactly(door.HELLO))
                writer.write(answer)
                if not hmac.compare_digest(await reader.readexactly(door.PROOF), expected):
                    raise ConnectionError("this is not the printer that was set up")
    except asyncio.IncompleteReadError:
        writer.close()
        raise ConnectionError("the printer refuses the connection") from None
    except BaseException:
        writer.close()
        raise
    return reader, writer
