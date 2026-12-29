# Updating the printer: firmware and Rinkhals

What Anycubic's and Rinkhals' updates change, looked at before Mainsail got a button for them. Seen on 2026-12-29.

- **In emulation** is what happened on the [emulated printer](../emulator/README.md): from firmware 2.5.2.8 with
  Rinkhals 20261203_01 to 2.5.3.4 with 20261214_01_test, Rinkhals first.
- **From the package** is what the scripts and programs in Anycubic's and Rinkhals' packages contain.
- **On a printer: nothing yet.** Nobody has installed an update this way on a real Kobra 3 Max.

## What does Anycubic's `update.sh` overwrite?

From the package, it is the same script in 2.5.2.8 and 2.5.3.4, and confirmed in emulation.

| | |
|---|---|
| **Replaced** in `/userdata/app/gk` | the programs (`K3SysUi`, `gkapi`, `gklib`, `gkcam`), `printer.cfg`, `config/api.cfg`, `start.sh`, `restart_k3c.sh`, the translations, `fw_update/` |
| **Replaced** elsewhere | the version in `/useremain/dev`, Anycubic's test models |
| **Written** | the system, to the half of the storage that is not in use. The printer then starts from that half |
| **Gone** | **Rinkhals' start block** in `start.sh` and `restart_k3c.sh`. Without it, the printer starts without Rinkhals, SSH and the tunnel |
| **Kept** | Rinkhals in `/useremain/rinkhals`, the tunnel app with its settings and its key, `printer_mutable.cfg` (calibration), `ams_config.cfg` (spools), `device.ini`, `para.cfg` |

So the start block has to be put back before the printer restarts. Rinkhals has it as a file, `start.sh.patch`. In emulation that
was enough: after the restart, Rinkhals, SSH and the tunnel were there, and Klipper was "ready".

The script only restarts the printer itself when it was started from a USB stick.

## Does an update of Rinkhals reset the password or the host key?

**The password: yes. The host key: only if it was changed.** Both are files of each release, in `/useremain/rinkhals/VERSION`. A password
that was set with `passwd` stays in the folder of the old release. In emulation only `rockchip` worked after the update.
The host key is the same file in 20261203_01 and 20261214_01_test, so the server saw no other printer.

An update therefore has to copy the line of `root` in `etc/shadow`, and the host key, to the new release before the restart.

## Does a restart work after the tunnel was open?

**In emulation, yes**, three times out of three. The tunnel was stopped with the app's own "stop" first, and GoKlipper answered 5 to
6 seconds later. Rinkhals' release notes warn that a restart can hang while the MCUs belong to Klipper or a tunnel, see
[rollback.md](rollback.md#switch-off-and-on-do-not-reboot). An emulated MCU cannot show whether that is over after "stop".
**Unproven on a real printer.**

## Does the firmware update the MCUs as well?

**Not by itself.** `update.sh` only puts the file into `fw_update/`. Afterwards both MCUs still had v1.4.2, the
touchscreen showed its usual first page, and nothing waited for an answer. That fits to the one real printer that was looked
at: firmware 2.5.3.4 with MCUs at v1.4.2.

- From the package: the program of the touchscreen updates the MCUs, when an update is started there or from a stick, and
  has a question for it ("New mcu firmware version detected. Proceed with update?"). It also refuses to start with MCUs that are too old.
  2.5.3.4 did start with v1.4.2.
- Klipper works with v1.4.2 and v1.4.41, see [open-questions.md](open-questions.md#11-does-the-mcu-firmware-match-this-klipper).
- The emulator cannot flash an MCU, because Anycubic's packages do not contain the boot loader.

## Do Klipper's config and the touchscreen fit the new firmware?

**For 2.5.3.4 yes**, this project was made with it. Klipper also became ready with the 2.5.2.8 printer.

| `printer.cfg` | 2.5.2.8 | 2.5.3.4 |
|---|---|---|
| `fade_*` of the bed mesh | set | switched off |
| `backup_axes_map` | - | new |
| Range of the vibration test | 70 to 80 Hz | 10 to 100 Hz |
| `shaper_freq_x` | 23 | 50 |

Klipper on the server has a config of its own and takes none of these. A firmware that this project does not know may speak
differently with the touchscreen, or have other MCU firmware. Mainsail has to say so before the update.

## How much space does it take?

A package has 150 MB. Unpacked in the usual way, it needs its own size again, then the content (323 MB) and the images of the
system (286 MB). In emulation, `/useremain` had about 700 MB less than afterwards while the update ran, and the package came on top of
that. Between two looks it may have been more.
"500 MB free, plus the package" is not enough for that, so the update has to unpack without intermediate files, or ask for more.
