"""Gives the emulated printer the address that Docker gave to the container, and counts
what it sends through the tunnel.

The DHCP server is on a raw socket, because the container has no address any more: it
belongs to the printer. There is exactly one client and one lease.
"""
import ctypes
import ipaddress
import socket
import struct

SERVER_MAC = bytes.fromhex("024b334d0001")
DISCOVER, OFFER, REQUEST, ACK, NAK = 1, 2, 3, 5, 6


def checksum(data):
    total = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    total = (total >> 16) + (total & 0xffff)
    return ~(total + (total >> 16)) & 0xffff


def options(data):
    result, i = {}, 0
    while i < len(data) and data[i] != 255:
        if data[i] == 0:
            i += 1
            continue
        result[data[i]] = data[i + 2:i + 2 + data[i + 1]]
        i += 2 + data[i + 1]
    return result


def answer(frame, interface, gateway):
    """The reply to an Ethernet frame, or None if it is not a DHCP request."""
    if len(frame) < 282 or frame[12:14] != b"\x08\x00" or frame[23] != 17:
        return None
    udp = 14 + (frame[14] & 15) * 4
    if frame[udp + 2:udp + 4] != b"\x00\x43":  # port 67
        return None
    request = frame[udp + 8:]
    asked = options(request[240:])
    kind = asked.get(53, b"\0")[0]
    if request[0] != 1 or kind not in (DISCOVER, REQUEST):
        return None
    address = interface.ip.packed
    server = (gateway or interface.network.network_address + 1).packed
    wanted = asked.get(50) or request[12:16]
    reply_kind = OFFER if kind == DISCOVER else ACK if wanted == address else NAK
    fields = [(53, bytes([reply_kind])), (54, server)]
    if reply_kind != NAK:
        fields += [(51, b"\xff\xff\xff\xff"), (1, interface.netmask.packed)]
        if gateway:
            fields += [(3, gateway.packed), (6, gateway.packed)]
    payload = (b"\x02\x01\x06\x00" + request[4:8] + bytes(8)
               + (bytes(4) if reply_kind == NAK else address) + server + bytes(4)
               + request[28:44] + bytes(192) + b"\x63\x82\x53\x63"
               + b"".join(bytes([k, len(v)]) + v for k, v in fields) + b"\xff")
    payload = payload.ljust(300, b"\0")
    datagram = struct.pack("!HHHH", 67, 68, 8 + len(payload), 0) + payload
    header = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(datagram), 0, 0, 64, 17, 0,
                         server, b"\xff" * 4)
    header = header[:10] + struct.pack("!H", checksum(header)) + header[12:]
    return frame[6:12] + SERVER_MAC + b"\x08\x00" + header + datagram


def serve(device, interface, gateway, log):
    """Runs until the program ends: for a thread."""
    gateway = gateway and ipaddress.ip_address(gateway)
    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0800)) as s:
        s.bind((device, 0))
        while True:
            reply = answer(s.recv(2048), interface, gateway)
            if reply:
                s.send(reply)
                log()


class Counter:
    """Counts the TCP packets from a port, without having to look at each of them. Not
    those that refuse a connection: a server without a tunnel keeps on trying."""

    def __init__(self, device, port):
        # For the kernel, see man 7 socket, SO_ATTACH_FILTER
        program = b"".join(struct.pack("HBBI", *line) for line in (
            (0x28, 0, 0, 12), (0x15, 0, 8, 0x0800),         # IPv4
            (0x30, 0, 0, 23), (0x15, 0, 6, 6),              # TCP
            (0xb1, 0, 0, 14), (0x48, 0, 0, 14),             # source port, behind the IP header
            (0x15, 0, 3, port),
            (0x50, 0, 0, 27), (0x45, 1, 0, 4),              # not with the flag RST
            (0x06, 0, 0, 1),                                # keep one byte
            (0x06, 0, 0, 0)))
        code = ctypes.create_string_buffer(program, len(program))
        self.socket = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
        self.socket.setsockopt(socket.SOL_SOCKET, 26,       # SO_ATTACH_FILTER
                               struct.pack("HP", len(program) // 8, ctypes.addressof(code)))
        self.socket.bind((device, 3))   # all protocols: only so it sees what a bridge takes

    def packets(self):
        """Since the last call. They are never read, the kernel drops them."""
        statistics = self.socket.getsockopt(263, 6, 8)      # SOL_PACKET, PACKET_STATISTICS
        return struct.unpack("II", statistics)[0]
