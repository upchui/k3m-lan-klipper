# LAN Tunnel K3M

Rinkhals app for the **Anycubic Kobra 3 Max** and the **Kobra 3 Max V2**, and no other model. It stops
GoKlipper (`gklib`) and offers the printer's serial lines on the wired network,
for a Klipper that runs on another computer. The printer's own screen shows and
controls that Klipper.

| TCP port | Device |
|---|---|
| 7003 | main MCU, `/dev/ttyS3` |
| 7005 | nozzle MCU, `/dev/ttyS0` |
| 7010 | ACE Pro, found by its USB id `28e9:018a` |
| 7011 | a second ACE Pro, plugged into the first one |
| 7012 | one or two ACE 2 Pro behind Anycubic's cable, found by its USB id `1a86:55d3` |
| 7020 | the printer's screen: what it says to GoKlipper, `/tmp/unix_uds1` |
| 7021 | print files for the screen and the spools of the filament box, see `files.py` |

> **Read this first.** It prints on a real Kobra 3 Max, so far on one. For the
> first time, follow [docs/first-start.md](../../docs/first-start.md).
>
> **Whoever gets into these ports controls motors and heaters**, and can read the print files on
> the printer. So the app only accepts the address of the server, and asks it for a key.

## Install

The easy way is the page **"Setup"** in the server's Mainsail, see the
[main README](../../README.md#setup). It installs the app over SSH, sets it, and can remove it
again. Without it:

1. On your computer: `./printer-app/build-swu.sh`. It creates
   `dist/lan-tunnel-k3m.swu`. Needs Docker.
2. Install it like any other Rinkhals app: copy it as `aGVscF9zb3Nf/update.swu`
   to a USB drive (FAT32, MBR) and plug that into the printer.

This only copies the files. It does not start the app and GoKlipper keeps
running. Leave the app **disabled** in the Rinkhals menu, so that a power cycle
always brings GoKlipper back.

## Configure

The page "Setup" sets `allowed_client` to the address at which the printer sees the server, and
`bind_address` only if there are several wired ones.

By hand it works on Rinkhals' web page, `http://PRINTER_IP:8090`: "Apps", then "Configure".
This exists in Rinkhals 20261214_01_test, an older version may not have it. On the printer's
screen this does not work in that version: the pencil next to a setting only causes an error
in Rinkhals. Or over SSH on the printer:

```sh
. /useremain/rinkhals/.current/tools.sh
set_app_property 90-lan-tunnel-k3m allowed_client ADDRESS_OF_SERVER
```

| Setting | Meaning |
|---|---|
| `allowed_client` | The address of the server, the only one that may connect. Without it, the app does not start. |
| `bind_address` | The printer's own IPv4 address on the wired adapter. The app listens there and nowhere else. Empty: it finds the address itself, and follows when the printer gets another one. |
| `main_device`, `nozzle_device` | Serial ports, if the defaults turn out to be wrong |

**The key** is in `90-lan-tunnel-k3m.key` beside the folder of the app, and only root can read it. The
page "Setup" makes a new one at each installation. Without that file, for example after an
installation by hand, only the address counts. How it is checked: [door.py](door.py).

Give the printer and the server fixed addresses in the router. With a new one of the
server, the app refuses its connections, and with a new one of the printer, the server does
not find it. The page "Setup" sets both again. Another network adapter counts as another
device for the router.

## Start and stop

In the Rinkhals menu, tap the app's **name** and use Start and Stop there. The
checkbox in the list does more: it also enables the app, which then starts at
every power-on. The web page can start and stop it too. Or over SSH:

```sh
cd /useremain/home/rinkhals/apps/90-lan-tunnel-k3m
./app.sh start
./app.sh status
./app.sh stop
```

**Starting stops GoKlipper, which ends a running print.** Start it only when the
printer is idle.

| Program in the printer | Tunnel on | Tunnel off |
|---|---|---|
| GoKlipper (`gklib`) | stopped | starts again, after a reset of both MCUs |
| Moonraker | stopped | starts again if it ran before |
| Touchscreen (`K3SysUi` and `gkapi`) | runs unchanged, for the server's Klipper | runs, for GoKlipper |
| Rinkhals' menu and web page, camera | stay, to switch the tunnel off | |

**Do not start Moonraker in the Rinkhals menu while the tunnel is on.** It would take the
connection of the screen.

The reset is the firmware's own command, which Klipper also sends for "Firmware
restart". It switches the heaters off at once. If GoKlipper does not come back within 30
seconds, the app tries once more. If that does not help either, the Rinkhals log says so:
switch the printer off and on. **Do not reboot it** by software, see
[docs/rollback.md](../../docs/rollback.md).

The log is `/tmp/90-lan-tunnel-k3m/tunnel.log`. Messages about a refused start
are in the Rinkhals log.

## The screen while the tunnel is on

It is Anycubic's own program. The server answers it in GoKlipper's place, see
[docs/architecture.md](../../docs/architecture.md#the-printers-screen).

The app adds one thing, a **small bridge** in the bar on top: green while the server is
connected, orange while it is not. Without the tunnel it is not there.

- A print shows its name, picture, progress and time, wherever it was started. Pause,
  resume, stop, temperatures, speed and fan work. While a print prepares (heating, wiping,
  measuring the bed, loading), "Stop" works after the current one of these steps, and
  everything else when all are done. That is the same in Mainsail. Its emergency stop
  works at once.
- "Print" shows the printer's own files, the USB stick and a folder "Mainsail" with the
  100 newest files of the server. A file from the printer is copied to the server
  first, into the folder `from-printer`.
- Moving the axes, homing, and the spools, the dryer and the "Filament Backup" of the ACE
  work. What is changed here shows in Mainsail and the other way round.
- "Auto-leveling" measures the whole bed. The result is for the prints that do not measure
  it themselves.
- The button "Leveling" on the page of a file is always on when the page opens, Anycubic's
  program does that. Left like this, the print does what is set
  [in Mainsail](../../README.md#everyday-use): by default it uses the kept mesh. Switched off, it
  does not measure. Switched off and on again, it measures the bed for this one print.
- "PID calibration" and the button "Flow-calibration" of a file work. The results are kept
  without a restart.
- The vibration compensation measures X and Y with Klipper. The result is in use at once and kept.
- Objects can be skipped if the slicer has written their outlines and a preview of 512 x 512
  dots into the file. Without these, the screen has no button for it.
- "E-" on the page for moving the axes, and "Retract", cut the filament first, and home the axes
  for that if necessary. With a spool of the ACE in the nozzle, it goes back into the ACE.
- "Filament Break Sensor" switches Klipper's sensor, until Klipper starts again. With an ACE it is
  always on.
- When nobody has touched the screen for a while, it goes to sleep and switches the motors, the
  heaters and the fan off, unless Klipper prints or moves something.
- The size of the nozzle is only shown, it changes nothing in Klipper. Whether a file fits the nozzle
  is not checked.
- Firmware updates, power loss recovery and time-lapse need GoKlipper.
- The screen can only show its own messages. So one of them may name another cause than the
  real one, which is in Mainsail's console. "Z-axis sensor detection is abnormal" also comes if
  homing did not work for another reason. Windows without a button to close them stay until the
  printer is switched off, that is Anycubic's way.

## It refuses to start when

- the printer is not a Kobra 3 Max or Kobra 3 Max V2 (`modelId` in `/userdata/app/gk/config/api.cfg` is not 20026 or 20032)
- `allowed_client` is empty
- `bind_address` is not an address of this printer, on Wi-Fi or loopback
- `bind_address` is empty, and the printer has no wired address or more than one
- another interface, usually Wi-Fi, is in the same network as the wired one.
  Linux may then send the tunnel's data over Wi-Fi although it listens on the
  cable. Switch Wi-Fi off, or put the cable into a network of its own.
- something else than GoKlipper uses one of the MCU ports, for example the apps
  "Klipper (vanilla)" or "tunneled-klipper"
- one of the TCP ports is taken

It changes no file of Anycubic or Rinkhals. It writes to `/tmp`, and while the tunnel is
on there is a link `Mainsail` in the folder of the print files. `reset-mcu.py`,
`files.py` and `icon.py` run in Rinkhals' own Python.

## Remove

With "Uninstall" on the page "Setup" in Mainsail. Or by hand: go back to GoKlipper first, see
[docs/rollback.md](../../docs/rollback.md). Then:

```sh
rm -r /useremain/home/rinkhals/apps/90-lan-tunnel-k3m
rm -f /useremain/home/rinkhals/apps/90-lan-tunnel-k3m.*
```
