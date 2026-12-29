"""The printer app under BusyBox ash, with Rinkhals' own tools.sh."""
import importlib.util
import json
import re
import sys
import time
import unittest
import unittest.mock

import harness

APP = "/useremain/home/rinkhals/apps/90-lan-tunnel-k3m"
RINKHALS = ". /useremain/rinkhals/.current/tools.sh\n"
PORTS = 7003, 7005, 7010, 7011, 7012, 7020, 7021
GCODES = "/useremain/app/gk/gcodes"


class App(unittest.TestCase):
    env = {}

    def setUp(self):
        self.box = harness.Printer("app-" + self._testMethodName[5:].replace("_", "-"),
                                   **self.env.get(self._testMethodName, {}))
        self.addCleanup(self.box.remove)
        self.address = self.box.sh(
            "ifconfig eth0 | sed -n 's/.*inet addr:\\([0-9.]*\\).*/\\1/p'").strip()
        # While a script starts a program, there are two processes of its name for a moment
        self.wait(lambda: len(self.pids("gklib")) == 1)
        self.gklib = self.pids("gklib")

    env["test_start_returns_in_time_when_gklib_is_slow"] = dict(GKLIB_STOP_SECONDS=8)
    env["test_kills_a_hanging_gklib"] = dict(GKLIB_STOP_SECONDS=60)
    env["test_opens_when_the_address_is_back"] = dict(GKLIB_STOP_SECONDS=4)
    env["test_start_and_stop_while_goklipper_comes_back"] = dict(GKLIB_WITHOUT_SOCKET=1)

    # Helpers

    def pids(self, name):
        """Processes with exactly this name."""
        return self.box.sh("for d in /proc/[0-9]*; do read -r n < $d/comm && [ \"$n\" = %s ]"
                           " && echo ${d#/proc/}; done 2> /dev/null; true" % name).split()

    client = None

    def set(self, **properties):
        """Without another one, the printer itself is the allowed client."""
        self.client = properties.setdefault("allowed_client", self.client or self.address)
        self.box.sh(RINKHALS + "\n".join(
            "set_app_property 90-lan-tunnel-k3m %s '%s'" % i for i in properties.items()))

    def app(self, command):
        """Returns exit code and output."""
        # 2>&1: else both come on lines of their own, in any order
        out = self.box.sh("cd /; %s/app.sh %s 2>&1; echo \"exit $?\"" % (APP, command))
        code = re.search(r"exit (\d+)\n$", out)
        self.assertTrue(code, "no exit code in " + repr(out))
        return int(code[1]), out[:code.start()]

    def listeners(self):
        """Addresses and ports that are open, without the printer's SSH."""
        out = self.box.sh("awk '$4 == \"0A\" { print $2 }' /proc/net/tcp")
        return sorted("%s:%d" % (".".join(str(b) for b in reversed(bytes.fromhex(a))), int(p, 16))
                      for a, p in (line.split(":") for line in out.split()) if int(p, 16) != 22)

    def wait(self, condition, seconds=10):
        end = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), end, "timeout")
            time.sleep(0.2)

    def start(self):
        self.set(bind_address=self.address)
        code, out = self.app("start")
        self.assertEqual(0, code, out)
        self.wait(lambda: self.address + ":7021" in self.listeners())

    def assertRefuses(self, message):
        """start fails with the message and leaves everything as it was. So
        does the stop that Rinkhals calls after a failed start."""
        before = self.box.changed_files()
        code, out = self.app("start")
        self.assertNotEqual(0, code)
        self.assertIn(message, out)
        self.app("stop")
        self.assertEqual(self.gklib, self.pids("gklib"), "gklib was touched")
        new = [f for f in self.box.changed_files() if f not in before]
        self.assertEqual([], [f for f in new if "/tmp/rinkhals" not in f])

    # Refusing

    def test_wrong_model(self):
        self.box.sh("echo '\"modelId\" : \"20025\"' > /userdata/app/gk/config/api.cfg")
        self.set(bind_address=self.address)
        self.assertRefuses("only for the Kobra 3 Max")

    def test_unknown_model(self):
        self.box.sh("rm /userdata/app/gk/config/api.cfg")
        self.set(bind_address=self.address)
        self.assertRefuses("only for the Kobra 3 Max")

    def test_a_v2_that_rinkhals_does_not_know(self):
        """KOBRA_MODEL_CODE is empty then. The server hears which printer it is."""
        self.box.sh("echo '\"modelId\" : \"20032\"' > /userdata/app/gk/config/api.cfg;"
                    " printf 'max_accel:1\\ndevice_type: Anycubic Kobra 3 Max V2\\n[mcu]\\n' > /userdata/app/gk/printer.cfg")
        self.assertEqual("", self.box.sh(RINKHALS + "echo $KOBRA_MODEL_CODE").strip())
        self.start()
        said = json.loads(self.box.sh("echo '{\"do\": \"version\"}' | %s/files.py /tmp" % APP))
        self.assertEqual(("20032", "Anycubic Kobra 3 Max V2"), (said["model"], said["device_type"]))
        self.app("stop")
        self.wait(lambda: not self.listeners())

    def test_no_settings(self):
        self.assertRefuses("allowed_client is not set")

    def test_waits_for_the_network(self):
        """Not on Wi-Fi instead, and GoKlipper keeps running until then."""
        harness.run("docker", "exec", self.box.name, "sh", "-c",
                    "ip addr flush dev eth0 && ip link add wlan0 type veth peer name x0 &&"
                    " ip addr add 198.51.100.7/24 dev wlan0 && ip link set wlan0 up")
        for settings in dict(allowed_client="192.0.2.50"), dict(bind_address=self.address):
            self.set(**settings)
            code, out = self.app("start")
            self.assertEqual(0, code, out)
            time.sleep(3)
            self.assertIn("Status: started", self.app("status")[1])
            self.assertEqual((self.gklib, []), (self.pids("gklib"), self.listeners()))
            self.app("stop")
            self.assertIn("Status: stopped", self.app("status")[1])
            self.assertEqual(self.gklib, self.pids("gklib"))
        self.app("start")
        harness.run("docker", "exec", self.box.name, "ip", "addr", "add",
                    self.address + "/16", "dev", "eth0")
        self.wait(lambda: self.address + ":7021" in self.listeners(), 15)

    def test_waits_for_an_address_that_stays(self):
        """The printer may have one for a moment while it starts, and none right after that."""
        self.set(allowed_client="192.0.2.50")
        out = self.box.sh("""
            sed '/^case "$1" in/,$d; s|^APP_ROOT=.*|APP_ROOT=%s|' %s/app.sh > /tmp/functions.sh
            . /tmp/functions.sh
            echo 0 > /tmp/asked
            wired_addresses() {
                read -r asked < /tmp/asked
                echo $((asked + 1)) > /tmp/asked
                case $asked in 1 | [5-9]*) echo 198.51.100.7 ;; esac
            }
            interface_of_address() { [ -z "$1" ] || echo eth7; }
            wait_for_network 2>&1
            echo "address $BIND_ADDRESS" """ % (APP, APP))
        self.assertIn("address 198.51.100.7", out)
        self.assertNotIn("not starting", out)

    def test_two_wired_addresses(self):
        harness.run("docker", "exec", self.box.name, "sh", "-c",
                    "ip link add eth1 type veth peer name x1 &&"
                    " ip addr add 198.51.100.7/24 dev eth1 && ip link set eth1 up")
        self.set(allowed_client="192.0.2.50")
        self.assertRefuses("set bind_address to one of:")

    def test_foreign_address(self):
        for address in "192.0.2.1", "0.0.0.0", "eth0", self.address + "0":
            self.set(bind_address=address)
            self.assertRefuses("is not an address of this printer")

    def test_loopback_address(self):
        self.set(bind_address="127.0.0.1")
        self.assertRefuses("needs a wired network")

    def test_wifi_address(self):
        harness.run("docker", "exec", self.box.name, "sh", "-c",
                    "ip link add wlan0 type veth peer name x0 &&"
                    " ip addr add 198.51.100.7/24 dev wlan0 && ip link set wlan0 up")
        self.set(bind_address="198.51.100.7")
        self.assertRefuses("needs a wired network")

    def test_wifi_in_the_same_network(self):
        """Listening on the cable's address does not keep the data off Wi-Fi."""
        harness.run("docker", "exec", self.box.name, "sh", "-c",
                    "ip link add wlan0 type veth peer name x0 && ip link set wlan0 up &&"
                    " ip route add $(ip -4 route show dev eth0 scope link | cut -d ' ' -f 1)"
                    " dev wlan0 metric 600")
        self.set(bind_address=self.address)
        self.assertRefuses("wlan0 is in the same network as eth0")

    def test_bad_client_address(self):
        self.set(bind_address=self.address, allowed_client="1.2.3.4,fork")
        self.assertRefuses("is not an IPv4 address")

    def test_serial_port_in_use(self):
        self.box.background("exec sleep 100 3< /dev/ttyS0")
        self.set(bind_address=self.address)
        self.assertRefuses("an MCU port is in use by")

    def test_tcp_port_in_use(self):
        self.box.background("exec socat TCP4-LISTEN:7005 STDOUT")
        self.set(bind_address=self.address)
        self.assertRefuses("TCP port 7005 is in use")
        # The same on a kernel without IPv6, as the printer's
        self.box.sh("sed -i s,/proc/net/tcp6,/proc/net/none, %s/app.sh" % APP)
        self.assertIn("/proc/net/none", self.box.sh("cat %s/app.sh" % APP))
        self.assertRefuses("TCP port 7005 is in use")

    def test_missing_device(self):
        self.set(bind_address=self.address, nozzle_device="/dev/ttyS9")
        self.assertRefuses("/dev/ttyS9 does not exist")

    # Running

    def test_start_status_stop(self):
        self.box.sh("mkdir -p /tmp/rinkhals; echo > /tmp/rinkhals/gklib.log")
        # Neither of these may be ended: one only has gklib in its arguments,
        # the other is somebody else's socat
        self.box.background("exec tail -f /tmp/rinkhals/gklib.log")
        self.box.background("exec socat TCP4-LISTEN:7999 STDOUT")
        # gkapi keeps its old logs, which would fill the memory. The current one stays.
        self.box.sh("touch /tmp/gkapi.log /tmp/gkapi-1970-01-01T00-00-00.000.log")
        self.assertIn("Status: stopped", self.app("status")[1])
        before = self.box.changed_files()

        self.start()
        self.assertEqual([self.address + ":%d" % p for p in PORTS],
                         [l for l in self.listeners() if not l.endswith(":7999")])
        self.assertEqual([], self.pids("gklib"))
        self.assertEqual("started", self.box.sh(
            RINKHALS + "get_app_status 90-lan-tunnel-k3m").strip())
        own = re.search("PIDs: (.*)", self.app("status")[1])[1].split()
        self.assertEqual(len(PORTS) + 1, len(own))

        self.assertEqual("Mainsail", self.box.sh("ls " + GCODES).strip())
        self.wait(lambda: self.box.sh("ls /tmp/gkapi*").split() == ["/tmp/gkapi.log"])

        # A second start changes nothing
        self.assertIn("already running", self.app("start")[1])
        self.assertEqual(own, re.search("PIDs: (.*)", self.app("status")[1])[1].split())

        # A connected client is a child process, and has to go as well
        self.box.background("exec socat -u TCP4:%s:7003 STDOUT" % self.address)
        self.wait(lambda: len(self.pids("socat")) == len(PORTS) + 3)
        code, out = self.app("stop")
        self.assertEqual(0, code, out)
        self.assertEqual("stopped", self.box.sh(
            RINKHALS + "get_app_status 90-lan-tunnel-k3m").strip())
        self.wait(lambda: len(self.pids("socat")) == 1)
        self.assertEqual(["0.0.0.0:7999"], self.listeners())
        self.assertEqual("", self.box.sh("ls " + GCODES))
        self.assertEqual(1, len(self.pids("tail")))

        # GoKlipper runs again, started as Rinkhals does it
        self.wait(lambda: len(self.pids("gklib")) == 1)
        self.assertEqual(["gklib -a /tmp/unix_uds1 rinkhals_gklib.cfg USE_MUTABLE_CONFIG=1"],
                         self.box.sh("cat /tmp/gklib.started").strip().split("\n")[1:])
        gklib = self.pids("gklib")
        self.app("stop")
        time.sleep(1)
        self.assertEqual(gklib, self.pids("gklib"), "stop twice started a second gklib")

        # It wrote to /tmp only, apart from the settings that set_app_property saved
        new = [f[2:] for f in self.box.changed_files() if f not in before]
        self.assertEqual([], [f for f in new if not f.startswith("/tmp") and
                              not f.startswith("/useremain/home/rinkhals/apps/90-lan-tunnel-k3m.config")
                              and f not in ("/useremain", "/useremain/home", "/useremain/home/rinkhals",
                                            "/useremain/home/rinkhals/apps",
                                            # The server's files were linked here
                                            "/useremain/app", "/useremain/app/gk", GCODES)])

    def test_the_mcus_come_before_the_boxes(self):
        """Each time the server looks for a box, programs start here, on the only core. An MCU that
        has to wait for them ends homing or a print."""
        self.start()
        nice = {}
        for line in self.box.sh("for d in /proc/[0-9]*; do echo \"$(sed 's/^.*) //' $d/stat | cut -d ' ' -f 17)"
                                " $(tr '\\0' ' ' < $d/cmdline)\"; done 2> /dev/null; true").splitlines():
            if match := re.match(r"(-?\d+) .*TCP4-LISTEN:(\d+),", line):
                nice[int(match[2])] = int(match[1])
        self.assertEqual(sorted(PORTS), sorted(nice))
        self.assertEqual((-20, -20), (nice[7003], nice[7005]))
        self.assertEqual((0, 0, 0), (nice[7010], nice[7011], nice[7012]))

    def test_stop_resets_the_mcus(self):
        """Otherwise GoKlipper hangs when a Klipper has used them."""
        def log(text):
            return self.box.sh("cat /tmp/rinkhals/*.log; true").count(text)
        self.app("stop")
        self.assertEqual(0, log("resetting the MCUs"))
        self.start()
        self.app("stop")
        self.assertEqual((1, 0), (log("resetting the MCUs"), log("not reset")))
        self.wait(lambda: len(self.pids("gklib")) == 1)
        self.app("stop")
        self.assertEqual(1, log("resetting the MCUs"))

    def test_moonraker_stops_with_goklipper(self):
        """And only starts again if it was running before. Right after power-on
        it says "stopped", but its script is already starting it."""
        app = "/useremain/rinkhals/test/home/rinkhals/apps/40-moonraker"
        self.box.sh("mkdir -p %s && cp %s/app.json %s/ && cat > %s/app.sh" % (app, APP, app, app)
                    + """ << 'X'
#!/bin/sh
case $1 in
    status) [ -e /tmp/moonraker ] && echo "Status: started" || echo "Status: stopped" ;;
    start) touch /tmp/moonraker ;;
    stop) rm -f /tmp/moonraker; kill_by_name moonraker.sh 15 ;;
esac
X
sed -i '2i . /useremain/rinkhals/.current/tools.sh' %s/app.sh; chmod +x %s/app.sh
echo 'sleep 4; touch /tmp/moonraker' > /tmp/moonraker.sh""" % (app, app))
        for before, running in ("touch /tmp/moonraker", 1), ("exec sh /tmp/moonraker.sh", 1), ("true", 0):
            self.box.background(before)
            time.sleep(.5)
            self.start()
            time.sleep(4)
            self.assertEqual("0", self.box.sh("ls /tmp | grep -cx moonraker; true").strip())
            # Rinkhals' functions change APP_ROOT
            self.assertIn("EXEC:%s/ace-relay.sh" % APP,
                          self.box.sh("cat /proc/[0-9]*/cmdline | tr '\\0' ' '"))
            self.app("stop")
            self.wait(lambda: len(self.pids("gklib")) == 1)
            time.sleep(3)   # it comes after GoKlipper
            self.assertEqual(str(running),
                             self.box.sh("ls /tmp | grep -cx moonraker; true").strip())
            self.box.sh("rm -f /tmp/moonraker")

    def test_start_returns_in_time_when_gklib_is_slow(self):
        """Rinkhals gives an app 5 seconds, then it calls stop."""
        self.set(bind_address=self.address)
        out = self.box.sh(RINKHALS + "start_app 90-lan-tunnel-k3m 5")
        self.assertNotIn("Timeout", out)
        self.assertIn("Status: started", self.app("status")[1])
        self.wait(lambda: len(self.listeners()) == len(PORTS), 15)
        self.assertEqual([], self.pids("gklib"))

    def test_kills_a_hanging_gklib(self):
        self.set(bind_address=self.address)
        self.app("start")
        self.wait(lambda: len(self.listeners()) == len(PORTS), 25)
        self.assertEqual([], self.pids("gklib"))

    def test_stop_while_starting(self):
        self.set(bind_address=self.address)
        self.app("start")
        self.app("stop")
        self.wait(lambda: len(self.pids("gklib")) == 1)
        time.sleep(4)
        self.assertEqual([], self.listeners())

    def test_start_and_stop_while_goklipper_comes_back(self):
        """The background part of "stop" has the MCU ports open while it resets them."""
        hold = """
            until pid=$(grep -l '[r]eset-mcu.py' /proc/[0-9]*/cmdline 2> /dev/null | cut -d / -f 3); [ -n "$pid" ]; do
                sleep 0.05
            done
            kill -STOP $pid"""
        for command, gklibs in ("start", 0), ("stop", 1):
            self.start()
            self.app("stop")
            self.box.sh(hold)  # in the second try, after 30 seconds
            code, out = self.app(command)
            self.assertEqual(0, code, out)
            self.wait(lambda: len(self.pids("gklib")) == gklibs
                      and len(self.listeners()) == len(PORTS) * (command == "start"))
            self.assertEqual("", self.box.sh("grep -l '[r]eset-mcu.py' /proc/[0-9]*/cmdline 2> /dev/null; true"))
            time.sleep(3)
            self.assertEqual(gklibs, len(self.pids("gklib")))
            self.app("stop")

    def test_dead_listener_closes_the_tunnel(self):
        self.start()
        self.box.sh("kill -9 $(ps | grep '[T]CP4-LISTEN:7005' | awk '{print $1}')")
        self.wait(lambda: "Status: stopped" in self.app("status")[1])
        self.assertEqual([], self.listeners())

    def test_opens_when_the_address_is_back(self):
        """After its cable was plugged in, the printer has none for a moment. This may be when the
        listeners open."""
        for settings in dict(allowed_client="192.0.2.50"), dict(bind_address=self.address):
            self.set(**settings)
            self.assertEqual(0, self.app("start")[0])
            harness.run("docker", "exec", self.box.name, "ip", "addr", "flush", "dev", "eth0")
            log = lambda: self.box.sh("cat /tmp/90-lan-tunnel-k3m/tunnel.log")
            self.wait(lambda: "the tunnel did not open, trying again" in log(), 15)
            self.assertNotIn("tunnel is open", log())
            time.sleep(2)
            self.assertIn("Status: started", self.app("status")[1])
            harness.run("docker", "exec", self.box.name, "ip", "addr", "add",
                        self.address + "/16", "dev", "eth0")
            self.wait(lambda: "tunnel is open on " + self.address in log(), 15)
            self.assertEqual(["%s:%d" % (self.address, p) for p in PORTS], self.listeners())
            self.assertIn("Status: started", self.app("status")[1])
            self.app("stop")
            self.wait(lambda: len(self.pids("gklib")) == 1)
            self.assertEqual([], self.listeners())

    def test_stop_leaves_gklib_off_when_a_port_is_in_use(self):
        """Another Klipper has the MCUs: do not start a second one."""
        self.box.sh("kill -9 %s" % self.gklib[0])
        self.box.background("exec sleep 100 3< /dev/ttyS3")
        self.assertIn("not starting gklib", self.app("stop")[1])
        self.assertEqual([], self.pids("gklib"))

    def test_finds_its_address(self):
        """Without bind_address, and not the one of Wi-Fi."""
        harness.run("docker", "exec", self.box.name, "sh", "-c",
                    "ip link add wlan0 type veth peer name x0 &&"
                    " ip addr add 198.51.100.7/24 dev wlan0 && ip link set wlan0 up")
        self.set(allowed_client="192.0.2.50")
        code, out = self.app("start")
        self.assertEqual(0, code, out)
        self.wait(lambda: len(self.listeners()) == len(PORTS))
        self.assertEqual([self.address + ":%d" % p for p in PORTS],
                         self.listeners())

    def test_follows_a_new_address(self):
        self.set(allowed_client="192.0.2.50")
        self.app("start")
        self.wait(lambda: self.address + ":7021" in self.listeners())
        harness.run("docker", "exec", self.box.name, "ip", "addr", "flush", "dev", "eth0")
        time.sleep(6)
        self.assertEqual(["%s:%d" % (self.address, p) for p in PORTS], self.listeners())
        harness.run("docker", "exec", self.box.name, "ip", "addr", "add",
                    "198.51.100.7/24", "dev", "eth0")
        self.wait(lambda: ["198.51.100.7:%d" % p for p in PORTS] == self.listeners(), 15)
        self.assertIn("Status: started", self.app("status")[1])
        self.assertEqual([], self.pids("gklib"))
        self.app("stop")
        self.assertEqual([], self.listeners())

    def test_keeps_the_address_of_the_settings(self):
        self.start()
        harness.run("docker", "exec", self.box.name, "sh", "-c",
                    "ip addr flush dev eth0 && ip addr add 198.51.100.7/24 dev eth0")
        time.sleep(7)
        self.assertEqual(["%s:%d" % (self.address, p) for p in PORTS], self.listeners())

    def test_allowed_client(self):
        self.set(allowed_client="192.0.2.50")
        self.start()
        out = self.box.sh("socat -u TCP4:%s:7003 STDOUT; true" % self.address)
        self.assertEqual("", out)
        self.assertIn("refusing connection", self.box.sh("cat /tmp/90-lan-tunnel-k3m/tunnel.log"))

    def test_key(self):
        """The right address is not enough: an open connection gets nothing from the MCU,
        and nothing gets there. With the key, it is the same line as without."""
        key = "5a" * 32
        self.box.sh("(umask 077; echo %s > %s.key)" % (key, APP))
        self.start()
        log = "cat /tmp/90-lan-tunnel-k3m/tunnel.log"
        self.assertIn("with the key", self.box.sh(log))
        for port in PORTS:
            out = self.box.sh("head -c 100 /dev/zero | socat -t 2 - TCP4:%s:%d | wc -c" % (self.address, port))
            # The question for the key, nothing else
            self.assertEqual("36", out.strip())
        self.assertEqual(len(PORTS), self.box.sh(log).count("wrong key"))
        self.assertEqual(0, len(self.pids("ace-relay.sh")) + len(self.pids("files.py")))

        def connect(key):
            self.box.sh("echo %s > /tmp/key" % key)
            return self.box.sh("printf '{\"do\": \"list\"}\\n' > /tmp/ask; %s/door.py %s 7021 /tmp/key"
                               " 'OPEN:/tmp/ask!!OPEN:/tmp/said,creat,trunc' 2>&1; cat /tmp/said 2> /dev/null; true"
                               % (APP, self.address))
        self.assertIn("not the printer that was set up", connect("a5" * 32))
        self.assertEqual({"files": {}}, json.loads(connect(key)))

    def test_print_files(self):
        """What the server may read and write through port 7021."""
        def ask(request, content=""):
            out = self.box.sh("printf '%%s\\n%%s' '%s' '%s' | %s/files.py /tmp/files" % (
                json.dumps(request), content, APP))
            line, _, rest = out.partition("\n")
            return json.loads(line), rest
        self.box.sh("mkdir -p /tmp/files; chmod +x %s/files.py; touch /tmp/files/preview.png;"
                    " echo secret > /tmp/x.gcode; echo G28 > %s/a.gcode" % (APP, GCODES))
        self.assertEqual({}, ask(dict(do="put", name="b/c.gcode", size=3, time=5), "G1\n")[0])
        self.assertEqual({"files": {"b/c.gcode": [3, 5]}}, ask(dict(do="list"))[0])
        self.assertEqual(({"size": 3}, "G1\n"), ask(dict(do="get", path="/tmp/files/b/c.gcode")))
        self.assertEqual(({"size": 4}, "G28\n"), ask(dict(do="get", path=GCODES + "/a.gcode")))
        for request in (dict(do="get", path="/tmp/x.gcode"), dict(do="get", path="/etc/passwd"),
                        dict(do="get", path=GCODES + "/../../../../tmp/x.gcode"),
                        dict(do="put", name="../x.gcode", size=0, time=5),
                        dict(do="put", name="b/x.sh", size=0, time=5), dict(do="delete", name="/tmp/x.gcode")):
            self.assertIn("not a print file", ask(request)[0].get("error", ""), request)
        self.assertIn("ended within", ask(dict(do="put", name="d.gcode", size=9, time=5), "G1")[0]["error"])
        self.assertEqual({}, ask(dict(do="delete", name="b/c.gcode"))[0])
        self.assertEqual("preview.png", self.box.sh("ls /tmp/files").strip())

        # The spools, in GoKlipper's settings
        path = "/userdata/app/gk/config/ams_config.cfg"
        self.assertEqual({"spools": {}}, ask(dict(do="spools"))[0])
        spool = {"type": "PLA+", "color": [1, 2, 3]}
        self.assertEqual({}, ask(dict(do="set_spools", spools={"1": spool}))[0])
        self.assertEqual({"spools": {"1": spool}}, ask(dict(do="spools"))[0])
        self.assertEqual({"auto_refill": True, "flush_multiplier": 1.5, "filaments": {"1": spool}},
                         json.loads(self.box.sh("cat " + path)))
        self.assertIn("not a slot", ask(dict(do="set_spools", spools={"9": spool}))[0]["error"])
        self.box.sh("echo damaged > " + path)
        self.assertEqual({"spools": {}}, ask(dict(do="spools"))[0])
        self.assertIn("not readable", ask(dict(do="set_spools", spools={"1": spool}))[0]["error"])
        self.assertEqual("damaged", self.box.sh("cat " + path).strip())

    # Installing

    def test_installing_the_package_does_not_start_it(self):
        """Builds the .swu and installs it with Rinkhals' own installer."""
        harness.run(str(harness.ROOT / "printer-app/build-swu.sh"))
        harness.run("docker", "cp", "-q", str(harness.ROOT / "dist/lan-tunnel-k3m.swu"),
                    self.box.name + ":/tmp/app.swu")
        files = "cd %s && md5sum *" % APP
        expected = self.box.sh(files)
        self.box.sh("rm -r " + APP)
        self.box.sh(RINKHALS + "install_swu /tmp/app.swu", check=False)
        self.assertEqual(expected, self.box.sh(files))
        self.assertEqual("0", self.box.sh(RINKHALS + "is_app_enabled 90-lan-tunnel-k3m").strip())
        self.assertNotIn(".enabled", self.box.sh("ls -A " + APP))
        self.assertIn("Status: stopped", self.app("status")[1])
        self.assertEqual([], self.listeners())
        self.assertEqual(self.gklib, self.pids("gklib"))

    def test_version_has_no_side_effect(self):
        """The installer calls it."""
        self.assertRegex(self.app("version")[1], r"^\d+\.\d+\.\d+\n$")
        self.assertEqual(self.gklib, self.pids("gklib"))

    def test_unknown_command(self):
        self.assertEqual(1, self.app("restart")[0])
        self.assertEqual(self.gklib, self.pids("gklib"))


if __name__ == "__main__":
    unittest.main()


class Icon(unittest.TestCase):
    """The symbol in the status bar, on a screen that is only a piece of memory."""
    TEXT, SYMBOL = b"\xf0\xf1\xf2\xff", b"\xff\xfe\xfd\xff"

    def setUp(self):
        path = harness.ROOT / "printer-app/90-lan-tunnel-k3m/icon.py"
        spec = importlib.util.spec_from_file_location("icon", path)
        self.module = importlib.util.module_from_spec(spec)
        with unittest.mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(self.module)
        self.screen = bytearray(b"\0\0\0\xff" * (480 * 272))
        self.icon = self.module.Icon(self.screen)
        self.paint(100, 171, self.TEXT)     # 250/250 degrees
        self.paint(210, 262, self.SYMBOL)

    def paint(self, first, last, dot):
        for x in range(first, last + 1):
            for y in range(6, 18):
                i = self.module.place(x, y)
                self.screen[i:i + 4] = dot

    def columns(self, colour):
        """First and last column with dots that have exactly this colour."""
        red, green, blue = colour
        dot = bytes((blue, green, red, 255))
        found = [x for x in range(272) if any(
            self.screen[i:i + 4] == dot for i in range(self.module.place(x, 0),
                                                       self.module.place(x, 24), 4))]
        return (found[0], found[-1]) if found else None

    def show(self, colour):
        """Shows it, and checks that everything else is as before."""
        self.icon.erase()
        before = bytes(self.screen)
        self.icon.show(colour)
        after = bytes(self.screen)
        self.icon.erase()
        self.assertEqual(before, bytes(self.screen), "it left something behind")
        self.icon.show(colour)
        self.assertEqual(after, bytes(self.screen))
        return self.columns(colour)

    def test_next_to_the_symbols(self):
        green, orange = self.module.GREEN, self.module.ORANGE
        self.assertEqual((190, 203), self.show(green))
        self.icon.show(orange)
        self.assertEqual((None, (190, 203)), (self.columns(green), self.columns(orange)))
        # A USB stick is plugged in and pulled out
        self.paint(188, 203, self.SYMBOL)
        self.icon.show(green)
        self.assertEqual((173, 186), self.columns(green))
        self.assertIsNone(self.columns(orange))
        self.assertEqual(self.SYMBOL, self.screen[self.module.place(190, 13):][:4])
        self.paint(188, 203, b"\0\0\0\xff")
        self.icon.show(green)
        self.assertEqual((190, 203), self.show(green))

    def test_comes_back_when_the_screen_was_painted_anew(self):
        green = self.module.GREEN
        self.icon.show(green)
        shown = bytes(self.screen)
        for first, last in (172, 209), (195, 199):
            self.paint(first, last, b"\0\0\0\xff")
            self.assertFalse(self.icon.whole())
            self.icon.show(green)
            self.assertEqual(shown, bytes(self.screen))
            self.assertTrue(self.icon.whole())

    def test_is_mended_at_once(self):
        """Without a look at the whole bar, and never over something else."""
        self.icon.show(self.module.GREEN)
        shown = bytes(self.screen)
        self.paint(172, 209, b"\0\0\0\xff")
        self.icon.wait()
        self.assertFalse(self.icon.whole())
        self.assertTrue(self.icon.mend())
        self.assertEqual(shown, bytes(self.screen))
        self.assertTrue(self.icon.whole())
        # A symbol is in its place now
        self.paint(172, 262, self.SYMBOL)
        shown = bytes(self.screen)
        self.assertFalse(self.icon.mend())
        self.assertEqual(shown, bytes(self.screen))
        # The bar is darkened behind a message
        self.paint(172, 209, b"\0\0\0\xff")
        self.paint(210, 262, b"\x33\x33\x33\xff")
        self.assertFalse(self.icon.mend())
        # The bar is gone: nothing stays behind
        self.paint(0, 271, b"\0\0\0\xff")
        self.assertFalse(self.icon.mend())
        self.assertIsNone(self.show(self.module.GREEN))

    def test_is_darkened_with_the_bar(self):
        """Behind a message."""
        self.paint(210, 262, b"\x33\x33\x33\xff")
        self.icon.show(self.module.GREEN)
        self.assertIsNone(self.columns(self.module.GREEN))
        self.assertEqual((190, 203), self.columns([c // 5 for c in self.module.GREEN]))

    def test_paints_nothing_without_room(self):
        green = self.module.GREEN
        self.icon.show(green)
        for first, last in (186, 209), (160, 175), (0, 271):    # symbols, text, a picture
            self.paint(first, last, self.SYMBOL)
            self.assertIsNone(self.show(green))
        self.paint(0, 271, b"\0\0\0\xff")                      # no bar at all
        self.assertIsNone(self.show(green))
