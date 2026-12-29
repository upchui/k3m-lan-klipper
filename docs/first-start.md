# First start on the printer

A checklist for the first time. The project prints on a real Kobra 3 Max, but yours
may differ, so every step is a test. **Nobody has done this with a Kobra 3 Max V2 yet**, only with an
emulated one. If yours is the first, the points with "V2" are for you. Do them in this order and **do not go on when a step
fails**.

> **Until step 6 is done, someone stands next to the printer with a hand on the
> power switch.** Not at the desk, not on a camera. Step 4 decides whether this
> project may be used at all.

**Cut the power at once** when something moves that should not, grinds against an
end, keeps heating, or smells. Asking the software to stop is not enough: it may
be exactly what has failed.

## 0. Before

- [ ] The power socket switches the printer off and on remotely. Best is one that
      shows the power drawn, steps 2 and 4 use it.
- [ ] A thermometer that can touch the bed and the heater block, for step 4.
- [ ] The way back is clear: [rollback.md](rollback.md) has been read, and a USB
      drive with an empty file `.enable-rinkhals` is at hand.
- [ ] The printer works with GoKlipper, is idle, cold, and nothing lies on the bed.
- [ ] With GoKlipper, the head is moved to about Z 100 mm. Klipper will not know
      where it is, so leave it room.
- [ ] No other Klipper app ("Klipper (vanilla)", "tunneled-klipper") is running or
      enabled in Rinkhals.
- [ ] Your printer's own values are saved to your computer. The config of this
      repo contains those of someone else's printer:
      `ssh root@PRINTER_IP cat /userdata/app/gk/printer_mutable.cfg > printer_mutable.cfg`

## 1. Look, without changing anything

- [ ] Plug in the USB network adapter and the cable. Give the adapter a fixed
      address in the router.
- [ ] Turn Wi-Fi off on the printer: Network > WLAN on the touchscreen. The cable goes on working. If both
      are in the same network, the printer may send the tunnel's data over Wi-Fi, and the app refuses to start.
- [ ] With GoKlipper running, on your computer, in this repo:

      ssh root@PRINTER_IP sh -s < tools/probe-printer.sh > report.txt

- [ ] Compare the report with [open-questions.md](open-questions.md):

| The report has to say | Otherwise |
|---|---|
| model id 20026 for the Kobra 3 Max, or 20032 for the V2, and the same model under "device type" | stop, wrong printer |
| `/dev/ttyS3` and `/dev/ttyS0` are open by `gklib`, both in its config with 576000 baud | set `main_device` and `nozzle_device` of the app |
| the console is not `ttyS0` or `ttyS3` | stop and ask |
| a wired interface with state up and carrier 1 | wrong adapter or cable, see question 2 |
| no two interfaces in the same network | switch Wi-Fi off, see question 7 |
| no `MISSING` under socat and commands | stop, the app has to be changed |
| the network adapter's port is not under "left the bus" | another adapter or port, see question 8. An ACE does so all the time |

- [ ] Measure the network from the server for a few minutes:
      `ping -i 0.05 -c 6000 PRINTER_IP`. No loss, average below 5 ms, maximum
      below 20 ms.

## 2. Connect. No heating, no movement

- [ ] Server: `docker compose up -d` in the folder of this repo.
      Mainsail shows that Klipper is waiting for the MCU.
- [ ] In Mainsail, open "Setup", enter the address of the printer's **cable**, and the password if it is
      not Rinkhals' default, and press "Check the printer". It lists no problem, and the model, the
      addresses and the versions are right. **V2:** the model has to be "Anycubic Kobra 3 Max V2".
- [ ] Settings on that page: "Start the tunnel now" **off**, "Start the tunnel whenever the
      printer is switched on" **off**, "Connect the ACE Pro too" **off**, the printer's own
      PID values **on**. Compare these with your `printer_mutable.cfg`. If the page does not
      offer them, put them into `printer.cfg` by hand, at the end of the file under
      `[extruder]` and `[heater_bed]`.
- [ ] Press "Install". GoKlipper keeps running, and the touchscreen still shows
      temperatures. In Rinkhals' menu, the app is there and not enabled.
- [ ] Start the app, on Rinkhals' web page, over SSH or by tapping its name in the
      Rinkhals menu. Not with the checkbox in the list, that also enables it.
- [ ] Within a minute Klipper is "ready", without a click. If it is not, look at the
      message in Mainsail, then switch the printer off and on and start the app again.
- [ ] The name at the top of Mainsail is the one of your model, "Kobra-3-Max" or "Kobra-3-Max-V2". **V2:** the line
      `Args:` at the beginning of `klippy.log` names `/opt/printer_data/K3MV2/config/printer.cfg`. If it is the one
      without `K3MV2`, stop.
- [ ] On the touchscreen, a small green bridge is in the bar on top.
- [ ] Nothing heats: both targets are 0 and the power drawn stays low.
- [ ] The touchscreen shows the same temperatures as Mainsail. If it waits or shows an error,
      go on without it: prints do not depend on it. See question 13 in the open questions.
- [ ] In `klippy.log`, both MCUs are listed with their firmware version. **Write it
      down.** Search the log for `Unable to` and `error`.
- [ ] Leave it connected for 30 minutes. It stays "ready". Then, on the server:

          docker compose exec -T klipper python3 - < tools/read-log.py

      An answer of the MCUs takes 2 to 5 ms, and seconds in which something was sent again are rare. On one
      printer it was 36 of 7313 seconds in the good hours, and 80 of 378 in the two prints that failed.
- [ ] On the printer, `top` shows how busy the CPU is without `gklib`. See question
      3 in the open questions.

## 3. Read the sensors

Printer at room temperature. Everything has to be plausible:

- [ ] Nozzle and bed show room temperature, a few degrees apart at most. When a sensor is
      not connected, Klipper stops with "ADC out of range". An update changes that in the
      `printer.cfg` of an older installation too, but have a look: `min_temp` in `[heater_bed]` has to be 0, not -200.
- [ ] Touch the bed with your hand: its value rises a little.
- [ ] `QUERY_ENDSTOPS` in the console: X, Y and Z are open.
- [ ] `QUERY_PROBE`: open.
- [ ] `ACCELEROMETER_QUERY` for the nozzle, `ACCELEROMETER_QUERY CHIP=bed` for the
      bed: three values, together about 9800 mm/s².
- [ ] Filament sensor: note what it shows with and without filament. It is
      still beta on this printer.

## 4. Cut the network while heating

**The most important test.** Klipper normally tells the MCU every few seconds that
a heater may stay on. When that stops, standard MCU code switches the heater off
after 3 seconds, and it did in the simulation. Whether Anycubic's firmware kept
that is unknown.

The bed hangs on the main MCU, the nozzle on the nozzle MCU, so **test both**.

- [ ] Bed: set 50 °C. While it is still heating, at about 35 °C, **pull the network
      cable** out of the printer.
- [ ] The power drawn has to fall within 10 seconds, and the thermometer must not
      rise further after a minute.
- [ ] Plug the cable in. Within a minute, Klipper is ready again by itself. Both
      targets are 0, nothing heats, nothing moves.
- [ ] Let it cool, then the same with the nozzle: set 100 °C, pull at about 50 °C.
- [ ] Once more with the bed, this time end Klipper on the server instead of
      pulling the cable: `docker compose kill klipper`. Then
      `docker compose up -d`.

> **If a heater stays on: cut the power, and stop the project here.** Without this
> protection, a broken cable can start a fire.

## 5. Move, one axis at a time

Hand on the power switch. Homing uses the motors' resistance as endstop, so
listen.

- [ ] The nozzle is well above the bed (step 0). With the motors off, push head and
      bed by hand to about the middle.
- [ ] `STEPPER_BUZZ STEPPER=stepper_x`, then the same for `stepper_y`,
      `stepper_y1`, `stepper_z` and `extruder`: the right motor moves 1 mm forth
      and back, ten times. The two Y motors move the same bed, so each one alone
      may sound rough.
- [ ] Home X. The head first rises by 15 mm, then runs to its end, stops there, and
      does not grind.
- [ ] Home Y, the same.
- [ ] Before the nozzle may come near the bed, test its sensor in the air: start
      `G28 Z` and, while it comes down, push the cold nozzle upwards with a piece
      of wood. It has to stop at once. If it does not, cut the power.
- [ ] Home Z. The nozzle comes down slowly and stops at the first touch.
- [ ] Repeat `G28` five times. Every time without an error.

"Communication timeout during homing" means that the network is too slow.

## 6. Probe, set the offset, print something small

- [ ] `PROBE_ACCURACY` in the middle of the bed: standard deviation below 0.01 mm.
      Compare with GoKlipper if you can.
- [ ] `BED_MESH_CALIBRATE`: the shape looks like your bed, without single peaks. Klipper measures a point
      again when two samples differ too much. `tools/read-log.py` counts them, see question 6.
- [ ] Set the Z offset. The one in the config belongs to another printer, so start
      too high and come closer during the first layer.
- [ ] `nozzle_diameter` in `[extruder]` is the one of your nozzle. The config says 0.4, before 2026-12-30 it said 0.6.
- [ ] Print a small part from a plain spool, ACE off. Stay with it to the end.
- [ ] After the print, `tools/read-log.py` again: no `Timer too close`, and hardly anything sent again.

From here on nobody has to stand next to it, but the socket has to be in reach.

## 7. ACE Pro or ACE 2 Pro

- [ ] Switch it on as described in [ace/README.md](../ace/README.md).
- [ ] The page "ACE Pro" in Mainsail's menu shows the slots and the right state.
- [ ] Load and unload every slot once, with the nozzle hot.
- [ ] Unplug the ACE while idle and plug it in again: it comes back by itself, and
      Klipper keeps running.
- [ ] Print something small in two colours.

With an ACE 2 Pro, which has never been tried on a real printer so far, also:

- [ ] Before you switch the tunnel on: Anycubic's own software shows it.
- [ ] `docker compose logs klipper` says "An ACE 2 Pro is connected", and nothing about the ACE every few seconds.
- [ ] Put in a new spool: the box pulls it in, and the page shows it.
- [ ] Switch the box off and on: it is back within half a minute, with the same spools.
- [ ] With two: switch off one, then the other. The one that is left goes on.

## 8. The large print

- [ ] Print the file that failed with GoKlipper.
- [ ] Keep `klippy.log`, whatever happens. It answers most questions, and `tools/read-log.py` sums it up without
      names of files and addresses.
