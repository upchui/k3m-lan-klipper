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

Unpacked in the usual way, a firmware package of 150 MB needs its own size again, then the content (323 MB) and the images of
the system (286 MB). Rinkhals' package has 75 MB, and its content of 330 MB lies there twice for a while. Rinkhals' own script
refuses to work with less than 500 MB. So the update here unpacks without a second copy, deletes the package right after
that, and asks for 500 MB plus five times the size of the packages: about 900 MB for Rinkhals and 1.6 GB for both.

# How the update works

`docker/klipper/setup/update.py` on the server, `package.sh` on the printer.

1. **Look:** nothing prints, the heaters are off, the tunnel app is there. Whether the bed is clear, only you can see.
2. **Load** the packages onto the server, only from the addresses in `packages.py`, and only over HTTPS. Rinkhals' package is checked
   with the SHA256 from GitHub, Anycubic's with the MD5 from Rinkhals' list, as there is no other. If Anycubic does not have it any more, it comes from
   the collection of the Rinkhals project, with the same MD5. Then: is there enough space on the printer?
3. **The tunnel app**, if it is outdated.
4. **Close the tunnel**, and wait until GoKlipper answers. If it does not, all ends here.
5. **Rinkhals**, if it is needed. The package goes to the printer and is checked there again. From here on `package.sh` works alone, and
   writes what it does into a file, which the server reads. The packages' own script does the work, but without its restart. The new
   release gets the printer's own SSH password and host key before it is copied. Then the printer restarts, and the
   server waits for SSH and the version.
6. **The firmware** in the same way. The new start files get Rinkhals' start block *before* they replace the old ones, so there
   is no moment without it. Afterwards the version, the programs and the block are compared. If something is missing, the
   printer is not restarted, and the dialog says so.
7. **Open the tunnel** again if it was open.

What protects it:

- **No print:** Klipper starts none until the end. GoKlipper ends right before something is changed, after one more look
  whether it prints. Until then somebody at the touchscreen can still start a print. Then that step ends without a change.
- **The server or the network is gone:** the server has written down what it was doing, and goes on when it is back.
- **The power is gone:** the step is done once more when the printer is back. See
  [rollback.md](rollback.md#after-an-update-of-rinkhals-or-the-firmware) for what can be left behind.
- **Another script than the known ones** in a package, one that would restart the printer in the middle for example, is not started.
- **The V2** gets no updates, until Rinkhals has a release for it.

| Tried | How |
|---|---|
| Both updates in one go, with the tunnel app, and the cable pulled during the transfer and the installation | in emulation, with the real packages: `tests/emulator_update.py` |
| Power lost while the firmware is installed | in emulation, `tests/emulator_update.py power` |
| Damaged package, too little space, another script, restart of the server, power loss | in simulation, with small packages: `tests/test_updates.py` |
| A real printer | **not yet** |
