#!/bin/sh
set -eu
: "${TRUSTED_CLIENTS:?is not set}"
# With folders of the server in place of volumes, see docker/data.yaml
if [ "$(id -u)" = 0 ]; then
    chown -R moonraker: /opt/printer_data || true
    exec setpriv --reuid=moonraker --regid=moonraker --init-groups "$0"
fi
config=/opt/printer_data/config

awk -v clients="$TRUSTED_CLIENTS" -v names="${WEB_NAMES:-}" '
    /@WEB_NAMES@/ { n = split(names, c, /[ ,]+/); for (i = 1; i <= n; i++) if (c[i] != "") print "    *://" c[i] "\n    *://" c[i] ":*"; next }
    /@TRUSTED_CLIENTS@/ { n = split(clients, c, /[ ,]+/); for (i = 1; i <= n; i++) if (c[i] != "") print "    " c[i]; next }
    { print }' /opt/default-config/moonraker.conf > "$config/moonraker.conf"
[ -e "$config/moonraker-custom.conf" ] ||
    echo "# Your own Moonraker settings" > "$config/moonraker-custom.conf"
# Mainsail reads its additional menu entries here: the pages for the ACE and the setup
mkdir -p "$config/.theme"
navi=$config/.theme/navi.json
# Earlier defaults are replaced: the ones from before there was "Setup", and "LIVE VIEW"
case $([ ! -e "$navi" ] || md5sum < "$navi") in
    "" | 16aa8b042323cc6496489d5a68d366df* | cca3e3f26c98fa8699e6c0e658ffb17c*)
        cp /opt/default-config/navi.json "$navi" ;;
esac

cd /opt/moonraker
exec /opt/venv/bin/python -m moonraker -d /opt/printer_data
