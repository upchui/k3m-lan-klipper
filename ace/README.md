# ACE Pro and ACE 2 Pro

One or two ACE Pros, the second one plugged into the first, work without any setting. It has
printed with several colors on a real printer. Two of them have only been tried in emulation.

- **Without one**, prints use the spool holder.
- **Plugged in**, an ACE is found within seconds and switched on. For a second one, Klipper
  restarts once.
- **Unplugged or switched off**, it counts as gone after a minute.

All of that waits until the printer is idle and its heaters are off. So nothing changes during a print. The first ACE has
the tools T0 to T3, the second one T4 to T7.

## ACE 2 Pro

One or two of them work in place of the ACE Pro, also without any setting. **This has only been
tried in simulation and emulation, never with a real ACE 2 Pro.** Please report how it goes.

- It needs firmware 2.5.2.5 or newer on the printer, as with Anycubic's own software, and version
  0.8.0 of the tunnel app: install it again on the page "Setup" after an update.
- Connect it with Anycubic's cable, which has a USB plug and an RS-485 adapter in it. The second box goes
  into the first one. Both share this one cable.
- **An ACE Pro and an ACE 2 Pro do not work together.** Anycubic's software refuses that as well: it stops
  with "Mixed ACE1 and ACE2 connection detected". If
  both are connected, the one that was in use stays in use, and a message asks to unplug one.
- To change from one to the other, plug in the new one in place of the old one. After about a minute,
  Klipper restarts once and has it.
- Each box is known by the serial number of its chip, so it keeps its tools T0 to T3 or T4 to T7, no matter
  which is plugged into which. If one of two is gone for longer than a minute, the other one gets T0 to T3 until it
  is back. A box that is new takes the place of one that is missing, and a message says so: then check
  what is set for spools without a chip.
- An ACE 2 Pro also measures the humidity, which the page and the printer's screen show. A new spool
  is pulled in by the box itself.

What is different inside: it does not speak JSON but protobuf, with 230400 instead of 115200 baud, and
every message has the address of a box. The driver can do that already, in `ace2_bus.py` and
`protocol_ace2.py` of ACEPRO. The tunnel has a line of its own for it, port 7012. The chip in the
cable, `1a86:55d3`, is a common one that other devices have too. So only an answer to the question for
the serial number counts as an ACE 2 Pro. A box forgets its address when it is not asked anything for
3.5 seconds, and is then found again, while the other one goes on.

As long as it feeds along with the extruder, an ACE 2 Pro is "busy", other than an ACE Pro. When Klipper dies in a
print, the driver forgets that it asked for this, and would wait in vain for the box at each tool change. So
the patch ends it when a box is found busy right after the connection.

Sources: ACEPRO, Anycubic's own software 2.5.3.4 running in the emulator,
[ace2-pro-firmware-research](https://github.com/Simon-CR/ace2-pro-firmware-research), and
[multiACE](https://github.com/decay71/multiACE), where the addresses were measured with several boxes.

## Two ways to connect it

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
appears there. The patch adds the paths of both ACEs to that list, described like an
ACE, while they exist. How many there are finds
[ace_watch.py](../docker/klipper/ace_watch.py): it asks each line, and only an ACE answers. Everything else in the driver stays as it is, except for a fault that has
nothing to do with the connection: [keep-changed-variables.patch](keep-changed-variables.patch). As
there is no USB description to detect the generation from, `ace_watch.py` also tells the driver
which one it is. The `protocol` in `ace_K3M.cfg` does not count then.

The ACE runs its motors by itself and is asked for its state about once a second,
so network delay matters much less than for the MCUs. The ACE leaves the USB bus by itself when it
hears nothing for about 3 seconds, and comes back at once. That matches the cycle
of about 3.6 seconds seen while GoKlipper hung. Relay and driver survived such
drops in the simulation.

## Tools

A print loads the slot that its start G-code names with `tool=[initial_tool]`. Anycubic's
slicer does not write that, so then the first `T` command in the file counts. T0 is the
first slot.

## The page "ACE Pro" in Mainsail

With an ACE 2 Pro, the entry in the menu and the page are called "ACE 2 Pro". Nobody has to set that.

It is ACEPRO's page, extended by [docker/mainsail/ace](../docker/mainsail/ace) with
the dryer presets, the switches of the ACE and of the filament backup, the dialog for colors, German
texts and a hint while Klipper is not ready. What is changed on the printer's screen shows here at once.

- **Material and color**: click the spool or the small rainbow button below it, and pick a color:
  from the area, one of the usual filament colors, or by its hex code. Choose the material below that.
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
- **Load** heats and purges, and takes some minutes. If the motors were off, Load and Unload home X
  first, for the cutter. The bed is not touched for that.

It opens in Mainsail because of `.theme/navi.json` among the config files. Delete the
entry there, not the file, to get rid of it: a missing file is written again.

## Switch it off

Click "Switch the ACE off" on the page, or switch the output pin "ACE Pro" on the dashboard off.
Then it stays off, also with an ACE connected, until you switch it on again. To never look for one,
switch "Look for an ACE Pro or ACE 2 Pro" off on the page "Setup" and install again, or set `ACE_TUNNEL=0` in
`.env` if the printer was not set up there.

With the ACE off, nobody talks to it, so it keeps leaving and rejoining the
printer's USB bus every few seconds. For the tunnel that is harmless. In emulation it does not
disturb a USB network adapter on the same bus either, and
[this is how to test yours](../docs/open-questions.md#8-does-the-ace-disturb-the-usb-network-adapter).
If it does, unplug the ACE while you do not use it.

## Fallback: cable to the server

ACEPRO's README describes the cable under "original cable and connector genders":
only `D+`, `D-` and `GND` are connected. Wire colours differ between
manufacturers, so measure. Then:

1. In the top folder of this repo, create `compose.override.yaml` and set `ACE_TUNNEL=0`:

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

## Spools on both sides

What is set on the page "ACE Pro", on the printer's screen or with Anycubic's own software is
the same everywhere. The ACE itself only reads tags, nobody can store anything in it. For
spools without a tag, Anycubic's software keeps material and color in a file on the printer:

- A change on the page or on the screen is written to that file after about a second. So it is
  still there when the tunnel is closed and Anycubic's software runs again.
- What was changed there while the tunnel was closed comes to Klipper when it opens again.
- A spool that is taken out and put back keeps its material and color, as with Anycubic's
  software.

The printer's screen writes "PLA" on every kind of PLA, also on PLA+ or PLA Silk. That is how
Anycubic made it, the full name is kept behind it. But whoever changes such a spool on the screen,
even only its color, sets it to plain PLA. So change those on the page.

If both sides were changed while the tunnel was closed, the printer's side counts. The first time,
when nothing is known about before, Klipper's side counts, if it has a material for the slot.

This needs version 0.6.0 of the tunnel app: install it again on the page "Setup" after an
update. It is done by [spools.py](../docker/klipper/screen/spools.py), which does not run with
`SCREEN=0`, and only for the first ACE.

## Spools in OrcaSlicer

OrcaSlicer can take over material and color of the slots. Moonraker keeps them in its database
under `lane_data`, where OrcaSlicer looks (tried with OrcaSlicer 2.5.4 and the emulated printer):

1. In the printer's settings, set "Printer Agent" to "Moonraker", and as host Mainsail's
   address.
2. Click the button "Synchronize filament list from AMS" at the list of filaments.

OrcaSlicer then picks Anycubic's presets for the Kobra 3 Max, T0 is the first slot:

| Material of the slot | Preset |
|---|---|
| PLA, also PLA SE and PLA Marble | Anycubic PLA |
| PLA+, PLA High Speed, PLA Matte, PLA Silk | the one with this name |
| PLA Glow | Anycubic PLA Luminous |
| PETG, ABS, TPU, PEBA 95A | the one with this name |
| ASA | Anycubic ASA, but there is none for the 0.4 nozzle: Generic ASA, after a message |
| others, as PC, PA or PLA-CF | a generic one, Anycubic has none |

A spool without an RFID tag needs its material and color set on the page "ACE Pro" or on the
printer's screen first. The printer's screen only offers PLA, PETG, ABS and other basic
materials, the page has all of the table.

This is done by [k3m_lanes.py](../docker/moonraker/k3m_lanes.py). The driver's own "lane sync" does
the same, but expects Moonraker in its own container. It is off in the default config. In an
older `ace_K3M.cfg`, it only logs once that it is unavailable. To stop that, add
`moonraker_lane_sync_enabled: False` below `[ace]`.
