"""The Klipper config: what differs from upstream, and whether Klipper accepts
it for a Kobra MCU."""
import difflib
import unittest

import harness

SIM, KLIPPER = "k3m-lan-klipper/sim", "k3m-lan-klipper/klipper"


def cat(image, path):
    return harness.run("docker", "run", "--rm", "--entrypoint", "cat", image, path)


class Config(unittest.TestCase):
    def changes(self, upstream, ours):
        diff = difflib.unified_diff(
            cat(SIM, "/sim/reference/" + upstream).split("\n"),
            cat(KLIPPER, "/opt/default-config/" + ours).split("\n"), n=0, lineterm="")
        return [line for line in diff if line[:3] not in ("---", "+++") and line[:2] != "@@"]

    def test_only_a_few_lines_differ_from_upstream(self):
        self.assertEqual([
            "-path: /home/k3mklipper/printer_data/gcodes", "+path: /opt/printer_data/gcodes",
            "-serial : /dev/ttyGS0", "+serial : /run/k3m/mcu",
            "-serial : /dev/ttyGS1", "+serial : /run/k3m/nozzle_mcu",
            "+[print_first_tool]", "+",
            "+# Two switches in Mainsail: does a print start with these calibrations?",
            '+# "value" only counts until the switch is used for the first time.',
            "+[print_calibration]", "+file: ~/printer_data/config/print_calibration.json", "+",
            "+[output_pin Bed_Mesh_Before_Print]", "+pin: print_calibration:bed_mesh", "+value: 1", "+",
            "+[output_pin Resonance_Test_Before_Print]", "+pin: print_calibration:resonance", "+value: 0", "+",
            "-  {% if ace_pin_enabled and not has_tool_param %}",
            "+  {% set first_tool = printer.print_first_tool.tool %}",
            "+  {% if ace_pin_enabled and not has_tool_param and first_tool < 0 %}",
            "+  {% elif ace_pin_enabled %}",
            "+    {% set TOOL = first_tool %}",
            '+    { action_respond_info("G9111: TOOL not passed, the print starts with T%d" % TOOL) }',
            "-    # --- BED MESH LOGIC (Temperature Based) ---",
            "-  {% set bed_int = BEDTEMP|int %}", '-  {% set MESH_NAME = "BED_" ~ bed_int %}', "-",
            "-  {% if printer.bed_mesh.profiles[MESH_NAME] is defined %}",
            """-      RESPOND TYPE=echo MSG="Bed mesh '{MESH_NAME}' found. Loading profile..." """.rstrip(),
            "-      BED_MESH_PROFILE LOAD={MESH_NAME}", "-  {% else %}",
            """-      RESPOND TYPE=echo MSG="Bed mesh '{MESH_NAME}' not found. Generating adaptive mesh..." """.rstrip(),
            "-      BED_MESH_CALIBRATE PROFILE=adaptive ADAPTIVE=1", "-  {% endif %}",
            "+    # --- CALIBRATION, see [print_calibration] ---",
            "+  PRINT_RESONANCE_TEST AXIS=X", "+  PRINT_RESONANCE_TEST AXIS=Y",
            "+  PRINT_BED_MESH BEDTEMP={BEDTEMP|int}",
        ], self.changes("printer_K3M.cfg", "printer.cfg"))
        self.assertEqual(
            ["-value: 1", "+value: 0", "+protocol: ace1_json", "+virtual_port: /run/k3m/ace",
             "+moonraker_lane_sync_enabled: False"],
            [line.split(" #")[0].rstrip() for line in self.changes("ace_K3M.cfg", "ace_K3M.cfg")])
        for name in "ace_macros_generic.cfg", "printer_generic_macros.cfg":
            self.assertEqual([], self.changes(name, name))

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


if __name__ == "__main__":
    unittest.main()
