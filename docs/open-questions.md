# Open questions

What only the printer can answer. "Known" is from public sources. "In emulation" is
what Anycubic's own firmware 2.5.3.4 did in the [emulated printer](../emulator/README.md).
"On a printer" is what was seen on one Kobra 3 Max with firmware 2.5.3.4 and Rinkhals
20261214_01_test, in the first hours and not as a planned test. "Until then" is what the project does without the
answer.

`tools/probe-printer.sh` answers questions 1, 2, 4 (in part), 7 and 9. The others
belong to the steps of [first-start.md](first-start.md).

## From the plan

### 1. Are `ttyS3` and `ttyS0` right, and is `ttyS0` also a system console?

- **Known:** two apps in Rinkhals.Apps use exactly these ports for the K3M:
  `vanilla-klipper` (beta there) and `tunneled-klipper`. So the ports are very
  probably right, and a console on `ttyS0` would have disturbed those as well.
- **In emulation:** yes, and there is no console. Anycubic's `printer.cfg` names
  `/dev/ttyS3` for the main MCU and `/dev/ttyS0` for the nozzle MCU, both with 576000
  baud. The kernel is started with an empty `console=` and reports "unable to open an
  initial console".
- **On a printer:** both ports are right. Klipper connects, homes, probes and heats.
- **Until then:** the app's settings `main_device` and `nozzle_device`, with these
  defaults.

### 2. Which USB network adapters work?

- **Known:** Rinkhals' documentation lists adapters with the chip **ASIX AX88179 or
  AX88179A** as verified on Kobra printers: TP-Link UE306, UGREEN 20256, Amazon
  Basics USB 3.0 Gigabit. It does not say on which model.
- **In emulation:** Anycubic's kernel has drivers for the AX88179 and AX88178A, for
  Realtek's RTL8152/8153 (`r8152`) and for adapters with the standard protocol
  `cdc_ether`. It has none for the older ASIX chips (AX88772), SMSC, DM9601 or RNDIS. The
  touchscreen program shows a plug symbol for wired network and starts `udhcpc` on
  `eth0` by itself, also without Rinkhals.
- **On a printer:** an adapter works with 1000 Mbit/s and gets an address. It is `eth1`,
  because the printer's chip has an unused network controller of its own, `eth0`.
- **How to find out:** probe script, "Drivers for USB network adapters", then plug
  one in and run it again.
- **Until then:** buy one of the three. Models change their chip without notice,
  so check for AX88179.

### 3. What do `gkapi` and `K3SysUi` do once `gklib` is gone?

Do they start it again, or load the CPU by trying to reach it?

- **Known:** the watchdog of Anycubic, `appCheck.sh`, is ended by Rinkhals.
  "Klipper (vanilla)" stops only `gklib` as well, and the touchscreen program stays
  up. The two existing tunnel apps go further and replace `gkapi` with a small
  stand-in, without saying why.
- **In emulation:** neither starts `gklib` again, and nothing else takes the MCU ports.
  `gkapi` tries to reach it every 1.5 seconds and `K3SysUi` waits, which costs next to no
  CPU: with the tunnel open and Klipper printing, the emulated processor was 85 % idle.
  But `gkapi` logs every attempt, about 7 MB per day, and never deletes a full log. Those
  are in the printer's memory, so the app removes them while the tunnel is open.
- **How to find out:** step 2, `top` on the printer with the tunnel open for 30
  minutes. The app's log shows if something else takes the MCU ports.
- **Until then:** the app leaves both programs alone. If they load the CPU, the
  stand-in is the known way out.

### 4. Is there an MCU reset line, and which GPIO is it?

- **Known:** only for the Kobra S1, GPIO 116. The apps say "not implemented" for the
  K3M. **Do not try GPIO 116 on the K3M**, nobody knows what it is connected to.
- **How to find out:** the probe script lists the GPIO lines in use while
  GoKlipper runs. That gives candidates, not proof. Better: ask in the Rinkhals
  community, or follow the line on the mainboard.
- **In emulation:** the MCU firmware's command `reset` is enough. After it, GoKlipper sets
  up both MCUs again. The app sends it when the tunnel is closed.
- **On a printer:** after every stop in Klipper the nozzle MCU was silent, whether by an emergency
  stop or by "Timer too close". Seen once: it answered again right after a `reset` of the
  main MCU. Anycubic's config has a line `power_pin`, `PB4` of the main MCU, that is commented
  out. Maybe that pin switches the power of the head.
- **Until then:** if that fails on the printer, a power cycle. The remotely switched socket
  stays a requirement.

### 5. Does the MCU firmware switch the heaters off when the connection is lost?

- **Known:** standard Klipper MCU code does, 3 seconds after the last command. In
  the simulation, which runs that standard code, it worked for every kind of
  interruption. Anycubic's firmware is built from Klipper, but is not standard.
- **In emulation:** Anycubic's MCU firmware v1.4.41 does so as well. Bed and nozzle went
  off 2.8 to 3.0 seconds after the last command, no matter if the cable was pulled, Klipper
  was killed or frozen, or the tunnel on the printer hung.
- **How to find out:** step 4. **If it does not, the project ends there.** The emulation
  runs the firmware, not the board: it says nothing about a transistor that is stuck.

### 6. How does the leveling sensor behave with extra network delay?

- **Known:** Klipper's weak spot is homing where the sensor is on one MCU and the
  motors on another: then a trigger has to pass through the server, and only 25 ms
  are allowed for it. By the K3M config this is **not** the case. The probe signal
  arrives at pin `PB15` of the main MCU, which drives X, Y and Z itself. X and Y use
  the motor drivers' own detection, on the main MCU as well. The network then only
  has to keep the homing move alive, for which 250 ms are allowed. In simulation it
  worked up to a round trip of 100 ms.
- **Not known:** how the nozzle MCU, which reads the strain gauge, decides to send
  that signal, whether it has to be told to by commands that arrive late, and how
  precise the result is.
- **How to find out:** steps 5 and 6, `PROBE_ACCURACY` compared with GoKlipper.

## Found while building

### 7. Can Wi-Fi and cable run at the same time?

With both in the same network, Linux may answer through Wi-Fi even for the
address of the cable. The tunnel would then have Wi-Fi's jitter without anybody
noticing.

- **How to find out:** probe script, "Network interfaces". Can Wi-Fi be switched off
  on the touchscreen while the cable stays usable, also after a power cycle?
- **Until then:** the app refuses to start in that case.

### 8. Does the ACE disturb the USB network adapter?

While nobody talks to it, the ACE leaves and rejoins the USB bus every few
seconds. If the network adapter hangs on the same USB hub, this might interrupt
it for a moment. More than 0.3 s ends a print.

- **On a printer:** both hang on the same hub. The ACE does leave the bus every 3 seconds
  while nobody talks to it. Whether that disturbs the adapter is not known.
- **How to find out:** step 1 and 2 with the ACE plugged in: `ping` from the server
  for some minutes, and `dmesg` on the printer.
- **Until then:** unplug the ACE for the first prints.

### 9. Does the printer's `socat` know all options?

- **Known:** Rinkhals is built with socat 1.7.4.4, and the simulation uses that
  version as well.
- **In emulation:** yes, the tunnel runs with Rinkhals' own `socat`.
- **How to find out:** probe script, "socat".

### 10. Is the printer's CPU fast enough for the tunnel alone?

The app only passes on about 5 kB/s in each direction, and `gklib` is gone. That
should be easy, but Rinkhals, the touchscreen program and the camera still run on
the same core. `socat` runs with the highest priority for that reason.

- **On a printer:** idle, the CPU was 95 % free, and a ping took 0.6 ms, at most 1.2 ms. But two prints
  ended in their first minutes with "Timer too close": commands arrived about 100 ms late.
  The reason is not known. Tests were running on the server during the first one.
- **In emulation:** up to app 0.7.0, the main MCU's answers sometimes took up to 162 ms when the server
  looked for a box, because the programs that this starts on the printer had the same priority as the
  MCUs. Homing then sometimes ended with "Communication timeout" or "Timer too close". Since 0.7.1 the
  boxes have the normal priority, and no answer took longer than 28 ms. Whether this was also the reason
  of the two prints is not known: the app of that day started less for a box.
- **How to find out:** step 2, `top` and `bytes_retransmit`. Then step 6.
- **Until then:** if it is not enough, switch off apps in Rinkhals that you do not
  need, first of all the camera.

### 11. Does the MCU firmware match this Klipper?

- **Known:** "Klipper (vanilla)" uses the same Klipper commit on the K3M. The config
  loads against the command list of a Kobra firmware (2.0.12) from the community.
  Which firmware the MCUs of this printer have is unknown.
- **In emulation:** firmware 2.5.3.4 brings v1.4.41 for the MCUs. Klipper connects with this
  config, homes all axes, probes, heats and prints.
- **On a printer:** v1.4.2 on both MCUs. Klipper connects with this config, homes, probes and
  heats.

### 12. Values in the K3M config that look wrong

They come from ACEPRO and are left as they are, because tuning was not part of the
task. To be looked at with the printer:

- PID values, Z offset and skew correction belong to someone else's printer. Anycubic's
  own `printer.cfg` has other PID values: nozzle 19.792 / 1.807 / 54.179, bed 53.444 /
  0.563 / 1268.631.
- `[heater_bed] min_temp: -200` switches off the check for a broken bed sensor. Anycubic
  has the same value.
- `nozzle_diameter: 0.6`. Anycubic's own file says 0.4.

### 13. Does the touchscreen work with the server's Klipper?

- **Known:** nothing. How `gkapi` talks to GoKlipper is not documented.
- **In emulation:** yes, with the programs of firmware 2.5.3.4 and the changes that
  Rinkhals makes to `K3SysUi`. Tried were starting, pausing and stopping a print,
  temperatures, moving, levelling, vibration compensation, skipping objects, loading and unloading
  with and without the ACE, the spools, the dryer and the filament backup. The symbol of the
  bridge needs a `/dev/fb0` with 480 dots per line and 32 bits. Otherwise it is missing, and
  `tunnel.log` says so.
- **How to find out:** step 2 for the temperatures, step 6 for a print. What the server
  could not answer is in `docker compose logs klipper`, in the lines with `screen:`.
- **Until then:** Mainsail does everything. If the screen disturbs, switch "The printer's
  screen shows and controls this Klipper" off on the page "Setup" and install again. If the
  printer was not set up there: `SCREEN=0` in `.env`, then `docker compose up -d`.

### 14. Does the measurement of the vibrations work through the tunnel?

The first print does it once, see [README](../README.md#everyday-use). During it, the sensors (X on the
nozzle MCU, Y on the main MCU) send values without a pause.

- **In emulation:** yes, for both axes, also as a part of the start of a print. The vibrations
  there are made up, so the values say nothing about a real printer.
- **How to find out:** after step 6 `SHAPER_CALIBRATE AXIS=X`, then `AXIS=Y`, and compare with
  the values in `[input_shaper]`, which belong to someone else's printer.
- **Until then:** stay next to the printer at the first print, which shakes the axes for some
  minutes. If the test gives no result, the print goes on with the values of the config.

### 15. Does the page "Setup" work with a real printer?

- **On a printer:** checking and installing worked.
- **In emulation:** yes, with Rinkhals 20261214_01_test: check, install, install again over an
  open tunnel, and uninstall, after which GoKlipper came back.
- **In emulation, with "Start the tunnel whenever the printer is switched on":** after a power cycle
  Klipper was ready by itself 45 seconds later, also when the power went right after the
  installation, or when the server started later than the printer.
- **Not known:** whether another version of Rinkhals has the same SSH access and the same
  functions in `tools.sh`, whether the PID values are in the same files, and how long
  GoKlipper takes to start there. The page waits 40 seconds for it. Not tried: a printer
  with more than one wired address.
- **How to find out:** step 2. "Check the printer" changes nothing.
- **Until then:** the way by hand is in the [app's README](../printer-app/90-lan-tunnel-k3m/README.md).

### 16. Does a real ACE 2 Pro behave like the emulated one?

Everything about the ACE 2 Pro was built and tested without one. Known from sources, see
[ace/README.md](../ace/README.md#ace-2-pro): the messages, the addresses and when a box forgets its own, what a
new spool does. Anycubic's own software 2.5.3.4 accepts one and two emulated boxes, and shows them.

- **Not known on a Kobra 3 Max:** whether the cable shows up as `1a86:55d3` and `ttyACM*`, whether the
  RS-485 adapter needs something of `socat` that a plain serial port does not, how far the driver's
  speeds and lengths for the K3M fit, and how the box takes the delay of a network. Its answers take up to 45 ms,
  so some milliseconds more should not matter. Also not known: whether a real box goes on feeding along when Klipper
  has died, as the emulated one does, and then ends it on command.
- **How to find out:** step 7 of [first-start.md](first-start.md).
- **Until then:** stay next to the printer when the ACE 2 Pro changes filament.

### 17. Is a real Kobra 3 Max V2 as its firmware says?

Everything about the V2 comes from Anycubic's firmware 1.0.5.2, see [k3m-v2.md](k3m-v2.md). By that it has the same
boards, pins, motors and sensors as the Kobra 3 Max, and four other values.

- **In emulation:** Klipper takes over an emulated V2, which runs that firmware. The hardware around it is the one of the
  Kobra 3 Max, so this says nothing about the parts that may be different.
- **Not known:**
  - whether homing and the bed mesh are right with `sensitivity: -1200`. A sensor that answers too late
    presses the nozzle into the bed
  - whether the cutter cuts at X471.2, and does not hit the end of the axis
  - whether the heaters behave as in the Kobra 3 Max. The PID values in the config are from one of those
  - whether the hotend can do more than 300 °C, as some shops say. The firmware does not allow it, and neither does this config
  - which revisions of the V2 there are, and whether all have the model id 20032
- **How to find out:** [first-start.md](first-start.md) from the start. At step 5, home Z with a finger on the power
  switch, and with a sheet of paper as thick as you like on the bed.
- **Until then:** take the PID values from the printer on the page "Setup".

### 18. Which Rinkhals for the Kobra 3 Max V2?

- **Known:** release 20261214_01_test does not know the model id 20032.
  [Pull request #290](https://github.com/rinkhals-community/Rinkhals/pull/290) adds it, and was open on 2026-12-28.
- **In emulation:** the release with the files of that pull request, at commit `c95be0e`. The installation, the web page, SSH and
  the change to the tunnel and back work with it. An app that asks Rinkhals for the model gets a wrong
  answer from one that was made for the K3M, so this project reads Anycubic's own settings.
- **Not known:** what the release will look like, and whether it works on a real V2.
- **Until then:** do not put the package of the emulator on a real printer.
