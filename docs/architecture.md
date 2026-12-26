# Architecture

```
Printer                                   Server (Docker)
                                          +- container klipper ---------------------+
 main MCU --ttyS3-- socat :7003 ---LAN------ tunnel.sh -- /run/k3m/mcu --------+     |
 nozzle MCU -ttyS0- socat :7005 ---LAN------ tunnel.sh -- /run/k3m/nozzle_mcu -+- Klipper
 ACE Pro --ttyACM*- ace-relay :7010 -LAN---- tunnel.sh -- /run/k3m/ace --------+     |
                                          +--------------------------|-------------+
                                            socket and files in shared volumes
                                          +- container moonraker ----|-------------+
                                          +--------------------------|-------------+
                       browser, slicer ------ container mainsail (nginx), only published port
```

## Printer side

`printer-app/90-lan-tunnel-k3m/app.sh` is modelled on `lan-tunneled-klipper` from
Rinkhals.Apps, which is for the Kobra S1 only.

- **Start:** check model, address and ports. Then, in the background, end `gklib`,
  check again that nobody has the MCU ports open, and start one `socat` per port.
  In the background because Rinkhals gives an app 5 seconds to start and `gklib`
  can take longer to end.
- **One connection per port.** A second client waits, so two Klippers cannot talk to
  one MCU.
- **All or nothing:** if one listener dies, the app closes everything.
- **Stop:** it ends exactly the process group it has started, then starts `gklib` the
  way Rinkhals' `start.sh` does, unless something else uses an MCU port.
- The **ACE** changes its device name when it reconnects. So `ace-relay.sh` looks it
  up by USB id for every connection.

## Server side

**Why the tunnel client is in the Klipper container.** `socat` turns the TCP
connection into a PTY, a serial port made of software. A PTY belongs to the
container that made it: its real device is in that container's `/dev/pts`, and a
link to it in a shared volume points to nothing, or to a wrong device, elsewhere.
A client container of its own would need `privileged` or the host's `/dev`. With
both in one container, no special rights are needed. Klipper runs as a normal user.

**The device exists only while the tunnel is up.** `tunnel.sh` connects first and
then makes the PTY. So for Klipper a missing tunnel looks like a USB cable that is
not plugged in, and it waits. In the other order Klipper finds a port that never
answers, and gives up with an error.

**Silent failures** are found on both ends by TCP keepalive and a limit for
unacknowledged data, after about 8 seconds. Klipper notices them earlier.

**Moonraker** has no published port. Only Mainsail's nginx reaches it and passes on
the real address of the client, which Moonraker compares with `TRUSTED_CLIENTS`.
What a client claims in its headers is thrown away.

**Data** is in named volumes: config, G-code, logs, database. Defaults are copied
only if a file does not exist yet.

## When the connection breaks

What happened in the simulation:

1. The MCU gets no more moves and stops with "Timer too close", or Klipper reports
   "Lost communication with MCU". Either way Klipper is in the state "shutdown" and
   the print is over.
2. The MCUs switch the heaters off by themselves after about 3 seconds.
3. `reconnect.py` restarts Klipper, which then waits for the printer in the state
   "startup". Mainsail shows this as a notice, not as an error.
4. `tunnel.sh` reconnects as soon as the printer is back, and Klipper connects. It
   resets MCUs that are still in shutdown.
5. Klipper is ready, with targets at 0, axes not homed and no print running. If a print
   was lost, Mainsail shows a dialog that names the file.

**Nothing heats or moves by itself after that.** Only the messages of a lost or late
connection lead to a restart. Klipper stays stopped after an emergency stop, a fault of a
heater or sensor, or an error in the config, until a person acts.

Unchanged, Klipper gives up after 90 seconds without a printer, and does not touch an MCU
that is in shutdown. `docker/klipper/wait-for-printer.patch` changes both.
And if the connection ends again while Klipper connects, it waits forever for an
answer. `reconnect.py` notices that too, and restarts it once the connection has been
back for 3 seconds.

A print cannot survive this. The MCU plans only a fraction of a second ahead, and
its position is lost.

## Network

Klipper sends commands ahead of time, but at most 12 blocks of 64 bytes before the
MCU has confirmed the first one. So the round trip limits the data rate: 768 bytes per
round trip are 6.4 kB/s at 120 ms and 4.8 kB/s at 160 ms. A print with much short infill
needed 5.2 kB/s. This is why such prints stopped at 160 ms in the simulation, and why the
delay matters more than the bandwidth. The Kobra firmware itself has room for 4096 bytes
and does not limit this. Values: [network-limits.md](network-limits.md).

Wi-Fi often stays far below that on average and still breaks prints, because a pause of
0.4 seconds is enough.

## Config

`config/build-config.sh` takes ACEPRO's K3M files at a pinned commit and applies
`config/patches/`. These patches are the complete list of changes: the two serial
devices, the G-code folder, the path and protocol of the ACE, the ACE switched off,
and the first tool of a print, which `docker/klipper/print_first_tool.py` reads from the
file when the start G-code does not name it. A test compares the result with upstream
line by line.

`restart_method: command` is upstream's setting and the only one possible: there is
no reset line, and the tunnel does not carry one.

## ACE

See [ace/README.md](../ace/README.md) for the two ways and why this one.

## Pinned versions

All in [versions.env](../versions.env): Git commits and image digests. Python
packages are pinned in `docker/*/constraints.txt`. Klipper and the ACE driver are the
pair that the Rinkhals app "Klipper (vanilla)" ships for the K3M.

Debian packages (`socat`, `tini` and the like) come from the Debian release of the
pinned image, in the version that is current when you build.

## Tests

The simulated printer is a container with BusyBox `ash`, Rinkhals' `tools.sh`, the
real app, a stand-in for `gklib`, a simulated ACE, and two Klipper MCUs built for
Linux. Those have stand-ins for the parts a Kobra has: temperature sensors that
follow the heater, endstops, motor drivers and the strain gauge.

What this cannot show: timing of the real MCU, anything about Anycubic's MCU
firmware, electrical or mechanical behaviour, the printer's CPU load and its kernel.
