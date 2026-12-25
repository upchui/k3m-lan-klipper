# Open questions

What only the printer can answer. "Known" is from public sources, nothing was
checked on a printer. "Until then" is what the project does without the answer.

`tools/probe-printer.sh` answers questions 1, 2, 4 (in part), 7 and 9. The others
belong to the steps of [first-start.md](first-start.md).

## From the plan

### 1. Are `ttyS3` and `ttyS0` right, and is `ttyS0` also a system console?

- **Known:** two apps in Rinkhals.Apps use exactly these ports for the K3M:
  `vanilla-klipper` (beta there) and `tunneled-klipper`. So the ports are very
  probably right, and a console on `ttyS0` would have disturbed those as well.
- **How to find out:** probe script, "Serial ports" and "Is one of them a system
  console?".
- **Until then:** the app's settings `main_device` and `nozzle_device`, with these
  defaults.

### 2. Which USB network adapters work?

- **Known:** Rinkhals' documentation lists adapters with the chip **ASIX AX88179 or
  AX88179A** as verified on Kobra printers: TP-Link UE306, UGREEN 20256, Amazon
  Basics USB 3.0 Gigabit. It does not say on which model.
- **Not known:** whether the K3M is one of them, whether other chips work,
  whether it has a free USB port that supplies enough power, and whether the
  printer fetches an address by itself.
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
- **Until then:** a power cycle, and the remotely switched socket is a requirement.

### 5. Does the MCU firmware switch the heaters off when the connection is lost?

- **Known:** standard Klipper MCU code does, 3 seconds after the last command. In
  the simulation, which runs that standard code, it worked for every kind of
  interruption. Anycubic's firmware is built from Klipper, but is not standard.
- **How to find out:** step 4. **If it does not, the project ends there.**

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
it for a moment. More than 0.2 s ends a print.

- **How to find out:** step 1 and 2 with the ACE plugged in: `ping` from the server
  for some minutes, and `dmesg` on the printer.
- **Until then:** unplug the ACE for the first prints.

### 9. Does the printer's `socat` know all options?

- **Known:** Rinkhals is built with socat 1.7.4.4, and the simulation uses that
  version as well.
- **How to find out:** probe script, "socat".

### 10. Is the printer's CPU fast enough for the tunnel alone?

The app only passes on about 5 kB/s in each direction, and `gklib` is gone. That
should be easy, but Rinkhals, the touchscreen program and the camera still run on
the same core. `socat` runs with the highest priority for that reason.

- **How to find out:** step 2, `top` and `bytes_retransmit`. Then step 6.
- **Until then:** if it is not enough, switch off apps in Rinkhals that you do not
  need, first of all the camera.

### 11. Does the MCU firmware match this Klipper?

- **Known:** "Klipper (vanilla)" uses the same Klipper commit on the K3M. The config
  loads against the command list of a Kobra firmware (2.0.12) from the community.
  Which firmware the MCUs of this printer have is unknown.
- **How to find out:** step 2, the version in `klippy.log`.

### 12. Values in the K3M config that look wrong

They come from ACEPRO and are left as they are, because tuning was not part of the
task. To be looked at with the printer:

- PID values, Z offset and skew correction belong to someone else's printer.
- `[heater_bed] min_temp: -200` switches off the check for a broken bed sensor.
- `nozzle_diameter: 0.6`, although the printer usually comes with 0.4.
- The start macro calls `nozzle_light_on`, which the K3M config does not define.
  Klipper reports an unknown command and goes on.
