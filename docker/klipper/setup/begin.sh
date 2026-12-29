# begin.sh TOKEN ARGUMENTS OF package.sh: starts it so that it goes on without this connection
# shellcheck shell=dash disable=SC2154
work=/useremain/.k3m-update
token=$1
shift
{
    say token "$token"
    say began "$(cat /proc/sys/kernel/random/boot_id)-$(awk '{ print $22 }' /proc/1/stat)"
} > $work/state || fail space
sync
setsid sh $work/package.sh "$@" > $work/log 2>&1 < /dev/null &
echo $! > $work/pid
say end 1
