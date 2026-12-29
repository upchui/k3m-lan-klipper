"""Runs commands on the printer over SSH."""
import asyncio
import contextlib
import os
import pathlib

HERE = pathlib.Path(__file__).parent
# The printer's key is accepted at the first connection and must stay the same after that
KNOWN_HOSTS = pathlib.Path("/opt/printer_data/config/.printer_known_hosts")
# The one that every printer has with Rinkhals, until its owner changes it. It is public
DEFAULT_PASSWORD = "rockchip"
OPTIONS = ("-F", "none", "-T", "-o", "UserKnownHostsFile=%s" % KNOWN_HOSTS,
           "-o", "StrictHostKeyChecking=accept-new", "-o", "HashKnownHosts=no",
           "-o", "PreferredAuthentications=password,keyboard-interactive",
           "-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1",
           "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=6")
# What ssh says, and the page's word for it
REASONS = (("Permission denied", "password"), ("Host key verification failed", "hostkey"),
           ("Connection refused", "refused"), ("Could not resolve", "unreachable"),
           ("timed out", "unreachable"), ("No route to host", "unreachable"),
           ("Network is unreachable", "unreachable"))


class SetupError(Exception):
    """The page has a text for each code."""
    def __init__(self, code, detail=""):
        super().__init__(code, detail)
        self.code, self.detail = code, detail


class Printer:
    def __init__(self, host, port, user, password):
        """Without a password, the default is tried."""
        self.host, self.port, self.user = host, port, user
        self.password, self.default = password or DEFAULT_PASSWORD, not password

    async def run(self, command, data, heard=lambda name, value: None, timeout=300):
        """Gives data to the command, and each line NAME=VALUE that comes back to heard()."""
        process = await asyncio.create_subprocess_exec(
            "ssh", *OPTIONS, "-p", str(self.port), "-l", self.user, "--", self.host, command,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={"PATH": os.environ["PATH"], "SSH_ASKPASS": str(HERE / "askpass.sh"),
                 "SSH_ASKPASS_REQUIRE": "force", "K3M_PASSWORD": self.password})

        async def send():
            with contextlib.suppress(ConnectionError):  # the command has ended before
                process.stdin.write(data)
                await process.stdin.drain()
            process.stdin.close()

        async def listen():
            async for line in process.stdout:
                name, equals, value = line.decode(errors="replace").rstrip("\n").partition("=")
                if equals:
                    heard(name, value)
        try:
            async with asyncio.timeout(timeout):
                _, _, errors = await asyncio.gather(send(), listen(), process.stderr.read())
                code = await process.wait()
        except TimeoutError:
            raise SetupError("timeout") from None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if code == 255:
            errors = errors.decode(errors="replace").strip()
            reason = next((word for text, word in REASONS if text in errors), "ssh")
            if reason == "password" and self.default:
                raise SetupError("default_password")
            raise SetupError(reason, errors.split("\n")[-1])
        return code
