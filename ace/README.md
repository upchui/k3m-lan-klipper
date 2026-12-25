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

1. Set `ACE_TUNNEL=1` in `docker/.env` and run `docker compose up -d` in
   `docker/`. This restarts Klipper, so not during a print.
2. In Mainsail, switch on the output pin "ACE Pro". The choice is saved.
3. Slicer: the start G-code has to contain `tool=[initial_tool]`, see the main
   README. Without it the print does not start.

The ACE dashboard is at `/ace/ace.html` on Mainsail's address.

## Switch it off

Switch the pin off in Mainsail. To remove the connection as well, set
`ACE_TUNNEL=0` and run `docker compose up -d`.

With the ACE off, nobody talks to it, so it keeps leaving and rejoining the
printer's USB bus every few seconds. For the tunnel that is harmless. Whether it
disturbs a USB network adapter on the same bus is an
[open question](../docs/open-questions.md#8-does-the-ace-disturb-the-usb-network-adapter).
If it does, unplug the ACE while you do not use it.

## Fallback: cable to the server

ACEPRO's README describes the cable under "original cable and connector genders":
only `D+`, `D-` and `GND` are connected. Wire colours differ between
manufacturers, so measure. Then:

1. In `docker/`, create `compose.override.yaml` and keep `ACE_TUNNEL=0`:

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
