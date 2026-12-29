# How far is package.sh, and since when is the printer on? Changes nothing.
# shellcheck shell=dash disable=SC2154
work=/useremain/.k3m-update
say firmware "$KOBRA_VERSION"
say rinkhals "$RINKHALS_VERSION"
say free_kb "$(free_space_kb /useremain)"
say tunnel "$(get_app_status $APP)"
# The second part is for the simulated printer, which restarts within the same Linux
say boot "$(cat /proc/sys/kernel/random/boot_id)-$(awk '{ print $22 }' /proc/1/stat)"
if [ -e $work/state ]; then
    cat $work/state
    ! grep -q "$work/package.sh" "/proc/$(cat $work/pid)/cmdline" 2> /dev/null || say alive 1
fi
say end 1
