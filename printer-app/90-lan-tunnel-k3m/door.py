#!/usr/bin/env python3
"""Lets only the server through that has the key of this installation.

An IP address alone proves little: another device can take it, and every program on the
server has the same one. The page "Setup" makes a key, and only the printer and the
container of Klipper have it. Both prove that they know it, without sending it:

  printer -> server   MAGIC, 32 random bytes
  server -> printer   32 random bytes, HMAC of both and of the port
  printer -> server   HMAC of the same, for the other direction

After that, socat takes over the connection, so the data does not pass through here. It is
neither encrypted nor signed: who can change the traffic between both is not kept out.

On the printer, socat runs this for each connection, with K3M_KEY (a file) and K3M_TARGET.
On the server, tunnel.sh runs "door.py HOST PORT KEY_FILE TARGET", and the program for the
screen uses reply().
"""
import hashlib
import hmac
import os
import socket
import sys

MAGIC = b"K3M1"
HELLO = len(MAGIC) + 32
REPLY = 64
PROOF = 32
SECONDS = 5     # for each answer of the server
# For each answer of the printer. Right after power-on it needs long to start Python, and
# giving up too early would make it start the next one
PATIENCE = 30


def read_key(path):
    """None if there is no key: then only the address counts."""
    try:
        with open(path) as file:
            key = bytes.fromhex(file.read())
    except FileNotFoundError:
        return None
    if len(key) != 32:
        raise ValueError("%s is damaged" % path)
    return key


def proof(key, side, port, hello, number):
    return hmac.new(key, b"%s %d " % (side, port) + hello + number, hashlib.sha256).digest()


def reply(key, port, hello):
    """What the server answers, and what the printer has to say then."""
    if not hello.startswith(MAGIC):
        raise ConnectionError("the printer does not ask for the key, install the app again on the page \"Setup\"")
    number = os.urandom(32)
    return number + proof(key, b"server", port, hello, number), proof(key, b"printer", port, hello, number)


def read(line, size):
    data = b""
    while len(data) < size:
        part = line.recv(size - len(data))
        if not part:
            raise ConnectionError("the other side has closed the connection")
        data += part
    return data


def printer():
    line = socket.socket(fileno=os.dup(0))
    line.settimeout(SECONDS)
    port = line.getsockname()[1]
    try:
        key = read_key(os.environ["K3M_KEY"])
        if not key:
            raise ConnectionError("the key is gone")
        hello = MAGIC + os.urandom(32)
        line.sendall(hello)
        answer = read(line, REPLY)
        number = answer[:32]
        if not hmac.compare_digest(answer[32:], proof(key, b"server", port, hello, number)):
            raise ConnectionError("wrong key")
        line.sendall(proof(key, b"printer", port, hello, number))
    except (OSError, ValueError) as error:
        sys.exit("door: port %d, refused %s: %s" % (port, line.getpeername()[0], error))
    line.settimeout(None)
    line.close()
    target = os.environ["K3M_TARGET"]
    if target.startswith("EXEC:"):
        command = target[5:].split(",")[0].split()
    else:
        command = ["socat", "-d", "STDIO", target]
    os.execvp(command[0], command)


def connect(host, port, path):
    """From the server to a port of the printer. Without a key at PATH, nothing is asked or proved."""
    key = read_key(path)
    line = socket.create_connection((host, port), SECONDS)
    try:
        # As in tunnel.sh
        for level, option, value in (
                (socket.IPPROTO_TCP, socket.TCP_NODELAY, 1), (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),
                (socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 5), (socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 1),
                (socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3), (socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 8000)):
            line.setsockopt(level, option, value)
        line.settimeout(PATIENCE)
        if key:
            answer, expected = reply(key, port, read(line, HELLO))
            line.sendall(answer)
            try:
                known = hmac.compare_digest(read(line, PROOF), expected)
            except ConnectionError:
                known = False       # it does not know this key, and hangs up
            if not known:
                raise PermissionError("this is not the printer that was set up")
    except BaseException:
        line.close()
        raise
    line.settimeout(None)
    return line


def server(host, port, path, target):
    try:
        line = connect(host, int(port), path)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    os.set_inheritable(line.fileno(), True)
    os.execvp("socat", ["socat", "FD:%d" % line.fileno(), target])


if __name__ == "__main__":
    server(*sys.argv[1:]) if len(sys.argv) > 1 else printer()
