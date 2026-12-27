# install.sh SERVER BIND_ADDRESS ENABLE START
# shellcheck shell=dash disable=SC2154
[ -e "$new_dir/app.sh" ] || fail copy
wait_for_app
if [ "$(get_app_status $APP)" = "$APP_STATUS_STARTED" ]; then
    say step stop
    stop_tunnel
fi
say step files
rm -rf "${app_dir:?}"
mkdir -p "$USER_APP_PATH"
mv "$new_dir" "$app_dir" || fail copy
chmod +x "$app_dir"/*.sh "$app_dir"/*.py
say step settings
set_app_property $APP allowed_client "$1"
set_app_property $APP bind_address "$2"
# __main__.py puts key=... before this script: as an argument, "ps" would show it
(umask 077 && echo "$key" > "$app_dir.key") || fail copy
# shellcheck disable=SC2086 # Rinkhals' functions need the name as it is
if [ "$3" = 1 ]; then
    enable_app $APP
else
    disable_app $APP force
fi > /dev/null
# The printer writes with a delay of up to a minute. Switched off before that, it would have
# empty files, and Rinkhals would skip the app
sync
[ "$4" != 1 ] || start_tunnel
say end 1
