#!/bin/sh
# Rinkhals app for the Anycubic Kobra 3 Max: stops GoKlipper (gklib) and offers
# the serial lines of the MCUs and of the ACE Pro on TCP ports, for a Klipper
# that runs on another computer.
#
#   7003 main MCU    7005 nozzle MCU    7010 ACE Pro
#
# The tunnel has no login: anyone who reaches it controls motors and heaters.
# So it only listens on the one wired address it is given.
#
# Runs in BusyBox ash. Writes to /tmp only, and deletes old logs of gkapi there.
# shellcheck shell=dash

# shellcheck source=/dev/null
. /useremain/rinkhals/.current/tools.sh

APP_ROOT=$(dirname "$(realpath "$0")")
APP_NAME=$(basename "$APP_ROOT")
GK=/userdata/app/gk
STATE_DIR=/tmp/$APP_NAME
PID_FILE=$STATE_DIR/pid
LOG_FILE=$STATE_DIR/tunnel.log

fail() {
    log "/!\\ $APP_NAME: $*"
    exit 1
}

start_time() {
    awk '{print $22}' "/proc/$1/stat" 2> /dev/null
}

# "start" puts everything it runs into one process group, so "stop" can end all
# of it and nothing else. Prints the group's id while any of it is alive.
tunnel_group() {
    [ -r "$PID_FILE" ] || return 1
    read -r group started < "$PID_FILE"
    # Another process may have got the number since
    now=$(start_time "$group")
    [ -z "$now" ] || [ "$now" = "$started" ] || return 1
    kill -0 "-$group" 2> /dev/null || return 1
    echo "$group"
}
group_pids() {
    awk -v group="$1" '{ pid = $1; sub(/^.*\) /, ""); if ($3 == group) print pid }' \
        /proc/[0-9]*/stat 2> /dev/null
}

# Rinkhals' get_by_name also finds the editor that has gklib.log open
gklib_pids() {
    for dir in /proc/[0-9]*; do
        name=
        { read -r name < "$dir/comm"; } 2> /dev/null
        [ "$name" != gklib ] || echo "${dir#/proc/}"
    done
}

# Prints the processes that have one of the MCU ports open, except GoKlipper
serial_users() {
    gklib=" $(gklib_pids | tr '\n' ' ')"
    # shellcheck disable=SC2010
    for pid in $(ls -l /proc/[0-9]*/fd/* 2> /dev/null |
        grep -e " -> $(readlink -f "$MAIN_DEVICE")\$" -e " -> $(readlink -f "$NOZZLE_DEVICE")\$" |
        sed 's|.*/proc/\([0-9]*\)/fd/.*|\1|' | sort -u); do
        case $gklib in
            *" $pid "*) ;;
            *) echo "$pid ($(get_command_line "$pid"))" ;;
        esac
    done
}

tcp_port_in_use() {
    awk -v port="$(printf ':%04X' "$1")" \
        '$4 == "0A" && substr($2, length($2) - 4) == port { found = 1 } END { exit !found }' \
        /proc/net/tcp /proc/net/tcp6 2> /dev/null
}

interface_of_address() {
    ifconfig 2> /dev/null | awk -v address="$1" '
        /^[^ \t]/ { name = $1; sub(/:$/, "", name) }
        $1 == "inet" { sub(/^addr:/, "", $2); if ($2 == address) { print name; exit } }'
}

read_settings() {
    BIND_ADDRESS=$(get_app_property "$APP_NAME" bind_address)
    ALLOWED_CLIENT=$(get_app_property "$APP_NAME" allowed_client)
    MAIN_DEVICE=$(get_app_property "$APP_NAME" main_device)
    NOZZLE_DEVICE=$(get_app_property "$APP_NAME" nozzle_device)
}

check_settings() {
    [ -n "$BIND_ADDRESS" ] ||
        fail "bind_address is not set, not starting. See the app's README"
    interface=$(interface_of_address "$BIND_ADDRESS")
    [ -n "$interface" ] ||
        fail "bind_address $BIND_ADDRESS is not an address of this printer, not starting"
    case $interface in
        lo | wl*) fail "bind_address $BIND_ADDRESS is on $interface, the tunnel needs a wired network" ;;
    esac
    if [ -e "/sys/class/net/$interface/wireless" ] || [ -e "/sys/class/net/$interface/phy80211" ]; then
        fail "bind_address $BIND_ADDRESS is on Wi-Fi ($interface), the tunnel needs a wired network"
    fi
    # Linux may then use the other interface, although the tunnel listens on
    # the address of this one. Fields: interface, network, ..., 8 is the mask
    other=$(awk -v wired="$interface" '
        NR > 1 && $8 != "00000000" { if ($1 == wired) own[$2 $8]; else net[$2 $8] = $1 }
        END { for (n in own) if (n in net) { print net[n]; exit } }' /proc/net/route)
    [ -z "$other" ] ||
        fail "$other is in the same network as $interface, the tunnel could end up on $other. Switch $other off"
    case $ALLOWED_CLIENT in
        *[!0-9.]*) fail "allowed_client $ALLOWED_CLIENT is not an IPv4 address, not starting" ;;
    esac
}

check_ports() {
    for device in "$MAIN_DEVICE" "$NOZZLE_DEVICE"; do
        [ -c "$device" ] || fail "$device does not exist"
    done
    users=$(serial_users)
    [ -z "$users" ] || fail "an MCU port is in use by $users"
    for port in 7003 7005 7010; do
        ! tcp_port_in_use $port || fail "TCP port $port is in use, is another tunnel running?"
    done
}

stop_gklib() {
    pids=$(gklib_pids)
    [ -n "$pids" ] || return 0
    log "$APP_NAME: stopping gklib"
    # shellcheck disable=SC2086
    kill -15 $pids 2> /dev/null
    waited=0
    while [ -n "$(gklib_pids)" ]; do
        if [ $waited -ge 15 ]; then
            log "$APP_NAME: gklib does not stop, killing it"
            # shellcheck disable=SC2046
            kill -9 $(gklib_pids) 2> /dev/null
        fi
        [ $waited -lt 20 ] || fail "gklib is still running, not starting the tunnel"
        sleep 1
        waited=$((waited + 1))
    done
}

# As in Rinkhals' start.sh
start_gklib() {
    [ -z "$(gklib_pids)" ] || return 0
    users=$(serial_users)
    [ -z "$users" ] || fail "not starting gklib, an MCU port is in use by $users"
    config=rinkhals_gklib.cfg
    [ -e $GK/$config ] || config=$GK/printer_data/config/printer.generated.cfg
    cd $GK || return 1
    rm -f /tmp/unix_uds1
    USE_MUTABLE_CONFIG=1 LD_LIBRARY_PATH=$GK:$LD_LIBRARY_PATH \
        setsid nice -n -5 ./gklib -a /tmp/unix_uds1 $config \
        < /dev/null >> "$RINKHALS_LOGS/gklib.log" 2>&1 &
    log "$APP_NAME: started gklib. If Klipper has used the MCUs, switch the printer off and on"
}

# listen PORT ADDRESS: one connection at a time, each opens ADDRESS anew.
# A server that vanished is noticed after 5 + 3 * 1 seconds by keepalive. While
# data waits to be sent, keepalive is silent: TCP_USER_TIMEOUT (option 18 of
# level 6), 8000 ms as raw bytes, covers that.
listen() {
    nice -n -20 socat -d "TCP4-LISTEN:$1,bind=$BIND_ADDRESS$RANGE,reuseaddr,fork,max-children=1,nodelay,keepalive,keepidle=5,keepintvl=1,keepcnt=3,setsockopt-listen=6:18:x401f0000" "$2" &
    listeners="$listeners $!"
}

run() {
    read_settings
    stop_gklib
    if ! (check_ports); then
        start_gklib
        exit 1
    fi
    listeners=
    RANGE=
    [ -z "$ALLOWED_CLIENT" ] || RANGE=",range=$ALLOWED_CLIENT/32"
    serial=rawer,b576000,clocal,crtscts=0
    listen 7003 "FILE:$MAIN_DEVICE,$serial"
    listen 7005 "FILE:$NOZZLE_DEVICE,$serial"
    listen 7010 "EXEC:$APP_ROOT/ace-relay.sh,nofork"
    log "$APP_NAME: tunnel is open on $BIND_ADDRESS"
    # All or nothing: with a listener missing, "status" would be a lie
    # shellcheck disable=SC2086
    while kill -0 $listeners 2> /dev/null; do
        # Without gklib, gkapi writes about 7 MB of errors per day. It starts a new
        # file after 1 MB but keeps the old ones, and /tmp is the printer's memory.
        rm -f /tmp/gkapi-[0-9]*.log
        sleep 5
    done
    log "/!\\ $APP_NAME: a listener has died, closing the tunnel"
    kill 0
}

start() {
    if [ "$KOBRA_MODEL_CODE" != K3M ]; then
        log "$APP_NAME: only for the Kobra 3 Max (K3M), not for ${KOBRA_MODEL_CODE:-this printer}"
        exit 1
    fi
    if tunnel_group > /dev/null; then
        log "$APP_NAME: already running"
        return
    fi
    read_settings
    check_settings
    check_ports
    chmod +x "$APP_ROOT/ace-relay.sh"
    mkdir -p "$STATE_DIR"
    # Rinkhals gives an app 5 seconds to start and gklib may need longer to stop
    setsid "$APP_ROOT/app.sh" run < /dev/null > "$LOG_FILE" 2>&1 &
    echo "$! $(start_time $!)" > "$PID_FILE"
}

stop() {
    # Rinkhals also calls this after a start that refused to do anything
    [ "$KOBRA_MODEL_CODE" = K3M ] || return 0
    if group=$(tunnel_group); then
        log "$APP_NAME: stopping"
        kill -15 "-$group"
        waited=0
        while kill -0 "-$group" 2> /dev/null; do
            [ $waited -lt 3 ] || kill -9 "-$group" 2> /dev/null
            [ $waited -lt 6 ] || fail "tunnel processes do not end"
            sleep 1
            waited=$((waited + 1))
        done
    fi
    rm -f "$PID_FILE"
    read_settings
    start_gklib
}

status() {
    if group=$(tunnel_group); then
        report_status "$APP_STATUS_STARTED" "$(group_pids "$group" | tr '\n' ' ')" "$LOG_FILE"
    else
        report_status "$APP_STATUS_STOPPED"
    fi
}

case "$1" in
    start) start ;;
    stop) stop ;;
    status) status ;;
    run) run ;; # internal, the background part of start
    version) jq -r .version "$APP_ROOT/app.json" ;;
    *)
        echo "Usage: $0 {start|stop|status}" >&2
        exit 1
        ;;
esac
