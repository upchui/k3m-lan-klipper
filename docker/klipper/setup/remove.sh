# Takes the app off the printer again
# shellcheck shell=dash disable=SC2154
if [ -e "$app_dir/app.sh" ]; then
    say step stop
    wait_for_app
    stop_tunnel     # also if it is not open: this starts GoKlipper if it does not run
fi
say step goklipper
if wait_for_socket /tmp/unix_uds1 40000 return && [ -n "$(get_by_name gklib)" ]; then
    say goklipper 1
fi
say step delete
rm -rf "${app_dir:?}" "$app_dir.config" "$app_dir.key" "$app_dir.enabled" "$app_dir.disabled" "${new_dir:?}" \
    "$TEMPORARY_APP_PATH/$APP.config" "/tmp/$APP"
[ ! -e "$app_dir" ] || fail delete
sync
say end 1
