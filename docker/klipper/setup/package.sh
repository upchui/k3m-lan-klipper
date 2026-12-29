# package.sh KIND VERSION MD5 NEEDED_KB TOKEN: installs the package that lies in $work, on its own.
# shellcheck shell=dash disable=SC2154
#
# __main__.py puts it on the printer and starts it apart from the SSH connection, so nothing depends on the network any
# more. What it does is in $work/state, for state.sh. At the end it restarts the printer itself.
kind=$1 version=$2
work=/useremain/.k3m-update
new=/useremain/update_swu
gk=/userdata/app/gk
programs="K3SysUi gkapi gklib gkcam"
state() {
    say "$1" "$2" >> $work/state
    sync
}
failed() {
    state failed "$*"
    rm -rf $new $work/package.swu
    sync
    exit 1
}
has_block() {
    grep -q Rinkhals/begin "$1"
}
state phase check
[ "$(md5sum < $work/package.swu | cut -d ' ' -f 1)" = "$3" ] || failed transfer
[ "$(free_space_kb /useremain)" -ge "$4" ] || failed space "$(free_space_kb /useremain)"

# Without a second copy of the content on the way: there may not be room for it
state phase unpack
rm -rf $new && mkdir -p $new
rm -f $work/broken
(unzip -p -P "$(get_swu_password K3M)" $work/package.swu update_swu/setup.tar.gz || touch $work/broken) |
    tar -xzf - -C $new || failed unpack
[ ! -e $work/broken ] && [ -s $new/update.sh ] || failed unpack
rm -f $work/package.swu

# The package's own script does the work, but it must not restart the printer before all is checked,
# and has nothing to do with a USB stick that may be there
sed -i 's/^\([ \t]*\)reboot[ \t\r]*$/\1:/; s|^\(USB_PATH\)=.*|\1=/nowhere|; s|^\(swu_path\)=.*|\1=/nowhere|' $new/update.sh
! grep -v '^[ \t]*#' $new/update.sh | grep -q -E '(^|[;&|/ \t])(reboot|poweroff|halt)([; \t\r]|$)' || failed script
chmod +x $new/update.sh
case $kind in
    rinkhals)
        [ "$(cat $new/.version)" = "$version" ] || failed version "$(cat $new/.version)"
        # Each release has its own password file and its own key for SSH. This printer keeps the ones that it has
        root=$(grep '^root:' /etc/shadow)
        [ -n "$root" ] && [ -s $new/rinkhals/etc/shadow ] || failed password
        { echo "$root" && grep -v '^root:' $new/rinkhals/etc/shadow; } > $work/shadow &&
            cat $work/shadow > $new/rinkhals/etc/shadow || failed password
        rm -f $work/shadow
        for key in /usr/local/etc/dropbear/dropbear_*_host_key; do
            [ ! -s "$key" ] || cp "$key" $new/rinkhals/usr/local/etc/dropbear/ || failed password
        done
        ;;
    firmware)
        [ "$(tr -d ' \t\r\n' < $new/version)" = "$version" ] || failed version "$(cat $new/version)"
        # Anycubic's start files replace the ones with Rinkhals' start block. So the new ones get it before
        # that: there is no moment without it, also if the power goes
        for file in start.sh restart_k3c.sh; do
            has_block $new/app/$file || cat /useremain/rinkhals/start.sh.patch >> $new/app/$file
            has_block $new/app/$file || failed script
        done
        # If the system cannot be written, the programs have to stay the old ones as well
        [ "$(grep -c '^[ \t]*rk_ota .*--set_slot=enable[ \t\r]*$' $new/update.sh)" = 1 ] || failed script
        sed -i 's/^\([ \t]*rk_ota .*--set_slot=enable\)[ \t\r]*$/\1 || exit 9/' $new/update.sh
        for file in $programs; do
            md5sum < "$new/app/$file" || failed unpack
        done > $work/programs
        ;;
    *) failed kind ;;
esac

# From here on nobody can start a print: GoKlipper ends, as in Anycubic's own updates
state phase idle
idle=$(
    python3 - << 'EOF'
import json, socket
with socket.socket(socket.AF_UNIX) as line:
    line.settimeout(10)
    line.connect("/tmp/unix_uds1")
    line.sendall(json.dumps({"id": 1, "method": "objects/query", "params": {
        "objects": {"print_stats": None, "extruder": ["target"], "heater_bed": ["target"]}}}).encode() + b"\3")
    data = b""
    while b"\3" not in data:
        data += line.recv(65536) or b"\3"
status = json.loads(data.split(b"\3")[0])["result"]["status"]
heats = any((status.get(name) or {}).get("target") for name in ("extruder", "heater_bed"))
print("heating" if heats else status["print_stats"]["state"])
EOF
)
case $idle in
    standby | complete | cancelled | error) ;;
    heating) failed heating ;;
    "") failed no_goklipper ;;
    *) failed printing ;;
esac
for pid in $(get_by_name gklib); do
    kill "$pid"
done

state phase install
cd / || failed script
$new/update.sh async >> $work/log 2>&1 < /dev/null
code=$?
rm -rf $new

state phase verify
if [ "$kind" = rinkhals ]; then
    # After a failure, the release that was there is still the one that starts
    if [ $code != 0 ] || [ "$(cat "/useremain/rinkhals/$(cat /useremain/rinkhals/.version)/.version")" != "$version" ]; then
        state failed "install $code"
    fi
elif [ $code = 9 ]; then
    state failed "install $code"
else
    # The script does not say when something went wrong. Not finished, it must not look like the new version
    for file in $programs; do
        md5sum < "$gk/$file"
    done > $work/installed
    if [ "$(cat $work/programs)" != "$(cat $work/installed)" ] || [ "$(tr -d ' \t\r\n' < /useremain/dev/version)" != "$version" ]; then
        state failed "incomplete $code"
    fi
fi
# Without it, the printer would start without Rinkhals and without SSH
for file in $gk/start.sh $gk/restart_k3c.sh; do
    [ -e "$file" ] || continue
    has_block "$file" || cat /useremain/rinkhals/start.sh.patch >> "$file"
    has_block "$file" || failed block
done
if grep -q '^failed=incomplete' $work/state; then
    exit 1      # better not without somebody who looks at it
fi
grep -q '^failed=' $work/state || state phase "done"
sync
sleep 2
reboot
