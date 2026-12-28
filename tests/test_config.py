"""The Klipper config: what differs from upstream, and whether Klipper accepts
it for a Kobra MCU."""
import difflib
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

import harness

sys.path.insert(0, str(harness.ROOT / "docker/klipper"))
import config_update
import reconnect

SIM, KLIPPER = "k3m-lan-klipper/sim", "ghcr.io/upchui/k3m-lan-klipper/klipper"


def cat(image, path):
    return harness.run("docker", "run", "--rm", "--entrypoint", "cat", image, path)


class Config(unittest.TestCase):
    def sections(self, image, path):
        """{name: its lines without comments and empty ones}"""
        found, name = {}, None
        for line in cat(image, path).split("\n"):
            if line.startswith("[") and "]" in line:
                name = line[1:line.index("]")]
                self.assertNotIn(name, found)
                found[name] = []
            elif line.startswith("#*#"):
                found.setdefault("#*#", []).append(line)
            elif name and re.sub(r"(^|\s)#.*", "", line).strip():
                found[name].append(re.sub(r"(^|\s)#.*", "", line).strip())
        return found

    def changes(self, upstream, ours):
        """{section: lines that are new or gone}"""
        old = self.sections(SIM, "/sim/reference/" + upstream)
        new = self.sections(KLIPPER, "/opt/default-config/" + ours)
        return {name: [line for line in difflib.ndiff(old.get(name, []), new.get(name, []))
                       if line[0] in "+-"]
                for name in {**old, **new} if old.get(name) != new.get(name)}

    def test_only_a_few_parts_differ_from_upstream(self):
        changes = self.changes("printer_K3M.cfg", "printer.cfg")
        macros = {name[len("gcode_macro "):] for name in changes if name.startswith("gcode_macro ")}
        self.assertEqual({
            # Purging and throwing off
            "MOVE_FLUSH_POS", "TO_THROW_POSITION", "CUT_TIP", "FLUSH_POOP", "_FLUSH_POOP",
            "_ACE_PURGE", "_RESUME_PURGE", "RESUME_NOZZLE_WIPE_SEQUENCE", "_PRIME_NOZZLE",
            # The start of a print
            "G9111", "_FILAMENT_AT_START", "_PAUSE_WITHOUT_FILAMENT",
            "_FILAMENT_INSERTED"}, macros)
        # What happens without filament
        self.assertEqual(["gcode:"], [line[2:] for line in changes.pop("delayed_gcode _WAIT_FOR_FILAMENT")][:1])
        sensor = changes.pop("filament_tracker filament_runout_nozzle")
        self.assertIn("+ PAUSE", sensor)
        self.assertIn("+ _FILAMENT_INSERTED", sensor)
        self.assertFalse([line for line in sensor if re.match(r". \w+: ", line)], "the sensor's settings")
        # Everything that is not a macro, so also currents, limits and heaters, line by line
        self.assertEqual({
            "virtual_sdcard": ["- path: /home/k3mklipper/printer_data/gcodes",
                               "+ path: /opt/printer_data/gcodes"],
            "mcu": ["- serial : /dev/ttyGS0", "+ serial : /run/k3m/mcu"],
            "mcu nozzle_mcu": ["- serial : /dev/ttyGS1", "+ serial : /run/k3m/nozzle_mcu"],
            "color_purge": ["+ file: ~/printer_data/config/color_purge.json", "+ multiplier: 1.0"],
            "print_first_tool": [],
            "print_calibration": ["+ file: ~/printer_data/config/print_calibration.json"],
            "output_pin Bed_Mesh_Before_Print": ["+ pin: print_calibration:bed_mesh", "+ value: 0"],
            "output_pin Resonance_Test_Before_Print": ["+ pin: print_calibration:resonance", "+ value: 0"],
            "output_pin PID_Calibration_Before_Print": ["+ pin: print_calibration:pid", "+ value: 0"],
            "output_pin Flow_Calibration_Before_Print": ["+ pin: print_calibration:flow", "+ value: 0"],
            "flow_calibration": [],
        }, {name: lines for name, lines in changes.items() if not name.startswith("gcode_macro ")})

    def test_the_motor_current_goes_back_after_a_cut(self):
        cut = self.sections(KLIPPER, "/opt/default-config/printer.cfg")["gcode_macro CUT_TIP"]
        currents = [line for line in cut if line.startswith("SET_TMC_CURRENT")]
        self.assertEqual(["SET_TMC_CURRENT STEPPER=stepper_x CURRENT=2.0 HOLDCURRENT=1.0",
                          "SET_TMC_CURRENT STEPPER=stepper_x CURRENT={motor.run_current}"
                          " HOLDCURRENT={motor.hold_current}"], currents)

    def test_the_other_files(self):
        self.assertEqual({
            "output_pin ACE_Pro": ["- value: 1", "+ value: 0"],
            "ace": ["+ protocol: ace1_json", "+ virtual_port: /run/k3m/ace",
                    "+ moonraker_lane_sync_enabled: False",
                    "- purge_max_chunk_length: 250", "+ purge_max_chunk_length: 150"],
        }, self.changes("ace_K3M.cfg", "ace_K3M.cfg"))
        self.assertEqual({}, self.changes("ace_macros_generic.cfg", "ace_macros_generic.cfg"))
        self.assertEqual(
            {"gcode_macro PURGE_IN_CHUNKS", "gcode_macro LOAD_FILAMENT"},
            set(self.changes("printer_generic_macros.cfg", "printer_generic_macros.cfg")))

    def test_loads_for_a_kobra_mcu(self):
        """Klipper's file mode with the dictionary of a Kobra firmware: every
        pin and command in the config has to exist there. No MCU answers, so
        this says nothing about how the hardware behaves."""
        out = harness.run(
            "docker", "run", "--rm", "-i", "--entrypoint", "sh", KLIPPER, "-c", """
                cp /opt/default-config/*.cfg /opt/printer_data/config/
                cd /tmp && cat > kobra.dict && echo G28 > t.gcode && echo G1 X100 Y100 F9000 >> t.gcode
                timeout 100 /opt/venv/bin/python /opt/klipper/klippy/klippy.py \
                    /opt/printer_data/config/printer.cfg -i t.gcode -o out \
                    -d kobra.dict -d nozzle_mcu=kobra.dict 2>&1
                echo "exit $?" """, input=cat(SIM, "/sim/reference/kobra.dict"))
        self.assertIn("\nexit 0", out[-3000:], out[-3000:])
        self.assertIn("CLOCK_FREQ=120000000", out)

    def updated(self, change):
        """An old server with changes of its owner starts with this image: what is there then"""
        out = harness.run(
            "docker", "run", "--rm", "-i", "--entrypoint", "sh", KLIPPER, "-c", """
                cd /opt/printer_data/config && cp /opt/default-config/*.cfg . && %s
                python=/opt/venv/bin/python; update=/usr/local/bin/config_update.py
                cp printer.cfg /tmp/before
                $python $update; cmp -s printer.cfg /tmp/before && echo SAME; cp printer.cfg /tmp/once
                $python $update; cmp printer.cfg /tmp/once && echo TWICE; ls -d config-before*
                cd /tmp && cat > kobra.dict && echo G28 > t.gcode
                timeout 100 $python /opt/klipper/klippy/klippy.py /opt/printer_data/config/printer.cfg \
                    -i t.gcode -o out -d kobra.dict -d nozzle_mcu=kobra.dict > log 2>&1; echo "KLIPPER $?"
                cat /opt/printer_data/run/config-update.json 2> /dev/null; echo; echo =====; cat /tmp/once""" % change,
            input=cat(SIM, "/sim/reference/kobra.dict"))
        return out.split("=====\n", 1)

    def test_an_update_puts_its_new_parts_into_the_owners_config(self):
        new = cat(KLIPPER, "/opt/default-config/printer.cfg")
        for old in "2026-12-26", "2026-12-27", "2026-12-28":
            said, text = self.updated(
                "cp /opt/earlier-config/%s/*.cfg . && sed -i 's/^max_velocity:.*/max_velocity: 321/; "
                "s/^#\\*# pid_kp = .*/#*# pid_kp = 33.3/' printer.cfg" % old)
            self.assertIn("KLIPPER 0", said, old)
            self.assertIn("TWICE", said, old)
            self.assertNotIn("conflict", said)
            self.assertIn("max_velocity: 321\n", text)
            self.assertEqual(2, text.count("#*# pid_kp = 33.3\n"))
            # Nothing else differs from the new default
            rest = [line for line in difflib.ndiff(new.split("\n"), text.split("\n")) if line[0] in "+-"]
            self.assertFalse([line for line in rest if "max_velocity" not in line and "pid_kp" not in line], old)

    def test_the_new_parts_are_there_already(self):
        """Put in by hand, as it was necessary before"""
        said, _ = self.updated("true")
        self.assertIn("SAME", said)
        self.assertNotIn("config-before", said.replace("cannot access 'config-before", ""))

    def test_the_owner_has_changed_the_same_lines(self):
        said, text = self.updated(
            "cp /opt/earlier-config/2026-12-27/*.cfg . && "
            "sed -i 's/^pin: print_calibration:resonance/&  # mine/; "
            "/^runout_gcode:/,/^insert_gcode:/s/MOVE_HEAT_POS/G28/; "
            "/^insert_gcode:/,/^event_delay/s/MOVE_FLUSH_POS/G28/' printer.cfg")
        self.assertIn("SAME", said)
        self.assertIn("KLIPPER 0", said)
        self.assertIn("_FILAMENT_INSERTED", said.split("KLIPPER 0")[1])
        self.assertNotIn("flow_calibration", text)

    def test_merge(self):
        def merge(base, mine, new):
            return config_update.merge(base.split(), mine.split(), new.split())
        self.assertEqual("a X c d Y".split(), merge("a b c d", "a X c d", "a b c d Y")[0])
        self.assertEqual("a X Y d".split(), merge("a b c d", "a X c d", "a b Y d")[0][:4])
        self.assertEqual(("a X c".split(), []), merge("a b c", "a X c", "a X c"))
        self.assertEqual(["Y"], merge("a b c", "a X c", "a Y c")[1])
        self.assertEqual(["Y"], merge("a c", "a X c", "a Y c")[1])
        self.assertEqual("a c Y".split(), merge("a b c", "a c", "a b c Y")[0])

class Busy(unittest.TestCase):
    def test_others_wait_for_klipper_already(self):
        """The setup page gave up at once, and an installation ended with "internal"."""
        with tempfile.TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX) as server:
            path = os.path.join(folder, "s")
            server.bind(path)
            server.listen(0)
            with mock.patch.object(reconnect, "SOCKET", path), socket.socket(socket.AF_UNIX) as first:
                first.connect(path)
                with socket.socket(socket.AF_UNIX) as full:
                    full.setblocking(False)
                    self.assertRaises(BlockingIOError, full.connect, path)
                timer = threading.Timer(0.5, lambda: server.accept()[0].close())
                timer.start()
                reconnect.Klipper().socket.close()
                timer.join()

if __name__ == "__main__":
    unittest.main()
