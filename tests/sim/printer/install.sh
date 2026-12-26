#!/bin/sh
# Lay out the image like the printer, as far as the app can see it
set -eu

# /printer/bin is the whole PATH of the app under test. Only commands that
# Rinkhals or its apps use on this printer family are in it, so a script that
# needs anything else fails here. pidof is missing on the real one too.
mkdir -p /printer/bin
cd /printer/bin
for tool in awk basename cat chmod chrt cp cut date df dirname dmesg find grep head \
    ifconfig kill ln ls md5sum mkdir mv nice nohup printf ps readlink realpath rm sed \
    setsid sleep sort stty sync tail tar timeout touch tr umount uname usleep wc wget; do
    /sim/busybox --list | grep -qx "$tool" || { echo "BusyBox has no $tool"; exit 1; }
    ln -s /sim/busybox "$tool"
done
ln -s /sim/busybox-sh ash
ln -s /sim/busybox-sh sh
ln -s "$(command -v jq)" "$(command -v socat)" "$(command -v python3)" "$(command -v unzip)" .

ln -s test /useremain/rinkhals/.current
echo 20261214_01_test > /useremain/rinkhals/test/.version
mkdir -p /useremain/dev /useremain/app/gk/gcodes /userdata/app/gk/config /userdata/app/gk/printer_data/config
echo 2.5.3.4 > /useremain/dev/version
printf '{\n  "modelId" : "20026"\n}\n' > /userdata/app/gk/config/api.cfg
echo '# made by GoKlipper' > /userdata/app/gk/printer_data/config/printer.generated.cfg
ln -s /userdata/app/gk/printer_data/config/printer.generated.cfg /userdata/app/gk/rinkhals_gklib.cfg
mv /sim/gklib /userdata/app/gk/gklib

# Last: from here on /bin/sh is the printer's shell
ln -sf /sim/busybox-sh /bin/sh
