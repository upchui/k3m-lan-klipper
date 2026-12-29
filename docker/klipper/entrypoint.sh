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

# First start: put the default config into the volume. Never overwrite a file,
# Klipper's SAVE_CONFIG and the owner's changes live there. What an update has changed in the
# default is put into them.
[ -e "$data/config/ace_K3M.cfg" ] || new=1
for f in /opt/default-config/*.cfg; do
    [ -e "$data/config/${f##*/}" ] || cp "$f" "$data/config/"
done
# The default has the ACE switched off, the emulator starts with it switched on
[ "${new:-}${ACE_PRO_ON:-0}" != 11 ] ||
    sed -i '/^\[output_pin ACE_Pro\]/,/^$/s/^value: 0/value: 1/' "$data/config/ace_K3M.cfg"
/opt/venv/bin/python /usr/local/bin/config_update.py || true

tunnel.sh mcu 7003 &
tunnel.sh nozzle_mcu 7005 &
tunnel.sh ace 7010 &
tunnel.sh ace2 7011 & # a second one that is plugged into the first
tunnel.sh ace-bus 7012 & # one or two ACE 2 Pro
while :; do
    /opt/venv/bin/python /usr/local/bin/reconnect.py || true
    sleep 5
done &
# Which ACEs there were last, so that Klipper need not restart for them each time
ln -sfn "$data/run/ace-count" /run/k3m/ace-count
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

exec /opt/venv/bin/python /opt/klipper/klippy/klippy.py \
    "$data/config/printer.cfg" \
    -l "$data/logs/klippy.log" -a "$data/run/klippy.sock" -I "$data/run/klippy.tty"
