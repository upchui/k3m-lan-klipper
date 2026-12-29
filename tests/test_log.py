"""tools/read-log.py: what it reads out of Klipper's log."""
import tempfile
import unittest

import harness

CONNECTED = """Start printer at Sat Jan  3 10:00:00 2026 (1.0 2.0)
serial = /run/k3m/mcu
Loaded MCU 'mcu' 98 commands ("v1.4.2" / gcc: x)
Loaded MCU 'nozzle_mcu' 98 commands ("v1.4.2" / gcc: x)
"""


def stats(second, repeated, delay):
    mcu = "bytes_retransmit=%d srtt=%.3f" % (repeated, delay)
    return "Stats %d.0: gcodein=0 mcu: %s nozzle_mcu: %s\n" % (second, mcu, mcu)


def probed(*samples):
    return "".join("probe: at %d.000,10.000 bed will contact at z=%f\n" % sample for sample in samples)


class Log(unittest.TestCase):
    def report(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".log") as log:
            log.write(text)
            log.flush()
            return harness.run("python3", "-B", harness.ROOT / "tools/read-log.py", log.name)

    def test_a_print_that_stopped(self):
        out = self.report(
            # A server that waits for the printer says nothing worth a line
            "Start printer at Sat Jan  3 09:00:00 2026 (1.0 2.0)\n" + stats(1, 0, 0) + stats(9, 0, 0)
            + CONNECTED + stats(100, 9, 0) + stats(101, 9, .002) + stats(102, 20, .005) + stats(220, 20, .002)
            + "Starting SD card print (position 0)\nwork_handler for secret-part.gcode at 192.0.2.7\n"
            + "MCU 'nozzle_mcu' shutdown: \nMCU 'nozzle_mcu' shutdown: Timer too close\n" * 2)
        self.assertEqual("""
Sat Jan  3 10:00:00 2026: 2 minutes, firmware of the MCUs v1.4.2
  connection: an answer takes 2 ms, at most 5 ms; something was sent again in 1 of 120 seconds
  prints: 1 started, 0 of them printed to the end
  MCU 'nozzle_mcu' shutdown: Timer too close
""", out)

    def test_the_first_sample_at_a_point(self):
        out = self.report(CONNECTED + stats(100, 0, .002) + stats(101, 0, .002) + stats(400, 0, .002) + probed(
            (10, .1), (10, .101), (60, -.2), (60, .2), (60, .201), (110, .1), (110, .3), (110, .1), (110, .101),
            (160, .1), (160, .12), (210, .1), (210, .1)))
        self.assertIn("leveling sensor: 5 points, 2 of them measured again, in 1 the first sample was wrong, "
                      "by -0.400 mm at most", out)
