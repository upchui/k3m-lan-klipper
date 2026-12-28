#!/bin/sh
# One connection to an ACE: ace-relay.sh NUMBER, or ace-relay.sh bus. socat runs this for
# every client on port 7010 (the first ACE Pro), 7011 (the second one) and 7012 (the cable of
# one or two ACE 2 Pro), with the TCP connection as stdin and stdout.
#
# An ACE drops off the USB bus now and then and may come back under another
# name, so it is looked up by its USB id each time. When it is gone, or goes
# away while connected, this ends, the connection closes, and the driver on the
# server tries again.
#
# The first one is the one closer to the printer: the second is plugged into it, and so is
# deeper in the USB tree. While one of them is away for a moment, the other must not take its
# place. So the last places of both are kept in a file.
# shellcheck shell=dash

number=$1
places=${0%/*}/ace-places

# "place tty" of each with this USB id, the closest first: 1-1.3 ttyACM0
find_boxes() {
    for tty in /sys/class/tty/ttyACM*; do
        # device is the USB interface, its parent the USB device
        read -r vendor < "$tty/device/../idVendor" || continue
        read -r product < "$tty/device/../idProduct" || continue
        [ "$vendor:$product" = "$1" ] || continue
        place=$(cd -P "$tty/device/.." && pwd) || continue
        echo "${place##*/} ${tty##*/}"
    done 2> /dev/null | awk '{
        n = split($1, part, /[-.]/)
        key = sprintf("%03d", n)
        for (i = 1; i <= n; i++) key = key sprintf("%03d", part[i])
        print key, $1, $2 }' | sort | cut -d " " -f 2- | head -n 2
}

# Sets tty to the one with this number, if it is there
choose() {
    tty=
    if [ "$number" = bus ]; then
        # Anycubic's cable from USB to RS-485. Its chip is a common one: whether there is an ACE
        # 2 Pro behind it, only the answer to the server's question says
        tty=$(find_boxes 1a86:55d3 | sed -n '1s/.* //p')
        [ -n "$tty" ]
        return
    fi
    found=$(find_boxes 28e9:018a)
    [ -n "$found" ] || return 1
    now=$(echo "$found" | cut -d " " -f 1)
    known=$(cat "$places" 2> /dev/null)
    if [ "$now" != "$known" ]; then
        # One of two that is where it always was: the other one is only away
        if [ "$(echo "$now" | wc -l)" = 1 ] && echo "$known" | grep -qxF "$now"; then
            now=$known
        else
            # Somebody has changed the cables. Who is connected may have the wrong one now
            [ -z "$known" ] || for process in /proc/[0-9]*; do
                ! tr '\0' ' ' < "$process/cmdline" 2> /dev/null | grep -q "FILE:/dev/ttyACM[0-9]*,rawer,b115200" ||
                    kill "${process#/proc/}"
            done
            echo "$now" > "$places"
        fi
    fi
    place=$(echo "$now" | sed -n "${number}p")
    [ -n "$place" ] || return 1
    tty=$(echo "$found" | awk -v place="$place" '$1 == place { print $2 }')
    [ -n "$tty" ]
}

# With nobody asking it anything, an ACE is there for 3 seconds and then away for a moment. So
# wait for it: who comes in that moment would else find nothing, maybe every time
tries=1
until choose; do
    [ $tries -lt 5 ] || exit 1
    tries=$((tries + 1))
    sleep 1
done
speed=115200
[ "$number" != bus ] || speed=230400
exec socat -d STDIO "FILE:/dev/$tty,rawer,b$speed,clocal,hupcl=0,crtscts=0"
