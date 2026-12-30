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
import flow_calibration
import print_first_tool
import reconnect

SIM = harness.SIM
KLIPPER = "ghcr.io/upchui/k3m-lan-klipper/klipper:" + os.environ.get("IMAGE_TAG", "latest")


# Runs in Klipper's image: Klipper's file with variables, and what the ACE driver does with them. While
# something is written, whatever is in "meanwhile" happens
VARIABLES = """
import importlib.util, os, shlex, types
meanwhile = []
def load(path):
    spec = importlib.util.spec_from_file_location("module", "/opt/klipper/klippy/extras/" + path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
def submit(call, *args):
    result = call(*args)
    if meanwhile:
        meanwhile.pop(0)()
    return result
commands, objects = {}, {}
def run(script):
    name, *rest = shlex.split(script)
    commands[name](types.SimpleNamespace(get=dict(p.split("=", 1) for p in rest).get, error=RuntimeError))
gcode = objects["gcode"] = types.SimpleNamespace(
    run_script_from_command=run, register_command=lambda name, call, desc=None: commands.update({name: call}))
printer = types.SimpleNamespace(
    command_error=RuntimeError, lookup_object=lambda name, default=None: objects.get(name, default),
    load_object=lambda config, name: types.SimpleNamespace(
        allocate_executor=lambda name: types.SimpleNamespace(submit=submit)))
config = types.SimpleNamespace(get_printer=lambda: printer, get=lambda name: "/tmp/variables.cfg", error=RuntimeError)
def store():
    objects["save_variables"] = load("save_variables.py").SaveVariables(config)
store()
state = load("ace/persistent_state.py").PersistentState(printer, gcode)
def check(**expected):
    for place in "memory", "file":
        found = {name: state.get(name) for name in expected}
        assert found == expected, (place, found, expected)
        state.flush()
        store()
"""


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

    def test_a_variable_that_is_changed_while_another_one_is_saved(self):
        """The driver had lost which spool is loaded, or a setting, if that changed in this moment."""
        for name, script in (
                ("by Klipper", "state.set('b', 1); meanwhile.append(lambda: state.set('b', 2))\n"
                               "run('SAVE_VARIABLE VARIABLE=a VALUE=1'); check(a=1, b=2)"),
                ("by the driver", "state.set('a', 1); state.set('b', 1)\n"
                                  "meanwhile.append(lambda: (state.set('a', 2), state.set('b', 2)))\n"
                                  "state.flush(); check(a=2, b=2)")):
            with self.subTest(name):
                harness.run("docker", "run", "--rm", "--network", "none", "--entrypoint", "/opt/venv/bin/python",
                            KLIPPER, "-c", VARIABLES + script)

    def test_only_a_few_parts_differ_from_upstream(self):
        changes = self.changes("printer_K3M.cfg", "printer.cfg")
        macros = {name[len("gcode_macro "):] for name in changes if name.startswith("gcode_macro ")}
        self.assertEqual({
            # Purging and throwing off
            "MOVE_FLUSH_POS", "TO_THROW_POSITION", "CUT_TIP", "FLUSH_POOP", "_FLUSH_POOP",
            "_ACE_PURGE", "_RESUME_PURGE", "RESUME_NOZZLE_WIPE_SEQUENCE", "_PRIME_NOZZLE",
            # The start of a print
            "G9111", "_FILAMENT_AT_START", "_PAUSE_WITHOUT_FILAMENT",
            "_FILAMENT_INSERTED",
            # Room above a high part
            "CANCEL_PRINT", "PRINT_END"}, macros)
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
            "extruder": ["- nozzle_diameter: 0.6", "+ nozzle_diameter: 0.4"],
            "heater_bed": ["- min_temp: -200", "+ min_temp: 0"],
            "color_purge": ["+ file: ~/printer_data/config/color_purge.json", "+ multiplier: 1.0"],
            "print_first_tool": [],
            # The values that the V2 has other ones of
            "include printer_profile.cfg": [], "cs1237": ["- sensitivity: -2000"],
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

    def test_the_nozzle_does_not_touch_the_bed_for_the_filament(self):
        """Loading and unloading with the motors off: only X is homed, and the height stays unknown. A
        move in a direction that is not homed would be an error"""
        macros = "CUT_TIP", "UNLOAD_FILAMENT", "LOAD_FILAMENT"
        out = harness.run(
            "docker", "run", "--rm", "-i", "--entrypoint", "sh", KLIPPER, "-c", """
                cp /opt/default-config/*.cfg /opt/printer_data/config/
                cat >> /opt/printer_data/config/printer_generic_macros.cfg <<'END'
[gcode_macro HOMED]
gcode:
  { action_respond_info("%%s homed <%%s>" %% (params.AFTER, printer.toolhead.homed_axes)) }
END
                cd /tmp && cat > kobra.dict && printf '%s' > t.gcode
                timeout 100 /opt/venv/bin/python /opt/klipper/klippy/klippy.py \
                    /opt/printer_data/config/printer.cfg -i t.gcode -o out \
                    -d kobra.dict -d nozzle_mcu=kobra.dict 2>&1
                echo "exit $?" """ % "".join("M84\\n%s\\nHOMED AFTER=%s\\n" % (name, name) for name in macros),
            input=cat(SIM, "/sim/reference/kobra.dict"))
        self.assertIn("\nexit 0", out[-3000:], out[-3000:])
        self.assertEqual([(name, "x") for name in macros], re.findall(r"(\w+) homed <(\w*)>", out))

    def test_a_print_starts_without_detours(self):
        """Filament is thrown off once, by _PRIME_NOZZLE or by the calibration that has used some.
        And every command is known: Klipper only says so when it is not."""
        config = self.sections(KLIPPER, "/opt/default-config/printer.cfg")
        self.assertNotIn("FLUSH_POOP", config["gcode_macro G9111"])
        self.assertNotIn("nozzle_light_on", config["gcode_macro G9111"])

    def test_the_other_files(self):
        self.assertEqual({
            "output_pin ACE_Pro": ["- value: 1", "+ value: 0"],
            "ace": ["+ protocol: ace1_json", "+ virtual_port: /run/k3m/ace", "+ toolchange_homing_axes: x",
                    "+ moonraker_lane_sync_enabled: False",
                    "- purge_max_chunk_length: 250", "+ purge_max_chunk_length: 150"],
        }, self.changes("ace_K3M.cfg", "ace_K3M.cfg"))
        self.assertEqual({}, self.changes("ace_macros_generic.cfg", "ace_macros_generic.cfg"))
        self.assertEqual(
            {"gcode_macro PURGE_IN_CHUNKS", "gcode_macro LOAD_FILAMENT", "gcode_macro UNLOAD_FILAMENT",
             "gcode_macro PAUSE"},
            set(self.changes("printer_generic_macros.cfg", "printer_generic_macros.cfg")))

    def test_the_v2_differs_only_in_its_profile(self):
        """Besides that, it has its own folders. Klipper wants the PID values in printer.cfg."""
        def changes(file):
            old, new = (self.sections(KLIPPER, "/opt/default-config/" + folder + file) for folder in ("", "K3MV2/"))
            self.assertEqual(list(old), list(new))
            return {name: [line for line in difflib.ndiff(old[name], new[name]) if line[0] in "+-"]
                    for name in old if old[name] != new[name]}
        self.assertEqual({
            "gcode_macro _PRINTER_PROFILE": [
                '- variable_name: "Kobra 3 Max"', '+ variable_name: "Kobra 3 Max V2"',
                "- variable_cutter_position: 472.7", "+ variable_cutter_position: 471.2"],
            "cs1237": ["- sensitivity: -2000", "+ sensitivity: -1200"]}, changes("printer_profile.cfg"))
        for file in "ace_macros_generic.cfg", "printer_generic_macros.cfg", "mainsail.cfg":
            self.assertFalse([line for lines in changes(file).values() for line in lines if "/K3MV2/" not in line
                              and "/printer_data/" not in line], file)
        printer = changes("printer.cfg")
        self.assertEqual(["+ #*# pid_kp = 19.792", "+ #*# pid_ki = 1.807", "+ #*# pid_kd = 54.179",
                          "+ #*# pid_kp = 53.444", "+ #*# pid_ki = 0.563", "+ #*# pid_kd = 1268.631"],
                         [line for line in printer.pop("#*#") if line[0] == "+"])
        self.assertEqual({
            "color_purge": ["- file: ~/printer_data/config/color_purge.json",
                            "+ file: ~/printer_data/K3MV2/config/color_purge.json"],
            "print_calibration": ["- file: ~/printer_data/config/print_calibration.json",
                                  "+ file: ~/printer_data/K3MV2/config/print_calibration.json"],
            "virtual_sdcard": ["- path: /opt/printer_data/gcodes", "+ path: /opt/printer_data/K3MV2/gcodes"]}, printer)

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

    def test_the_one_for_the_v2_loads_too(self):
        out = harness.run(
            "docker", "run", "--rm", "-i", "--entrypoint", "sh", KLIPPER, "-c", """
                cp -r /opt/default-config/K3MV2 /opt/printer_data/K3MV2/config
                mkdir /opt/printer_data/K3MV2/gcodes
                cd /tmp && cat > kobra.dict && echo G28 > t.gcode
                timeout 100 /opt/venv/bin/python /opt/klipper/klippy/klippy.py \
                    /opt/printer_data/K3MV2/config/printer.cfg -i t.gcode -o out \
                    -d kobra.dict -d nozzle_mcu=kobra.dict 2>&1
                echo "exit $?" """, input=cat(SIM, "/sim/reference/kobra.dict"))
        self.assertIn("\nexit 0", out[-3000:], out[-3000:])

    def test_probing_waits_after_travel(self):
        out = harness.run("docker", "run", "--rm", "-i", "--entrypoint", "/opt/venv/bin/python", KLIPPER, "-", input="""
import sys, types
sys.path.insert(0, "/opt/klipper/klippy")
from extras.probe_ks1 import KS1ProbeEndstop
waits, position = [], []
toolhead = types.SimpleNamespace(get_position=lambda: list(position), dwell=waits.append)
probe = KS1ProbeEndstop.__new__(KS1ProbeEndstop)
probe.printer = types.SimpleNamespace(lookup_object=lambda name: toolhead)
probe.homing_helper = types.SimpleNamespace(clear_trigger_positions=lambda: None)
probe.travel_settle_time, probe.last_xy, probe.stow_on_each_sample = 0.7, None, False
probe._enable_probe = probe._check_pre_triggered = lambda: None
probe.start_probe_session(None)
# Two samples at a point, the second one after a retract, then the next point
for position[:] in (10., 10., 4., 0.), (10.00001, 10., 2., 0.), (60., 10., 4., 0.), (60., 10., 2., 0.), (60., 60., 4., 0.):
    probe._probe_prepare()
    print(len(waits), end=" ")
print(set(waits))
""")
        self.assertEqual("1 1 2 2 3 {0.7}", out.strip())

    def test_a_late_first_answer_does_not_make_the_clock_wrong(self):
        """Klipper's own code, and an MCU with a perfect clock. One of its first answers is late."""
        out = harness.run("docker", "run", "--rm", "-i", "--entrypoint", "/opt/venv/bin/python", KLIPPER, "-", input="""
import sys
sys.path.insert(0, "/opt/klipper/klippy")
from clocksync import ClockSync
FREQ = 72e6
class Fake:
    \"\"\"The reactor, the line and the MCU\"\"\"
    NOW, now, asked = 0., 100., 0
    def __init__(self, late, by):
        self.msgparser, self.late, self.by = self, late, by
    def __getattr__(self, name):
        return lambda *args: self
    def monotonic(self):
        return self.now
    def pause(self, until):
        self.now = until
    def get_constant_float(self, name):
        return FREQ
    def send_with_response(self, *command):
        sent = self.now
        there = sent + .0005 + (self.by if self.asked == self.late else 0.)
        self.now, self.asked = there + .0005, self.asked + 1
        clock = int(there * FREQ)
        return {"high": clock >> 32, "clock": clock & 0xffffffff, "#sent_time": sent, "#receive_time": self.now}
wrong = []
for by in .003, .01, .04:
    for late in 0, 1, 4, 5:
        fake = Fake(late, by)
        sync = ClockSync(fake)
        sync.connect(fake)
        start = fake.now
        for second in range(20):
            fake.now = start + second
            wrong.append(abs(sync.estimated_print_time(fake.now) - fake.now))
            sync._handle_clock(fake.send_with_response())
print("%.3f" % max(wrong))
""")
        # Without the patch 0.29 s. A later answer that is late does no harm
        self.assertLess(float(out), 0.02)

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

    def test_the_owner_has_changed_a_value_that_is_in_the_profile_now(self):
        """Theirs stays, and Klipper runs as before"""
        for change in "s/G1 X472.7 F600/G1 X473.0 F600/", "s/^sensitivity: -2000/sensitivity: -2100/":
            said, text = self.updated("cp /opt/earlier-config/2026-12-28/*.cfg . && sed -i '%s' printer.cfg" % change)
            self.assertIn("SAME", said)
            self.assertIn("KLIPPER 0", said)
            self.assertNotIn("printer_profile.cfg", text)

    def test_merge(self):
        def merge(base, mine, new):
            return config_update.merge(base.split(), mine.split(), new.split())
        self.assertEqual("a X c d Y".split(), merge("a b c d", "a X c d", "a b c d Y")[0])
        self.assertEqual("a X Y d".split(), merge("a b c d", "a X c d", "a b Y d")[0][:4])
        self.assertEqual(("a X c".split(), []), merge("a b c", "a X c", "a X c"))
        self.assertEqual(["Y"], merge("a b c", "a X c", "a Y c")[1])
        self.assertEqual(["Y"], merge("a c", "a X c", "a Y c")[1])
        self.assertEqual("a c Y".split(), merge("a b c", "a c", "a b c Y")[0])


class Things:
    """As much of Klipper as print_first_tool.py needs."""
    def __init__(self, **objects):
        self.objects = objects

    def get_printer(self):
        return self

    def load_object(self, _config, name):
        return self.objects[name]

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)


class Busy(unittest.TestCase):
    def test_the_spool_of_a_box_that_is_gone(self):
        """A file with one color starts with the loaded spool, but not with one of a missing box."""
        with tempfile.NamedTemporaryFile(suffix=".gcode") as file:
            for index, boxes, expected in (2, 1, 2), (4, 2, 4), (4, 1, 0), (-1, 1, 0):
                ace = mock.Mock(get_status=lambda _, index=index: {"current_index": index})
                first = print_first_tool.PrintFirstTool(Things(
                    virtual_sdcard=mock.Mock(file_path=lambda: file.name), ace=ace,
                    **{"ace_instance_%d" % i: True for i in range(boxes)}))
                self.assertEqual({"tool": expected}, first.get_status(0), (index, boxes))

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


class Flow(unittest.TestCase):
    def measure(self, gaps):
        """How often it measures one value, if so many times in a row a part does not arrive."""
        flow = object.__new__(flow_calibration.FlowCalibration)
        flow.printer, flow.extruder, flow.toolhead = mock.MagicMock(), mock.Mock(), mock.Mock()
        ends = [0.4, 1.0, 1.4]
        flow.toolhead.get_position = lambda: [0., 0., 0., 0.]
        flow.toolhead.register_lookahead_callback = lambda call: call(
            ends[(flow.toolhead.manual_move.call_count - 1) % 3])

        def arrive():
            tries = flow.toolhead.wait_moves.call_count
            flow.samples += [(i / 200, 20000 if 80 <= i < 200 else 10000) for i in range(280)
                             if tries > gaps or not 85 < i < 105]
        flow.toolhead.wait_moves.side_effect = arrive
        try:
            self.assertAlmostEqual(0, flow.measure(.04, 3.))
        finally:
            self.tries = flow.toolhead.wait_moves.call_count

    def test_a_gap_in_the_measurements(self):
        """One short delay on the network ended the whole calibration."""
        for gaps in 0, 1, 3:
            self.measure(gaps)
            self.assertEqual(gaps + 1, self.tries)
        with self.assertRaisesRegex(flow_calibration.NotFound, "missing"):
            self.measure(100)
        self.assertEqual(flow_calibration.TRIES, self.tries)


if __name__ == "__main__":
    unittest.main()
