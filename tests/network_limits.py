#!/usr/bin/env python3
"""Measures with "tc netem" from which network quality on Klipper shuts down,
and writes docs/network-limits.md. The images have to exist: run tests/run.sh
first, which also checks the two most important values.
"""
import argparse
import concurrent.futures
import math
import os
import queue
import re
import time

import harness

PRINT_SECONDS = 25


def walls():
    """Circles of 1 mm segments at 200 mm/s."""
    radius, speed = 60, 200
    count = PRINT_SECONDS * speed
    for i in range(count + 1):
        a = i / radius
        yield 210 + radius * math.cos(a), 210 + radius * math.sin(a), speed


def infill(length):
    """Short zigzag lines at 300 mm/s and 10000 mm/s2. Accelerating all the
    time takes the most commands for the MCU per second."""
    count = int(PRINT_SECONDS / (2 * math.sqrt(length / 10000)))
    for i in range(count):
        yield 150 + (i % 300) * 0.4, 200 + length * (i % 2), 300


def gcode(points):
    lines, last = ["G90", "M83", "M204 S10000"], None
    for x, y, speed in points:
        extrude = " E%.4f" % (0.04 * math.dist((x, y), last)) if last else ""
        lines.append("G1 X%.3f Y%.3f%s F%d" % (x, y, extrude, speed * 60))
        last = x, y
    return "\n".join(lines) + "\n"


LOADS = dict(walls=gcode(walls()), infill=gcode(infill(10)))


def prepare(stack):
    stack.up()
    stack.wait_state("ready", timeout=60)
    # The simulated nozzle stays cold. Only the tests may do this.
    stack.exec("klipper", "sed", "-i", "s/^min_extrude_temp: 170/min_extrude_temp: 0/",
               "/opt/printer_data/config/printer.cfg")
    for name, load in LOADS.items():
        harness.run("docker", "exec", "-i", stack.project + "-klipper-1", "sh", "-c",
                    "cat > /opt/printer_data/gcodes/%s.gcode" % name,
                    input=load)
    # It would restart Klipper before the reason for its stop is read
    stack.exec("klipper", "sh", "-c",
               "kill -STOP $(grep -l '[r]econnect.py' /proc/[0-9]*/cmdline | cut -d/ -f3)")
    stack.gcode("RESTART")
    time.sleep(1)
    stack.wait_state("ready")


def bytes_written(stack):
    stats = stack.query("mcu")["last_stats"]
    return stats["bytes_write"], stats["bytes_retransmit"]


def measure(stack, load, spec=None, outage=None):
    """Home and print with the given network. Returns what happened."""
    # Home on a good network: this is about the print. Klipper may still stop
    # here when other programs keep the computer busy.
    for attempt in range(3):
        if stack.info()["state"] != "ready":
            stack.firmware_restart()
        try:
            stack.gcode("G28 X Y\nSET_KINEMATIC_POSITION Z=10")
            break
        except RuntimeError:
            if attempt == 2:
                raise
    stack.netem(spec)
    before, start = bytes_written(stack), time.monotonic()
    result = dict(load=load, spec=spec, outage=outage, ok=True, message="")
    try:
        stack.gcode("SDCARD_PRINT_FILE FILENAME=%s.gcode" % load)
        if outage:
            time.sleep(8)
            stack.exec("servernet", "sh", "-c",
                       "tc qdisc add dev eth0 root netem loss 100%%; sleep %s;"
                       " tc qdisc del dev eth0 root" % outage)
        while stack.query("print_stats")["state"] == "printing":
            if time.monotonic() - start > PRINT_SECONDS + 60:
                raise RuntimeError("print takes too long")
            time.sleep(1)
        after = bytes_written(stack)
        result["seconds"] = time.monotonic() - start
        state = stack.query("print_stats")["state"]
        if state != "complete" or result["seconds"] < PRINT_SECONDS * 0.8:
            raise RuntimeError("print ended as %s after %.0f s"
                               % (state, result["seconds"]))
        result["rate"] = (after[0] - before[0]) / result["seconds"]
        result["retransmit"] = after[1] - before[1]
    except RuntimeError as e:
        result.update(ok=False, message=str(e))
    info = stack.info()
    if info["state"] != "ready":
        result.update(ok=False, message=info["state_message"].strip().split("\n")[0],
                      seconds=time.monotonic() - start)
    stack.netem(None)
    return result


def measure_homing(stack, spec):
    """Home all axes with the given network."""
    if stack.info()["state"] != "ready":
        stack.firmware_restart()
    stack.netem(spec)
    result = dict(load="homing", spec=spec, outage=None, ok=True, message="")
    try:
        stack.gcode("G28")
    except RuntimeError as e:
        result.update(ok=False, message=str(e))
    stack.netem(None)
    info = stack.info()
    if info["state"] != "ready":
        result["message"] = info["state_message"]
    result["message"] = result["message"].strip().split("\n")[0]
    return result


def lead(stack):
    """For how long, in seconds, the commands for the bed's heater are at the MCU before they are due, at least.
    A pause of the line that is longer than this can stop a print. Klipper's log says it after a stop."""
    if stack.info()["state"] != "ready":
        stack.firmware_restart()
    stack.gcode("M140 S45")     # it is there within seconds, and then the power changes all the time
    time.sleep(20)
    stack.api("emergency_stop")
    stack.wait_state("shutdown")
    time.sleep(1)
    log = stack.klippy_log()
    log = log[log.rindex("Transition to shutdown state"):]
    log = log[log.index("MCU 'mcu' shutdown"):].split("\nMCU '")[0]
    then, clock, frequency = map(float, re.search(r"clock_est=\((\S+) (\S+) (\S+)\)", log).groups())
    found = []
    for sent, commands in re.findall(r"^Sent \d+ (\S+) (.*)", log, re.M):
        now = clock + (float(sent) - then) * frequency
        found += [((int(due) - now + 2**31) % 2**32 - 2**31) / frequency
                  for due in re.findall(r"queue_digital_out oid=\d+ clock=(\d+)", commands)]
    assert len(found) > 10, log
    return min(found)


def cases():
    """Section title, column title, and (label, load, netem rule, outage)."""
    # netem works on both directions, so half the round trip goes into each
    def delays(load, *round_trips):
        return [("%g ms" % r, load, "delay %gms" % (r / 2), None) for r in round_trips]
    yield "Delay: print with much short infill", "Round trip", delays(
        "infill", 2, 5, 10, 20, 40, 60, 80, 100, 120, 160)
    yield "Delay: print with long smooth walls", "Round trip", delays(
        "walls", 40, 80, 120, 160, 200)
    yield "Delay: homing X, Y and Z", "Round trip", delays(
        "homing", 20, 60, 100, 200, 300)
    yield "Jitter (infill)", "Round trip, standard deviation per direction", [
        ("%g ms, %g ms" % (r, j), "infill",
         "delay %gms %gms distribution normal" % (r / 2, j), None)
        for r, j in ((4, 1), (10, 5), (20, 5), (20, 10), (40, 10), (60, 20))]
    yield "Random packet loss (infill, 1 ms round trip)", "Loss per direction", [
        ("%g %%" % l, "infill", "delay 0.5ms loss %g%%" % l, None)
        for l in (0.1, 1, 2, 5, 10)]
    yield "One interruption during the print (infill)", "Length", [
        ("%g s" % o, "infill", None, o) for o in (0.1, 0.2, 0.3, 0.4, 0.5, 1, 3, 5)]


INTRO = """# Network limits, measured in simulation

Made by `tests/network_limits.py`. Do not edit.

A simulated print of %d seconds runs through the complete tunnel while
`tc netem` disturbs the network. "Stops" means that Klipper shut down. Every
case ran %d times.

What is real here: Klipper, both `socat` ends with the options that the app
uses, TCP, and the limits that Anycubic's MCU firmware v1.4.41 reports to Klipper
(a receive window of 4096 bytes, 576000 baud). What is simulated: the MCUs, the prints and
the network. **Nothing here was measured on a printer.** Take the values as an
upper limit: the real MCU and the printer's slow CPU can only make it worse.
"""


def run(rows, jobs):
    """Measure the given rows of cases(). Returns {row: [result, ...]}"""
    todo = queue.Queue()
    results = {}
    for row in rows:
        todo.put(row)
    total = todo.qsize()

    def work(number):
        stack = harness.Stack("limits%d" % number, 230 + number)
        try:
            prepare(stack)
            while True:
                try:
                    row = todo.get_nowait()
                except queue.Empty:
                    return
                _, load, spec, outage = row
                result = (measure_homing(stack, spec) if load == "homing"
                          else measure(stack, load, spec, outage))
                results.setdefault(row, []).append(result)
                print("%3d/%d %s: %s" % (sum(map(len, results.values())), total,
                                         row, result["message"] or "ok"), flush=True)
        finally:
            stack.down()

    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        for future in [pool.submit(work, i) for i in range(jobs)]:
            future.result()
    return results


def report(results, repeat):
    text = [INTRO % (PRINT_SECONDS, repeat)]
    for title, column, rows in cases():
        text.append("## %s\n\n| %s | Result | Klipper's message |\n|---|---|---|" % (
            title, column))
        for row in rows:
            failed = [r for r in results[row] if not r["ok"]]
            text.append("| %s | %s | %s |" % (
                row[0],
                "ok" if not failed else "**stops**" if len(failed) == repeat
                else "**stops %d of %d times**" % (len(failed), repeat),
                ", ".join(sorted({r["message"] for r in failed}))))
        text[-1] += "\n"
    rates = {load: max((r["rate"] for rs in results.values() for r in rs
                        if r["load"] == load and r["ok"]), default=0)
             for load in ("infill", "walls")}
    text.append("The infill print sends %.1f kB/s to the main MCU, the walls %.1f kB/s." % (
        rates["infill"] / 1000, rates["walls"] / 1000))
    return "\n".join(text) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=max(1, min(8, os.cpu_count() // 2)),
                        help="stacks to run at the same time")
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    rows = [row for _, _, rows in cases() for row in rows]
    text = report(run(rows * args.repeat, args.jobs), args.repeat)
    (harness.ROOT / "docs/network-limits.md").write_text(text)
    print(text)
