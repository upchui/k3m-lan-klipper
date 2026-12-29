#!/bin/sh
# Lay out the image like the printer, as far as the app can see it
set -eu

# /printer/bin is the whole PATH of the app under test. Only commands that
# Rinkhals or its apps use on this printer family are in it, so a script that
# needs anything else fails here. pidof is missing on the real one too.
mkdir -p /printer/bin
cd /printer/bin
for tool in awk basename cat chmod chrt cp cut date df dirname dmesg find grep head \
    ifconfig kill ln ls md5sum mkdir mv nice nohup printf readlink realpath rm sed \
    setsid sleep sort stty sync tail tar timeout touch tr umount uname usleep wc wget; do
    /sim/busybox --list | grep -qx "$tool" || { echo "BusyBox has no $tool"; exit 1; }
    ln -s /sim/busybox "$tool"
done
# The printer's cuts its lines, so whatever comes later in a long command is not found
# shellcheck disable=SC2016
printf '#!/bin/sh\n/sim/busybox ps "$@" | cut -c 1-79\n' > ./ps
chmod +x ./ps
# Ends the container. With PRINTER_RESTART=always it starts again
printf '#!/bin/sh\nkill 1\n' > ./reboot
chmod +x ./reboot
ln -s /sim/busybox-sh ash
ln -s /sim/busybox-sh sh
ln -s "$(command -v jq)" "$(command -v socat)" "$(command -v python3)" "$(command -v unzip)" .

ln -s test /useremain/rinkhals/.current
echo 20261214_01_test > /useremain/rinkhals/test/.version
mkdir -p /useremain/dev /useremain/app/gk/gcodes /userdata/app/gk/config /userdata/app/gk/printer_data/config
echo 2.5.3.4 > /useremain/dev/version
printf '{\n  "modelId" : "20026"\n}\n' > /userdata/app/gk/config/api.cfg
echo '{"auto_refill":true,"flush_multiplier":1.5}' > /userdata/app/gk/config/ams_config.cfg
cat > /userdata/app/gk/printer_data/config/printer.generated.cfg << 'EOF'
# made by GoKlipper
[extruder]
pid_Kp: 19.792
pid_Ki: 1.807
pid_Kd: 54.179
[heater_bed]
pid_Kp: 53.444
pid_Ki: 0.563
pid_Kd: 1268.631
EOF
# What a calibration on the printer has found goes first
echo '{"extruder": {"pid_kp": "21.5", "pid_ki": "1.9", "pid_kd": "55.25"}, "probe": {"z_offset": "-0.1"}}' \
    > /userdata/app/gk/printer_mutable.cfg
ln -s /userdata/app/gk/printer_data/config/printer.generated.cfg /userdata/app/gk/rinkhals_gklib.cfg
mv /sim/gklib /userdata/app/gk/gklib

# SSH as Rinkhals offers it: dropbear, root with the default password from Rinkhals'
# documentation, and only the commands of the printer
echo root:rockchip | chpasswd
printf '#!/bin/sh\nexport PATH=/printer/bin\nexec sh "$@"\n' > /sim/login
chmod +x /sim/login
echo /sim/login >> /etc/shells
sed -i '/^root:/s|[^:]*$|/sim/login|' /etc/passwd
dropbearkey -t ed25519 -f /sim/ssh_key > /dev/null

# Last: from here on /bin/sh is the printer's shell
ln -sf /sim/busybox-sh /bin/sh
