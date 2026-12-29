"""Runs the test classes, called by run.sh. Those that depend on timing run
alone, the others at the same time: TEST_JOBS says how many of them.

"run.py 2/3" runs the second of three parts, which together are everything."""
import concurrent.futures
import io
import os
import sys
import time
import unittest

import test_app
import test_config
import test_live
import test_log
import test_model
import test_probe
import test_screen
import test_setup
import test_stack
import test_updates

load = unittest.defaultTestLoader.loadTestsFromTestCase
# Every test of the app has a simulated printer of its own, so split them
PARALLEL = [(test_stack.EndToEnd.__name__, load(test_stack.EndToEnd)),
            (test_stack.Interruption.__name__, load(test_stack.Interruption)),
            (test_stack.Restart.__name__, load(test_stack.Restart)),
            (test_stack.Ace.__name__, load(test_stack.Ace)),
            (test_stack.Ace2.__name__, load(test_stack.Ace2)),
            (test_probe.Probe.__name__, load(test_probe.Probe)),
            (test_setup.Setup.__name__, load(test_setup.Setup)),
            (test_screen.Screen.__name__, load(test_screen.Screen)),
            (test_screen.Files.__name__, load(test_screen.Files)),
            (test_screen.Commands.__name__, load(test_screen.Commands)),
            (test_app.Icon.__name__, load(test_app.Icon)),
            (test_model.Model.__name__, load(test_model.Model)),
            (test_model.Mainsail.__name__, load(test_model.Mainsail)),
            (test_live.Live.__name__, load(test_live.Live)),
            (test_log.Log.__name__, load(test_log.Log)),
            (test_updates.Decide.__name__, load(test_updates.Decide)),
            (test_updates.Look.__name__, load(test_updates.Look)),
            ("Updates", load(test_updates.Install)),
            (test_config.Busy.__name__, load(test_config.Busy)),
            (test_config.Flow.__name__, load(test_config.Flow)),
            (test_config.Config.__name__, load(test_config.Config))]
PARALLEL += [("App", unittest.TestSuite([test])) for test in load(test_app.App)]
ALONE = [(test_stack.Network.__name__, load(test_stack.Network))]
# About how long the slow ones take, to make parts of the same length
SECONDS = {"Screen": 650, "Ace2": 410, "Ace": 315, "Interruption": 260, "Model": 255, "Restart": 170,
           "Network": 145, "Mainsail": 70, "Setup": 140, "Updates": 120, "EndToEnd": 40, "Config": 10, "App": 7}

# A class that is missing above would never run, and nobody would notice
FOUND = sum(unittest.defaultTestLoader.loadTestsFromModule(module).countTestCases() for module in (
    test_app, test_config, test_live, test_log, test_model, test_probe, test_screen, test_setup, test_stack,
        test_updates))
LISTED = sum(suite.countTestCases() for _, suite in PARALLEL + ALONE)
if FOUND != LISTED:
    sys.exit("tests/run.py: %d tests, but only %d of them are listed" % (FOUND, LISTED))


def part(number, count):
    """The longest one first, and each to the part that has the least so far."""
    parts = [[0, []] for _ in range(count)]
    for unit in sorted(PARALLEL + ALONE, key=lambda unit: -SECONDS.get(unit[0], 1)):
        least = min(parts, key=lambda one: one[0])
        least[0] += SECONDS.get(unit[0], 1)
        least[1].append(unit)
    return parts[number - 1][1]


def run(name, suite):
    out, start = io.StringIO(), time.monotonic()
    result = unittest.TextTestRunner(out, verbosity=2).run(suite)
    ok = result.wasSuccessful() and result.testsRun > 0
    print("%s  %-13s %2d tests, %3d s" % (
        "ok    " if ok else "FAILED", name, result.testsRun, time.monotonic() - start), flush=True)
    if not ok:
        print(out.getvalue(), flush=True)
    return ok, result.testsRun


if len(sys.argv) > 1:
    mine = part(*map(int, sys.argv[1].split("/")))
    PARALLEL, ALONE = ([unit for unit in units if unit in mine] for units in (PARALLEL, ALONE))
jobs = int(os.environ.get("TEST_JOBS", max(2, min(8, os.cpu_count() // 2))))
with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
    results = list(pool.map(lambda unit: run(*unit), PARALLEL))
results += [run(*unit) for unit in ALONE]
failed = sum(not ok for ok, _ in results)
print("\n%d tests, %s" % (sum(n for _, n in results), "%d groups FAILED" % failed if failed else "all passed"))
sys.exit(1 if failed else 0)
