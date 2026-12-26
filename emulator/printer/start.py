#!/usr/bin/env python3
"""The emulated printer: its computer in QEMU, its two MCU boards next to it.

At the first start it gets Rinkhals and the app of this repo, both from an
emulated USB stick, as on a real printer. In /run/k3m are:
  world         what the hardware does, see emulator/mcu/world.h
  printer.json  what the printer's computer does
  ace.json      what the filament box does
  screen.sock   its screen, VNC
  control.sock  commands, one JSON object per line, see Printer.command()
"""
import asyncio
import ipaddress
import json
import os
import pathlib
import signal
import struct
import subprocess
import threading
import time

import ace
import dhcp
import firmware
import world

FILES = pathlib.Path("/firmware")        # made by firmware.py
STATE = pathlib.Path("/state")           # what this printer has stored
RUN = pathlib.Path("/run/k3m")
HERE = pathlib.Path(__file__).parent
MAC = "00:0e:c6:4b:33:4d"                # of the network adapter


def sh(*args):
    return subprocess.run([str(a) for a in args], check=True, text=True, stdout=subprocess.PIPE).stdout


def log(text):
    print("emulator:", text, flush=True)


def boot_loader(disk):
    """Gets the kernel, the device tree and the kernel's arguments from the eMMC, as
    the printer's boot loader does. It adds the partitions, which have no table."""
    start, image = firmware.offset("boot_a"), RUN / "boot.img"
    sh("qemu-img", "dd", "-f", "qcow2", "-O", "raw", "bs=1M", "count=10",
       "if=%s" % disk, "of=%s" % image)
    image.write_bytes(image.read_bytes()[start:])
    for name in "kernel", "fdt":
        position, size = (int(sh("fdtget", "-t", "u", image, "/images/" + name, "data-" + what))
                          for what in ("position", "size"))
        (RUN / name).write_bytes(image.read_bytes()[position:position + size])
    return "%s blkdevparts=%s" % (sh("fdtget", RUN / "fdt", "/chosen", "bootargs").strip(),
                                  firmware.blkdevparts())


class Qmp:
    """QEMU's control connection."""

    def __init__(self, on_event):
        self.on_event, self.replies = on_event, asyncio.Queue()
        self.lock = asyncio.Lock()

    async def connect(self, path):
        while True:
            try:
                self.reader, self.writer = await asyncio.open_unix_connection(path)
                break
            except (FileNotFoundError, ConnectionRefusedError):
                await asyncio.sleep(0.1)
        await self.reader.readline()
        self.task = asyncio.create_task(self.read())
        await self.call("qmp_capabilities")

    async def read(self):
        while line := await self.reader.readline():
            message = json.loads(line)
            if "event" in message:
                self.on_event(message["event"], message.get("data", {}))
            else:
                self.replies.put_nowait(message)
        self.replies.put_nowait(dict(error=dict(desc="QEMU has ended")))

    async def call(self, command, **arguments):
        async with self.lock:
            self.writer.write(json.dumps(dict(execute=command, arguments=arguments)).encode()
                              + b"\n")
            reply = await asyncio.wait_for(self.replies.get(), 30)
        if "error" in reply:
            raise RuntimeError("%s: %s" % (command, reply["error"]["desc"]))
        return reply["return"]


class Printer:
    def __init__(self):
        self.status = dict(power=False, booted=False, address=None, cable=True, stick=None,
                           backlight=0, buzzer=0, installed=[], started=None)
        self.signals = asyncio.Queue()   # "beep" (a long one), "reboot", "power"
        self.booted = asyncio.Event()

    def update(self, **changes):
        self.status.update(changes)
        part = RUN / "printer.json.part"
        part.write_text(json.dumps(self.status))
        part.rename(RUN / "printer.json")

    # Network: the container's address goes to the printer

    def setup_network(self):
        info, = json.loads(sh("ip", "-j", "addr", "show", "dev", "eth0"))
        address = next(a for a in info["addr_info"] if a["family"] == "inet")
        interface = ipaddress.ip_interface("%s/%d" % (address["local"], address["prefixlen"]))
        routes = json.loads(sh("ip", "-j", "route", "show", "default") or "[]")
        gateway = routes[0]["gateway"] if routes else None
        for command in ("ip link add br0 type bridge forward_delay 0",
                        "ip tuntap add tap0 mode tap",
                        "ip addr flush dev eth0",
                        "ip link set eth0 master br0", "ip link set tap0 master br0",
                        "ip link set tap0 up", "ip link set br0 up"):
            sh(*command.split())
        threading.Thread(target=dhcp.serve, args=("br0", interface, gateway, self.asked),
                         daemon=True).start()
        self.address = interface

    def asked(self):
        if not self.status["address"]:
            log("the printer has asked for its address, it gets %s" % self.address)
            self.update(address=str(self.address.ip))

    # Power

    async def start_boards(self):
        (RUN / "world").unlink(missing_ok=True)
        self.boards = subprocess.Popen(
            [HERE / "mcu", FILES / "mcu.bin", RUN / "world",
             RUN / "main.sock", RUN / "nozzle.sock"])
        for _ in range(100):
            await asyncio.sleep(0.1)
            try:
                return world.attach(RUN / "world")
            except (FileNotFoundError, ValueError, RuntimeError):
                pass  # not written yet
        raise SystemExit("the MCU emulator does not start")

    async def show_ace(self):
        """Tells the viewer, and passes on what goes wrong in the box."""
        run = asyncio.create_task(self.ace.run())
        part = RUN / "ace.json.part"
        while not run.done():
            part.write_text(json.dumps(dict(self.ace.box.view(), plugged=self.ace.plugged,
                                            on_bus=self.ace.on_bus)))
            part.rename(RUN / "ace.json")
            await asyncio.sleep(0.2)
        run.result()

    async def power_on(self):
        for name in "main.sock", "nozzle.sock", "screen.sock", "qmp.sock", "ace.sock":
            (RUN / name).unlink(missing_ok=True)
        disk = STATE / "emmc.qcow2"
        if not disk.exists():
            sh("qemu-img", "create", "-q", "-f", "qcow2", "-F", "raw",
               "-b", FILES / "emmc.img", disk)
        arguments = await asyncio.to_thread(boot_loader, disk)
        self.booted.clear()
        self.rebooting = False
        self.qemu = await asyncio.create_subprocess_exec(
            "qemu-system-arm", "-nodefaults", "-display", "none",
            # One core and 256 MB, see qemu/k3m.c. Without a limit, QEMU takes up to
            # 1 GB for translated code
            "-M", "k3m", "-accel", "tcg,tb-size=96",
            # Each start goes through the boot loader
            "-action", "reboot=shutdown",
            "-kernel", RUN / "kernel", "-dtb", RUN / "fdt", "-append", arguments,
            "-qmp", "unix:%s,server,nowait" % (RUN / "qmp.sock"),
            "-drive", "if=sd,format=qcow2,discard=unmap,file=%s" % disk,
            # Bluetooth is on the second port, and nothing on the third
            "-chardev", "socket,id=nozzle,server=on,wait=off,path=%s" % (RUN / "nozzle.sock"),
            "-chardev", "socket,id=main,server=on,wait=off,path=%s" % (RUN / "main.sock"),
            "-serial", "chardev:nozzle", "-serial", "null", "-serial", "null",
            "-serial", "chardev:main",
            "-vnc", "unix:%s" % (RUN / "screen.sock"),
            "-netdev", "tap,id=net0,ifname=tap0,script=no,downscript=no",
            "-device", "usb-net,netdev=net0,mac=%s" % MAC,
            "-chardev", "socket,id=ace,server=on,wait=off,path=%s" % (RUN / "ace.sock"),
            "-device", "usb-redir,chardev=ace",
            *os.environ.get("EMULATOR_QEMU_ARGS", "").split(),  # for a look inside
            stdin=subprocess.DEVNULL)
        self.qmp = Qmp(self.on_event)
        await asyncio.wait_for(self.qmp.connect(RUN / "qmp.sock"), 30)
        self.received = self.world.mcu[0].rx_bytes
        self.update(power=True, booted=False, address=None, stick=None, buzzer=0,
                    started=time.time())

    async def power_cycle(self):
        """Computer and MCUs lose power, unlike with a reboot."""
        self.booted.clear()
        self.signals.put_nowait("power")
        self.update(power=False, booted=False, backlight=0, buzzer=0)
        self.qemu.kill()
        await self.qemu.wait()
        self.boards.send_signal(signal.SIGUSR1)
        await asyncio.sleep(1)
        await self.power_on()

    def on_event(self, event, data):
        if event == "SHUTDOWN" and data["reason"] == "guest-reset":
            self.rebooting = True

    async def watch(self):
        """Starts the computer again when it wants that, and looks at its outputs."""
        beep = None
        while True:
            await asyncio.sleep(0.2)
            if not self.status["power"]:
                continue
            if self.qemu.returncode is not None:
                if not self.rebooting:
                    raise SystemExit("QEMU has ended")
                log("the printer reboots")
                self.booted.clear()
                self.signals.put_nowait("reboot")
                await self.power_on()
            try:
                pulses = [await self.qmp.call("qom-get", path="/machine/pwm", property=name)
                          for name in ("period0", "period1", "duty1")]
            except (OSError, RuntimeError):
                continue  # it is ending
            state = dict(buzzer=round(1e9 / pulses[0]) if pulses[0] else 0,
                         backlight=round(255 * pulses[2] / pulses[1]) if pulses[1] else 0)
            if state["buzzer"]:
                beep = beep or time.time()
            elif beep:
                if time.time() - beep > 0.3:
                    self.signals.put_nowait("beep")
                beep = None
            # Its programs have started when they talk to the MCU
            if not self.booted.is_set() and self.world.mcu[0].rx_bytes - self.received > 2000:
                log("the printer has started")
                self.booted.set()
                state["booted"] = True
            if any(self.status[name] != value for name, value in state.items()):
                self.update(**state)

    # USB stick

    async def plug_stick(self, package):
        """A FAT stick with an update package in the folder the printer looks in.

        It has a partition table like one from a shop. Without it the printer finds
        two sticks, and the second one deletes what the first one is installing.
        """
        image, first, sectors = STATE / "stick.img", 2048, 1 << 20
        image.unlink(missing_ok=True)
        with open(image, "wb") as f:
            f.truncate(sectors * 512)
            f.seek(0x1be)
            f.write(struct.pack("<B3sB3sII", 0, b"\xfe\xff\xff", 0x0c, b"\xfe\xff\xff",
                                first, sectors - first))
            f.seek(0x1fe)
            f.write(b"\x55\xaa")
        partition = "%s@@%d" % (image, first * 512)
        sh("mformat", "-i", partition, "-F", "-v", "K3M", "-T", sectors - first,
           "-h", 64, "-s", 32, "-H", first, "::")
        sh("mmd", "-i", partition, "::aGVscF9zb3Nf")
        sh("mcopy", "-i", partition, package, "::aGVscF9zb3Nf/update.swu")
        await self.qmp.call("blockdev-add", driver="raw", **{"node-name": "stick"},
                            file=dict(driver="file", filename=str(image)))
        await self.qmp.call("device_add", driver="usb-storage", id="stick", drive="stick",
                            removable=True)
        self.update(stick=package.name)

    async def pull_stick(self):
        await self.qmp.call("device_del", id="stick")
        await asyncio.sleep(1)
        await self.qmp.call("blockdev-del", **{"node-name": "stick"})
        self.update(stick=None)

    async def install(self):
        """What is missing on a new printer, one after the other."""
        done = STATE / "installed.json"
        installed = json.loads(done.read_text()) if done.exists() else []
        self.update(installed=installed)
        # Every installation begins with a long beep. The one of Rinkhals ends with
        # a tune and a reboot, the one of an app with a second long beep.
        for name, package, end in (("rinkhals", FILES / "rinkhals.swu", "reboot"),
                                   ("lan-tunnel-k3m", HERE / "app.swu", "beep")):
            while name not in installed:
                await self.booted.wait()
                await asyncio.sleep(30)  # as a person would: when the screen is there
                log("installing %s from a USB stick" % name)
                while not self.signals.empty():
                    self.signals.get_nowait()
                await self.plug_stick(package)
                heard = [await self.signals.get()]
                while heard[-1] == "beep" and (end == "reboot" or len(heard) < 2):
                    heard.append(await self.signals.get())
                if len(heard) < 2 or heard[-1] != end:
                    log("this did not work, trying again")
                    if self.status["stick"]:
                        await self.pull_stick()
                    continue
                if end == "beep":  # after a reboot, QEMU starts without the stick
                    await self.pull_stick()
                installed.append(name)
                done.write_text(json.dumps(installed))
                self.update(installed=installed)
        log("everything is installed")

    # Commands from the viewer and the tests

    async def command(self, name, **arguments):
        if name == "power_cycle":
            await self.power_cycle()
        elif name == "cable":
            on = bool(arguments["on"])
            sh("ip", "link", "set", "tap0", *(["master", "br0"] if on else ["nomaster"]))
            self.update(cable=on)
        elif name == "ace":
            self.ace.plugged = bool(arguments["plugged"])
        elif name == "load":
            self.ace.box.load(arguments["index"])
        elif name == "slot":
            slot = self.ace.box.slots[int(arguments["index"])]
            slot.empty = bool(arguments.get("empty", slot.empty))
            slot.kind = str(arguments.get("type", slot.kind))
            slot.color = [int(c) & 255 for c in arguments.get("color", slot.color)][:3]
        else:
            raise ValueError("unknown command %s" % name)

    async def serve(self, reader, writer):
        while line := await reader.readline():
            try:
                request = json.loads(line)
                await self.command(request.pop("command"), **request)
                reply = dict(ok=True)
            except Exception as e:  # the answer for whoever asked
                reply = dict(ok=False, error=str(e))
            writer.write(json.dumps(reply).encode() + b"\n")
        writer.close()

    async def run(self):
        RUN.mkdir(parents=True, exist_ok=True)
        STATE.mkdir(parents=True, exist_ok=True)
        self.setup_network()
        self.world = await self.start_boards()
        self.ace = ace.UsbDevice(ace.Box(self.world), RUN / "ace.sock", log)
        (RUN / "control.sock").unlink(missing_ok=True)
        await asyncio.start_unix_server(self.serve, RUN / "control.sock")
        await self.power_on()
        tasks = [asyncio.create_task(job) for job in
                 (self.watch(), self.install(), self.show_ace())]
        while True:
            await asyncio.sleep(1)
            for task in tasks:
                if task.done():
                    task.result()  # shows what went wrong
            if self.boards.poll() is not None:
                raise SystemExit("the MCU emulator has ended")


if __name__ == "__main__":
    asyncio.run(Printer().run())
