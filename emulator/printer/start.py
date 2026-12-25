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
import pathlib
import re
import signal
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

# As on the printer, except for the partitions, which its boot loader knows
KERNEL_ARGS = ("console=ttyFIQ0 rootwait root=/dev/mmcblk0p8 rootfstype=squashfs"
               " blkdevparts=%s mac80211_hwsim.radios=1"
               " gpio_mockup.gpio_mockup_ranges=0,160" % firmware.blkdevparts())


def sh(*args):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE).stdout


def log(text):
    print("emulator:", text, flush=True)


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
        self.status = dict(power=False, booted=False, cable=True, stick=None,
                           backlight=200, buzzer=0, installed=[], started=None)
        self.resets = asyncio.Queue()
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
        threading.Thread(target=dhcp.serve, args=("br0", interface, gateway),
                         daemon=True).start()
        log("the printer gets the address %s" % interface)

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
        self.booted.clear()
        self.qemu = await asyncio.create_subprocess_exec(
            "qemu-system-arm", "-nodefaults", "-display", "none",
            # One slow core and 256 MB, like the RV1106
            "-M", "virt,highmem=off", "-cpu", "cortex-a7", "-smp", "1", "-m", "256",
            # Without a limit, QEMU takes up to 1 GB for translated code
            "-accel", "tcg,tb-size=96",
            "-kernel", HERE / "zImage", "-append", KERNEL_ARGS,
            "-chardev", "stdio,id=console,signal=off", "-serial", "chardev:console",
            "-qmp", "unix:%s,server,nowait" % (RUN / "qmp.sock"),
            "-drive", "if=none,id=emmc,format=qcow2,discard=unmap,file=%s" % disk,
            "-device", "sdhci-pci", "-device", "sd-card,drive=emmc",
            # ttyS0 is the nozzle MCU, ttyS3 the main MCU. See kernel/patch.sh
            "-global", "serial.baudbase=4608000",
            "-chardev", "socket,id=ttyS0,server=on,wait=off,path=%s" % (RUN / "nozzle.sock"),
            "-chardev", "null,id=ttyS1", "-chardev", "null,id=ttyS2",
            "-chardev", "socket,id=ttyS3,server=on,wait=off,path=%s" % (RUN / "main.sock"),
            "-device", "pci-serial-4x,chardev1=ttyS0,chardev2=ttyS1,chardev3=ttyS2,chardev4=ttyS3",
            "-device", "bochs-display,xres=480,yres=272", "-device", "virtio-tablet-pci",
            "-vnc", "unix:%s" % (RUN / "screen.sock"),
            "-device", "qemu-xhci,id=usb",
            "-netdev", "tap,id=net0,ifname=tap0,script=no,downscript=no",
            "-device", "usb-net,bus=usb.0,netdev=net0,mac=%s" % MAC,
            "-chardev", "socket,id=ace,server=on,wait=off,path=%s" % (RUN / "ace.sock"),
            "-device", "usb-redir,bus=usb.0,chardev=ace",
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        self.qmp = Qmp(self.on_event)
        await self.qmp.connect(RUN / "qmp.sock")
        self.console = asyncio.create_task(self.read_console(self.qemu.stdout))
        self.update(power=True, booted=False, stick=None, buzzer=0, started=time.time())

    async def power_cycle(self):
        """Computer and MCUs lose power, unlike with a reboot."""
        self.update(power=False, booted=False, buzzer=0)
        self.qemu.kill()
        await self.qemu.wait()
        await self.console
        self.boards.send_signal(signal.SIGUSR1)
        await asyncio.sleep(1)
        await self.power_on()

    def on_event(self, event, data):
        if event == "RESET" and data.get("guest"):
            log("the printer reboots")
            self.booted.clear()
            self.update(booted=False)
            self.resets.put_nowait(time.time())

    async def read_console(self, stream):
        """The kernel log and the login prompt. k3m-board.c reports here."""
        text = ""
        while data := await stream.read(4096):
            text += data.decode(errors="replace")
            *lines, text = text.split("\n")
            for line in lines:
                print("printer:", line.rstrip(), flush=True)
                if m := re.search(r"k3m: buzzer (\d) (\d+)", line):
                    self.update(buzzer=int(m[2]) if m[1] == "1" else 0)
                elif m := re.search(r"k3m: backlight (\d+)", line):
                    self.update(backlight=int(m[1]))
            if text.endswith("login: ") and not self.booted.is_set():
                self.booted.set()
                self.update(booted=True)
                log("the printer has started")

    # USB stick

    async def plug_stick(self, package):
        """A FAT stick with an update package in the folder the printer looks in."""
        image = STATE / "stick.img"
        image.unlink(missing_ok=True)
        with open(image, "wb") as f:
            f.truncate(512 << 20)
        sh("mformat", "-i", image, "-F", "-v", "K3M", "::")
        sh("mmd", "-i", image, "::aGVscF9zb3Nf")
        sh("mcopy", "-i", image, package, "::aGVscF9zb3Nf/update.swu")
        await self.qmp.call("blockdev-add", driver="raw", **{"node-name": "stick"},
                            file=dict(driver="file", filename=str(image)))
        await self.qmp.call("device_add", driver="usb-storage", id="stick", bus="usb.0",
                            drive="stick", removable=True)
        self.update(stick=package.name)

    async def unplug_stick(self):
        await self.qmp.call("device_del", id="stick")
        await asyncio.sleep(1)
        await self.qmp.call("blockdev-del", **{"node-name": "stick"})
        self.update(stick=None)

    async def install(self):
        """What is missing on a new printer, one after the other."""
        done = STATE / "installed.json"
        installed = json.loads(done.read_text()) if done.exists() else []
        self.update(installed=installed)
        for name, package in (("rinkhals", FILES / "rinkhals.swu"),
                              ("lan-tunnel-k3m", HERE / "app.swu")):
            if name in installed:
                continue
            await self.booted.wait()
            await asyncio.sleep(15)  # Anycubic's programs start after the login prompt
            log("installing %s from a USB stick" % name)
            while not self.resets.empty():
                self.resets.get_nowait()
            await self.plug_stick(package)
            await self.resets.get()  # the installer ends with a reboot
            await self.unplug_stick()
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
        self.ace = ace.UsbDevice(ace.Box(await self.start_boards()), RUN / "ace.sock", log)
        (RUN / "control.sock").unlink(missing_ok=True)
        await asyncio.start_unix_server(self.serve, RUN / "control.sock")
        await self.power_on()
        tasks = [asyncio.create_task(self.install()), asyncio.create_task(self.show_ace())]
        while True:
            await asyncio.sleep(1)
            for task in tasks:
                if task.done():
                    task.result()  # shows what went wrong
            if self.boards.poll() is not None:
                raise SystemExit("the MCU emulator has ended")
            if self.status["power"] and self.qemu.returncode is not None:
                raise SystemExit("QEMU has ended")


if __name__ == "__main__":
    asyncio.run(Printer().run())
