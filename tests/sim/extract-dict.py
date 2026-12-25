"""Take the MCU dictionary out of a Klipper firmware image: extract-dict.py IMAGE OUT

The dictionary lists the pins, commands and constants of the firmware. It is
stored in the image as zlib data, somewhere.
"""
import json
import sys
import zlib

with open(sys.argv[1], "rb") as f:
    image = f.read()
start = image.find(b"\x78\xda")
while start >= 0:
    try:
        data = zlib.decompressobj().decompress(image[start:])
        if "commands" in json.loads(data):
            break
    except (zlib.error, ValueError):
        pass
    start = image.find(b"\x78\xda", start + 1)
else:
    sys.exit("no dictionary found")
with open(sys.argv[2], "wb") as f:
    f.write(data)
