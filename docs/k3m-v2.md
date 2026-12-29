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
| System (`system`, `oem`) | the same 309 files. 65 programs and kernel modules were built again (July 2026, not September 2025) | F: SHA256 of each file |
| Libraries (`ac_lib`) | all 116 files are the same | F: SHA256 of each file |
| Screen and camera programs | the same `K3SysUi` and `gkcam` | F: SHA256 |
| GoKlipper (`gklib`, `gkapi`) | other builds. The one for the V1 knows the name of the V2 too | F: SHA256, texts in the program |
| Motors, axes, end stops | the same pins, currents, distances and limits (478 × 440 × 502 mm) | F: `printer.cfg` |
| Bed and height for the slicer | the same, 426 × 420 × 501 mm | O: `printable_area`, `printable_height` |
| Print head: heater, fans, runout sensor | the same pins | F: `printer.cfg` |
| Thermistors | the same types, nozzle `ZM3863 HNS112HC4570G0`, bed `100K beta 3950` | F: `printer.cfg`, `sensor_type` |
| Highest nozzle temperature | the same: 300 °C for use, 320 °C as the limit. A shop's 350 °C is not in the firmware | F: `printer.cfg`, `max_safe_temp`, `max_temp` |
| Light | no pin for one in either | F: `printer.cfg` |
| **Levelling sensor** (`cs1237`) | the same pins, but `sensitivity` is **-1200**, not -2000 | F: `printer.cfg`, `[cs1237]` |
| **Cutter** | `cutter_position` is **471.2**, not 472.7 | F: `printer.cfg`, `[filament_hub]` |
| **Extruder** | `max_e_accel` is **6500**, not 10000 | F: `printer.cfg`, `[printer]`. O: `machine_max_acceleration_e` |
| **Nozzle height for a print** | `expansion_factor` is **0.045**, not 0.06 | F: `printer.cfg`, `[leviQ3]` |
| Filament box | the same section for the ACE 2 Pro (230400 baud), and the same `enable_mixed_connection: 0` | F: `printer.cfg`, `[filament_hub]` |
| First ACE Pro | still supported: GoKlipper has both protocols. In the emulator, this firmware finds one and two of them and shows them | F: names in `gklib` (`ACEProxy`, `ACEProxyV2`). E: `tests/matrix.py`, step "own software" |
| Filament presets | the same, but "PLA Glow" in place of "PLA Luminous", and ASA also for the 0.4 nozzle | O: `filament_id` |
| Password of the update packages | the same | tried with the package |

## What Klipper gets of it

The config for the V2 is the one for the V1 with [another set of patches](../config/k3mv2/) on top:

- `[cs1237] sensitivity: -1200`, as in the firmware.
- The macro `CUT_TIP` cuts at X471.2, as in the firmware.
- `max_e_accel` needs nothing: the `max_extrude_only_accel` that Klipper calculates from this config is about 6000,
  below both values.
- `expansion_factor` belongs to GoKlipper's own levelling, which Klipper does not have.

The PID values, the Z offset and the skew at the end of `printer.cfg` are from someone's V1. On the page "Setup",
"Take the heaters' values from the printer" brings the printer's own.

## What the firmware cannot tell

- Whether the hardware behind the same pins is the same, for example the hotend, its power and its fan.
- Why the sensor has another `sensitivity`, and whether Klipper's way to probe goes well with it.
- Whether a V2 that is sold later has another firmware or other boards.
