# The start of each script that __main__.py runs on the printer, in BusyBox ash.
# They answer with lines NAME=VALUE.
# shellcheck shell=dash disable=SC2034
APP=90-lan-tunnel-k3m
say() {
    echo "$1=$2"
}
fail() {
    say error "$*"
    exit 1
}

# Without Rinkhals there is no SSH, but it may be a very old one or another device
tools=/useremain/rinkhals/.current/tools.sh
[ -r $tools ] || fail no_rinkhals
# shellcheck source=/dev/null
. $tools
# Its functions use variables like "app", so other names here
app_dir=$USER_APP_PATH/$APP
new_dir=$RINKHALS_HOME/.$APP.new     # __main__.py unpacks the app here
log_file=/tmp/$APP/tunnel.log

# Rinkhals has SSH long before it is through. After that it still starts GoKlipper, and stops every app
# that is not enabled, so also a tunnel that was opened in between. Until then it keeps this file, see its start.sh
waited=0
while [ -e /useremain/rinkhals/.disable-rinkhals ] && [ $waited -lt 240 ]; do
    [ $waited -gt 0 ] || say step rinkhals
    sleep 1
    waited=$((waited + 1))
done

# Rinkhals' menu and web page start and stop the app as well. And "stop" gives the printer
# back to GoKlipper in the background, which is only done when "restore" is gone. Not with
# "ps": it cuts its lines after 80 characters. The brackets keep grep from finding itself
working() {
    cat /proc/[0-9]*/cmdline 2> /dev/null | tr '\0' ' ' |
        grep -q -e "$APP/[a]pp.sh start" -e "$APP/[a]pp.sh stop" -e "$APP/[a]pp.sh restore"
}
wait_for_app() {
    waited=0
    while working && [ $waited -lt 150 ]; do
        sleep 1
        waited=$((waited + 1))
    done
}
stop_tunnel() {
    "$app_dir/app.sh" stop > /dev/null 2>&1 || fail stop
    wait_for_app
}

start_tunnel() {
    say step start
    rm -f $log_file
    output=$("$app_dir/app.sh" start 2>&1)
    waited=0
    until grep -q "tunnel is open on" $log_file 2> /dev/null; do
        if [ "$(get_app_status $APP)" != "$APP_STATUS_STARTED" ] || [ $waited -ge 90 ]; then
            fail start "$(printf '%s\n' "$output" | cat - $log_file 2> /dev/null | tail -n 3 | tr '\n' ' ')"
        fi
        sleep 1
        waited=$((waited + 1))
    done
}
