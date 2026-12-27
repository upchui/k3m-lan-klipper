"""Fake ACE Pro (first generation) on a PTY, with the USB ids in a fake sysfs: fake_ace.py [2]

Like the real one it leaves the USB bus when it gets no complete request for
3 seconds and comes back 0.6 seconds later, here under a new ttyACM number.
Tests can also write to /tmp/ace.mode:
    gone    stay away          a number    drop off every so many seconds
/tmp/ace.log gets a line for every arrival and departure. With the argument 2 it is a second
one, plugged into the first, and the files are ace2.mode and ace2.log.
"""
import json
import os
import pty
import select
import shutil
import struct
import sys
import time
import tty

SECOND = sys.argv[1:] == ["2"]
NAME = "ace2" if SECOND else "ace"
MODE = "/tmp/%s.mode" % NAME
PLACE = "1-1.2" if SECOND else "1-1"   # in the USB tree
SLOTS = [dict(index=i, status="ready", sku="", brand="", type="PLA",
              color=[0, 0, 0], rfid=0) for i in range(4)]
DRYER_OFF = dict(status="stop", target_temp=0, duration=0, remain_time=0)
dryer = dict(DRYER_OFF)


def crc16_mcrf4xx(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ 0x8408 if crc & 1 else crc >> 1
    return crc


def answer(request):
    result = {}
    if request["method"] == "get_info":
        result = dict(id=0, slots=4, model="Anycubic Color Engine Pro",
                      firmware="V1.3.863", boot_firmware="V1.0.1")
    elif request["method"] == "get_status":
        result = dict(status="ready", action="", temp=25, enable_rfid=1,
                      fan_speed=0, feed_assist_count=0, cont_assist_time=0.0,
                      slots=SLOTS, dryer_status=dryer)
    elif request["method"] == "drying":     # minutes, but it says seconds
        wish = request["params"]
        dryer.update(status="drying", target_temp=wish["temp"], duration=wish["duration"],
                     remain_time=wish["duration"] * 60)
    elif request["method"] == "drying_stop":
        dryer.update(DRYER_OFF)
    payload = json.dumps(dict(id=request["id"], code=0, msg="success",
                              result=result)).encode()
    return (b"\xff\xaa" + struct.pack("<H", len(payload)) + payload
            + struct.pack("<H", crc16_mcrf4xx(payload)) + b"\xfe")


def mode():
    try:
        with open(MODE) as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def log(text):
    with open("/tmp/%s.log" % NAME, "a") as f:
        f.write("%.1f %s\n" % (time.monotonic(), text))


def serve(name):
    """One stay on the USB bus."""
    master, slave = pty.openpty()
    tty.setraw(slave)
    os.symlink(os.ttyname(slave), "/dev/" + name)
    # ttyACM0/device is the USB interface, its parent the USB device
    device = "/tmp/usb-%s/%s" % (name, PLACE)
    os.makedirs("%s/%s:1.0" % (device, PLACE))
    for file, value in ("idVendor", "28e9"), ("idProduct", "018a"):
        with open("%s/%s" % (device, file), "w") as f:
            f.write(value + "\n")
    os.makedirs("/sys/class/tty/" + name)
    os.symlink("%s/%s:1.0" % (device, PLACE), "/sys/class/tty/%s/device" % name)
    log("arrive " + name)
    arrived = last = time.monotonic()
    buffer = b""
    while True:
        now, wanted = time.monotonic(), mode()
        if wanted == "gone":
            reason = "gone"
            break
        if wanted and now - arrived > float(wanted):
            reason = "forced"
            break
        if now - last > 3:
            reason = "idle"
            break
        if not select.select([master], [], [], 0.05)[0]:
            continue
        buffer += os.read(master, 4096)
        while True:
            start = buffer.find(b"\xff\xaa")
            if start < 0 or len(buffer) < start + 4:
                break
            end = start + 4 + struct.unpack_from("<H", buffer, start + 2)[0] + 3
            if len(buffer) < end:
                break
            frame, buffer = buffer[start:end], buffer[end:]
            payload = frame[4:-3]
            if crc16_mcrf4xx(payload) == struct.unpack("<H", frame[-3:-1])[0]:
                last = time.monotonic()
                os.write(master, answer(json.loads(payload)))
    shutil.rmtree("/sys/class/tty/" + name)
    shutil.rmtree("/tmp/usb-" + name)
    os.unlink("/dev/" + name)
    os.close(slave)
    os.close(master)
    log("leave %s %s" % (name, reason))


number = 0
while True:
    while mode() == "gone":
        time.sleep(0.1)
    serve("ttyACM%d" % (number + 2 * SECOND))
    number ^= 1
    time.sleep(0.6)
