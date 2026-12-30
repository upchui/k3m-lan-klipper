#!/bin/bash
# Power on: MCUs, fake ACE and GoKlipper. With START_APP=1 also start the
# tunnel app the way Rinkhals does.
set -eu

# A real MCU does nothing else, so other programs on this computer must not
# push the simulated ones aside. Not every host allows realtime priority.
realtime="chrt -f 50"
$realtime true 2> /dev/null || { realtime=; echo "no realtime priority for the simulated MCUs"; }

# Pins from ACEPRO's printer_K3M.cfg: the bed heater, and a home position 20 mm
# away on X (sensorless), Y (sensorless) and Z (probe).
SIM_HEATER=PA0:PC0 SIM_STATE=/tmp/mcu.state \
    SIM_AXES=PA5:PA4:0:PA6:2000,PC4:PA7:0:PC5:1333,PC9:PB1:0:PB15:8000 \
    $realtime /sim/mcu -I /dev/ttyS3 &
SIM_HEATER=PB8:PA0 SIM_STATE=/tmp/nozzle_mcu.state $realtime /sim/mcu -I /dev/ttyS0 &
until [ -e /dev/ttyS3 ] && [ -e /dev/ttyS0 ]; do sleep 0.1; done

if [ "${FAKE_ACE:-0}" = 1 ]; then
    python3 /sim/fake_ace.py &
    [ -e /tmp/ace2.mode ] || echo gone > /tmp/ace2.mode
    python3 /sim/fake_ace.py 2 &
    [ -e /tmp/ace-bus.mode ] || echo gone > /tmp/ace-bus.mode
    python3 /sim/fake_ace.py bus &
fi

dropbear -F -E -P /run/dropbear.pid -r /sim/ssh_key &

export PATH=/printer/bin
# After "reboot", see install.sh: /tmp is empty then, and the Rinkhals that was installed last starts
rm -rf /tmp/unix_uds1 /tmp/90-lan-tunnel-k3m
[ ! -e /useremain/rinkhals/.version ] || ln -sfn "$(cat /useremain/rinkhals/.version)" /useremain/rinkhals/.current
cd /userdata/app/gk
./gklib -a /tmp/unix_uds1 rinkhals_gklib.cfg &

# Rinkhals starts it as well if it is enabled
if [ "${START_APP:-0}" != 0 ] || [ -e /useremain/home/rinkhals/apps/90-lan-tunnel-k3m.enabled ]; then
    /sim/start-app.sh
fi
while :; do sleep 3600; done
