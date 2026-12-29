#!/bin/sh
# Server end of one serial line: tunnel.sh NAME PORT
#
# Connects to TCP port PORT on the printer and then offers the line as
# /run/k3m/NAME. The order matters: the device exists only while the tunnel is
# up. So Klipper waits for it as for a USB device that is not plugged in, and
# gets an error, not silence, when the connection ends. Then the loop retries.
set -u
# shellcheck source=SCRIPTDIR/settings.sh
. settings.sh
name=$1 port=$2
key_file=/opt/printer_data/run/tunnel.key # from the page "Setup"

# keep*: a printer that is gone is noticed after 5 + 3 * 1 seconds. While data
# waits to be sent, keepalive is silent: TCP_USER_TIMEOUT (option 18 of level
# 6), in milliseconds, covers that.
last=none
short=0 # connections in a row that ended at once
while :; do
    read_settings
    started=$(date +%s)
    if [ -z "$PRINTER_IP" ]; then
        message="no printer is set up"
    elif [ "${name#ace}" != "$name" ] && [ "$ACE_TUNNEL" != 1 ]; then
        message="switched off"
    elif [ "${name%mcu}" != "$name" ] &&
        ! message=$(/opt/venv/bin/python /usr/local/bin/model.py check "$PRINTER_IP" 2>&1); then
        : # not there, or Klipper must not have it: a wrong config could break the printer
    elif [ -e "$key_file" ]; then
        # Proves that this is the server, and then runs the same socat
        message=$(/opt/venv/bin/python -IS /opt/setup/app/door.py "$PRINTER_IP" "$port" "$key_file" \
            "PTY,link=/run/k3m/$name,rawer,mode=0600" 2>&1 | tail -n 1 | sed 's/^.*socat\[[0-9]*\] //')
        message=${message:-connection closed}
    else
        message=$(socat \
            "TCP4:$PRINTER_IP:$port,connect-timeout=5,nodelay,keepalive,keepidle=5,keepintvl=1,keepcnt=3,setsockopt=6:18:i8000" \
            "PTY,link=/run/k3m/$name,rawer,mode=0600" 2>&1 | tail -n 1 | sed 's/^.*socat\[[0-9]*\] //')
        message=${message:-connection closed}
    fi
    # Without an ACE, the question of ace_watch.py is never read. That is no fault
    case $name:$message in ace*"reset by peer") message="connection closed" ;; esac
    # Once per change, not every second while the printer is off
    [ "$message" = "$last" ] || echo "tunnel $name: $message"
    last=$message
    # Without an ACE the printer closes the connection after some seconds. Each one starts a Python
    # there, which it needs its time for: do not ask it all the time whether there is one now. But
    # a box that has answered lately (ace_watch.py) is only away for a moment, and wants to be served
    if [ $(($(date +%s) - started)) -ge 10 ] ||
        [ -n "$(find "/opt/printer_data/run/$name-seen" -mmin -1 2> /dev/null)" ]; then
        short=0
    else
        short=$((short + 1))
    fi
    # And even less for the generation that is not in use: "2" or "2 ace2", see ace_watch.py
    pause=5
    case $name:$(cat /run/k3m/ace-count 2> /dev/null) in
        ace-bus:[0-9] | ace:*ace2 | ace2:*ace2) pause=15 ;;
    esac
    case $name in ace*) [ $short -lt 5 ] || sleep $pause ;; esac
    sleep 1
done
