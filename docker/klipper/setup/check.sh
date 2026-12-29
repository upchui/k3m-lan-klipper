# What is on this printer? Changes nothing.
# shellcheck shell=dash disable=SC2154
# SSH_CONNECTION: address and port of the server, address and port of the printer
# shellcheck disable=SC2086
set -- $SSH_CONNECTION
say server "${1#::ffff:}"
say reached "${3#::ffff:}"
say model_name "$KOBRA_MODEL"
say firmware "$KOBRA_VERSION"
say rinkhals "$RINKHALS_VERSION"
say free_kb "$(free_space_kb "$RINKHALS_HOME")"
for tool in awk ifconfig jq python3 setsid socat tar; do
    command -v $tool > /dev/null || say missing $tool
done

# As in app.sh. Without its cable, or with Wi-Fi in the same network, it would refuse to start
ifconfig 2> /dev/null | awk '
    /^[^ \t]/ { name = $1; sub(/:$/, "", name) }
    $1 == "inet" { sub(/^addr:/, "", $2); print name, $2 }' |
    while read -r name address; do
        case $name in lo | wl*) continue ;; esac
        [ ! -e "/sys/class/net/$name/wireless" ] && [ ! -e "/sys/class/net/$name/phy80211" ] || continue
        say wired "$address"
        other=$(awk -v wired="$name" '
            NR > 1 && $8 != "00000000" { if ($1 == wired) own[$2 $8]; else net[$2 $8] = $1 }
            END { for (n in own) if (n in net) { print net[n]; exit } }' /proc/net/route)
        [ -z "$other" ] || say same_network "$other"
    done

if [ -e "$app_dir/app.json" ]; then
    say app "$(jq -r .version "$app_dir/app.json")"
    say enabled "$(is_app_enabled $APP)"
    address=$(get_app_property $APP bind_address 2> /dev/null)
    [ "$address" = null ] || say bind_address "$address"
    # Not the key itself. It is random and long, so nobody can guess it from this
    [ ! -r "$app_dir.key" ] || say key_sum "$(tr -d '\n' < "$app_dir.key" | md5sum | cut -d ' ' -f 1)"
fi
tunnel=$(get_app_status $APP)
say tunnel "$tunnel"
if [ "$tunnel" != "$APP_STATUS_STARTED" ] && ! working; then
    for property in main_device nozzle_device; do
        device=$(get_app_property $APP $property 2> /dev/null)
        case $property:$device in
            main_device: | main_device:null) device=/dev/ttyS3 ;;
            nozzle_device: | nozzle_device:null) device=/dev/ttyS0 ;;
        esac
        [ -c "$device" ] || say no_device "$device"
        # shellcheck disable=SC2010
        for pid in $(ls -l /proc/[0-9]*/fd/* 2> /dev/null | grep -e " -> $(readlink -f "$device")\$" |
            sed 's|.*/proc/\([0-9]*\)/fd/.*|\1|' | sort -u); do
            read -r name < "/proc/$pid/comm"
            [ "$name" = gklib ] || say port_user "$name"
        done
    done
fi

python3 - "$tunnel" << 'EOF'
import json, re, socket, sys

# As in files.py: which printer it is, from Anycubic's own settings
def said_in(path, pattern):
    try:
        with open(path, errors="replace") as file:
            found = set(re.findall(pattern, file.read(), re.M))
    except OSError:
        return ""
    return found.pop() if len(found) == 1 else ""
print("model_id=%s" % said_in("/userdata/app/gk/config/api.cfg", r'"modelId"\s*:\s*"?(\w+)'))
print("device_type=%s" % said_in("/userdata/app/gk/printer.cfg", r"^device_type\s*[:=][ \t]*(.*?)[ \t\r]*(?:#.*)?$"))

def printing():
    """GoKlipper has the API of Klipper."""
    with socket.socket(socket.AF_UNIX) as line:
        line.settimeout(5)
        line.connect("/tmp/unix_uds1")
        line.sendall(json.dumps({"id": 1, "method": "objects/query", "params": {
            "objects": {"print_stats": None, "extruder": ["target"], "heater_bed": ["target"]}}}).encode() + b"\3")
        data = b""
        while b"\3" not in data:
            data += line.recv(65536) or b"\3"
    status = json.loads(data.split(b"\3")[0])["result"]["status"]
    print("heating=%d" % any((status.get(name) or {}).get("target") for name in ("extruder", "heater_bed")))
    return status["print_stats"]["state"]

# While the tunnel is on, this socket leads to the server
if sys.argv[1] != "started":
    try:
        print("print_state=%s" % printing())
    except (OSError, ValueError, KeyError):
        print("print_state=")

# This printer's own values for its heaters: from its own calibration, else Anycubic's
found = {}
GK = "/userdata/app/gk/"
try:
    section = None
    for line in open(GK + "printer_data/config/printer.generated.cfg", errors="replace"):
        if line.startswith("["):
            section = line.strip().strip("[]")
        elif value := re.match(r"(pid_k[pid])\s*[:=]\s*([\d.]+)", line, re.I):
            found.setdefault(section, {})[value[1].lower()] = value[2]
except OSError:
    pass
try:
    with open(GK + "printer_mutable.cfg") as file:
        for section, values in json.load(file).items():
            for name, value in values.items():
                if re.fullmatch(r"pid_k[pid]", name, re.I) and re.fullmatch(r"[\d.]+", str(value)):
                    found.setdefault(section, {})[name.lower()] = str(value)
except (OSError, ValueError, AttributeError):
    pass
for section in "extruder", "heater_bed":
    values = [found.get(section, {}).get("pid_k" + part) for part in "pid"]
    if all(values):
        print("pid_%s=%s" % (section, " ".join(values)))

# The spools in the ACE without a chip, as they were set on the printer's screen
spools = {}
try:
    with open("/userdata/app/gk/config/ams_config.cfg") as file:
        for slot, spool in json.load(file)["filaments"].items():
            if slot in ("0", "1", "2", "3") and spool["type"]:
                spools[slot] = {"type": spool["type"], "color": [int(part) for part in spool["color"][:3]]}
except (OSError, ValueError, AttributeError, KeyError, TypeError):
    pass
print("spools=%s" % json.dumps(spools))
EOF
say end 1
