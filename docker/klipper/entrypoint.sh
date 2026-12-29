#!/bin/sh
# Start the tunnel ends and Klipper in one container: a PTY only exists in the
# /dev/pts of the container that made it, so both have to share it.
set -eu
# With folders of the server in place of volumes, see docker/data.yaml
if [ "$(id -u)" = 0 ]; then
    chown -R klipper: /opt/printer_data || true
    # Keeps groups from "group_add", see ace/README.md
    exec setpriv --reuid=klipper --regid=klipper --groups="$(id -G | sed 's/^0/1000/; s/ /,/g')" "$0"
fi
# shellcheck source=SCRIPTDIR/settings.sh
. settings.sh
data=/opt/printer_data

# Left over when the container was killed. Such a link can now point to another PTY, even to Klipper's
# own console, and Klipper would wait there for the answer of an MCU
rm -f /run/k3m/mcu /run/k3m/nozzle_mcu /run/k3m/ace /run/k3m/ace2 /run/k3m/ace-bus

# First start: puts the default config into the volume, for the model of the last printer
model() {
    /opt/venv/bin/python /usr/local/bin/model.py prepare
}
config=$(model)

tunnel.sh mcu 7003 &
tunnel.sh nozzle_mcu 7005 &
tunnel.sh ace 7010 &
tunnel.sh ace2 7011 & # a second one that is plugged into the first
tunnel.sh ace-bus 7012 & # one or two ACE 2 Pro
while :; do
    /opt/venv/bin/python /usr/local/bin/reconnect.py || true
    sleep 5
done &
while :; do
    /opt/venv/bin/python /usr/local/bin/ace_watch.py || true
    sleep 5
done &
# The printer's screen. Klipper goes first: it has to be in time, the screen does not
while :; do
    read_settings
    [ "${SCREEN:-1}" = 0 ] || [ -z "$PRINTER_IP" ] || nice /opt/venv/bin/python /opt/screen || true
    sleep 5
done &
# Behind the page "Setup", which puts the app on the printer
while :; do
    nice /opt/venv/bin/python /opt/setup || true
    sleep 5
done &
# The page "LIVE VIEW" in Mainsail. It only listens, and comes last when the server is busy.
# "any": the printer need not be behind the default route
[ "${LIVE_VIEW:-1}" = 0 ] || while :; do
    nice -n 19 /opt/venv/bin/python /usr/local/bin/kobra_live.py -i any --data "$data/run" || true
    sleep 5
done &

# For a printer of the other model, model.py ends Klipper, and it starts again with the other config.
# K3M_PRINTER: Mainsail shows it at the top until its setting "Printer Name" says something else
while :; do
    model=$(cat /run/k3m/model)
    K3M_PRINTER=$(/opt/venv/bin/python /usr/local/bin/model.py name) \
        /opt/venv/bin/python /opt/klipper/klippy/klippy.py "$config" \
        -l "${config%/config/*}/logs/klippy.log" -a "$data/run/klippy.sock" -I "$data/run/klippy.tty" && status=0 || status=$?
    config=$(model)
    [ "$(cat /run/k3m/model)" != "$model" ] || exit "$status"
done
