"""tools/probe-printer.sh: reads only, answers the questions, masks secrets."""
import unittest

import harness

# As they would appear on a printer. Addresses are from the ranges that are
# reserved for documentation.
SECRETS = {
    "device id": "CLOUDDEVICE0042", "Wi-Fi name": "Smith Family", "MAC": "00:00:5e:00:53:01",
    "IP": "192.0.2.77", "IPv6": "2001:db8::77", "serial number": "SN99887766",
    "Wi-Fi password": "horse", "token": "tok3nvalue", "host name": "smiths-printer",
}
SETUP = """
printf %s CLOUDDEVICE0042 > /useremain/dev/device_id
mkdir -p /userdata/wifi
printf 'network={\\n ssid="Smith Family"\\n psk="correct horse"\\n}\\n' > /userdata/wifi/wpa.conf
printf '[mcu]\\nserial: /dev/ttyS3\\nbaud: 576000\\n[extruder]\\nstep_pin: PA0\\n[mcu nozzle_mcu]\\nserial: /dev/ttyS0\\n' \
    > /userdata/app/gk/printer_data/config/printer.generated.cfg
printf 'mcu-"v1.4.2"\\nnozzle_mcu-"v1.4.2"\\nmcu-"v1.4.2"\\n' > /tmp/mcu_info.txt
touch /userdata/app/gk/wifi_off.flag
"""
# A process whose command line has everything in it
LEAK = """
exec 3< /dev/ttyS3
exec /printer/bin/sh -c 'sleep 60; :' socat 'Smith Family' 192.0.2.77 192.0.2.78 2001:db8::77 \
    00:00:5e:00:53:01 serialno=SN99887766 token=tok3nvalue 'psk="correct horse"' CLOUDDEVICE0042 smiths-printer
"""


class Probe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.box = harness.Printer("probe", "--hostname", "smiths-printer", FAKE_ACE=1)
        cls.box.sh(SETUP)
        cls.box.background(LEAK)
        cls.before = cls.box.changed_files()
        script = (harness.ROOT / "tools/probe-printer.sh").read_text()
        # As documented: ssh root@PRINTER_IP sh -s < probe-printer.sh
        cls.report = harness.run(
            "docker", "exec", "-i", "-e", "PATH=/printer/bin", cls.box.name,
            "/printer/bin/sh", "-s", input=script)
        cls.after = cls.box.changed_files()

    @classmethod
    def tearDownClass(cls):
        cls.box.remove()

    def test_answers(self):
        lines = self.report.split("\n")
        for line in ("model id: 20026 (K3M", "firmware: 2.5.3.4", "rinkhals: 20261214_01_test",
                     "socat version 1.7.4.4", "range: yes", "setsockopt-listen: yes",
                     "eth0: wired", "no two interfaces in the same network",
                     "[mcu nozzle_mcu]", "serial: /dev/ttyS0", 'nozzle_mcu-"v1.4.2"',
                     "Wi-Fi on the touchscreen: off", "left the bus", "(done)"):
            self.assertTrue(any(line in l for l in lines), line)
        self.assertEqual(1, lines.count('mcu-"v1.4.2"'))
        self.assertEqual([], [l for l in lines if "step_pin" in l or "MISSING" in l])

    def test_port_users(self):
        for port in "ttyS3", "ttyS0":
            line = next(l for l in self.report.split("\n") if l.startswith("/dev/%s:" % port))
            self.assertRegex(line, r"gklib\(\d+\)")

    def test_masks_everything(self):
        lines = self.report.split("\n")
        self.assertTrue(any("socat <masked>" in l for l in lines),
                        "the process with the secrets is not in the report")
        for what, value in SECRETS.items():
            self.assertEqual([], [l for l in lines if value in l], what)

    def test_changes_nothing(self):
        # The simulated ACE leaves and rejoins the USB bus in the meantime
        before, after = ([f for f in files if "/tmp/usb-ttyACM" not in f]
                         for files in (self.before, self.after))
        self.assertEqual(before, after)

    def test_uses_no_writing_command(self):
        """The simulation cannot show writes to /sys or /proc, so check the text."""
        code = [line.split(" #")[0] for line in
                (harness.ROOT / "tools/probe-printer.sh").read_text().split("\n")
                if not line.lstrip().startswith("#")]
        for line in code:
            rest = line.replace(" -> ", "").replace("2> /dev/null", "").replace("> /dev/null", "").replace("2>&1", "")
            for word in ("<masked>", "<mac>", "<ip>", "<ipv6>", "<id>"):
                rest = rest.replace(word, "")
            self.assertNotIn(">", rest, line)
            self.assertNotRegex(
                rest, r"(^|[|;&(]|\b(then|do|else))\s*(rm|mv|cp|kill|touch|mkdir|tee|dd|chmod|chown|mount|insmod|modprobe|"
                      r"reboot|set_app_property|sed -i|curl|wget|nc)\b", line)


if __name__ == "__main__":
    unittest.main()
