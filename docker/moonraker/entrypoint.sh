#!/bin/sh
set -eu
: "${TRUSTED_CLIENTS:?set TRUSTED_CLIENTS in docker/.env}"
config=/opt/printer_data/config

awk -v clients="$TRUSTED_CLIENTS" '
    /@TRUSTED_CLIENTS@/ { n = split(clients, c, /[ ,]+/); for (i = 1; i <= n; i++) if (c[i] != "") print "    " c[i]; next }
    { print }' /opt/default-config/moonraker.conf > "$config/moonraker.conf"
[ -e "$config/moonraker-custom.conf" ] ||
    echo "# Your own Moonraker settings" > "$config/moonraker-custom.conf"
# Mainsail reads its additional menu entries here: the ACE's page
mkdir -p "$config/.theme"
[ -e "$config/.theme/navi.json" ] || cp /opt/default-config/navi.json "$config/.theme/"

cd /opt/moonraker
exec /opt/venv/bin/python -m moonraker -d /opt/printer_data
