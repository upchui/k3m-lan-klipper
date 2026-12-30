# Only the versions, every few hours. Changes nothing, and starts as little as possible
# shellcheck shell=dash disable=SC2154
gk=/userdata/app/gk
say model_id "$(sed -n 's/.*"modelId"[^:"]*:[^:"]*"\([0-9]*\)".*/\1/p' $gk/config/api.cfg 2> /dev/null)"
say device_type "$(sed -n 's/^device_type[ \t]*[:=][ \t]*\([^#\r]*[^# \t\r]\).*/\1/p' $gk/printer.cfg 2> /dev/null)"
say firmware "$KOBRA_VERSION"
say rinkhals "$RINKHALS_VERSION"
[ ! -e "$app_dir/app.json" ] || say app "$(jq -r .version "$app_dir/app.json")"
say end 1
