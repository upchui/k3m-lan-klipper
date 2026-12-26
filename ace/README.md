# ACE Pro

**Off by default.** Print from a plain spool until that works, then switch the
ACE on. All of this was tested against a simulated ACE only.

There are two ways to connect the ACE Pro (gen 1) to a Klipper on the server:

| | 1. Over the tunnel (built) | 2. Cable to the server (fallback) |
|---|---|---|
| Hardware | none | an adapter cable from the ACE to USB-A, bought or soldered |
| Where the server stands | anywhere in the LAN | within reach of a USB cable |
| Change to the ACE driver | a small patch, [virtual-port.patch](virtual-port.patch) | none |
| Load on the printer's CPU | one more `socat` | none |
| ACE drops off the USB bus | relay looks it up again, driver reconnects | driver reconnects |
| Way back to GoKlipper | nothing to do | plug the ACE back into the printer |

**Why option 1 needs a patch:** the driver looks for the ACE in the list of the
computer's USB serial ports. The end of a tunnel is a plain PTY and never
appears there. The patch adds one configured path to that list, described like an
ACE, while the path exists. Everything else in the driver stays as it is. As
there is no USB description to detect the generation from, `ace_K3M.cfg` names
the protocol: `ace1_json`.

The ACE runs its motors by itself and is asked for its state about once a second,
so network delay matters much less than for the MCUs. The ACE leaves the USB bus by itself when it
hears nothing for about 3 seconds, and comes back at once. That matches the cycle
of about 3.6 seconds seen while GoKlipper hung. Relay and driver survived such
drops in the simulation.

## Switch it on

1. Mainsail, "Setup": switch "Connect the ACE Pro too" on and install again. If the printer was
   not set up on that page: set `ACE_TUNNEL=1` in `docker/.env` and run `docker compose up -d` in
   `docker/`. This restarts Klipper, so not during a print.
2. In Mainsail, open "ACE Pro" in the menu and click "Switch the ACE on". The choice is
   saved. The output pin "ACE Pro" on the dashboard does the same.

A print loads the slot that its start G-code names with `tool=[initial_tool]`. Anycubic's
slicer does not write that, so then the first `T` command in the file counts. T0 is the
first slot.

## The page "ACE Pro" in Mainsail

It is ACEPRO's page, extended by [docker/mainsail/ace](../docker/mainsail/ace) with
the dryer presets, the switches of the ACE and of the filament backup, German texts and a
hint while Klipper is not ready. What is changed on the printer's screen shows here at once.

- **Material and color**: click the spool for the color, and choose the material below it.
  A spool with an RFID tag keeps the values of the tag, unless you untick the box above
  the slots.
- **Dryer**: one click on a preset starts it. "+ Preset" keeps the temperature and duration
  below under a name of your choice, × deletes a preset. They are stored in Moonraker. The
  ones at the start are a suggestion, not Anycubic's values: follow the filament's maker.
- **Filament backup**: when a spool runs out, the print goes on with another one of the same
  material and color. It is ACEPRO's "endless spool" and the same as "Filament Backup" on the
  printer's screen.
- **Purge amount**: how much filament is pushed through the nozzle when the color changes. 1 is
  what Anycubic's slicer calculates for each pair of colors, and the table shows the length
  for your spools. Raise it if the old color still shows in the print, lower it to save
  filament and time. It is kept, counts from the next change on, and is the same as "Purge
  Volume" on the printer's screen. The same color again always gets 10 mm. Another material gets at least
  the length for unknown spools, 50 mm. Loading a spool pushes out 60 mm before that. Up to 150 mm
  together are thrown off as one blob, more as two or three. On a real printer, only the change
  from red to blue has been looked at so far: it was clean after 120 mm with the loading.
- **Load** homes, heats and purges, and takes some minutes.

It opens in Mainsail because of `.theme/navi.json` among the config files. Delete the
entry there, not the file, to get rid of it: a missing file is written again.

## Switch it off

Click "Switch the ACE off" on the page, or switch the pin off. To remove the connection as well, undo
step 1.

With the ACE off, nobody talks to it, so it keeps leaving and rejoining the
printer's USB bus every few seconds. For the tunnel that is harmless. Whether it
disturbs a USB network adapter on the same bus is an
[open question](../docs/open-questions.md#8-does-the-ace-disturb-the-usb-network-adapter).
If it does, unplug the ACE while you do not use it.

## Fallback: cable to the server

ACEPRO's README describes the cable under "original cable and connector genders":
only `D+`, `D-` and `GND` are connected. Wire colours differ between
manufacturers, so measure. Then:

1. In `docker/`, create `compose.override.yaml` and leave the ACE off in step 1 above:

   ```yaml
   services:
     klipper:
       # ttyACM devices, also after the ACE has reconnected
       device_cgroup_rules: ["c 166:* rmw"]
       volumes: ["/dev:/dev"]
       group_add: ["GROUP_ID"] # of the device: stat -c %g /dev/ttyACM0
   ```

2. In `ace_K3M.cfg`, remove the line `virtual_port:`.

This fallback is written down only. No ACE, real or simulated, has been used with
it.

## Known gap

The driver can copy its spools to Moonraker for some slicers ("lane sync"). It
expects Moonraker at `127.0.0.1`, which is not true between containers, so it
logs that this is unavailable. Nothing else depends on it.
