#!/bin/sh
# One connection to the ACE Pro. socat runs this for every client on port 7010,
# with the TCP connection as stdin and stdout.
#
# The ACE drops off the USB bus now and then and may come back under another
# name, so it is looked up by its USB id each time. When it is gone, or goes
# away while connected, this ends, the connection closes, and the driver on the
# server tries again.
# shellcheck shell=dash

for tty in /sys/class/tty/ttyACM*; do
    # device is the USB interface, its parent the USB device
    read -r vendor < "$tty/device/../idVendor" || continue
    read -r product < "$tty/device/../idProduct" || continue
    if [ "$vendor:$product" = 28e9:018a ]; then
        exec socat -d STDIO "FILE:/dev/${tty##*/},rawer,b115200,clocal,hupcl=0,crtscts=0"
    fi
done 2> /dev/null
exit 1
