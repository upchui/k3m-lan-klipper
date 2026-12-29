"""Runs the real stack against a simulated printer, for the tests.

Every Stack is its own Compose project with its own subnet, so several can run
at the same time. Nothing here talks to a real printer.
"""
import hashlib
import io
import json
import os
import pathlib
import struct
import subprocess
import tarfile
import tempfile
import time
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
# First two numbers of the subnets that the tests use
NET = os.environ.get("K3M_TEST_NET", "172.31")

SIM = "k3m-lan-klipper/sim:" + os.environ.get("IMAGE_TAG", "latest")

# Runs inside the Klipper container: one request to Klipper's API socket
API = r"""
import json, socket, sys
s = socket.socket(socket.AF_UNIX)
s.settimeout(float(sys.argv[2]))
s.connect("/opt/printer_data/run/klippy.sock")
s.sendall(sys.argv[1].encode() + b"\x03")
data = b""
while b"\x03" not in data:
    chunk = s.recv(65536)
    if not chunk:
        sys.exit("closed")
    data += chunk
sys.stdout.buffer.write(data.split(b"\x03")[0])
"""


def run(*args, check=True, **kwargs):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, **kwargs)
    if check and result.returncode:
        raise RuntimeError("%s\nexit code %d\n%s" % (
            " ".join(args)[:300], result.returncode, result.stdout[-3000:]))
    return result.stdout


def tar(files):
    """{name: content} as a .tar.gz"""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(content), 0o755
            archive.addfile(info, io.BytesIO(content))
    return data.getvalue()


# The password for the packages of the Kobra 3 Max, from Rinkhals' tools.sh
SWU_PASSWORD = b"4DKXtEGStWHpPgZm8Xna9qluzAI8VJzpOsEIgd8brTLiXs8fLSu3vRx8o7fMf4h6"


def swu(files):
    """A package as the printer knows it: a .tar.gz in a ZIP file with the old kind of encryption, which
    Python can read but not write."""
    keys, table = [0x12345678, 0x23456789, 0x34567890], [_crc_entry(i) for i in range(256)]

    def update(byte):
        keys[0] = keys[0] >> 8 ^ table[(keys[0] ^ byte) & 255]
        keys[1] = ((keys[1] + (keys[0] & 255)) * 134775813 + 1) & 0xffffffff
        keys[2] = keys[2] >> 8 ^ table[(keys[2] ^ keys[1] >> 24) & 255]

    def encrypt(data):
        out = bytearray()
        for byte in data:
            k = keys[2] | 2
            out.append(byte ^ (k * (k ^ 1) >> 8 & 255))
            update(byte)
        return bytes(out)
    for byte in SWU_PASSWORD:
        update(byte)
    name, content = b"update_swu/setup.tar.gz", tar(files)
    crc = zlib.crc32(content)
    data = encrypt(bytes(11) + bytes([crc >> 24])) + encrypt(content)
    fields = struct.pack("<HHHHHIIIHH", 20, 1, 0, 0, 0x21, crc, len(data), len(content), len(name), 0)
    local = b"PK\3\4" + fields + name + data
    central = b"PK\1\2" + struct.pack("<H", 20) + fields + struct.pack("<HHHII", 0, 0, 0, 0, 0) + name
    return local + central + b"PK\5\6" + struct.pack("<HHHHIIH", 0, 0, 1, 1, len(central), len(local), 0)


def _crc_entry(value):
    for _ in range(8):
        value = value >> 1 ^ (0xedb88320 if value & 1 else 0)
    return value


class Printer:
    """The simulated printer alone, without starting the app."""

    def __init__(self, name, *docker_args, **env):
        self.name = "k3mtest-" + name
        self.remove()
        env = [a for k, v in env.items() for a in ("-e", "%s=%s" % (k, v))]
        run("docker", "run", "-d", "--name", self.name, "--cap-add", "NET_ADMIN",
            "--cap-add", "SYS_NICE", "--tmpfs", "/sys/class/tty",
            "--security-opt", "apparmor=unconfined", *env, *docker_args, SIM)
        # Up when GoKlipper has the MCU ports
        for _ in range(100):
            if "gklib" in run("docker", "exec", self.name, "ls", "/tmp"):
                return
            time.sleep(0.1)
        raise RuntimeError("the simulated printer does not start")

    def sh(self, script, check=True):
        """Run a script with the printer's shell and only its commands."""
        return run("docker", "exec", self.name, "/printer/bin/sh", "-c",
                   "export PATH=/printer/bin\n" + script, check=check)

    def background(self, script):
        run("docker", "exec", "-d", self.name, "/printer/bin/sh", "-c",
            "export PATH=/printer/bin\n" + script)
        time.sleep(0.3)

    def changed_files(self):
        return sorted(run("docker", "diff", self.name).split("\n"))

    def remove(self):
        run("docker", "rm", "-f", self.name, check=False)


class Stack:
    def __init__(self, name, subnet, **env):
        self.project = "k3mtest-" + name
        self.printer_ip = "%s.%d.10" % (NET, subnet)
        settings = dict(PRINTER_IP=self.printer_ip, SERVER_IP="%s.%d.11" % (NET, subnet),
                        SUBNET="%s.%d.0/24" % (NET, subnet),
                        WEB_BIND="127.0.0.1", WEB_PORT=0,
                        TRUSTED_CLIENTS="%s.%d.0/24" % (NET, subnet),
                        ACE_TUNNEL=0, START_APP=1)
        settings.update(env)
        self.env_file = tempfile.NamedTemporaryFile("w", suffix=".env")
        self.configure(**settings)

    def configure(self, **settings):
        self.settings = dict(getattr(self, "settings", {}), **settings)
        self.env_file.seek(0)
        self.env_file.truncate()
        self.env_file.writelines("%s=%s\n" % i for i in self.settings.items())
        self.env_file.flush()

    def compose(self, *args, **kwargs):
        return run("docker", "compose", "--progress", "quiet",
                   "-p", self.project,
                   "--env-file", str(ROOT / "versions.env"),
                   "--env-file", self.env_file.name,
                   "-f", str(ROOT / "docker/stack.yaml"),
                   "-f", str(ROOT / "tests/compose.yaml"), *args, **kwargs)

    def up(self, *services):
        self.down()
        self.compose("up", "-d", "--no-build", "--pull", "never",
                     *(services or ("printer", "klipper", "servernet")))

    def down(self):
        self.compose("down", "-v", "-t", "1")

    def lists(self, firmwares, releases):
        """What Anycubic and Rinkhals have released, in this test: {version: package}, {version: (firmwares, package)}.
        For docker/klipper/setup/versions.py and packages.py, from a web server in the container."""
        host = "raw.githubusercontent.com/rinkhals-community/"
        files = {host + "Rinkhals.Firmwares/refs/heads/main/manifests-anycubic/manifest-k3m.json": {"firmwares": [
            {"version": version, "changes": "better", "md5": hashlib.md5(package).hexdigest(), "supported_models": ["K3M"],
             "url": "https://cdn.cloud-universe.anycubic.com/%s.swu" % version} for version, package in firmwares.items()]}}
        files["api.github.com/repos/rinkhals-community/Rinkhals/releases"] = [
            {"tag_name": tag, "draft": False, "prerelease": tag.endswith("test"), "body": "new", "assets": [
                {"name": "update-k3m.swu", "size": len(package), "digest": "sha256:" + hashlib.sha256(package).hexdigest(),
                 "browser_download_url": "https://github.com/%s.swu" % tag}]} for tag, (_, package) in releases.items()]
        for tag, (supported, package) in releases.items():
            files[host + "Rinkhals/%s/files/3-rinkhals/manifest.json" % tag] = {"supported_models": {"K3M": supported}}
            files["github.com/%s.swu" % tag] = package
        for version, package in firmwares.items():
            files["cdn.cloud-universe.anycubic.com/%s.swu" % version] = package
        self.put_files("klipper", "/tmp/lists", {name: content if isinstance(content, bytes) else json.dumps(
            content).encode() for name, content in files.items()})
        self.exec("klipper", "sh", "-c", "pgrep -f 'http.server.* 18099' > /dev/null 2>&1 ||"
                                         " python -m http.server -b 127.0.0.1 -d /tmp/lists 18099 > /dev/null 2>&1 &")

    def put_files(self, service, folder, files):
        """{name: content} into a container"""
        subprocess.run(["docker", "exec", "-i", "%s-%s-1" % (self.project, service), "sh", "-c",
                        "mkdir -p %s && tar -xzf - -C %s" % (folder, folder)], input=tar(files), check=True)

    def restart_klipper(self):
        """The container. servernet lives in its network, so it has to follow."""
        self.compose("stop", "-t", "1", "servernet")
        self.compose("restart", "klipper")
        self.compose("start", "servernet")

    def exec(self, service, *args, **kwargs):
        return run("docker", "exec",
                   "%s-%s-1" % (self.project, service), *args, **kwargs)

    def printer(self, script, **kwargs):
        """Run a script in the simulated printer, with the printer's shell and
        only the commands that the printer has."""
        return self.exec("printer", "/printer/bin/sh", "-c",
                         "export PATH=/printer/bin\n" + script, **kwargs)

    # Klipper

    def api(self, method, timeout=60, **params):
        request = json.dumps(dict(id=1, method=method, params=params))
        reply = json.loads(self.exec("klipper", "python", "-c", API,
                                     request, str(timeout)))
        if "error" in reply:
            raise RuntimeError(reply["error"]["message"])
        return reply["result"]

    def gcode(self, script, timeout=120):
        return self.api("gcode/script", timeout, script=script)

    def query(self, name):
        return self.api("objects/query", objects={name: None})["status"][name]

    def info(self):
        try:
            return self.api("info", 5)
        except RuntimeError as e:  # Klipper is restarting
            return dict(state="unreachable", state_message=str(e))

    def wait_state(self, *states, timeout=60, stays=0):
        """Returns the seconds until Klipper reached one of the states, and was
        still there after "stays" seconds."""
        start = since = time.monotonic()
        while True:
            info = self.info()
            if info["state"] not in states:
                since = time.monotonic()
            elif time.monotonic() - since >= stays:
                return time.monotonic() - start
            if time.monotonic() - start > timeout:
                raise RuntimeError("Klipper is not %s after %d s but %s: %s" % (
                    "/".join(states), timeout, info["state"],
                    info["state_message"]))
            time.sleep(0.25)

    def wait_line(self, timeout=30):
        """Wait until the server end of the main MCU's line is connected."""
        start = time.monotonic()
        while "mcu" not in self.exec("klipper", "ls", "/run/k3m").split():
            if time.monotonic() - start > timeout:
                raise RuntimeError("no connection to the printer")
            time.sleep(0.1)

    def firmware_restart(self, timeout=30):
        """As a user would: press it again if it did not work. Returns how
        often it took."""
        for count in 1, 2, 3:
            self.gcode("FIRMWARE_RESTART")
            time.sleep(1)
            self.wait_state("ready", "error", "shutdown", timeout=timeout)
            if self.info()["state"] == "ready":
                return count
        raise RuntimeError("not ready after 3 restarts: "
                           + self.info()["state_message"])

    def klippy_log(self):
        return self.exec("klipper", "cat", "/opt/printer_data/logs/klippy.log")

    # The simulated MCUs

    def mcu(self, name="mcu"):
        """State of the simulated chip: heater, temp, last_on, shutdown."""
        text = self.exec("printer", "cat", "/tmp/%s.state" % name)
        return {k: float(v) for k, v in
                (item.split("=") for item in text.strip("\0\n ").split("\n")[0].split())}

    # The network

    def netem(self, spec):
        """Apply a tc netem rule to both directions, or None to remove it."""
        for service in "printer", "servernet":
            self.exec(service, "tc", "qdisc", "del", "dev", "eth0", "root",
                      check=False)
            if spec:
                self.exec(service, "tc", "qdisc", "add", "dev", "eth0", "root",
                          "netem", "limit", "10000", *spec.split())
