# Back to GoKlipper

Untested on hardware. It follows from how Rinkhals 20261214_01_test starts and
from its release notes.

**In short: switch the printer off and on at the power socket.** The app is not
enabled, so after that the printer runs GoKlipper as before. The app changes no
file of Anycubic or Rinkhals.

## Switch off and on, do not reboot

After Klipper has used the MCUs, GoKlipper cannot set them up again until they
were reset or have lost power. A restart of the printer's computer alone does not do that:

- **`reboot`, "Reboot printer" and updates that reboot can hang.** Rinkhals' release
  notes say so for the Kobra 3 family while Klipper or a tunnel is running.
- When GoKlipper does not come up during such a start, **Rinkhals switches itself
  off** and stays off at every further start.

## Steps

1. Wait until nothing prints. In Mainsail, set all heaters to 0.
2. Server, in the folder of this repo: `docker compose down`. After `docker compose stop`,
   everything would come back with the next restart of the server.
3. Make sure that the app is disabled in the Rinkhals menu.
4. Switch the printer off at the socket, wait 10 seconds, switch it on.
5. Check on the touchscreen: temperatures are shown, and homing works.

## If Rinkhals does not come back

The printer starts with Anycubic's own software, without Rinkhals and without SSH.
Rinkhals left the file `/useremain/rinkhals/.disable-rinkhals`.

1. Put an empty file `.enable-rinkhals` into the top folder of a USB drive
   (FAT32) and plug it into the printer.
2. Switch the printer off and on at the socket.
3. When Rinkhals is back, remove the drive.

The Rinkhals installer shows the same problem in its diagnostics and offers to
fix it.

## After an update of Rinkhals or the firmware

Mainsail can update both, see [printer-updates.md](printer-updates.md). **Tried in the emulated printer only.** Have a
USB stick at hand before you begin: FAT32, with an MBR partition table.

**The dialog says that something went wrong before the installation.** Nothing was changed. Read what it says, and try again.

**The connection was lost, or the server was off.** The printer goes on alone and restarts by itself. The server
reads on as soon as both are there again. Leave the printer on for 20 minutes.

**The printer lost its power during the installation.** Switch it on.

| Power lost while it | What the printer starts with | What to do |
|---|---|---|
| receives, checks or unpacks the package | the versions from before | nothing, the server does it once more |
| installs Rinkhals | the release from before | the same |
| writes the firmware's system | the system from before, from the other half of the storage | the same |
| exchanges Anycubic's programs, the last seconds | old and new files next to each other, with Rinkhals' start block in both | the same. If the touchscreen stays black: the stick |

**The printer does not come back.** Switch it off and on once at the socket. After that:

1. Firmware: get the package `K3M_VERSION.swu` from the [collection of the Rinkhals project](https://rinkhals.firmwareforge.org),
   the version from before or the new one. Make the folder `aGVscF9zb3Nf` on the stick, and put the package there as `update.swu`.
2. Plug the stick into the printer that is on. It beeps, installs for some minutes, beeps twice, and restarts.
3. Rinkhals: the same with `update-k3m.swu` from [its releases](https://github.com/rinkhals-community/Rinkhals/releases). Take one that
   supports the firmware that is on the printer now. A firmware from a stick always removes Rinkhals' start block, so this step
   is needed after every step 1.
4. The tunnel app and its settings are still there. SSH has the password `rockchip` again, so save the login anew on the page "Setup".

A printer whose touchscreen program does not start any more does not look at a stick. Then only Anycubic's support or the
[community of Rinkhals](https://github.com/rinkhals-community/Rinkhals) can help.

**The dialog says "Do not switch the printer off".** Then Rinkhals' start block is missing, or the firmware is only there in
part, and the printer was not restarted on purpose: SSH still works now, and after a restart it may not. Put the block back
yourself, over SSH, and only then restart:

```sh
for file in /userdata/app/gk/start.sh /userdata/app/gk/restart_k3c.sh; do
    grep -q Rinkhals/begin $file || cat /useremain/rinkhals/start.sh.patch >> $file
done
sync
```

## Without a power cycle

Stop the app, in the Rinkhals menu or with `./app.sh stop`. It closes the tunnel, resets
both MCUs with their firmware's own command, and starts GoKlipper and the printer's
Moonraker again. In the emulated printer this works. On hardware it is untested: if the
touchscreen shows no temperatures after two minutes, do the steps above.

"Uninstall" on the page "Setup" in Mainsail does the same and then removes the app. It says
so when GoKlipper does not answer.

## Remove everything

Printer: "Uninstall" on the page "Setup" in Mainsail. Or by hand, after the steps above:

```sh
rm -r /useremain/home/rinkhals/apps/90-lan-tunnel-k3m
rm -f /useremain/home/rinkhals/apps/90-lan-tunnel-k3m.*
```

Server, in the folder of this repo:

```sh
docker compose down --volumes --rmi all
```

Your config, G-code files, logs and print history are still in `docker-data/`. Delete it
when you do not need them any more.
