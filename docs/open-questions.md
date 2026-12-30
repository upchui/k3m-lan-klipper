# Open questions

What was not known when this project began, and what is still not known. Last worked through on 2026-12-29.

- **In emulation** is what Anycubic's own firmware did in the [emulated printer](../emulator/README.md). It says
  nothing about real hardware.
- **On a printer** is what was seen on one Kobra 3 Max with firmware 2.5.3.4 and Rinkhals 20261214_01_test, most of it
  in Klipper's log of the first day, 2026-12-26. Nobody has tried a Kobra 3 Max V2 or an ACE 2 Pro yet.
- **From the firmware** is what Anycubic's programs and configs for the Kobra 3 Max (2.5.3.4) and its V2 (1.0.5.2) contain.

| Still open | How to find out |
|---|---|
| [5. Do the heaters go off when the connection is lost?](#5-does-the-mcu-firmware-switch-the-heaters-off-when-the-connection-is-lost) | Step 4 of [first-start.md](first-start.md#4-cut-the-network-while-heating), about 30 minutes |
| [6. Why was the first sample of a point sometimes wrong?](#6-how-does-the-leveling-sensor-behave-with-extra-network-delay) | Measure a bed mesh, then `tools/read-log.py` |
| [10. Why did the first two prints stop?](#10-is-the-printers-cpu-fast-enough-for-the-tunnel-alone) | Print, then `tools/read-log.py` |
| [13. Does the touchscreen work?](#13-does-the-touchscreen-work-with-the-servers-klipper) | Look at it during a print |
| [14. Does the measurement of the vibrations work?](#14-does-the-measurement-of-the-vibrations-work-through-the-tunnel) | `SHAPER_CALIBRATE`, then `tools/read-log.py` |
| [16. Is a real ACE 2 Pro like the emulated one?](#16-does-a-real-ace-2-pro-behave-like-the-emulated-one) | Needs an ACE 2 Pro |
| [17. Is a real V2 as its firmware says?](#17-is-a-real-kobra-3-max-v2-as-its-firmware-says) | Needs a Kobra 3 Max V2 |
| [18. Which Rinkhals for the V2?](#18-which-rinkhals-for-the-kobra-3-max-v2) | Wait for a release |

Two scripts collect the answers. They only read, and leave out names of files, addresses and passwords:

    docker compose exec -T klipper python3 - < tools/read-log.py            # on the server: Klipper's log
    ssh root@PRINTER_IP sh -s < tools/probe-printer.sh > report.txt         # the printer, while GoKlipper runs

## Open: only a printer can tell

### 5. Does the MCU firmware switch the heaters off when the connection is lost?

- **Known:** standard Klipper MCU code does, 3 seconds after the last command. Anycubic's firmware is built from
  Klipper, but is not standard.
- **In emulation:** Anycubic's MCU firmware v1.4.41 does so as well. Bed and nozzle went off 2.8 to 3.0 seconds after
  the last command, no matter if the cable was pulled, Klipper was killed or frozen, or the tunnel on the printer hung.
- **Not known:** whether v1.4.2 does it, which is on the one printer that was looked at, and whether the board behaves
  as well: the emulation says nothing about a transistor that is stuck.
- **How to find out:** step 4. **If it does not, the project ends there.**

### 6. How does the leveling sensor behave with extra network delay?

**The network does not matter for it. But on the printer some measurements were wrong, and the reason is not proven.**

- **From the firmware:** the nozzle MCU reads the strain gauge and decides by itself. It compares a fast with a slow
  average, so it reacts to a *change* of force, and tells the main MCU over a wire (`PA7` to `PB15`). The main MCU drives
  X, Y and Z itself. The server only starts the sensor, half a second before it is needed.
- **In emulation:** `PROBE_ACCURACY` had a standard deviation of 0.001 to 0.002 mm, with 0, 10, 25 and 50 ms of extra
  delay, and also with a delay that changed by 10 ms.
- **On a printer:** two samples at a point were mostly 0.005 to 0.010 mm apart. But in two of three bed meshes, 37 of 137
  points had to be measured again, because their samples were more than 0.04 mm apart. In 27 of them the *first* sample was
  wrong, right after the travel to the point. All but one of these were too low, by up to 0.45 mm: the sensor answered late,
  and the nozzle pressed into the bed. Klipper throws such samples away, so the mesh was right, but it took longer. The
  connection was good at that time. The third mesh, of 24 points, had none.
- **What was different from GoKlipper:** the time between the travel to a point and the first sample. In emulation it was
  1.0 s with GoKlipper and 0.3 s here. Between two samples at the same point it was about 0.7 s with both. Pins, speeds,
  thresholds and repetitions are the same. So Klipper now waits as long as GoKlipper does
  ([settle-after-travel.patch](../docker/klipper/settle-after-travel.patch)). A bed mesh takes one minute longer by that.
- **Not known:** whether that was the reason. Against it speaks that the direction of the travel made no difference, and
  that some later samples were wrong too. GoKlipper may also have such points: its config allows 20 repetitions.
- **How to find out:** `BED_MESH_CALIBRATE`, then `tools/read-log.py`. It counts the points that were measured again. To
  compare, put `travel_settle_time: 0` into `[probe_ks1]` of `printer.cfg`: that is as before.

### 10. Is the printer's CPU fast enough for the tunnel alone?

**Yes. But why the first two prints stopped is not proven.**

- **On a printer:** idle, the CPU was 95 % free. Klipper's log of the first day says how long the MCUs took to answer:

  | | Answer, median | at most | Something was sent again |
  |---|---|---|---|
  | The two prints that ended with "Timer too close", after 105 and 273 seconds | 6 and 9 ms | 26 and 27 ms | in 80 of 378 seconds |
  | The connection between these two | 2 ms | 5 ms | in 4 of 802 seconds |
  | All twelve connections after them, together two hours | 2 ms | 5 ms | in 36 of 7313 seconds |

  Two of the later prints ran to their end, both with four changes of the color. No other print ended because
  of the connection. So the printer is fast enough, and something disturbed it at times.
- **Not known:** what that was. Repetitions came about every 15 seconds and lasted 2 to 3 seconds. The server's program for
  the touchscreen tried to connect in that rhythm, and tests were running on the server during the first print. In
  emulation, up to app 0.7.0, programs that the server started on the printer while it looked for a box had the same
  priority as the MCUs, and some answers took 162 ms. Since 0.7.1 no answer took longer than 28 ms there.
- **Changed since:** Klipper sends the commands for the heaters 0.25 s before they are due, not 0.1 s, so that a short pause
  of the line does less harm ([send-earlier.patch](../docker/klipper/send-earlier.patch)). Measured in simulation only.
  Whether such a pause has stopped the two prints is not known.
- **How to find out:** print with app 0.7.1 or newer, then `tools/read-log.py`. Seconds in which something was sent again
  have to be rare.
- **Until then:** if a print stops with "Timer too close", switch off apps in Rinkhals that you do not need, first of
  all the camera.

### 13. Does the touchscreen work with the server's Klipper?

- **In emulation:** yes, with the programs of firmware 2.5.3.4 and the changes that
  Rinkhals makes to `K3SysUi`. Tried were starting, pausing and stopping a print,
  temperatures, moving, levelling, vibration compensation, skipping objects, loading and unloading
  with and without the ACE, the spools, the dryer and the filament backup. The symbol of the
  bridge needs a `/dev/fb0` with 480 dots per line and 32 bits. Otherwise it is missing, and
  `tunnel.log` says so.
- **Not known:** all of that on a printer.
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
- **On a printer:** not done so far. The log of the first day has no measurement.
- **How to find out:** after step 6 `SHAPER_CALIBRATE AXIS=X`, then `AXIS=Y`, and compare with
  the values in `[input_shaper]`, which belong to someone else's printer. `tools/read-log.py` shows the results.
- **Until then:** stay next to the printer at the first print, which shakes the axes for some
  minutes. If the test gives no result, the print goes on with the values of the config.

### 16. Does a real ACE 2 Pro behave like the emulated one?

Everything about the ACE 2 Pro was built and tested without one. Known from sources, see
[ace/README.md](../ace/README.md#ace-2-pro): the messages, the addresses and when a box forgets its own, what a
new spool does. Anycubic's own software 2.5.3.4 accepts one and two emulated boxes, and shows them. Anycubic lists the
Kobra 3 Max as compatible, but not with both generations at the same time.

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

- **In emulation:** Klipper takes over an emulated V2, which runs that firmware. The hardware around it has its own nozzle
  sensor, knife, nozzle and heaters, made of what the firmware says about them.
  [Which value is based on what](k3m-v2.md#the-emulated-v2), and which ones are only assumed, is in a table there. So the
  emulator shows that Klipper goes well with such a printer. It cannot show that a V2 is one.
- **Not known:**
  - whether homing and the bed mesh are right with `sensitivity: -1200`. A sensor that answers too late
    presses the nozzle into the bed
  - whether the cutter cuts at X471.2, and does not hit the end of the axis
  - whether the sensor gives less than the Kobra 3 Max's, or Anycubic only wanted a lighter touch. The emulated one gives less
  - whether the heaters behave as Anycubic's PID values say. They are the same in the firmware for both printers, but by
    Anycubic's shop the hotends are not interchangeable
  - whether the hotend can do more than 300 °C, as some shops say. The firmware does not allow it, and neither does this config
  - which revisions of the V2 there are, and whether all have the model id 20032
- **How to find out:** [first-start.md](first-start.md) from the start. At step 5, keep one hand on the power
  switch when Z homes for the first time.
- **Until then:** take the PID values from the printer on the page "Setup". What turns out to be different belongs in its
  [profile](../config/profiles/K3MV2.cfg).

### 18. Which Rinkhals for the Kobra 3 Max V2?

- **Known:** no release knows the model id 20032, not even the newest one, 20261214_01_test.
  [Pull request #290](https://github.com/rinkhals-community/Rinkhals/pull/290) adds it, and was still open on
  2026-12-29. Its author says there that it runs on a real V2 with firmware 1.0.5.2.
- **In emulation:** the release with the files of that pull request, at commit `c95be0e`. The installation, the web page, SSH and
  the change to the tunnel and back work with it. An app that asks Rinkhals for the model gets a wrong
  answer from one that was made for the K3M, so this project reads Anycubic's own settings.
- **Until then:** do not put the package of the emulator on a real printer. And with a build of that pull request, do not
  install the update that Rinkhals' own web page offers: that is a release without the V2, and SSH is gone after it. The way
  back is to install the build from a USB drive again.

## Answered

### 1. Are `ttyS3` and `ttyS0` right, and is `ttyS0` also a system console?

**Both are right, and there is no console.**

- **From the firmware:** Anycubic's `printer.cfg` names `/dev/ttyS3` for the main MCU and `/dev/ttyS0` for the nozzle MCU,
  both with 576000 baud, for both models.
- **On a printer:** Klipper connects, homes, probes, heats and prints through them.
- If yours differs: `main_device` and `nozzle_device` in the app's settings.

### 2. Which USB network adapters work?

**Those with the chip ASIX AX88179 or AX88179A, or with Realtek's RTL8152 or RTL8153.**

- **From the firmware:** the kernel has drivers for the AX88179 and AX88178A, for
  Realtek's RTL8152/8153 (`r8152`) and for adapters with the standard protocol
  `cdc_ether`. It has none for the older ASIX chips (AX88772), SMSC, DM9601 or RNDIS.
- **Known:** Rinkhals' documentation lists adapters with the AX88179 or AX88179A as verified on Kobra printers: TP-Link
  UE306, UGREEN 20256, Amazon Basics USB 3.0 Gigabit. Models change their chip without notice, so check it before you buy.
- **On a printer:** an adapter works with 1000 Mbit/s and gets an address. It is `eth1`,
  because the printer's chip has an unused network controller of its own, `eth0`.
- `tools/probe-printer.sh` shows the driver of an adapter that is plugged in.

### 3. What do `gkapi` and `K3SysUi` do once `gklib` is gone?

**They wait. Nothing starts `gklib` again, and it costs next to no CPU.**

- **In emulation:** `gkapi` tries to reach it every 1.5 seconds and `K3SysUi` waits. With the tunnel open and Klipper
  printing, the emulated processor was 85 % idle. But `gkapi` logs every attempt, about 7 MB per day, and never deletes a
  full log. Those are in the printer's memory, so the app removes them while the tunnel is open.
- **On a printer:** with the tunnel open, the CPU was 95 % free, and nothing else took the MCU ports.

### 4. Is there an MCU reset line, and which GPIO is it?

**None that Anycubic uses on the Kobra 3 Max or its V2. A command does it instead.**

- **From the firmware:** the scripts of the Kobra S1 reset its MCUs with GPIO 116. Those for the Kobra 3 Max and the V2 have
  nothing like that, and their config says `restart_method: command`. GPIO 41, which they do switch, belongs to the USB
  ports: **leave it alone**, the network adapter hangs on them. **Do not try GPIO 116 either**, nobody knows what it is
  connected to here.
- **In emulation:** the command `reset` of the MCU firmware is enough. After it, GoKlipper sets
  up both MCUs again. The app sends it when the tunnel is closed.
- **On a printer:** after a stop in Klipper the nozzle MCU was silent, and answered again right after a `reset` of the
  main MCU. The firmware explains it: the main MCU switches its pin `PB4` on at every start, and Anycubic's config
  calls that one `power_pin`. So it probably switches the power of the head.
- If that does not help, a power cycle does. The remotely switched socket stays a requirement.

### 7. Can Wi-Fi and cable run at the same time?

**Not in the same network. Switch Wi-Fi off on the touchscreen: the cable stays usable, also after a power cycle.**

- **Why:** Linux may answer through Wi-Fi even for the address of the cable. The tunnel would then have Wi-Fi's jitter
  without anybody noticing. So the app refuses to start in that case, and the page "Setup" says why.
- **From the firmware:** the switch under Network > WLAN writes the file `/userdata/app/gk/wifi_off.flag`. The
  touchscreen program looks for it at every start of the printer and switches only `wlan0` off. The cable is set up apart from
  that. The emulated printer has no Wi-Fi, so this is read, not tried.
- `tools/probe-printer.sh` says "SAME NETWORK" if both are in one, and whether the switch is off.

### 8. Does the ACE disturb the USB network adapter?

**Not that anybody has seen.** The ACE leaves and rejoins the USB bus every 3 seconds while nobody talks to it, and both hang on the
same hub.

- **In emulation:** with the ACE leaving the bus all the time, none of 400 pings was lost, and the longest took 2.5 ms.
  Without it, it was 2.1 ms. A real hub may behave differently.
- **On a printer:** prints with an ACE Pro ran with hardly any repetition. But then the server talks to the ACE, and it
  stays on the bus.
- If you want to be sure with your adapter: switch the ACE off in Mainsail, leave it plugged in, and
  `ping -i 0.05 -c 6000 PRINTER_IP` from the server. No loss, and nothing above 20 ms.

### 9. Does the printer's `socat` know all options?

**Yes.** The tunnel runs with Rinkhals' own `socat` 1.7.4.4, in emulation and on a printer.

### 11. Does the MCU firmware match this Klipper?

**Yes, both versions that are known for the Kobra 3 Max.**

- **On a printer:** v1.4.2 on both MCUs. Klipper connects with this config, homes, probes, heats and prints.
- **In emulation:** v1.4.41, which is part of the firmware packages 2.5.3.4 and 1.0.5.2. The same.
- **Why a printer with 2.5.3.4 can have v1.4.2:** GoKlipper updates the MCUs itself, but only after somebody has agreed to
  it on the touchscreen. While the tunnel is open the screen does not offer it.

### 12. Values in the K3M config that look wrong

They came from ACEPRO.

- **Changed:** `nozzle_diameter` is 0.4 now, as in Anycubic's file, not 0.6. And `[heater_bed] min_temp` is 0, not -200:
  Klipper now stops at once when the cable of the bed's sensor is broken. Before, it took the bed for a very cold one and could
  heat it with full power for up to 5 minutes. Anycubic has -200 as well.
- **No effect:** the skew correction. The profile is in the config, but nothing loads it.
- **Yours to set:** the PID values and the Z offset belong to someone else's printer. The page "Setup" takes over the PID
  values of yours, and the Z offset is set at the first print, see [first-start.md](first-start.md).

### 15. Does the page "Setup" work with a real printer?

**Yes.**

- **On a printer:** checking and installing worked, with Rinkhals 20261214_01_test.
- **In emulation:** check, install, install again over an open tunnel, and uninstall, after which GoKlipper came back.
  With "Start the tunnel whenever the printer is switched on", Klipper was ready by itself 45 seconds after a power
  cycle, also when the power went right after the installation, or when the server started later than the printer.
- **In simulation:** a printer with two wired addresses.
- **Too early after switching on:** Rinkhals stops every app that is not enabled at the end of its own start, also one that was
  installed in the meantime. The page waits for that end now.
- **Other versions of Rinkhals:** what the page uses is the same in 20261203_01, 20261214_01_test and the branch of the
  next release. But 20261203_01 does not support firmware 2.5.3.4.
