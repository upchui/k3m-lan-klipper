# Kobra 3 Max V2: what is different

Nobody has tried this project on a real Kobra 3 Max V2 yet. Everything here comes from comparing
Anycubic's two firmware packages, and from OrcaSlicer's profiles. What they cannot tell is at the end, and in
[open-questions.md](open-questions.md).

| | Kobra 3 Max ("V1") | Kobra 3 Max V2 |
|---|---|---|
| Name in this project | `K3M` | `K3MV2` |
| `modelId` in `/userdata/app/gk/config/api.cfg` | 20026 | 20032 |
| Firmware that was compared | 2.5.3.4 | 1.0.5.2 |
| `device_type` in Anycubic's `printer.cfg` | Anycubic Kobra 3 Max | Anycubic Kobra 3 Max V2 |

1.0.5.2 was the only version, so also the newest one, in
[Anycubic's firmware log for the V2](https://wiki.anycubic.com/en/fdm-3d-printer/k3-max-v2/firmware-update-log) on 2026-12-28.
A printer may be offered a newer one before it is listed there.

Addresses and SHA256 of both packages are in [versions.env](../versions.env). The packages belong to Anycubic, so they are
neither in this repo nor in an image.

## Point by point

Sources: **F** is the file in both firmware packages, **O** is OrcaSlicer 2.5.5, `resources/profiles/Anycubic`, **E** is
the emulator with this firmware, which is not a test on a printer.

| | Result | Source |
|---|---|---|
| Firmware of the MCUs | the same file, `firmware_v1.4.41_20260731.bin` | F: SHA256 |
| Serial ports | the same: main MCU `ttyS3`, nozzle `ttyS0`, 576000 baud | F: `printer.cfg`, `[mcu]` |
| Device tree | the same | F: `boot.img`, hash of the part `fdt` |
| Kernel | the same version, built again | F: `boot.img`. The parts `kernel` differ by 56 bytes in length |
| System (`system`, `oem`) | the same 309 files. 65 programs and kernel modules were built again (July 2026, not September 2025). Of the modules, only six for Wi-Fi chips have another content, all others differ in their build number | F: SHA256 of each file, and of each section of the modules |
| Libraries (`ac_lib`) | all 116 files are the same | F: SHA256 of each file |
| Screen and camera programs | the same `K3SysUi` and `gkcam` | F: SHA256 |
| GoKlipper (`gklib`) | another build, with two of 16638 functions changed: the V2's tells the MCU at the start which accelerometer there is (`lis_chip_type=0`), and does not check for commands that the MCU does not know. No number is different in any other function | F: both programs compared function by function |
| Its web interface (`gkapi`) | the same, only the build number is different | F: 77 bytes differ |
| Accelerometers | the same pins. The V1's GoKlipper does not tell the MCU any type | F: `printer.cfg`, `gklib` |
| Heaters | the same pins, PID values, limits and checks (`verify_heater`) | F: `printer.cfg` |
| Motors, axes, end stops | the same pins, currents, distances and limits (478 × 440 × 502 mm) | F: `printer.cfg` |
| Bed and height for the slicer | the same, 426 × 420 × 501 mm | O: `printable_area`, `printable_height` |
| Print head: heater, fans, runout sensor | the same pins | F: `printer.cfg` |
| Thermistors | the same types, nozzle `ZM3863 HNS112HC4570G0`, bed `100K beta 3950` | F: `printer.cfg`, `sensor_type` |
| Highest nozzle temperature | the same: 300 °C for use, 320 °C as the limit. A shop's 350 °C is not in the firmware | F: `printer.cfg`, `max_safe_temp`, `max_temp` |
| Light | no pin for one in either | F: `printer.cfg` |
| **Levelling sensor** (`cs1237`) | the same pins, but `sensitivity` is **-1200**, not -2000 | F: `printer.cfg`, `[cs1237]` |
| **Cutter** | `cutter_position` is **471.2**, not 472.7 | F: `printer.cfg`, `[filament_hub]` |
| **Extruder** | `max_e_accel` is **6500**, not 10000 | F: `printer.cfg`, `[printer]`. O: `machine_max_acceleration_e` |
| **Growth of the hot nozzle** | `expansion_factor` is **0.045**, not 0.06. GoKlipper lifts the nozzle by `(T - 140) * expansion_factor / 80`, with the nozzle temperature T of the print: this many millimeters for each 80 °C above the 140 °C at which it probes. So the hot part of the V2 gets a quarter less longer | F: `printer.cfg`, `[leviQ3]`, and `CMD_LEVIQ3_TEMP_OFFSET` in `gklib`, with `PrintInfo.ExtruderTemp` |
| Filament box | the same section for the ACE 2 Pro (230400 baud), and the same `enable_mixed_connection: 0` | F: `printer.cfg`, `[filament_hub]` |
| First ACE Pro | still supported: GoKlipper has both protocols. In the emulator, this firmware finds one and two of them and shows them | F: names in `gklib` (`ACEProxy`, `ACEProxyV2`). E: `tests/matrix.py`, step "own software" |
| Filament presets | the same, but "PLA Glow" in place of "PLA Luminous", and ASA also for the 0.4 nozzle | O: `filament_id` |
| Password of the update packages | the same | tried with the package |

## What Klipper gets of it

Each printer has a **profile**, the file `printer_profile.cfg` in its config folder. In it is what is different. All other
files are the same for both. Klipper asks the printer which one it is and takes the right one, [nobody has to
choose](architecture.md#which-printer-is-it). `_PRINTER_PROFILE` in Mainsail's console says which one is in use.

| | [Kobra 3 Max](../config/profiles/K3M.cfg) | [V2](../config/profiles/K3MV2.cfg) |
|---|---|---|
| Name | Kobra 3 Max | Kobra 3 Max V2 |
| `[cs1237] sensitivity`, how lightly the nozzle feels the bed | -2000 | -1200 |
| `cutter_position`, where the macro `CUT_TIP` cuts | X472.7 | X471.2 |

- **The PID values** are different too, but Klipper keeps them at the end of `printer.cfg`. For the V2 they are the ones of
  Anycubic's firmware until you take the printer's own on the page "Setup" or calibrate. For the V1 they are from someone's printer.
- `max_e_accel` needs nothing with the nozzle that is on the printer: the `max_extrude_only_accel` that Klipper calculates from this config is
  2660 with 0.4 mm and 5990 with 0.6 mm. With 0.8 mm it would be 10640, more than Anycubic allows for the V2. Its profile has
  the line for that, switched off.
- `expansion_factor` belongs to GoKlipper's own levelling, which Klipper does not have. Klipper does not
  reckon with the growth of the nozzle, for neither printer: it is part of the Z offset that was set with a warm nozzle.

The Z offset and the skew at the end of `printer.cfg` are from someone's V1, for both printers. On the page "Setup",
"Take the heaters' values from the printer" brings the printer's own.

## The emulated V2

The [emulator](../emulator/README.md) has its own hardware for the V2 since 2026-12-29. Before, it was the one of the V1 with the V2's
firmware. The numbers are in one table, `models` in [devices.c](../emulator/mcu/devices.c). The V1 has the same numbers as before.

**Nothing of it was measured on a V2.** What a value is based on:

- **firmware:** it is in Anycubic's firmware 1.0.5.2 for the V2, or follows from what is there
- **Anycubic:** said by Anycubic elsewhere, about the V2
- **V1:** measured on a real Kobra 3 Max with this project, from Klipper's log
- **assumed:** nobody has said or measured it

| | Emulated V2 | Emulated V1 | Based on |
|---|---|---|---|
| **Nozzle sensor:** counts of the strain gauge for 1 mm that the nozzle is pressed into the bed | 360000 | 600000 | **Assumed.** From the firmware is only the threshold, 1200 counts in place of 2000. The model takes the reason to be a gauge that gives that much less, so that the nozzle touches as lightly as the V1's |
| The same for the pressure in the nozzle (flow calibration) | 6000 for 1 mm/s | 10000 | **Assumed**, as above: it is the same gauge |
| Noise, speed of the sensor | the same | | Speed: **firmware** (`register`, the same in both). Noise: **assumed** |
| **Growth of the nozzle** | 0.045 mm for 80 °C | none | **Firmware**, `expansion_factor` |
| **Knife:** where it cuts | X471.2, and not before X471.1 | none | **Firmware**, `cutter_position`. That it does not cut earlier is **assumed**: the strictest case that fits |
| Knife: its switch at `PB1` of the nozzle MCU | on while the knife is pressed in | always off | Pin and direction: **firmware**, `cutter_pin`. GoKlipper ignores the switch because of `cali_cutter_pos: 1` |
| Knife: filament below it | 44.5 mm | – | **Firmware**, `flush_volume_min` (107 mm³, the least for a change of the color). That this is the filament below the knife is **assumed** |
| Uncut filament | cannot be pulled out of a cold nozzle, and is counted as "uncut" out of a hot one | no difference | **Assumed** |
| End of the X axis | X480 | X480 | **Firmware**: up to X478 is allowed, and GoKlipper goes up to 2 mm beyond the cutter's position if its switch says nothing. Where it hits something is not known |
| **Nozzle heater:** delay until the sensor feels it | 1.2 s, and then it follows with a time constant of 2 s | none | **Firmware**, its PID values, and **V1**, see below |
| Nozzle heater: speed without losses, loss of heat | 5.43 °C/s, 0.69 % of the difference to the room per second | 5 °C/s, 1.2 % | **V1**. No source gives the power of the V2's heater |
| Nozzle heater: more loss by the part fan | half as much again | half as much again | **Assumed** |
| **Bed heater:** delay until the sensor feels it | 3.5 s, and then it follows with a time constant of 4 s | none | **Firmware**, its PID values, and **V1**, see below |
| Bed heater: loss of heat | 0.13 % per second | 0.35 % | **V1** |
| Bed heater: speed without losses | 0.319 °C/s | 0.6 °C/s | **Anycubic**: "from 25 °C to 60 °C" in 125 seconds, with 800 W ([shop](https://store.anycubic.com/products/kobra-3-max-v2-3d-printer)) |
| Thermistors | the same tables | | **Firmware**, `sensor_type` |
| Motors, drivers, distances, encoder, accelerometers, fans | the same | | **Firmware** |

**The PID values tell how a heater behaves.** Klipper and GoKlipper find them by switching the heater on and off around a temperature:
from the length of such a swing (T) and its height (h) follow Kp, Ki and Kd. The other way round, both heaters' values in Anycubic's
`printer.cfg` fit to one swing each, which nobody gets by choosing numbers: the nozzle T = 21.9 s and h = 19.7 °C, the bed
T = 190 s and h = 7.3 °C. That says how long the heat takes to the sensor, all in all. How this is shared between a delay and a sensor that follows
slowly is from the log of a real Kobra 3 Max, which ran with just these PID values:

| | Real Kobra 3 Max | Emulated V2, same PID values |
|---|---|---|
| Nozzle from 138 °C to 220 °C: too hot by | 3.3 to 3.7 °C | 3.1 °C, reckoned |
| It holds its temperature, in the calmest minute | within 0.4 °C | within 0.4 °C, run |
| Half of all minutes swing by at least, most of them in a print | 3.7 °C | 1.8 °C, run |
| Bed from 25 °C to 65 °C: takes | 171 s | 172 s, reckoned |
| Bed: too hot by | 1.7 to 1.8 °C | 1.7 °C, reckoned |

"Reckoned" is with the emulator's model and Klipper's control, "run" is from Klipper's log in the emulator.

And Klipper's PID calibration finds about what Anycubic has in its config, Kp and Ki within 8 %, Kd within 17 %. This was
run in the emulator for the nozzle:

| | Kp | Ki | Kd |
|---|---|---|---|
| Nozzle, Anycubic's `printer.cfg` | 19.79 | 1.81 | 54.2 |
| Nozzle, emulated V2 at 210 °C | 21.36 | 1.80 | 63.3 |
| Bed, Anycubic's `printer.cfg` | 53.4 | 0.56 | 1269 |
| Bed, emulated V2, only reckoned | 55.5 | 0.55 | 1396 |

One thing limits it: **the PID values are the same in both firmware packages, to the last digit.** So Anycubic has measured at most one of the two
printers, and it is not known which one. By Anycubic's shop the hotends are not interchangeable. So these are the
heaters that Anycubic's firmware for the V2 reckons with, not proven to be those of a V2.

Not emulated, because the emulator has no forces: that the V2's extruder shall accelerate with 6500 mm/s² at most.

## What the firmware cannot tell

- Whether the hardware behind the same pins is the same, for example the hotend, its power and its fan.
- Why the sensor has another `sensitivity`, and whether Klipper's way to probe goes well with it. The gauge can give less, or
  Anycubic wanted a lighter touch with the same one.
- The power of the heaters. The manual for the V2 only has the whole printer, 1100 W.
- Whether a V2 that is sold later has another firmware or other boards.
