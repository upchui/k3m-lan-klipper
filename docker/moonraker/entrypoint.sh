#!/bin/sh
set -eu
: "${TRUSTED_CLIENTS:?is not set}"
# With folders of the server in place of volumes, see docker/data.yaml
if [ "$(id -u)" = 0 ]; then
    chown -R moonraker: /opt/printer_data || true
    exec setpriv --reuid=moonraker --regid=moonraker --init-groups "$0"
fi
# The one of the printer that is there
data=$(/opt/venv/bin/python /usr/local/bin/prepare.py)
config=$data/config

awk -v clients="$TRUSTED_CLIENTS" -v names="${WEB_NAMES:-}" '
    /@WEB_NAMES@/ { n = split(names, c, /[ ,]+/); for (i = 1; i <= n; i++) if (c[i] != "") print "    *://" c[i] "\n    *://" c[i] ":*"; next }
    /@TRUSTED_CLIENTS@/ { n = split(clients, c, /[ ,]+/); for (i = 1; i <= n; i++) if (c[i] != "") print "    " c[i]; next }
    { print }' /opt/default-config/moonraker.conf > "$config/moonraker.conf"

cd /opt/moonraker
exec /opt/venv/bin/python -m moonraker -d "$data"
