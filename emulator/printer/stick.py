"""USB sticks: files with a partition table and FAT32, as from a shop.

Without the table the printer finds two sticks, and the second one deletes what the
first one is installing.
"""
import os
import re
import struct
import subprocess

FIRST = 2048                                # sector where the partition begins
UPDATES = "aGVscF9zb3Nf"                    # the folder where the printer looks for updates


def mtools(command, image, *args):
    result = subprocess.run([command, "-i", "%s@@%d" % (image, FIRST * 512), *map(str, args)],
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            env=dict(os.environ, LC_ALL="C.UTF-8", MTOOLS_SKIP_CHECK="1"))
    if result.returncode:
        raise ValueError("%s: %s" % (command, result.stdout.strip()[-200:]))
    return result.stdout


def make(image, megabytes):
    """An empty one. It only takes up the space that is used."""
    sectors = megabytes << 11
    with open(image, "wb") as f:
        f.truncate(sectors * 512)
        f.seek(0x1be)
        f.write(struct.pack("<B3sB3sII", 0, b"\xfe\xff\xff", 0x0c, b"\xfe\xff\xff",
                            FIRST, sectors - FIRST))
        f.seek(0x1fe)
        f.write(b"\x55\xaa")
    mtools("mformat", image, "-F", "-v", "K3M", "-T", sectors - FIRST, "-h", 64, "-s", 32,
           "-H", FIRST, "::")


def add(image, file, name):
    """An update package goes where the printer looks for it, everything else on top."""
    name = re.sub(r'[\x00-\x1f\\/:*?"<>|]', "_", name).strip()[-200:] or "file"
    if name.endswith(".swu"):
        name = UPDATES + "/update.swu"
        if UPDATES + "/" not in names(image):
            mtools("mmd", image, "::" + UPDATES)
    mtools("mcopy", image, "-o", file, "::" + name)


def remove(image, name):
    pattern = "::" + re.sub(r"([\[\]*?\\])", r"\\\1", name.rstrip("/"))
    mtools("mdeltree" if name.endswith("/") else "mdel", image, pattern)


def names(image):
    """What is on top, folders with a / at the end."""
    return sorted(line[3:] for line in mtools("mdir", image, "-b", "-a", "::").splitlines()
                  if line.startswith("::/"))
