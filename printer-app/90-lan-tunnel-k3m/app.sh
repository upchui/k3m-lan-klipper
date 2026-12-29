#!/bin/sh
# Rinkhals app for the Anycubic Kobra 3 Max and Kobra 3 Max V2: stops GoKlipper (gklib) and offers
# the serial lines of the MCUs and of the filament box on TCP ports, for a Klipper
# that runs on another computer. "stop" gives them back to GoKlipper.
#
#   7003 main MCU    7005 nozzle MCU    7010 ACE Pro    7011 a second ACE Pro
#   7012 one or two ACE 2 Pro, which share one line
#   7020 the printer's screen: what it says to GoKlipper goes to the server
#   7021 print files for the screen and the spools of the box, see files.py
#
# Whoever gets into the tunnel controls motors and heaters. So it only listens on one
# wired address, the one it is given or the only one the printer has, only accepts the
# address of the server, and asks it for the key that the page "Setup" has made, see
# door.py. Without a key, for example if the app was installed by hand, only the address counts.
#
# Runs in BusyBox ash. Writes to /tmp only, except for one link in the folder of
# the print files and for the spools of the filament box, which files.py keeps in
# GoKlipper's own settings. Deletes old logs of gkapi in /tmp.
# shellcheck shell=dash

# shellcheck source=/dev/null
. /useremain/rinkhals/.current/tools.sh

APP_ROOT=$(dirname "$(realpath "$0")")
APP_NAME=$(basename "$APP_ROOT")
GK=/userdata/app/gk
STATE_DIR=/tmp/$APP_NAME
PID_FILE=$STATE_DIR/pid
RESTORE_FILE=$STATE_DIR/restore # as PID_FILE, of the background part of "stop"
LOG_FILE=$STATE_DIR/tunnel.log
KEY_FILE=$USER_APP_PATH/$APP_NAME.key
USED=$STATE_DIR/used            # exists when a Klipper may have set up the MCUs
MOONRAKER=40-moonraker          # the app of Rinkhals
GKLIB_SOCKET=/tmp/unix_uds1     # gkapi, the screen's partner, asks GoKlipper here
# The screen shows this folder. Its content is in the memory: after "stop" or
# without power nothing of it is left
SERVER_FILES=$STATE_DIR/files
SCREEN_FOLDER=/useremain/app/gk/gcodes/Mainsail

# Which printer this is, from Anycubic's own settings. Rinkhals' KOBRA_MODEL_CODE is empty for a
# model that it does not know yet, and wrong if it takes the V2 for a Kobra 3 Max. Which config the
# printer needs is up to the server, see model.py there: it asks files.py
model_id() {
    sed -n 's/.*"modelId"[^:"]*:[^:"]*"\([0-9]*\)".*/\1/p' $GK/config/api.cfg 2> /dev/null
}
is_supported() {
    case $(model_id) in
        20026 | 20032) return 0 ;; # Kobra 3 Max, Kobra 3 Max V2
    esac
    return 1
}

fail() {
    log "/!\\ $APP_NAME: $*"
    exit 1
}

start_time() {
    awk '{print $22}' "/proc/$1/stat" 2> /dev/null
}

# "start" puts everything it runs into one process group, so "stop" can end all
# of it and nothing else. Prints the group's id while any of it is alive.
live_group() {
    [ -r "$1" ] || return 1
    read -r group started < "$1"
    # Another process may have got the number since
    now=$(start_time "$group")
    [ -z "$now" ] || [ "$now" = "$started" ] || return 1
    kill -0 "-$group" 2> /dev/null || return 1
    echo "$group"
}
tunnel_group() {
    live_group "$PID_FILE"
}
end_group() {
    kill -15 "-$1" 2> /dev/null
    waited=0
    while kill -0 "-$1" 2> /dev/null; do
        [ $waited -lt 3 ] || kill -9 "-$1" 2> /dev/null
        [ $waited -lt 6 ] || fail "processes of the app do not end"
        sleep 1
        waited=$((waited + 1))
    done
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

# The printer's kernel has no IPv6. BusyBox' awk ends without an answer if a file is missing
tcp_port_in_use() {
    cat /proc/net/tcp /proc/net/tcp6 2> /dev/null | awk -v port="$(printf ':%04X' "$1")" \
        '$4 == "0A" && substr($2, length($2) - 4) == port { found = 1 } END { exit !found }'
}

interface_of_address() {
    ifconfig 2> /dev/null | awk -v address="$1" '
        /^[^ \t]/ { name = $1; sub(/:$/, "", name) }
        $1 == "inet" { sub(/^addr:/, "", $2); if ($2 == address) { print name; exit } }'
}

is_wifi() {
    case $1 in wl*) return 0 ;; esac
    [ -e "/sys/class/net/$1/wireless" ] || [ -e "/sys/class/net/$1/phy80211" ]
}

wired_addresses() {
    ifconfig 2> /dev/null | awk '
        /^[^ \t]/ { name = $1; sub(/:$/, "", name) }
        $1 == "inet" { sub(/^addr:/, "", $2); print name, $2 }' |
        while read -r name address; do
            [ "$name" = lo ] || is_wifi "$name" || echo "$address"
        done
}

# As Rinkhals' get_app_property, but with one start of jq instead of up to 12: Rinkhals
# gives "start" only 5 seconds, and the printer is slow while it is still starting
read_settings() {
    settings=$({
        cat "$TEMPORARY_APP_PATH/$APP_NAME.config" 2> /dev/null || echo '{}'
        cat "$USER_APP_PATH/$APP_NAME.config" 2> /dev/null || echo '{}'
        cat "$APP_ROOT/app.json"
    } | jq -rs '(.[2].properties | map_values(.default)) as $default | .[0] as $now | .[1] as $saved |
        ("bind_address", "allowed_client", "main_device", "nozzle_device") |
        [$now[.], $saved[.], $default[.]] | map(select(. != null and . != "")) | .[0] // ""')
    {
        read -r BIND_ADDRESS
        read -r ALLOWED_CLIENT
        read -r MAIN_DEVICE
        read -r NOZZLE_DEVICE
    } << EOF
$settings
EOF
}

# Leaves BIND_ADDRESS empty if the printer has no wired address yet
check_settings() {
    case $ALLOWED_CLIENT in
        *[!0-9.]*) fail "allowed_client $ALLOWED_CLIENT is not an IPv4 address, not starting" ;;
        "") fail "allowed_client is not set, not starting. See the app's README" ;;
    esac
    if [ -z "$BIND_ADDRESS" ]; then
        BIND_ADDRESS=$(wired_addresses)
        case $BIND_ADDRESS in
            "") return ;; # not yet
            *[!0-9.]*) fail "the printer has more than one wired address, set bind_address to one of: $(wired_addresses | tr '\n' ' ')" ;;
        esac
    fi
    interface=$(interface_of_address "$BIND_ADDRESS")
    if [ -z "$interface" ] && [ -z "$(wired_addresses)" ]; then
        BIND_ADDRESS=
        return
    fi
    [ -n "$interface" ] ||
        fail "bind_address $BIND_ADDRESS is not an address of this printer, not starting"
    if [ "$interface" = lo ] || is_wifi "$interface"; then
        fail "bind_address $BIND_ADDRESS is on $interface, the tunnel needs a wired network"
    fi
    # Linux may then use the other interface, although the tunnel listens on
    # the address of this one. Fields: interface, network, ..., 8 is the mask
    other=$(awk -v wired="$interface" '
        NR > 1 && $8 != "00000000" { if ($1 == wired) own[$2 $8]; else net[$2 $8] = $1 }
        END { for (n in own) if (n in net) { print net[n]; exit } }' /proc/net/route)
    [ -z "$other" ] ||
        fail "$other is in the same network as $interface, the tunnel could end up on $other. Switch $other off"
}

# When Rinkhals starts the app after power-on, the cable often has no address yet
wait_for_network() {
    log "$APP_NAME: waiting for the wired network"
    waited=0
    while [ $waited -lt 180 ]; do
        if [ -n "$(wired_addresses)" ]; then
            read_settings
            check_settings
            # While the printer starts, it can lose its first address again at once
            [ -z "$BIND_ADDRESS" ] || return 0
        fi
        sleep 1
        waited=$((waited + 1))
    done
    fail "the printer has no wired address, not starting"
}

check_ports() {
    for device in "$MAIN_DEVICE" "$NOZZLE_DEVICE"; do
        [ -c "$device" ] || fail "$device does not exist"
    done
    users=$(serial_users)
    [ -z "$users" ] || fail "an MCU port is in use by $users"
    for port in 7003 7005 7010 7011 7012 7020 7021; do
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

# The printer's own Moonraker controls the printer through GoKlipper only.
# In subshells, because Rinkhals' functions change APP_ROOT and the directory.
# After power-on it is still starting: "stopped", but its script runs already. It
# must not come up later, because it would take the socket of the screen.
stop_moonraker() {
    [ "$(get_app_status $MOONRAKER)" = "$APP_STATUS_STARTED" ] ||
        [ -n "$(get_by_name moonraker.sh)" ] || return 0
    log "$APP_NAME: stopping the printer's Moonraker"
    touch "$STATE_DIR/moonraker"
    (stop_app $MOONRAKER)
}
start_moonraker() {
    [ -e "$STATE_DIR/moonraker" ] || return 0
    log "$APP_NAME: starting the printer's Moonraker"
    (start_app $MOONRAKER 20)
}

# The rest of "stop", in the background. As in Rinkhals' start.sh, GoKlipper gets a
# second try, and Moonraker comes after it: both need the processor to start. The next
# "start" or "stop" may end this anywhere, so what is still to do has to stay on record.
restore() {
    read_settings
    for try in 1 2; do
        ! wait_for_socket $GKLIB_SOCKET 30000 return || break
        if [ $try = 2 ]; then
            log "/!\\ $APP_NAME: GoKlipper does not start, switch the printer off and on"
            break
        fi
        log "$APP_NAME: GoKlipper does not start, trying again"
        touch "$USED"
        stop_gklib
        start_gklib
    done
    start_moonraker
    rm -f "$STATE_DIR/moonraker" "$RESTORE_FILE"
}
# It uses the MCU ports and starts GoKlipper
end_restore() {
    ! group=$(live_group "$RESTORE_FILE") || end_group "$group"
}

# GoKlipper hangs when another Klipper has set up the MCUs
reset_used_mcus() {
    [ -e "$USED" ] || return 0
    log "$APP_NAME: resetting the MCUs"
    if result=$(python3 "$APP_ROOT/reset-mcu.py" "$MAIN_DEVICE" "$NOZZLE_DEVICE" 2>&1); then
        rm "$USED"
    else
        log "/!\\ $APP_NAME: $result. Switch the printer off and on if GoKlipper does not work"
    fi
}

# If the printer lost its power, the link is still there but leads nowhere
show_server_files() {
    mkdir -p "$SERVER_FILES"
    [ -e "$SCREEN_FOLDER" ] || ln -sfn "$SERVER_FILES" "$SCREEN_FOLDER"
}
hide_server_files() {
    [ ! -L "$SCREEN_FOLDER" ] || rm "$SCREEN_FOLDER"
    rm -rf "$SERVER_FILES"
}

# As in Rinkhals' start.sh
start_gklib() {
    [ -z "$(gklib_pids)" ] || return 0
    users=$(serial_users)
    [ -z "$users" ] || fail "not starting gklib, an MCU port is in use by $users"
    reset_used_mcus
    config=rinkhals_gklib.cfg
    [ -e $GK/$config ] || config=$GK/printer_data/config/printer.generated.cfg
    cd $GK || return 1
    rm -f $GKLIB_SOCKET
    USE_MUTABLE_CONFIG=1 LD_LIBRARY_PATH=$GK:$LD_LIBRARY_PATH \
        setsid nice -n -5 ./gklib -a $GKLIB_SOCKET $config \
        < /dev/null >> "$RINKHALS_LOGS/gklib.log" 2>&1 &
    log "$APP_NAME: started gklib"
}

# listen PORT ADDRESS [NICE]: one connection at a time, each opens ADDRESS anew.
# A server that vanished is noticed after 5 + 3 * 1 seconds by keepalive. While
# data waits to be sent, keepalive is silent: TCP_USER_TIMEOUT (option 18 of
# level 6), 8000 ms as raw bytes, covers that. With a key, door.py goes first and then
# opens ADDRESS itself. A damaged key lets nobody in.
listen() {
    target=$2
    [ ! -e "$KEY_FILE" ] || target="EXEC:python3 -IS $APP_ROOT/door.py,nofork"
    K3M_KEY=$KEY_FILE K3M_TARGET=$2 \
        nice -n "${3:--20}" socat -d "TCP4-LISTEN:$1,bind=$BIND_ADDRESS,range=$ALLOWED_CLIENT/32,reuseaddr,fork,max-children=1,nodelay,keepalive,keepidle=5,keepintvl=1,keepcnt=3,setsockopt-listen=6:18:x401f0000" "$target" &
    listeners="$listeners $!"
}

# The router gave the printer another address, or the cable is in another adapter.
# While there is none, the listeners can stay: the old one may come back. Sets
# BIND_ADDRESS. Not if the settings name an address: then only that one is right.
has_moved() {
    [ -n "$automatic" ] && [ -z "$(interface_of_address "$BIND_ADDRESS")" ] || return 1
    new=$(wired_addresses)
    # Refused ones are in the log once, not every 5 seconds
    [ "$new" != "$refused" ] || return 1
    refused=$new
    [ -n "$new" ] && (BIND_ADDRESS='' && check_settings) || return 1
    BIND_ADDRESS=$new
    refused=
}

# run [ADDRESS]: the one that "start" has checked, if there was one
run() {
    read_settings
    automatic=
    refused=
    [ -n "$BIND_ADDRESS" ] || automatic=1
    BIND_ADDRESS=$1
    [ -n "$BIND_ADDRESS" ] || wait_for_network
    end_restore
    stop_moonraker
    stop_gklib
    if ! (check_ports); then
        mv "$PID_FILE" "$RESTORE_FILE"
        start_gklib
        restore
        exit 1
    fi
    touch "$USED"
    tries=0
    while :; do
        serve
        case $? in
            0) log "$APP_NAME: the printer's address is now $BIND_ADDRESS" ;;
            2)
                tries=$((tries + 1))
                [ $tries -lt 5 ] || break
                log "$APP_NAME: the tunnel did not open, trying again"
                ;;
            *) break ;;
        esac
        # Ends everything but this script
        trap : TERM
        kill 0
        wait
        trap - TERM
        [ -n "$(interface_of_address "$BIND_ADDRESS")" ] || wait_for_network
    done
    log "/!\\ $APP_NAME: a listener has died, closing the tunnel"
    kill 0
}

# Returns 0 when the printer has another address, 1 when a listener has died, and 2 when one
# could not even open its port. The address may have been gone at that moment: the screen's
# program asks the router anew when it notices the cable, and drops the address until then
serve() {
    listeners=
    serial=rawer,b576000,clocal,crtscts=0
    listen 7003 "FILE:$MAIN_DEVICE,$serial"
    listen 7005 "FILE:$NOZZLE_DEVICE,$serial"
    # The server also asks for the boxes that are not there, and each time a Python and a shell
    # start here, on the only core. With the priority of the MCUs, those sometimes had to wait
    # for more than 0.1 seconds, and homing ended with a timeout
    listen 7010 "EXEC:$APP_ROOT/ace-relay.sh 1,nofork" 0
    listen 7011 "EXEC:$APP_ROOT/ace-relay.sh 2,nofork" 0
    listen 7012 "EXEC:$APP_ROOT/ace-relay.sh bus,nofork" 0
    # gkapi tries again every 1.5 seconds. If it does not come, let the server go,
    # which else would not notice an end of this connection
    listen 7020 "UNIX-LISTEN:$GKLIB_SOCKET,unlink-early,accept-timeout=10" 0
    show_server_files
    listen 7021 "EXEC:$APP_ROOT/files.py $SERVER_FILES,nofork" 10
    # Not one of the listeners: the tunnel works without it. After them, but before the
    # screen's program: it needs little time, but at once, or the symbol flickers
    nice -n -10 "$APP_ROOT/icon.py" &
    for port in 7003 7005 7010 7011 7012 7020 7021; do
        until tcp_port_in_use $port; do
            # shellcheck disable=SC2086
            kill -0 $listeners 2> /dev/null || return 2
            sleep 1
        done
    done
    tries=0
    log "$APP_NAME: tunnel is open on $BIND_ADDRESS"
    if [ -e "$KEY_FILE" ]; then
        log "$APP_NAME: only for $ALLOWED_CLIENT with the key"
    else
        log "$APP_NAME: only for $ALLOWED_CLIENT, without a key"
    fi
    # All or nothing: with a listener missing, "status" would be a lie
    # shellcheck disable=SC2086
    while kill -0 $listeners 2> /dev/null; do
        # Without gklib, gkapi writes about 7 MB of errors per day. It starts a new
        # file after 1 MB but keeps the old ones, and /tmp is the printer's memory.
        rm -f /tmp/gkapi-[0-9]*.log
        ! has_moved || return 0
        sleep 5
    done
    return 1
}

start() {
    is_supported ||
        fail "only for the Kobra 3 Max and the Kobra 3 Max V2, not for this printer, model id $(model_id | grep . || echo unknown)"
    if tunnel_group > /dev/null; then
        log "$APP_NAME: already running"
        return
    fi
    read_settings
    check_settings
    # While an earlier "stop" is still at work, only "run" can tell
    [ -z "$BIND_ADDRESS" ] || live_group "$RESTORE_FILE" > /dev/null || check_ports
    chmod +x "$APP_ROOT/ace-relay.sh" "$APP_ROOT/files.py" "$APP_ROOT/icon.py"
    mkdir -p "$STATE_DIR"
    # Rinkhals gives an app 5 seconds to start and gklib may need longer to stop
    setsid "$APP_ROOT/app.sh" run "$BIND_ADDRESS" < /dev/null > "$LOG_FILE" 2>&1 &
    echo "$! $(start_time $!)" > "$PID_FILE"
}

stop() {
    # Rinkhals also calls this after a start that refused to do anything. But what runs has to end
    is_supported || [ -e "$STATE_DIR" ] || return 0
    if group=$(tunnel_group); then
        log "$APP_NAME: stopping"
        end_group "$group"
    fi
    end_restore
    rm -f "$PID_FILE"
    hide_server_files
    read_settings
    start_gklib
    [ -e "$STATE_DIR" ] || return 0
    setsid "$APP_ROOT/app.sh" restore < /dev/null > /dev/null 2>&1 &
    echo "$! $(start_time $!)" > "$RESTORE_FILE"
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
    run) run "$2" ;; # internal, the background part of start
    restore) restore ;; # internal, the background part of stop
    version) jq -r .version "$APP_ROOT/app.json" ;;
    *)
        echo "Usage: $0 {start|stop|status}" >&2
        exit 1
        ;;
esac
