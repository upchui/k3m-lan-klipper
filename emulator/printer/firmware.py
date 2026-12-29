#!/usr/bin/env python3
"""Downloads Anycubic's firmware and Rinkhals, checks them, and builds the eMMC
of a printer as it leaves the factory.

Writes emmc.img, mcu.bin, rinkhals.swu and rinkhals.login to the folder of the
printer's model, and does nothing if they are there. The addresses and checksums come from
versions.env. A package that is already on this computer is taken from there, if it
has the right checksum.
"""
import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

MODELS = {"K3M": "Kobra 3 Max", "K3MV2": "Kobra 3 Max V2"}
MODEL = os.environ.get("PRINTER_MODEL") or "K3M"
if MODEL not in MODELS:
    raise SystemExit("PRINTER_MODEL is %s, but has to be one of: %s" % (MODEL, ", ".join(MODELS)))
# "old": a printer with an earlier firmware and Rinkhals, to try updates. It is one more printer
START = os.environ.get("PRINTER_START") or ""
if START not in ("", "old") or START and MODEL != "K3M":
    raise SystemExit("PRINTER_START is %s, but has to be empty, or \"old\" for a K3M" % START)
# Everything of one printer is apart from that of the others
FOLDER = pathlib.Path("/firmware" if MODEL == "K3M" else "/firmware-" + MODEL.lower()) / START
LOCAL = pathlib.Path("/local")
# What Rinkhals' pull request changes for the V2: {in the package: in the repository}
RINKHALS_V2 = {"update.sh": "files/update.sh", **{"rinkhals/" + name: "files/3-rinkhals/" + name for name in (
    "manifest.json", "start.sh", "tools.sh", "opt/rinkhals/ui/common.py", "opt/rinkhals/ui/rinkhals-ui.py",
    "opt/rinkhals/ui/rinkhals-ui.sh", "opt/rinkhals/patches/K3SysUi.K3MV2_1.0.5.2.sh",
    "opt/rinkhals/patches/gkapi.K3MV2_1.0.5.2.sh")}}

# The partitions in the order of the printer, /etc/init.d/S20linkmount. Their
# sizes are not known and only have to be large enough. In KiB.
PARTITIONS = [
    ("env", 32), ("idblock", 512), ("uboot_a", 256), ("uboot_b", 256), ("misc", 992),
    ("boot_a", 8 << 10), ("boot_b", 8 << 10), ("system_a", 64 << 10), ("system_b", 64 << 10),
    ("oem_a", 64 << 10), ("oem_b", 64 << 10), ("userdata", 256 << 10),
    ("ac_lib_a", 384 << 10), ("ac_lib_b", 384 << 10),
    ("ac_app_a", 64 << 10), ("ac_app_b", 64 << 10), ("useremain", 5 << 20)]
DISK_SIZE = 8 << 30  # QEMU wants a power of two


def blkdevparts():
    """For the kernel's command line."""
    return "mmcblk0:" + ",".join("%dK(%s)" % (size, name) for name, size in PARTITIONS)


def offset(partition):
    names = [name for name, _ in PARTITIONS]
    return sum(size for _, size in PARTITIONS[:names.index(partition)]) << 10


def number(partition):
    """As in /dev/mmcblk0p..."""
    return [name for name, _ in PARTITIONS].index(partition) + 1


def checksum(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def direct(url):
    """Google Drive first shows a page about files that it cannot scan. This is where its button leads."""
    found = re.fullmatch(r"https://drive\.google\.com/uc\?id=([\w-]+)", url)
    return url if not found else \
        "https://drive.usercontent.google.com/download?id=%s&export=download&confirm=t" % found[1]


def download(url, sha256, path):
    if path.exists() and checksum(path) == sha256:
        return
    part = path.with_suffix(".part")
    local = next((file for file in sorted(LOCAL.glob("*.swu")) if checksum(file) == sha256), None)
    if local:
        print("Using", local.name, flush=True)
        shutil.copyfile(local, part)
    else:
        help = "\nYou can also put the package into the folder emulator/firmware, see emulator/README.md." \
               "\nIts SHA256 has to be %s" % sha256
        print("Downloading", url, flush=True)
        try:
            with urllib.request.urlopen(direct(url), timeout=60) as reply, open(part, "wb") as f:
                shutil.copyfileobj(reply, f, 1 << 20)
        except OSError as error:
            sys.exit("%s: %s%s" % (url, error, help))
        if checksum(part) != sha256:
            part.unlink()
            sys.exit("%s is not the expected file%s" % (url, help))
    part.rename(path)


def from_rinkhals(path, pattern):
    """Passwords that Rinkhals has published. They are read there, not copied here."""
    url = "%s/raw/%s/%s" % (os.environ["RINKHALS_REPO"].removesuffix(".git"),
                            os.environ["RINKHALS_COMMIT"], path)
    with urllib.request.urlopen(url, timeout=60) as reply:
        return re.search(pattern, reply.read().decode()).groups()


def password():
    """Of Anycubic's update packages."""
    return from_rinkhals("docs/docs/printers/kobra-3-max.md", r"SWU password\*\*: `([^`]+)`")[0]


def login():
    """Which Rinkhals' web page asks for on a new printer."""
    return from_rinkhals("files/4-apps/home/rinkhals/apps/65-rinkhals-web/web_server.go",
                         r'defaultAuth := "([^"]+)"')[0]


def rinkhals_for_v2(release, target):
    """The release with the files of the pull request in it, packed again as Rinkhals does it."""
    source = "%s/raw/%s/" % (os.environ["EMULATOR_K3MV2_RINKHALS_REPO"].removesuffix(".git"),
                             os.environ["EMULATOR_K3MV2_RINKHALS_COMMIT"])
    print("Adding the Kobra 3 Max V2 to Rinkhals", flush=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        temp = pathlib.Path(temp)
        package, files = temp / "update_swu/setup.tar.gz", temp / "files"
        files.mkdir()
        secret = password()
        if subprocess.run(["unzip", "-q", "-P", secret, release, "-d", temp]).returncode:
            sys.exit("cannot unpack Rinkhals")
        subprocess.run(["tar", "xzf", package, "-C", files], check=True)
        for name, path in RINKHALS_V2.items():
            with urllib.request.urlopen(source + path, timeout=60) as reply:
                (files / name).write_bytes(reply.read())
            (files / name).chmod(0o755)
        subprocess.run(["tar", "czf", package, "--owner=0", "--group=0", "-C", files, "."], check=True)
        with open(package, "rb") as f:
            (temp / "update_swu/setup.tar.gz.md5").write_text(hashlib.file_digest(f, "md5").hexdigest() + "\n")
        if subprocess.run(["zip", "-q", "-0", "-P", secret, "-r", "new.swu", "update_swu"], cwd=temp).returncode:
            sys.exit("cannot pack Rinkhals")
        (temp / "new.swu").rename(target)


def write(image, name, source):
    if os.path.getsize(source) > dict(PARTITIONS)[name] << 10:
        sys.exit("%s is too large for its partition" % source)
    subprocess.run(["dd", "if=%s" % source, "of=%s" % image, "bs=1M", "conv=notrunc,sparse",
                    "oflag=seek_bytes", "seek=%d" % offset(name), "status=none"], check=True)


def filesystem(path, name, tree):
    """An ext4 partition with the files of a directory, owned by root."""
    # Without features that the printer's old e2fsck does not know
    subprocess.run(["mke2fs", "-q", "-F", "-t", "ext4", "-L", name, "-d", tree,
                    "-E", "root_owner=0:0",
                    "-O", "^orphan_file,^metadata_csum,^metadata_csum_seed,^64bit",
                    path, "%dk" % dict(PARTITIONS)[name]], check=True)


def install(setup, userdata, useremain):
    """What the factory and Anycubic's update.sh put on the two partitions."""
    gk = userdata / "app/gk"
    shutil.copytree(setup / "app", gk)
    shutil.rmtree(gk / "gcodes", ignore_errors=True)
    for name in "fw_update", "restore":
        shutil.copytree(setup / name, gk / name, dirs_exist_ok=True)
    mcu, = setup.glob("firmware_*.bin")
    shutil.copy(mcu, gk / "fw_update")
    shutil.copy(setup / "version", gk / "fw_update/version.tmp")
    shutil.copy(setup / "app/printer.cfg", gk / "fw_update/printer.cfg.tmp")
    for source, target in (("start_factory_mode.sh", "app/gk/start_factory_mode.sh"),
                           ("run.sh", "app/kenv/run.sh"),
                           ("wpa_supplicant.conf", "wifi_cfg/wpa_supplicant.conf"),
                           ("channel", "channel"), ("channel.sh", "channel.sh"),
                           ("ex_and_im_factory.sh", "ex_and_im.sh")):
        (userdata / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(setup / source, userdata / target)
    shutil.copytree(setup / "certs", userdata / "app/certs")
    for path in userdata.rglob("*"):
        if path.suffix == ".sh" or path.name in ("gklib", "gkapi", "gkcam", "K3SysUi", "channel"):
            path.chmod(0o755)
    # What the owner chooses on the screen at the first start. Without it the screen
    # asks, and then waits for a Wi-Fi, which does not exist here.
    (gk / "config/para.cfg").write_text('{"ParaConfig": {"language": "English"}}')
    models = useremain / "app/gk/gcodes/test_model"
    if (setup / "app/gcodes").is_dir():
        shutil.copytree(setup / "app/gcodes", models)
    models.mkdir(parents=True, exist_ok=True)
    (useremain / "dev").mkdir()
    shutil.copy(setup / "version", useremain / "dev/version")
    return mcu


def build(swu, target):
    with tempfile.TemporaryDirectory(dir=target) as temp:
        temp = pathlib.Path(temp)
        # As the printer's channel.sh does. The password is not a secret, but it is
        # not ours: do not show it in an error either.
        if subprocess.run(["unzip", "-q", "-P", password(), str(swu), "-d", str(temp)]).returncode:
            sys.exit("cannot unpack the firmware")
        setup = temp / "setup"
        setup.mkdir()
        subprocess.run(["tar", "xf", temp / "update_swu/setup.tar.gz", "-C", setup,
                        "--no-same-owner"], check=True)
        subprocess.run(["tar", "xf", setup / "update_ota.tar", "-C", temp], check=True)

        image = temp / "emmc.img"
        with open(image, "wb") as f:
            f.truncate(DISK_SIZE)
        for name in "uboot", "boot", "system", "oem", "ac_lib":
            write(image, name + "_a", temp / (name + ".img"))
        userdata, useremain = temp / "userdata", temp / "useremain"
        userdata.mkdir()
        useremain.mkdir()
        mcu = install(setup, userdata, useremain)
        for tree in userdata, useremain:
            filesystem(temp / "part.img", tree.name, tree)
            write(image, tree.name, temp / "part.img")
            (temp / "part.img").unlink()
        shutil.copy(mcu, target / "mcu.bin")
        image.rename(target / "emmc.img")  # last: it means that all is done


def main():
    target = FOLDER
    target.mkdir(parents=True, exist_ok=True)
    old = "EMULATOR_OLD_" if START else "EMULATOR_"
    rinkhals = os.environ[old + "RINKHALS_URL"], os.environ[old + "RINKHALS_SHA256"]
    if MODEL == "K3M":
        download(*rinkhals, target / "rinkhals.swu")
    elif not (target / "rinkhals.swu").exists():
        release = target / "release.swu"
        download(*rinkhals, release)
        rinkhals_for_v2(release, target / "rinkhals.swu")
        release.unlink()
    if not (target / "rinkhals.login").exists():
        (target / "rinkhals.login").write_text(login())
    if (target / "emmc.img").exists():
        return
    swu = target / "firmware.swu"
    name = old + "FIRMWARE_" if MODEL == "K3M" else "EMULATOR_%s_FIRMWARE_" % MODEL
    download(os.environ[name + "URL"], os.environ[name + "SHA256"], swu)
    print("Building the printer's storage", flush=True)
    build(swu, target)
    swu.unlink()


if __name__ == "__main__":
    main()
