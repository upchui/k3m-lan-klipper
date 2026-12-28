#!/bin/sh
# Make the default Klipper config: build-config.sh ACEPRO_DIR MAINSAIL_CONFIG_DIR OUT_DIR
#
# Takes ACEPRO's K3M files as they are and applies patches/*.patch. The patches
# are the complete list of changes: serial devices, file paths, the ACE
# switch, the first tool of a print, the switches for its calibration, how much is purged and
# how that is thrown off, no line before a print, a pause without filament, no light, and room
# above a high part. The printer's PID, Z offset and skew stay at ACEPRO's values.
set -eu
acepro=$1 mainsail_config=$2 out=$3
here=$(cd "$(dirname "$0")" && pwd)

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/config"
for f in printer_K3M.cfg ace_K3M.cfg ace_macros_generic.cfg printer_generic_macros.cfg; do
    cp "$acepro/config/$f" "$work/config/"
done
for p in "$here"/patches/*.patch; do
    patch --fuzz=0 -d "$work" -p1 < "$p"
done

mkdir -p "$out"
# SAVE_CONFIG only writes to the main file, and printer_K3M.cfg carries the
# saved values at its end. So it has to be printer.cfg, not an include.
mv "$work/config/printer_K3M.cfg" "$work/config/printer.cfg"
cp "$mainsail_config/client.cfg" "$work/config/mainsail.cfg"
cp "$work"/config/*.cfg "$out/"
