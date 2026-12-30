#!/usr/bin/env python3
"""The emulated printer: its computer in QEMU, its two MCU boards next to it.

At the first start it gets Rinkhals and the app of this repo, both from an
emulated USB stick, as on a real printer. What the printer stores is in /state.
In /run/k3m are the following. The first three also say how the hardware was left,
and it goes on from there:
  world         what the hardware does, see emulator/mcu/world.h
  printer.json  what the printer's computer does
  ace.json      what the filament box does, and under "second" the same of another one
  clock         the time for all of them, see emulator/printer/qemu/clock.h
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
import zlib

import ace
import ace2
import clock
import dhcp
import firmware
import stick
import world

FILES = firmware.FOLDER                 # made by firmware.py
# What this printer has stored. The other model is another printer
STATE = pathlib.Path("/state" if firmware.MODEL == "K3M" else "/state-" + firmware.MODEL.lower()) / firmware.START
USB = STATE / "usb.img"                 # a stick, see stick.py
RUN = pathlib.Path("/run/k3m")
HERE = pathlib.Path(__file__).parent
ACE_SOCKETS = "ace.sock", "ace2.sock", "ace-bus.sock"     # for QEMU
MAC = "00:0e:c6:4b:33:4d"                # of the network adapter


def sh(*args):
    return subprocess.run([str(a) for a in args], check=True, text=True, stdout=subprocess.PIPE).stdout


def log(text):
    print("emulator:", text, flush=True)


def crc32(data):
    """The order of the bytes is that of U-Boot."""
    return struct.pack(">I", zlib.crc32(data))


def choose_slot(misc):
    """Everything of the system is there twice, so that an update writes to the half that is not in use.
    Which one to start is in the partition "misc", in the format of Android's boot control, with
    Rockchip's "last boot" in it. (0 for A or 1 for B, the new content for misc)"""
    slots, valid = [[15, 7, 0, 0], [14, 7, 0, 0]], misc[:4] == b"\0AB0" and crc32(misc[:28]) == misc[28:32]
    if valid:
        slots = [list(misc[8:12]), list(misc[12:16])]
    # A slot has seven tries until its system says that it has started, see S99_bootcontrol there
    possible = [i for i in (0, 1) if slots[i][0] and (slots[i][1] or slots[i][2])]
    chosen = max(possible, key=lambda i: slots[i][0]) if possible else misc[16] & 1
    if not slots[chosen][2] and slots[chosen][1]:
        slots[chosen][1] -= 1
    new = b"\0AB0\1\0\0\0" + bytes(slots[0] + slots[1]) + bytes([chosen]) + bytes(11)
    return chosen, new + crc32(new)


def boot_loader(disk):
    """Gets the kernel, the device tree and the kernel's arguments from the eMMC, as
    the printer's boot loader does. It adds the partitions, which have no table."""
    image = RUN / "boot.img"
    sh("qemu-img", "dd", "-f", "qcow2", "-O", "raw", "bs=1M", "count=18",
       "if=%s" % disk, "of=%s" % image)
    start, misc = image.read_bytes(), firmware.offset("misc") + 2048
    chosen, new = choose_slot(start[misc:misc + 32])
    if new != start[misc:misc + 32]:
        (RUN / "misc").write_bytes(new)
        sh("qemu-io", "-f", "qcow2", "-c", "write -s %s %d 32" % (RUN / "misc", misc), disk)
    log("the system starts from slot %s" % "AB"[chosen])
    image.write_bytes(start[firmware.offset("boot_" + "ab"[chosen]):])
    for name in "kernel", "fdt":
        position, size = (int(sh("fdtget", "-t", "u", image, "/images/" + name, "data-" + what))
                          for what in ("position", "size"))
        (RUN / name).write_bytes(image.read_bytes()[position:position + size])
    arguments = sh("fdtget", RUN / "fdt", "/chosen", "bootargs").strip()
    if chosen:
        a, b = ("root=/dev/mmcblk0p%d " % firmware.number("system_" + slot) for slot in "ab")
        arguments = arguments.replace(a, b)
    return "%s blkdevparts=%s" % (arguments, firmware.blkdevparts())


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
        try:
            while line := await self.reader.readline():
                message = json.loads(line)
                if "event" in message:
                    self.on_event(message["event"], message.get("data", {}))
                else:
                    self.replies.put_nowait(message)
        except ConnectionError:
            pass
        self.replies.put_nowait(dict(error=dict(desc="QEMU has ended")))

    async def call(self, command, **arguments):
        async with self.lock:
            if self.task.done():
                raise RuntimeError("QEMU has ended")
            self.writer.write(json.dumps(dict(execute=command, arguments=arguments)).encode()
                              + b"\n")
            reply = await asyncio.wait_for(self.replies.get(), 30)
        if "error" in reply:
            raise RuntimeError("%s: %s" % (command, reply["error"]["desc"]))
        return reply["return"]


class Printer:
    def __init__(self):
        self.status = dict(model=firmware.MODELS[firmware.MODEL], power=False, booted=False, address=None, cable=True, stick=None,
                           usb=None, files=[],
                           backlight=0, buzzer=0, installed=[], started=None, speed=1)
        self.signals = asyncio.Queue()   # "beep" (a long one), "reboot", "power"
        self.booted = asyncio.Event()
        self.switch = asyncio.Lock()     # for whoever turns the power on or off
        self.changing_usb = asyncio.Lock()

    @staticmethod
    def left(name):
        """One of the files in /run/k3m, as the last start has left it."""
        try:
            return json.loads((RUN / name).read_text())
        except (FileNotFoundError, ValueError):
            return {}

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

    def set_cable(self, on):
        sh("ip", "link", "set", "tap0", *(["master", "br0"] if on else ["nomaster"]))
        self.update(cable=on)

    def asked(self):
        if not self.status["address"]:
            log("the printer has asked for its address, it gets %s" % self.address)
            self.update(address=str(self.address.ip))

    # Power

    async def start_boards(self):
        path = RUN / "world"
        last = path.stat().st_ino if path.exists() else None
        self.boards = subprocess.Popen(
            [HERE / "mcu", FILES / "mcu.bin", path, RUN / "clock",
             RUN / "main.sock", RUN / "nozzle.sock", firmware.MODEL])
        for _ in range(100):
            await asyncio.sleep(0.1)
            if path.exists() and path.stat().st_ino != last:  # a new file
                self.world = world.attach(path)
                return
        raise SystemExit("the MCU emulator does not start")

    async def show_ace(self):
        """Tells the viewer, and passes on what goes wrong in the boxes."""
        run = asyncio.gather(*(device.run() for device in self.usb_devices))
        part = RUN / "ace.json.part"
        while not run.done():
            first, second = (box.view() for box in self.boxes)
            part.write_text(json.dumps(dict(first, second=second)))
            part.rename(RUN / "ace.json")
            await asyncio.sleep(0.2)
        run.result()

    async def power_on(self):
        for name in "main.sock", "nozzle.sock", "screen.sock", "qmp.sock", *ACE_SOCKETS:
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
            # 1 GB for translated code. With 96 MB it was full every ten seconds, and
            # everything had to be translated again
            "-M", "k3m,clock=%s" % (RUN / "clock"), "-accel", "tcg,tb-size=512",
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
            # The second one is plugged into the first, so it is deeper in the USB tree
            "-chardev", "socket,id=ace2,server=on,wait=off,path=%s" % (RUN / "ace2.sock"),
            "-device", "usb-hub,port=3", "-device", "usb-redir,chardev=ace2,port=3.1",
            # The adapter of the ACE 2 Pro
            "-chardev", "socket,id=ace-bus,server=on,wait=off,path=%s" % (RUN / "ace-bus.sock"),
            "-device", "usb-redir,chardev=ace-bus,port=3.2",
            *os.environ.get("EMULATOR_QEMU_ARGS", "").split(),  # for a look inside
            stdin=subprocess.DEVNULL)
        self.qmp = Qmp(self.on_event)
        await asyncio.wait_for(self.qmp.connect(RUN / "qmp.sock"), 30)
        self.received = self.world.mcu[0].rx_bytes
        self.real_time = False
        self.update(power=True, booted=False, address=None, stick=None, buzzer=0,
                    started=time.time())
        if self.status["usb"]:
            await self.plug("usb", USB)

    async def power_off(self):
        """For the printer this comes without a warning. But QEMU is asked to end, so that
        it can complete the file with the storage."""
        self.booted.clear()
        self.update(power=False, booted=False, stick=None, backlight=0, buzzer=0)
        self.signals.put_nowait("power")
        try:
            await self.qmp.call("quit")
        except (OSError, RuntimeError):
            pass  # it was faster than its answer
        try:
            await asyncio.wait_for(self.qemu.wait(), 7)
        except asyncio.TimeoutError:
            log("QEMU does not end by itself")
            self.qemu.kill()
            await self.qemu.wait()

    async def power_cycle(self):
        """Computer and MCUs lose power, unlike with a reboot."""
        async with self.switch:
            await self.power_off()
            self.boards.send_signal(signal.SIGUSR1)
            await asyncio.sleep(1)
            await self.power_on()

    async def reset(self):
        """Another printer, new from the factory."""
        async with self.switch:
            log("everything is reset")
            self.installing.cancel()
            await self.power_off()
            self.boards.terminate()
            await asyncio.to_thread(self.boards.wait)
            self.status["usb"] = None       # it is not part of the printer, so it stays
            for path in (RUN / "world", STATE / "installed.json", STATE / "stick.img",
                         STATE / "emmc.qcow2"):
                path.unlink(missing_ok=True)
            await self.start_boards()
            self.new_boxes()
            self.set_cable(True)
            self.installing = asyncio.create_task(self.install())
            await self.power_on()

    def on_event(self, event, data):
        if event == "SHUTDOWN" and data["reason"] == "guest-reset":
            self.rebooting = True

    async def watch(self):
        """Starts the computer again when it wants that, and looks at its outputs."""
        beep, tunnel, looked = None, -99, 0     # when
        while True:
            # The beeps of an installation take 0.5 seconds, the longest tone of Rinkhals' tune 0.28
            await asyncio.sleep(0.2 if self.installing.done() else 0.05)
            if self.tunnel.packets():
                tunnel = time.monotonic()
            if not self.status["power"]:
                continue
            async with self.switch:
                if self.status["power"] and self.qemu.returncode is not None:
                    if not self.rebooting:
                        raise SystemExit("QEMU has ended")
                    log("the printer reboots")
                    self.booted.clear()
                    self.signals.put_nowait("reboot")
                    await self.power_on()
            try:
                pulses = [await self.qmp.call("qom-get", path="/machine/pwm", property=name)
                          for name in ("period0", "period1", "duty1")]
                # Klipper at the other end of the tunnel has a clock of its own
                if self.real_time != (time.monotonic() - tunnel < 3):
                    self.real_time = not self.real_time
                    await self.qmp.call("qom-set", path="/machine", property="real-time",
                                        value=self.real_time)
            except (OSError, RuntimeError):
                continue  # it is ending
            state = dict(buzzer=round(1e9 / pulses[0]) if pulses[0] else 0,
                         backlight=round(255 * pulses[2] / pulses[1]) if pulses[1] else 0)
            if state["buzzer"]:
                beep = beep or self.clock.now()
            elif beep:
                if self.clock.now() - beep > 0.38:
                    self.signals.put_nowait("beep")
                beep = None
            if time.monotonic() - looked > 2:
                looked, state["speed"] = time.monotonic(), round(self.clock.speed(), 1)
            # Its programs have started when they talk to the MCU
            if not self.booted.is_set() and self.world.mcu[0].rx_bytes - self.received > 2000:
                log("the printer has started")
                self.booted.set()
                state["booted"] = True
            if any(self.status[name] != value for name, value in state.items()):
                self.update(**state)

    # USB sticks. "stick" is the one for the installation, "usb" belongs to whoever
    # looks at the 3D view.

    async def plug(self, name, image):
        await self.qmp.call("blockdev-add", driver="raw", **{"node-name": name},
                            file=dict(driver="file", filename=str(image)))
        await self.qmp.call("device_add", driver="usb-storage", id=name, drive=name,
                            removable=True)

    async def unplug(self, name):
        await self.qmp.call("device_del", id=name)
        await asyncio.sleep(1)
        await self.qmp.call("blockdev-del", **{"node-name": name})
        self.update(**{name: None})

    async def plug_update(self, package):
        image = STATE / "stick.img"
        stick.make(image, 512)
        stick.add(image, package, package.name)
        await self.plug("stick", image)
        self.update(stick=package.name)

    async def set_usb(self, on):
        if on and self.status["stick"]:
            raise ValueError("the printer is being installed from another stick")
        if on and not self.status["usb"]:
            if not USB.exists():
                stick.make(USB, 4096)
            await self.plug("usb", USB)
            self.update(usb=True)
        elif not on and self.status["usb"]:
            await self.unplug("usb")
        self.update(files=stick.names(USB) if USB.exists() else [])

    async def change_usb(self, files=(), remove=None):
        """Pulls the stick out for it, as one would have to. With new files, it is
        plugged in afterwards."""
        plugged = self.status["usb"]
        await self.set_usb(False)
        if not USB.exists():
            stick.make(USB, 4096)
        try:
            if remove is not None:
                stick.remove(USB, remove)
            for file in files:
                source = RUN / "upload" / pathlib.Path(file["file"]).name
                try:
                    await asyncio.to_thread(stick.add, USB, source, file["name"])
                finally:
                    source.unlink(missing_ok=True)
        finally:
            if plugged:
                await asyncio.sleep(2)      # the printer has to notice that it was away
            await self.set_usb(bool(plugged or files) and not self.status["stick"])

    async def heard(self):
        """The next signal of the printer. "silence" if there is none for so long that it must have
        got lost: watch() only looks now and then."""
        since = self.clock.now()
        while self.clock.now() - since < 300:
            try:
                return await asyncio.wait_for(self.signals.get(), 5)
            except asyncio.TimeoutError:
                pass
        return "silence"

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
                if self.status["usb"]:
                    await self.set_usb(False)
                await self.plug_update(package)
                heard = [await self.heard()]
                while heard[-1] == "beep" and (end == "reboot" or len(heard) < 2):
                    heard.append(await self.heard())
                if len(heard) < 2 or heard[-1] != end:
                    log("this did not work (%s), trying again" % ", ".join(heard))
                    if self.status["stick"]:
                        await self.unplug("stick")
                    continue
                if end == "beep":  # after a reboot, QEMU starts without the stick
                    await self.unplug("stick")
                installed.append(name)
                done.write_text(json.dumps(installed))
                self.update(installed=installed)
        log("everything is installed")

    def new_boxes(self):
        """The second one is there, but its cable is not plugged in. In the first generation each
        box has a USB port of its own, in the second both are behind the adapter."""
        self.boxes = []
        for number, device in enumerate(self.usb_devices[:2]):
            device.box = ace.Box(self.world, self.clock, self.boxes)
            device.box.plugged = number == 0
        self.usb_devices[2].connect(self.boxes)

    # Commands from the viewer and the tests

    async def command(self, name, /, box=0, **arguments):
        """box: 0 or 1, for the commands about the filament box."""
        one = self.boxes[box]
        if name == "power_cycle":
            await self.power_cycle()
        elif name == "reset":
            await self.reset()
        elif name == "clear_bed":
            self.world.path_head = 0
        elif name == "cable":
            self.set_cable(bool(arguments["on"]))
        elif name in ("usb", "usb_add", "usb_remove"):
            async with self.changing_usb:
                if name == "usb":
                    await self.set_usb(bool(arguments["on"]))
                elif name == "usb_add":
                    await self.change_usb(files=arguments["files"])
                else:
                    await self.change_usb(remove=arguments["name"])
        elif name == "ace":
            one.plugged = bool(arguments["plugged"])
        elif name == "generation":
            if arguments["value"] not in (1, 2):
                raise ValueError("there are two generations")
            if arguments["value"] != one.generation:    # another box, it does not go on with anything
                one.stop_move()
                one.set_assist(None)
            one.generation = arguments["value"]
        elif name == "adapter":     # the USB adapter of the second generation without a box
            self.usb_devices[2].alone = bool(arguments["plugged"])
        elif name == "softness":
            self.world.softness = float(arguments["seconds"])
        elif name == "load":
            one.load(arguments["index"])
        elif name == "new_spool":
            one.new_spool(int(arguments["index"]))
        elif name == "slot":
            slot = one.slots[int(arguments["index"])]
            slot.empty = bool(arguments.get("empty", slot.empty))
            slot.left = float(arguments.get("left", slot.left))
            slot.tail = float(arguments.get("tail", slot.tail))
            slot.chip = bool(arguments.get("chip", slot.chip))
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
        stop = asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
        RUN.mkdir(parents=True, exist_ok=True)
        STATE.mkdir(parents=True, exist_ok=True)
        last, box = self.left("printer.json"), self.left("ace.json")
        self.status["usb"] = last.get("usb") and USB.exists() or None
        self.status["files"] = stick.names(USB) if USB.exists() else []
        for file in (RUN / "upload").glob("*"):
            file.unlink()
        self.setup_network()
        self.set_cable(last.get("cable", True))
        self.clock = clock.Clock(RUN / "clock")
        self.tunnel = dhcp.Counter("tap0", 7003)
        await self.start_boards()
        first, second, bus = (RUN / name for name in ACE_SOCKETS)
        self.usb_devices = [ace.AcePro(self.clock, first, log), ace.AcePro(self.clock, second, log, serial="2"),
                            ace2.Adapter(self.clock, bus, log)]
        self.new_boxes()
        for one, view in zip(self.boxes, (box, box.get("second"))):
            if view:
                one.restore(view)
        (RUN / "control.sock").unlink(missing_ok=True)
        await asyncio.start_unix_server(self.serve, RUN / "control.sock")
        await self.power_on()
        self.installing = asyncio.create_task(self.install())
        tasks = [asyncio.create_task(job) for job in (self.watch(), self.show_ace())]
        while not stop.is_set():
            await asyncio.sleep(0.5)
            for task in (*tasks, self.installing):
                if task.done() and not task.cancelled():
                    task.result()  # shows what went wrong
            if self.status["power"] and self.boards.poll() is not None:
                raise SystemExit("the MCU emulator has ended")
        async with self.switch:
            log("switching off")
            await self.power_off()


if __name__ == "__main__":
    asyncio.run(Printer().run())
