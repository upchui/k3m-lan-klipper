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
exists in Rinkhals 20261214_01_test, an older version may not have it. Rinkhals'
screen cannot edit text yet. Or over SSH on the printer:

```sh
. /useremain/rinkhals/.current/tools.sh
set_app_property 90-lan-tunnel-k3m bind_address WIRED_ADDRESS_OF_PRINTER
set_app_property 90-lan-tunnel-k3m allowed_client ADDRESS_OF_SERVER
```

| Setting | Meaning |
|---|---|
| `bind_address` | **Required.** The printer's own IPv4 address on the wired adapter. The app listens there and nowhere else. |
| `allowed_client` | The only address that may connect. Empty means everyone in the network. Set it. |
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

`stop` closes the tunnel and starts GoKlipper again. If a Klipper has used the
MCUs since the last power-on, GoKlipper will probably not get them back: switch
the printer off and on. **Do not reboot it** by software, see
[docs/rollback.md](../../docs/rollback.md).

The log is `/tmp/90-lan-tunnel-k3m/tunnel.log`. Messages about a refused start
are in the Rinkhals log.

## It refuses to start when

- the printer is not a Kobra 3 Max (`KOBRA_MODEL_CODE` is not `K3M`)
- `bind_address` is empty, not an address of this printer, on Wi-Fi or loopback
- another interface, usually Wi-Fi, is in the same network as `bind_address`.
  Linux may then send the tunnel's data over Wi-Fi although it listens on the
  cable. Switch Wi-Fi off, or put the cable into a network of its own.
- something else than GoKlipper uses one of the MCU ports, for example the apps
  "Klipper (vanilla)" or "tunneled-klipper"
- one of the TCP ports is taken

It writes to `/tmp` only and changes no file of Anycubic or Rinkhals.

## Remove

Go back to GoKlipper first, see [docs/rollback.md](../../docs/rollback.md). Then:

```sh
rm -r /useremain/home/rinkhals/apps/90-lan-tunnel-k3m
rm -f /useremain/home/rinkhals/apps/90-lan-tunnel-k3m.*
```
