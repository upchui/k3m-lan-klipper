<div align="center">

<img src="docs/images/banner.png" alt="k3m-lan-klipper: Klipper on your own server for the Anycubic Kobra 3 Max. The original touchscreen keeps working.">

<br><br>

<a href="https://github.com/upchui/k3m-lan-klipper/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/upchui/k3m-lan-klipper/ci.yml?branch=main&style=flat-square&label=tests" alt="Tests"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-3f8cff?style=flat-square" alt="License: GPL-3.0"></a>
<a href="#requirements"><img src="https://img.shields.io/badge/printer-Kobra%203%20Max-19a37f?style=flat-square" alt="Printer: Kobra 3 Max"></a>
<a href="https://github.com/rinkhals-community/Rinkhals"><img src="https://img.shields.io/badge/firmware-Rinkhals-e0762f?style=flat-square" alt="Needs Rinkhals"></a>
<a href="#setup"><img src="https://img.shields.io/badge/docker-compose-2496ed?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose"></a>

**[Setup](#setup)** · **[Try it without a printer](#try-it-without-a-printer)** · **[What is tested](#what-is-tested)** · **[Requirements](#requirements)** · **[Security](#who-can-control-the-printer)** · **[Everyday use](#everyday-use)** · **[Documentation](#more)**

</div>

# k3m-lan-klipper

Run Klipper for the **Anycubic Kobra 3 Max** in Docker on your own server, and for the **Kobra 3 Max V2**,
which was [only tried in emulation](#what-is-tested) so far. A small
[Rinkhals](https://github.com/rinkhals-community/Rinkhals) app on the printer passes the serial
lines of its two MCUs, and of the ACE Pro or ACE 2 Pro, over wired LAN.

![Mainsail during a print, with the entries "ACE Pro" and "Setup" in the menu](docs/images/mainsail.png)
*The pictures were taken with a simulated and with the emulated printer.*

## What it can do

- **The original touchscreen stays in use.** Anycubic's own programs run unchanged, and the
  server answers them in GoKlipper's place. Start, pause and stop prints there, follow the
  progress, set temperatures and spools.
- **One command on the server**, `docker compose up -d`. A page in Mainsail then installs the app
  on the printer, changes its settings, and removes it again.
- **Not every device in your network gets to the motors and heaters any more.** The tunnel only lets
  your server's Klipper container in, by its address and a secret key, and adds no delay to the
  data. [How that works](#who-can-control-the-printer), and what else to close.
- **ACE Pro in Mainsail:** slots, dryer with presets, filament backup, and purging that is
  calculated for each pair of colors.
- **One or two ACE 2 Pro** instead, without a setting. So far this has only run in emulation,
  see [ace/README.md](ace/README.md#ace-2-pro).
- **Files from Anycubic's slicer print as they are.**
- **Connects again by itself** after the connection was lost. Nothing heats or moves on its own then.
- **A whole emulated printer** to [try it without one](#try-it-without-a-printer).

| ACE Pro in Mainsail | The original touchscreen |
|---|---|
| <img src="docs/images/ace-pro.png" width="620" alt="Page &quot;ACE Pro&quot; with four spools"> | <img src="docs/images/touchscreen.png" width="236" alt="Home page of Anycubic's touchscreen"> |

> [!IMPORTANT]
> It moves motors and switches heaters. The first start has to follow
> [docs/first-start.md](docs/first-start.md), with someone next to the printer and a hand on the
> power switch.

## How it works

```
Printer (Rinkhals)                      Docker host, same wired LAN
 main MCU    /dev/ttyS3 -- socat --TCP 7003-- socat -- PTY --+
 nozzle MCU  /dev/ttyS0 -- socat --TCP 7005-- socat -- PTY --+-- Klipper -- Moonraker -- Mainsail
 ACE Pro     ttyACM*    -- relay --TCP 7010-- socat -- PTY --+
 ACE 2 Pro   ttyACM*    -- relay --TCP 7012-- socat -- PTY --+
 Touchscreen gkapi      -- socat --TCP 7020------------------+
```

Why: the printer's own computer has one slow core and about 213 MB of memory.
When it cannot keep up, a print stops with "Timer too close".

## Who can control the printer

**Since version 0.5.0 of the app, being in the same network is not enough to get into the tunnel.**
Whoever is in there controls motors and heaters directly, so the printer lets only one in: the
Klipper container of your server. A connection has to pass two checks:

1. **The address.** The tunnel listens only on the printer's wired address, and closes connections
   from any address but the server's at once.
2. **The key.** Another device could take over the server's address, and other programs on the server
   have the same one. So the printer also asks for a key, 32 random bytes that the page "Setup"
   makes when it installs the app. It goes to the printer over SSH, and only the printer and the
   Klipper container have it.

```mermaid
sequenceDiagram
    participant P as Printer
    participant K as Klipper container
    K->>P: connects to a port of the tunnel
    Note over P: Is it the server's address? If not, close
    P->>K: random number A
    K->>P: random number B + HMAC-SHA256(key, "server", port, A, B)
    Note over P: Does the server know the key? If not, close
    P->>K: HMAC-SHA256(key, "printer", port, A, B)
    Note over K: Is it my printer? If not, close
    Note over P,K: Serial data, straight through socat
```

- **The key itself is never sent through the tunnel**, only a proof that the other side knows it. The
  random numbers are new each time, so a recorded answer is of no use later.
- **Both sides prove it**, so the server also notices a device that only pretends to be the printer.
- **No extra delay while printing.** The check runs once, when a connection opens. Then the program
  that did it hands over to `socat`, and the data takes the same way as without a key.

The code is in [door.py](printer-app/90-lan-tunnel-k3m/door.py). The
[test in the emulator](tests/emulator.py) tries to get in from another address, and from the server's
address without the key.

**What this does not cover:** the data is neither encrypted nor signed, so a device that can change
the traffic between printer and server is not kept out. And the tunnel is not the only way to the
printer:

| Way | Who gets in | What you can do |
|---|---|---|
| Tunnel, ports 7003 to 7021 of the printer | only the Klipper container: right address **and** key | nothing, "Setup" does it |
| Mainsail on the server | **by default everyone in your LAN**, without a login | set `TRUSTED_CLIENTS` in `.env` to the addresses that may, everyone else gets no access |
| SSH of the printer | everyone who knows the password, and `rockchip` is public | change it. With it, someone can also read the key |
| Rinkhals' web page, port 8090 of the printer | everyone in your LAN, it can stop the tunnel | belongs to Rinkhals. A network of its own for the printer helps |

If you have installed the app before version 0.5.0, or by hand, there is no key and only the
address counts. Install it again on the page "Setup" to get one.

## Try it without a printer

[emulator/](emulator/README.md) is a whole Kobra 3 Max, or Kobra 3 Max V2, in Docker: Anycubic's own firmware
on emulated hardware, with Rinkhals and the tunnel app installed from an emulated USB
stick, and a 3D view of the printer, its touchscreen and the ACE Pro in the browser.

![The emulated printer with its touchscreen and the ACE Pro, in the browser](docs/images/emulator.png)

```sh
cd emulator
docker compose up -d     # then open http://localhost:8090
```

## What is tested

**On a real Kobra 3 Max** with firmware 2.5.3.4 and Rinkhals 20261214_01_test, so far on one printer:

- the tunnel over a USB network adapter, with Klipper, Moonraker and Mainsail
- heaters, motors, homing and bed mesh
- prints, also with several colors from the ACE Pro
- the page "Setup"

**In simulation and emulation**, again and again by the [tests](#tests): the same programs, and
also delay, loss and interruptions of the network. The emulator runs Anycubic's own firmware,
also that of both MCUs.

**Only in simulation and emulation, never on real hardware:**

- **The Kobra 3 Max V2.** The emulated one runs Anycubic's firmware 1.0.5.2 for it. By that firmware it is nearly
  the same printer, and the config has its values where they are different: [docs/k3m-v2.md](docs/k3m-v2.md).
- **The ACE 2 Pro**, one or two of them, and two ACE Pros. The emulated boxes are written after what is
  known about the real ones. Anycubic's own software finds and shows them, but that does not prove that a real box
  behaves the same.

**Do this one yourself, on your printer:** pull the network cable while it heats. In emulation, the
heaters go off after 3 seconds. No test of it on a real printer is written down yet, see
[step 4 of the first start](docs/first-start.md#4-cut-the-network-while-heating).

The K3M config comes from [ACEPRO](https://github.com/Kobra-S1/ACEPRO), which
calls it beta, also its filament detection. What only the printer can
answer is in [docs/open-questions.md](docs/open-questions.md).

## What changes when you use it

- You control the printer in Mainsail on the server, and on the printer's touchscreen as
  before: it shows every print, and starts, pauses and stops them. Some calibrations and
  the firmware update need GoKlipper. See the
  [app's README](printer-app/90-lan-tunnel-k3m/README.md#the-screen-while-the-tunnel-is-on).
- The printer's own Mainsail is switched off.
- Anycubic's app, cloud and "Remote Print" are not supported. Slicers upload to
  Moonraker.
- A print depends on the server and the network. If either fails for more than a
  moment, the print stops and cannot be resumed.
- Whether the printer goes back to GoKlipper without a power cycle is only tested in
  emulation, see [docs/rollback.md](docs/rollback.md).

## Requirements

- Kobra 3 Max with Rinkhals. The app was tested against the scripts of
  Rinkhals 20261214_01_test. No release of Rinkhals knows the **Kobra 3 Max V2** yet, see
  [pull request #290](https://github.com/rinkhals-community/Rinkhals/pull/290) there. Until there is one, a V2 cannot
  use this project.
- **Wired LAN from printer to server**, both in the same network. No Wi-Fi, no
  VPN. The printer needs a USB network adapter, see
  [open questions](docs/open-questions.md#2-which-usb-network-adapters-work).
- **Network quality: round trip below 5 ms, no interruption longer than 0.1 s.**
  In simulation, prints stopped from a round trip of 160 ms and from an
  interruption of 0.4 s, sometimes already of 0.3 s. The margin is there because
  a real MCU and the printer's slow CPU can only make it worse. All values:
  [docs/network-limits.md](docs/network-limits.md).
- **A power socket for the printer that you can switch remotely**, best with a
  power reading. The MCUs have no known reset line, and a command cannot help when one does not listen, so some
  errors need a power cycle. Do not run this without one.
- A server that is always on, with Docker and Compose 2.20 or newer. The images are
  for x86-64 and 64-bit ARM (aarch64), Docker takes the right ones by itself. On ARM they are
  only tested with the simulated printer.

> [!WARNING]
> **Only the server gets into the tunnel**: the printer accepts its address alone, and asks for a
> key that the page "Setup" has made. But the data is not encrypted, so never forward these ports,
> and [close the other ways to the printer](#who-can-control-the-printer) as well.

## Setup

You need a Kobra 3 Max or Kobra 3 Max V2 with [Rinkhals](https://github.com/rinkhals-community/Rinkhals) and a network
cable, see [Requirements](#requirements). The printer has to be idle.

### 1. Start the server

```sh
git clone https://github.com/upchui/k3m-lan-klipper.git
cd k3m-lan-klipper
docker compose up -d
```

This downloads the finished images, about 200 MB. No settings are needed.

### 2. Connect the printer

Open `http://ADDRESS_OF_SERVER` in the browser and click **"Setup"** in the menu. Enter:

| Field | Value |
|---|---|
| Address of the printer | the IP address of its network cable |
| User | `root` |
| Password | leave it empty, then `rockchip` is tried, the default with Rinkhals. If you have changed it, enter yours |

Then press **"Check the printer"**. This only looks and changes nothing. The page shows which model it is. You
do not choose one anywhere: the server [finds it out](docs/architecture.md#which-printer-is-it) at every connection and takes the
config for it.

![Address, user and password on the page "Setup"](docs/images/setup-1-connect.png)

### 3. Install

Press **"Install"**. The page puts the app on the printer, stops GoKlipper, and connects Klipper.

![What the page has found, the settings, and the button "Install"](docs/images/setup-2-install.png)

> [!IMPORTANT]
> **The first time**, switch "Start the tunnel now" off before you install, and go on with
> [step 2 of docs/first-start.md](docs/first-start.md#2-connect-no-heating-no-movement). Stay next to
> the printer.

<details>
<summary><b>More about the setup</b>: settings, data, access, password, without the page</summary>

<br>

- **Settings:** another port than 80 and a few more are in [.env.example](.env.example).
- **Your data** is in `docker-data/`: config, G-code files, logs and print history. For a Kobra 3 Max V2 all of
  that is in `docker-data/K3MV2/`. The files belong to the user with the number 1000, usually the first one of
  the server.
- **Another printer at the same address:** nothing to choose. Put the app on it with "Install", and Klipper, Mainsail and
  the page of the filament box are the ones for that model. Its config, calibrations, files, print history and
  Mainsail's settings are its own, and the ones of the other model are there again when it is back.
- **Everyone in your LAN can control the printer**, without a login. `TRUSTED_CLIENTS` in
  `.env` narrows that down.
- **Later**, the same page changes the settings, puts a newer version of the app on the printer, and
  uninstalls it. While the server prints, it is locked.
- **Updates for the printer:** with a saved login, the server looks every six hours which firmware, Rinkhals and
  tunnel app the printer has, and whether there is something newer. The section "Updates" shows it. While something
  prints, the server does not log in. After a wrong password or another key of the printer it stops, until you save
  the login again.
- **The server starts by itself** again after a restart of the computer.
- **The password** goes from your browser to the server without encryption, like everything in
  Mainsail. The server uses it for this one job, and only keeps it if you press **"Save"**. Then it is on the server
  in plain text, in `docker-data/`, and whoever can read that folder can read it. No page and no log shows it.
  "Forget" deletes it. The connection from there to the printer is encrypted. At the first connection, the server cannot know whether
  it is really your printer. Later it notices if another device answers.
- **Without the page**, for example if SSH is switched off: build the package with
  `./printer-app/build-swu.sh`, install and configure it as described in the
  [app's README](printer-app/90-lan-tunnel-k3m/README.md), and set `PRINTER_IP` in
  `.env`, see [.env.example](.env.example).

</details>

### 4. Set up the slicer

- Upload: host type "OctoPrint/Klipper", with Mainsail's address.
- OrcaSlicer can also read the spools in the ACE, see [ace/README.md](ace/README.md#spools-in-orcaslicer).
- Start G-code: the one of Anycubic's slicer works as it is. Others need
  `G9111 bedTemp=[first_layer_bed_temperature] extruderTemp=[first_layer_temperature[initial_tool]] tool=[initial_tool]`
- End G-code: `PRINT_END CUT_TIP=1`, or `CUT_TIP=0` to keep the filament in.

These are the macros of the K3M config, see ACEPRO's README for their options.

## Everyday use

- **After the connection was lost**, Klipper waits and connects again by itself as soon
  as the printer is back. Heaters are then off, no print is running, and the axes are
  not homed. A print cannot be continued, Mainsail says so. An emergency stop or
  a fault of the printer still waits for you to press "Firmware restart".
- **After every power-on** the printer runs GoKlipper, and you start the tunnel in the
  Rinkhals menu. Once you trust it, you can enable the app there, and it starts by
  itself. Switching it off there gives the printer back to GoKlipper. After the power-on, wait a
  minute before you home or print, also if Klipper is ready: the printer is still busy with its
  own start then, and in emulation homing often failed.
- **Starting the tunnel ends a print that GoKlipper is running.**
- **Calibration before a print**: Mainsail has four switches for it in the panel
  "Miscellaneous". They stay as you set them, also after a restart.
  - **On:** it is measured before each print.
  - **Off**, as by default: each print uses the last result, also after a restart. If there is
    none yet, the first print measures it this one time.

  The bed is always measured as a whole. Do it again when you have changed the plate or the
  nozzle, with `BED_MESH_CALIBRATE` or with "Auto-leveling" on the printer's screen. The
  resonance test measures the vibrations of X and Y and takes some minutes. If its first time
  does not work, the print goes on with the values of the config.

  "PID" tunes the heaters of the bed and the nozzle for the temperatures of the print, which takes
  several minutes. "Flow" is the printer's "Flow-calibration": the sensor in the head finds the
  pressure advance, once for each material. A print uses the measured value even if its file has
  another one. `FLOW_CALIBRATE MATERIAL=PLA` measures it again for a material.

  On the printer's screen, the button "Leveling" is on each time you open a file. That alone
  measures nothing, these switches decide. To measure for one print, switch it off and on again.
  "Flow-calibration" is off at first, and switching it on there counts for the next print.
  Without these switches your config is from before they existed, see "Update".
- **LIVE VIEW** in the menu shows what Klipper sends to the printer: the path of the nozzle, the
  temperatures, each command and statistics about the connection. It only listens and cannot
  control anything, and gets all of that from the network packets themselves. `LIVE_VIEW=0` in `.env` switches it off.
- **Quiet, Standard, Sport**: the three speeds of the printer's screen are also in Mainsail, below
  the slider for the speed in the panel "Toolhead". You can change them during a print, and both
  places show the same.
- **The printer's name** at the top of Mainsail is "Kobra-3-Max" or "Kobra-3-Max-V2" until you choose one: the cogs
  at the top right, "General", "Printer Name". It applies to every browser and to OrcaSlicer.
- **The menu has no "Setup"?** Then you have a menu of your own in `.theme/navi.json`, which
  an update does not change. The page is at `/setup/index.html`.
- **Your config** is in `docker-data/config/`, for a V2 in `docker-data/K3MV2/config/`. In it, `printer_profile.cfg` has what
  is [different between the two printers](docs/k3m-v2.md#what-klipper-gets-of-it). Edit it in Mainsail. An update keeps your
  changes and saved values and only puts its new parts in, when Klipper's container starts. The files from before are then in
  `config-before-update-…`. If you have changed the same lines yourself, it changes nothing, and a
  banner in Mainsail names them: copy these parts from the new default by hand, then
  `docker compose restart klipper`. This shows the differences:
  `docker compose exec klipper diff /opt/printer_data/config/printer.cfg /opt/default-config/printer.cfg`,
  for a V2 with `/K3MV2` after `printer_data` and after `default-config`.
- **Moonraker settings** go into `moonraker-custom.conf`. They belong to the server, as the logins do: they are the same for
  both models.
- **A device is refused** ("Unauthorized") if its address is not in `TRUSTED_CLIENTS`. By default,
  that is everyone who is not in a private network. With rootless Docker or Docker Desktop,
  Docker hides the real address: everyone who reaches the port then counts as trusted.
- **ACE Pro**: the entry "ACE Pro" in Mainsail's menu, or "ACE 2 Pro" with that box, shows what is in the slots. There
  you set material and color, load and unload, dry with presets of your own, choose how much is purged
  when the color changes, and switch the filament backup on or off: with it, a print goes on with another spool of the same material
  and color when one runs out. One or two ACE Pro, or one or two ACE 2 Pro, are found by themselves,
  and without one, prints use the spool holder. More, and the alternative with a cable:
  [ace/README.md](ace/README.md).
- **Out of filament**: the print is paused, and a dialog says what to do. New filament is pulled in
  by itself. With an ACE the filament backup goes first. A print that starts without filament is
  paused before its first layer.
- **A filament box is unplugged** during a print: the print is paused, and goes on by itself some
  seconds after the box is back. **Keep your hands out of the printer then.** That comes from Anycubic's
  program on the printer's screen. A print that you have paused yourself stays paused, whatever
  happens to the box.
- **"Unauthorized" under a name of your own**: Mainsail answers under the address of the
  server and under the usual names of a home network, like `printer.lan` or `printer`. Put any
  other name into `WEB_NAMES` in `.env`, then `docker compose up -d`.
- **A banner in Mainsail** says when there is a newer version of this project. For that the server asks
  GitHub every six hours at most, while Mainsail is open.
- **Mainsail asks for an update of the printer** in a dialog: when its tunnel app is older than the one of the server, and
  when there is a new firmware or a new stable Rinkhals that fit together. The updates of firmware and Rinkhals have
  **only been tried in the emulated printer**, read [docs/printer-updates.md](docs/printer-updates.md) and have
  [the way back](docs/rollback.md#after-an-update-of-rinkhals-or-the-firmware) ready. What needs a test release of Rinkhals is only on
  the page "Setup", below "Updates". "Update now" does it, with all settings as they are. It needs the login that you have saved on the page "Setup", and only
  begins when nothing prints and the heaters are off. Until it is done, no print starts. Nothing is ever updated without that click.
  "Skip this version" ends the question for that version, and the section "Updates" on the page "Setup" still has it.
- `check_for_updates: False` below `[k3m_updates]` in `moonraker-custom.conf` turns all this looking for updates off.
- **Update**: `git pull`, then `docker compose up -d`, while nothing is printing. It gets the
  finished images from GitHub, nothing is built on your server. Any later `docker compose up -d` does
  the same, also after a change in `.env`. To stay on one version, set `IMAGE_TAG` there. Your
  config gets the new parts by itself.

## Uninstall

1. In Mainsail, "Setup": "Check the printer", with your password if you have changed it, then "Uninstall". This
   removes the app and starts GoKlipper again. If GoKlipper does not come back, or without the
   page: [docs/rollback.md](docs/rollback.md).
2. On the server, in the folder of this repo: `docker compose down`. Your config, G-code
   files, logs and print history stay in `docker-data/` until you delete it.

## Tests

```sh
./tests/run.sh
```

Needs Docker with Compose and Python 3.9 or newer, no printer. It checks all
scripts with `shellcheck`, builds every image with `docker compose build` in the top folder
as you do, and runs the complete stack against a simulated printer. `tests/network_limits.py` repeats the network
measurement, and `tests/emulator.py` runs the [emulated printer](emulator/README.md)
from the first start to a pulled cable, `tests/matrix.py` with every combination of filament boxes, and with `--model K3MV2` for the V2. To run your own changes: `docker compose up -d --build`.

GitHub does this for every pull request and every push to `main`, on many machines at the same time:
`tests/run.sh` in three parts, each on amd64 and arm64, and `tests/matrix.py` with one emulated
printer for each combination of model and filament box. The page of a run shows the table with the
results. The images are published only if all of it has passed. The firmware is downloaded anew for each
emulated printer and never stored at GitHub.

## More

- [docs/architecture.md](docs/architecture.md): how it works and why
- [emulator/README.md](emulator/README.md): the emulated printer
- [docs/first-start.md](docs/first-start.md): checklist for the first time
- [docs/rollback.md](docs/rollback.md): back to GoKlipper
- [docs/open-questions.md](docs/open-questions.md): what is not known yet
- [docs/printer-updates.md](docs/printer-updates.md): what an update of the firmware or of Rinkhals changes on the printer
- [docs/network-limits.md](docs/network-limits.md): the measured limits

## Credits

Built on the work of others. The exact versions are in [versions.env](versions.env).

| Project | Used for | License |
|---|---|---|
| [Kobra-S1/klipper-kobra-s1](https://github.com/Kobra-S1/klipper-kobra-s1) | Klipper with the Kobra modules | GPL-3.0 |
| [Kobra-S1/ACEPRO](https://github.com/Kobra-S1/ACEPRO) | ACE driver, dashboard, K3M config | GPL-3.0 |
| [Klipper](https://github.com/Klipper3d/klipper), [Moonraker](https://github.com/Arksine/moonraker), [Mainsail](https://github.com/mainsail-crew/mainsail) and [mainsail-config](https://github.com/mainsail-crew/mainsail-config) | the stack | GPL-3.0 |
| [rinkhals-community/Rinkhals](https://github.com/rinkhals-community/Rinkhals) | the firmware layer the app runs in | MIT |
| [rinkhals-community/Rinkhals.Apps](https://github.com/rinkhals-community/Rinkhals.Apps) | `lan-tunneled-klipper`, `tunneled-klipper` as models, app packaging | MIT |
| [moosbewohner/Kobra-S1-Lan-Tunnel](https://github.com/moosbewohner/Kobra-S1-Lan-Tunnel) | the host side of the tunnel, as a model, no code taken | none stated |
| [mkuf/prind](https://github.com/mkuf/prind) | Klipper in Docker, as a model | GPL-3.0 |

This repo is licensed under the [GPL-3.0](LICENSE). It is a private project and not
affiliated with Anycubic, Klipper, Mainsail or Rinkhals.
