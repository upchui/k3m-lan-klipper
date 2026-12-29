#!/bin/sh
# Prints facts about a Kobra 3 Max or a Kobra 3 Max V2 that docs/open-questions.md asks for.
#
# READ ONLY: it changes nothing on the printer, writes no file, starts and stops
# nothing and sends nothing over the network. Run it from your computer, with
# GoKlipper running and no print in progress:
#
#     ssh root@PRINTER_IP sh -s < tools/probe-printer.sh > report.txt
#
# Names of Wi-Fi networks, passwords, tokens, serial numbers, MAC and IP
# addresses are masked. Read the report before you share it all the same.
# shellcheck shell=dash

# Replaces what identifies the printer or its network: first the values that
# this printer is known to have, then everything that looks like one. Rather too
# much than too little. Only the two version lines may look like an IP address.
mask() {
    sed -r -e "$known" \
        -e 's/[0-9a-f]{2}([:-][0-9a-f]{2}){5}/<mac>/Ig' \
        -e 's/enx[0-9a-f]{12}/enx<mac>/Ig' \
        -e '/^(firmware:|socat version)/!s/[0-9]{1,3}(\.[0-9]{1,3}){3}/<ip>/g' \
        -e 's/[0-9a-f]{0,4}(:[0-9a-f]{0,4}){2,7}/<ipv6>/Ig' \
        -e 's/(ssid[^:=]*[:=]).*/\1<masked>/Ig' \
        -e 's/((pass[a-z_]*|psk|token|secret|api[_-]?key|serial ?(no|number))"?[:= ]+)("[^"]*"|[^ ",]+)/\1<masked>/Ig' \
        -e 's/[0-9a-f]{24,}/<id>/Ig'
}

# sed commands for the values that no pattern can recognise
secrets() {
    {
        for file in /useremain/dev/device_id /sys/bus/usb/devices/*/serial; do
            # shellcheck disable=SC2005 # adds the newline that a file may lack
            echo "$(cat "$file")"
        done
        uname -n
        sed -n 's/^Serial[^:]*: *//p' /proc/cpuinfo
        sed -n -r 's/.*ssid="?([^"]*)"?.*/\1/p' /etc/wpa_supplicant.conf \
            /userdata/wifi/*.conf /userdata/app/gk/config/*.conf
    } 2> /dev/null | while IFS= read -r value; do
        # Shorter ones, and serial numbers like 0000, would mask innocent text
        case $value in
            *[!0]*) [ ${#value} -ge 4 ] || continue ;;
            *) continue ;;
        esac
        printf 's/%s/<masked>/g\n' "$(printf '%s' "$value" | sed -r 's/[][\/.*^$+?(){}|]/\\&/g')"
    done
}

title() {
    printf '\n## %s\n\n' "$*"
}

# The name of each process, its id and its command line
processes() {
    for dir in /proc/[0-9]*; do
        line=$(tr '\000' ' ' < "$dir/cmdline" 2> /dev/null)
        [ -z "$line" ] || echo "${dir#/proc/} $line"
    done
}

report() {
    echo "# k3m-lan-klipper: printer report"

    title "Model and versions"
    model=$(sed -n 's/.*"modelId"[^"]*"\([0-9]*\)".*/\1/p' /userdata/app/gk/config/api.cfg)
    case $model in
        20026) echo "model id: $model (K3M, Kobra 3 Max)" ;;
        20032) echo "model id: $model (K3MV2, Kobra 3 Max V2)" ;;
        *) echo "model id: ${model:-unknown} (NOT a Kobra 3 Max, 20026, or Kobra 3 Max V2, 20032)" ;;
    esac
    # Both have to name the same model, or the server does not use the printer
    echo "device type: $(sed -n 's/^device_type *[:=] *//p' /userdata/app/gk/printer.cfg)"
    # From Rinkhals. An older one, or one that was made for the other model, may be wrong here
    # shellcheck source=/dev/null
    echo "model code in Rinkhals: $(. /useremain/rinkhals/.current/tools.sh > /dev/null; echo "${KOBRA_MODEL_CODE:-none}")"
    # What is known to be different between the two, see docs/k3m-v2.md
    grep -E '^(cutter_position|max_e_accel|expansion_factor|sensitivity) *:' /userdata/app/gk/printer.cfg
    echo "firmware: $(cat /useremain/dev/version)"
    echo "rinkhals: $(cat /useremain/rinkhals/.current/.version)"
    echo "kernel: $(uname -r) $(uname -m)"
    echo "cpu cores: $(grep -c '^processor' /proc/cpuinfo)"
    echo "load: $(cat /proc/loadavg)"
    echo "uptime in seconds: $(cut -d ' ' -f 1 /proc/uptime)"
    grep -e MemTotal -e MemFree -e MemAvailable -e SwapTotal /proc/meminfo

    title "Serial ports and who has them open"
    for port in /dev/ttyS* /dev/ttyACM* /dev/ttyUSB* /dev/ttyGS* /dev/ttyFIQ*; do
        [ -e "$port" ] || continue
        users=
        # shellcheck disable=SC2010
        for pid in $(ls -l /proc/[0-9]*/fd/* 2> /dev/null | grep -- " -> $(readlink -f "$port")\$" |
            sed 's|.*/proc/\([0-9]*\)/fd/.*|\1|' | sort -u); do
            read -r name < "/proc/$pid/comm"
            users="$users $name($pid)"
        done
        echo "$port:${users:- not in use}"
    done

    title "Is one of them a system console? (ttyS0 must not be)"
    echo "active: $(cat /sys/class/tty/console/active)"
    cat /proc/consoles
    echo "kernel command line: $(cat /proc/cmdline)"
    grep -n tty /etc/inittab

    title "MCU serial settings in GoKlipper's active config"
    awk '/^\[/ { show = ($0 ~ /^\[mcu/) } show && /^(\[mcu|serial|baud|restart_method)/' \
        /userdata/app/gk/printer_data/config/printer.generated.cfg

    title "Firmware of the MCUs, as GoKlipper has found it"
    sort -u /tmp/mcu_info.txt

    title "Processes that matter for the tunnel"
    processes | grep -e gklib -e gkapi -e gkcam -e K3SysUi -e appCheck -e socat -e klippy \
        -e moonraker -e tunnel | grep -v -e 'sh -s' -e 'grep -e' -e '<masked>'

    title "GPIO lines in use (a line that resets the MCUs?)"
    ls /sys/class/gpio
    cat /sys/kernel/debug/gpio

    title "USB devices"
    for dir in /sys/bus/usb/devices/*; do
        [ -r "$dir/idVendor" ] || continue
        echo "${dir##*/} $(cat "$dir/idVendor"):$(cat "$dir/idProduct") $(cat "$dir/manufacturer") / $(cat "$dir/product"), $(cat "$dir/speed") Mbit/s"
    done
    # An ACE does so every 3 seconds while nobody talks to it. A network adapter must not
    echo "left the bus, as far as the kernel's log goes back, by port:"
    dmesg | sed -n 's/.*\(usb [0-9.-]*\): USB disconnect.*/\1/p' | sort | uniq -c

    title "Network interfaces"
    for dir in /sys/class/net/*; do
        kind=wired
        [ ! -e "$dir/wireless" ] && [ ! -e "$dir/phy80211" ] || kind=Wi-Fi
        [ "${dir##*/}" != lo ] || kind=loopback
        driver=$(readlink "$dir/device/driver")
        echo "${dir##*/}: $kind, driver ${driver##*/}, state $(cat "$dir/operstate"), carrier $(cat "$dir/carrier")"
    done
    # Fields of /proc/net/route: interface, network, ..., 8 is the mask
    awk 'NR != 1 && $8 != "00000000" { n[$2 $8]++; names[$2 $8] = names[$2 $8] " " $1 }
        END { for (i in n) if (n[i] != 1) { print "SAME NETWORK on" names[i]; same = 1 }
              if (!same) print "no two interfaces in the same network" }' /proc/net/route
    # What "Network > WLAN" on the touchscreen does. K3SysUi looks for it when the printer starts
    if [ -e /userdata/app/gk/wifi_off.flag ]; then
        echo "Wi-Fi on the touchscreen: off"
    else
        echo "Wi-Fi on the touchscreen: on"
    fi
    ifconfig

    title "Drivers for USB network adapters in the kernel"
    if [ -r /proc/config.gz ]; then
        gunzip -c /proc/config.gz |
            grep -i -e USB_NET -e USB_USBNET -e USB_RTL -e USB_LAN -e USB_PEGASUS
    else
        echo "no /proc/config.gz"
    fi
    find "/lib/modules/$(uname -r)" /oem /vendor -name '*.ko' 2> /dev/null |
        grep -i -e usbnet -e asix -e ax88 -e r815 -e rtl81 -e cdc -e smsc -e dm96 -e pegasus -e mcs78 -e lan78
    grep -i -e usbnet -e asix -e ax88 -e r815 -e cdc -e smsc -e dm96 -e lan78 "/lib/modules/$(uname -r)/modules.builtin"
    ls /sys/bus/usb/drivers
    cut -d ' ' -f 1 /proc/modules | tr '\n' ' '
    echo

    title "socat"
    socat -V | sed -n 2p
    options=$(socat -hhh)
    for option in range max-children rawer b576000 b115200 crtscts clocal hupcl nodelay \
        keepidle keepintvl keepcnt setsockopt-listen nofork; do
        if echo "$options" | grep -q "[^a-z0-9-]${option}[^a-z0-9-]"; then
            echo "$option: yes"
        else
            echo "$option: MISSING"
        fi
    done

    title "Commands that the app needs"
    for tool in awk basename cat dirname echo grep head ifconfig jq kill ls mkdir nice \
        printf readlink realpath rm sed setsid sleep socat sort tr; do
        command -v "$tool" > /dev/null || echo "$tool: MISSING"
    done
    echo "(done)"
}

known=$(secrets)
report 2> /dev/null | mask
