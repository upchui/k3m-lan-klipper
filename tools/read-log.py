#!/usr/bin/env python3
"""What Klipper's log says about the connection, the leveling sensor and the prints: the questions 5, 6, 10,
11 and 14 of docs/open-questions.md. Reads only. In the folder of this repo, on the server:

    docker compose exec -T klipper python3 - < tools/read-log.py

Or with the files: python3 tools/read-log.py klippy.log klippy.log.2026-12-26

It prints numbers, versions and Klipper's own reasons for a stop, but no names of files and no addresses.
"""
import glob
import re
import sys

LOGS = "/opt/printer_data/logs/klippy.log*", "/opt/printer_data/K3MV2/logs/klippy.log*"
TOLERANCE = 0.04    # samples_tolerance of [probe_ks1]
PROBED = re.compile(r"probe: at ([-\d.]+),([-\d.]+) bed will contact at z=([-\d.]+)")


def sessions(lines):
    """From one connection with the printer to the next"""
    part = []
    for line in lines:
        if line.startswith("Start printer at "):
            yield part
            part = []
        # Klipper writes the whole config into its log, and nobody needs that here
        if line.startswith(("Start printer at ", "Stats ", "Loaded MCU ", "Transition to shutdown state",
                            "Starting SD card print", "Finished SD card print")) \
                or "probe: at " in line or "Recommended shaper" in line or re.match(r"MCU '\w+' shutdown: \w", line):
            part.append(line)
    yield part


def points(part):
    """The samples of each point of the bed, in the order in which they were taken"""
    found = []
    for line in part:
        match = PROBED.search(line)
        if match:
            x, y, z = map(float, match.groups())
            if not found or abs(found[-1][0] - x) + abs(found[-1][1] - y) > 1:
                found.append((x, y, []))
            found[-1][2].append(z)
    return [samples for _, _, samples in found if len(samples) > 1]


def values(line, name):
    """One of the main MCU, one of the nozzle MCU"""
    return [float(value) for value in re.findall(r"\b%s=([\d.]+)" % name, line)]


def report(part):
    versions = sorted({match[1] for match in (re.match(r"Loaded MCU .*?\(\"([^\"]*)\"", line) for line in part) if match})
    stats = [line for line in part if line.startswith("Stats ")]
    if not versions or len(stats) < 2:
        return
    first, last = (float(line.split()[1].rstrip(":")) for line in (stats[0], stats[-1]))
    print("\n%s: %d minutes, firmware of the MCUs %s"
          % (part[0].split("(")[0].replace("Start printer at", "").strip(), (last - first) / 60, ", ".join(versions)))

    # The first lines are from before the connection is measured
    delays = sorted(max(values(line, "srtt")) for line in stats[1:] if values(line, "srtt"))
    sent = [sum(values(line, "bytes_retransmit")) for line in stats]
    repeated = sum(after > before for before, after in zip(sent[1:], sent[2:]))
    if delays:
        print("  connection: an answer takes %.0f ms, at most %.0f ms; something was sent again in %d of %d seconds"
              % (delays[len(delays) // 2] * 1000, delays[-1] * 1000, repeated, last - first))

    bed = points(part)
    if len(bed) >= 5:
        again = [samples for samples in bed if max(samples[:2]) - min(samples[:2]) > TOLERANCE]
        off = [samples[0] - sorted(samples)[len(samples) // 2] for samples in again]
        wrong = [value for value in off if abs(value) > TOLERANCE]
        print("  leveling sensor: %d points, %d of them measured again, in %d the first sample was wrong%s"
              % (len(bed), len(again), len(wrong),
                 ", by %+.3f mm at most" % max(wrong, key=abs) if wrong else ""))

    started = sum(line.startswith("Starting SD card print (position 0)") for line in part)
    finished = sum(line.startswith("Finished SD card print") for line in part)
    if started:
        print("  prints: %d started, %d of them printed to the end" % (started, finished))
    # Once each: Klipper repeats the reason of a stop
    for line in dict.fromkeys(part):
        if "Recommended shaper" in line or line.startswith(("Transition to shutdown state", "MCU ")):
            print("  " + line.strip().removeprefix("// ")[:200])


def main(names):
    for name in names:
        with open(name, encoding="utf-8", errors="replace") as log:
            for part in sessions(log):
                if part:
                    report(part)


if __name__ == "__main__":
    main(sys.argv[1:] or sorted((name for pattern in LOGS for name in glob.glob(pattern)),
                                key=lambda name: (name.endswith(".log"), name)))
