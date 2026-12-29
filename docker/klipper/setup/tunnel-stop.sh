# Gives the printer back to GoKlipper, and waits until it answers
# shellcheck shell=dash disable=SC2154
wait_for_app
if [ "$(get_app_status $APP)" = "$APP_STATUS_STARTED" ]; then
    stop_tunnel
fi
wait_for_socket /tmp/unix_uds1 90000 return && [ -n "$(get_by_name gklib)" ] || fail no_goklipper
say end 1
