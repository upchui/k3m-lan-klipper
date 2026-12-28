"""The page "LIVE VIEW": docker/klipper/kobra_live.py reads along what goes over the network."""
import io
import json
import struct
import sys
import unittest

import harness

sys.path[:0] = [str(harness.ROOT / "docker/klipper"), str(harness.ROOT / "emulator/printer")]
sys.dont_write_bytecode = True
import ace2  # noqa: E402
import kobra_live as live  # noqa: E402

SERVER, PRINTER = bytes((192, 0, 2, 11)), bytes((192, 0, 2, 10))


class Wire:
    """A recording as tcpdump makes it on "any": Linux cooked v2, IPv4, TCP."""

    def __init__(self):
        self.data = bytearray(struct.pack("<IHHiIII", 0xa1b2c3d4, 2, 4, 0, 0, 262144, 276))
        self.now, self.sent = 1000.0, {}

    def tcp(self, port, to_printer, body):
        self.now += 0.01
        ends = (SERVER, PRINTER, 40000 + port, port) if to_printer else (PRINTER, SERVER, port, 40000 + port)
        for flags, data in ((2, b""), (24, body)) if ends not in self.sent else ((24, body),):
            seq = self.sent.get(ends, 0)
            self.sent[ends] = seq + len(data) + (flags == 2)
            packet = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 40 + len(data), 0, 0, 64, 6, 0, *ends[:2])
            packet += struct.pack("!HHIIBBHHH", *ends[2:], seq, 0, 0x50, flags, 1000, 0, 0) + data
            packet = b"\x08\x00" + bytes(18) + packet
            self.data += struct.pack("<IIII", int(self.now), int(self.now % 1 * 1e6), len(packet), len(packet)) + packet

    def ace(self, port, to_printer, **message):
        text = json.dumps(message).encode()
        self.tcp(port, to_printer, b"\xff\xaa" + struct.pack("<H", len(text)) + text
                 + struct.pack("<H", live.crc16(text)) + b"\xfe")

    def decoder(self):
        decoder = live.Decoder()
        live.Sniffer(decoder).pcap(io.BytesIO(bytes(self.data)))
        return decoder


def status(color):
    return {"status": "ready", "action": "", "temp": 25, "dryer_status": {"status": "stop"}, "slots": [
        {"index": i, "status": "ready", "type": "PLA", "color": color, "rfid": 2 * (i > 0), "sku": ""}
        for i in range(4)]}


class Live(unittest.TestCase):
    def test_two_boxes_are_kept_apart(self):
        wire = Wire()
        for port, color in (7010, [1, 1, 1]), (7011, [2, 2, 2]):
            wire.ace(port, True, id=1, method="get_status")
            wire.ace(port, False, id=1, code=0, msg="success", result=status(color))
        hand = [{"id": n, "slots": [{"index": 0, "type": kind, "color": [9, 9, n], "rfid": 0}]}
                for n, kind in enumerate(("PETG", "TPU"))]
        wire.tcp(7020, True, json.dumps({"method": "notify", "params": {"status": {"filament_hub": {
            "current_filament": "1-2", "filament_hubs": hand}}}}).encode() + b"\x03")
        first, second = wire.decoder().state()["aces"]
        self.assertEqual([0, 1], [first["number"], second["number"]])
        self.assertEqual(["PETG", "TPU"], [box["slots"][0]["type"] for box in (first, second)])
        self.assertEqual([[1, 1, 1], [2, 2, 2]], [box["slots"][1]["color"] for box in (first, second)])
        self.assertEqual([None, 2], [first["loaded"], second["loaded"]])

    def test_a_box_that_is_not_there_is_not_shown(self):
        wire = Wire()
        wire.ace(7010, True, id=1, method="get_status")
        wire.ace(7010, False, id=1, code=0, msg="success", result=status([1, 1, 1]))
        wire.ace(7011, True, id=1, method="get_info")      # the server looks for it, nobody answers
        decoder = wire.decoder()
        self.assertEqual([0], [box["number"] for box in decoder.state()["aces"]])
        self.assertEqual(["ACE Pro"], list(decoder.totals()["traffic"]))

    def test_two_ace_2_pro_on_one_line(self):
        """Protobuf, and the address says which box it is."""
        wire = Wire()

        def bus(address, command, question, reply):
            wire.tcp(7012, True, ace2.frame(address, 7, command, question))
            wire.tcp(7012, False, ace2.frame(address | 0x80, 7, command, reply))
        chip, plain, none = (ace2.message(0, kind) for kind in (2, 1, 0))
        for address, temp, left in (1, 25, 0), (2, 50, 3600):
            dryer = ace2.message(2, 50, 7200, left) if left else b""
            bus(address, 6, b"", ace2.message(1, dryer, temp, 38, 1, 1, 0, 0, [chip, plain, none, chip]))
            bus(address, 13, b"", ace2.message(0, 1, "SKU", "PETG", [ace2.message(0x010203ff)],
                                               ace2.message(220, 250)))
        bus(2, 8, ace2.message(3, 25, 100, 0), ace2.message(0))
        first, second = wire.decoder().state()["aces"]
        self.assertEqual([0, 1], [first["number"], second["number"]])
        self.assertEqual(["ready", "ready", "empty", "ready"], [slot["status"] for slot in first["slots"]])
        self.assertEqual(("PETG", [1, 2, 3], [220, 250]), tuple(first["slots"][0][key] for key in ("type", "color", "hot")))
        self.assertEqual((25, 38, False), (first["temp"], first["humidity"], first["drying"]))
        self.assertEqual((True, 50, 3600), (second["drying"], second["target"], second["left"]))
        self.assertEqual((3, "feeding", 100, 25), tuple(second["move"]))

    def test_the_path_ends_where_the_nozzle_stops(self):
        decoder = live.Decoder()
        for axis, way in ("X", 80.0), ("Y", 0.0), ("Z", 0.0), ("E", 0.0):
            stepper = decoder.steppers[axis]
            stepper.t, stepper.p = [1000.0, 1001.0], [0.0, way]
            stepper.last_start = 1000.9
        decoder.mcus[live.MAIN].last_step = 1000.5
        for i in range(60):
            decoder.advance(1000 + i / 20)
        points = [live.POINT.unpack(point) for point in decoder.path.news()[0]]
        self.assertEqual(80000, points[-1][1])

    def test_the_page_has_a_name_for_every_line(self):
        ways = live.PAGE.split("const WAYS = [")[1].split("]")[0].split(",")
        self.assertEqual(live.EVENT + 1, len(ways))
        self.assertIn("EVENT = %d;" % live.EVENT, live.PAGE)


if __name__ == "__main__":
    unittest.main()
