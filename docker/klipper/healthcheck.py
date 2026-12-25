"""Healthy means: Klipper answers on its API socket, so it does not hang.
Whether the printer is connected is a different question, see Mainsail."""
import json
import socket

with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(5)
    s.connect("/opt/printer_data/run/klippy.sock")
    s.sendall(json.dumps({"id": 1, "method": "info", "params": {}}).encode() + b"\x03")
    data = b""
    while b"\x03" not in data:
        chunk = s.recv(4096)
        if not chunk:
            raise SystemExit("Klipper closed the connection")
        data += chunk
print(json.loads(data.split(b"\x03")[0])["result"]["state"])
