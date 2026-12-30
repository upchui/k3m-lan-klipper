# Opens the tunnel if it is not open yet
# shellcheck shell=dash disable=SC2154
wait_for_app
[ "$(get_app_status $APP)" = "$APP_STATUS_STARTED" ] || start_tunnel
say end 1
