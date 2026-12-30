#!/bin/sh
# Make the default Klipper config: build-config.sh ACEPRO_DIR MAINSAIL_CONFIG_DIR OUT_DIR
#
# Takes ACEPRO's K3M files as they are and applies patches/*.patch. The patches
# are the complete list of changes: serial devices, file paths, the ACE
# switch, the first tool of a print, the switches for its calibration, how much is purged and
# how that is thrown off, no line before a print, a pause without filament, no light, room
# above a high part, the size of the nozzle, a check of the bed's sensor, and only X is homed for
# the filament. The printer's PID, Z offset and skew stay at ACEPRO's values.
#
# What is different between the Kobra 3 Max and the V2 is in printer_profile.cfg, from profiles/.
# OUT_DIR/K3MV2 is the config for the V2: the same files with the other profile, its own PID values
# (k3mv2/*.patch, Klipper wants them in printer.cfg), and its own folder for the print files and for
# what Klipper and the driver store. See docs/k3m-v2.md.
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
cp "$here/profiles/K3M.cfg" "$work/config/printer_profile.cfg"
cp "$work"/config/*.cfg "$out/"

mkdir -p "$out/K3MV2"
cp "$here/profiles/K3MV2.cfg" "$work/config/printer_profile.cfg"
sed -i 's|/printer_data/|/printer_data/K3MV2/|' "$work"/config/*.cfg
for p in "$here"/k3mv2/*.patch; do
    patch --fuzz=0 -d "$work" -p1 < "$p"
done
cp "$work"/config/*.cfg "$out/K3MV2/"
