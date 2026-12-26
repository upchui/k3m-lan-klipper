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
