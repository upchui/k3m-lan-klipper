# LAN Tunnel K3M

Rinkhals app for the **Anycubic Kobra 3 Max** and no other model. It stops
GoKlipper (`gklib`) and offers the printer's serial lines on the wired network,
for a Klipper that runs on another computer.

| TCP port | Device |
|---|---|
| 7003 | main MCU, `/dev/ttyS3` |
| 7005 | nozzle MCU, `/dev/ttyS0` |
| 7010 | ACE Pro, found by its USB id `28e9:018a` |

> **Experimental, untested on hardware.** For the first time, follow
> [docs/first-start.md](../../docs/first-start.md).
>
> **There is no login.** Whoever reaches these ports controls motors and heaters.

## Install

1. On your computer: `./printer-app/build-swu.sh`. It creates
   `dist/lan-tunnel-k3m.swu`. Needs Docker.
2. Install it like any other Rinkhals app: copy it as `aGVscF9zb3Nf/update.swu`
   to a USB drive (FAT32, MBR) and plug that into the printer.

This only copies the files. It does not start the app and GoKlipper keeps
running. Leave the app **disabled** in the Rinkhals menu, so that a power cycle
always brings GoKlipper back.

## Configure

On Rinkhals' web page, `http://PRINTER_IP:8090`: "Apps", then "Configure". This
exists in Rinkhals 20261214_01_test, an older version may not have it. On the
printer's screen this does not work in that version: the pencil next to a setting only
causes an error in Rinkhals. Or over SSH on the printer:

```sh
. /useremain/rinkhals/.current/tools.sh
set_app_property 90-lan-tunnel-k3m allowed_client ADDRESS_OF_SERVER
```

| Setting | Meaning |
|---|---|
| `allowed_client` | **Set it.** The address of the server, the only one that may connect. |
| `bind_address` | The printer's own IPv4 address on the wired adapter. The app listens there and nowhere else. Empty: it finds the address itself, but only with `allowed_client` set. |
| `main_device`, `nozzle_device` | Serial ports, if the defaults turn out to be wrong |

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
| Touchscreen, Rinkhals' menu and web page, camera | stay, to switch the tunnel off | |

The reset is the firmware's own command, which Klipper also sends for "Firmware
restart". It switches the heaters off at once. If GoKlipper does not come back within 30
seconds, the app tries once more. If that does not help either, the Rinkhals log says so:
switch the printer off and on. **Do not reboot it** by software, see
[docs/rollback.md](../../docs/rollback.md).

The log is `/tmp/90-lan-tunnel-k3m/tunnel.log`. Messages about a refused start
are in the Rinkhals log.

## It refuses to start when

- the printer is not a Kobra 3 Max (`KOBRA_MODEL_CODE` is not `K3M`)
- both addresses are empty
- `bind_address` is not an address of this printer, on Wi-Fi or loopback
- `bind_address` is empty, and the printer has no wired address or more than one
- another interface, usually Wi-Fi, is in the same network as the wired one.
  Linux may then send the tunnel's data over Wi-Fi although it listens on the
  cable. Switch Wi-Fi off, or put the cable into a network of its own.
- something else than GoKlipper uses one of the MCU ports, for example the apps
  "Klipper (vanilla)" or "tunneled-klipper"
- one of the TCP ports is taken

It writes to `/tmp` only and changes no file of Anycubic or Rinkhals. The MCU reset is
`reset-mcu.py`, for Rinkhals' own Python.

## Remove

Go back to GoKlipper first, see [docs/rollback.md](../../docs/rollback.md). Then:

```sh
rm -r /useremain/home/rinkhals/apps/90-lan-tunnel-k3m
rm -f /useremain/home/rinkhals/apps/90-lan-tunnel-k3m.*
```
