# The emulated Kobra 3 Max and Kobra 3 Max V2

A whole printer in Docker containers, to try this project without one: Anycubic's
own firmware runs unchanged on emulated hardware, installs Rinkhals and the tunnel
app from a USB stick, and hands its motors and heaters over to Klipper on the
"server". A 3D view in the browser shows what the hardware does.

> **This is not a printer.** What works here is "tested in emulation". It does not
> replace a single step of [first-start.md](../docs/first-start.md).

![The emulated printer with its touchscreen and the ACE Pro, in the browser](../docs/images/emulator.png)

## Start

Needs Docker with Compose 2.20 or newer, about 6 GB of disk space, and internet for
the first start. The images are for x86-64 and
64-bit ARM, but it has only run on x86-64 so far.

```sh
cd emulator
docker compose up -d
```

| Open | Shows |
|---|---|
| <http://localhost:8090> | the printer in 3D |
| <http://localhost:8091> | Mainsail of Klipper on the server |

The first time, this downloads the finished images, and Anycubic's firmware and Rinkhals
from their public addresses, and checks both files. After a change to this repo,
`docker compose up -d --build` builds the images here, which also compiles QEMU. Then the printer starts, gets
Rinkhals from an emulated USB stick, restarts by itself, and gets the tunnel app the
same way. `docker compose logs -f printer` says how far it is: ready at "everything is
installed". Later starts take about a minute.

Both pages have no login and are only reachable from this computer.

## The Kobra 3 Max V2

```sh
PRINTER_MODEL=K3MV2 docker compose up -d      # and without it, the Kobra 3 Max again
```

It is another printer, with Anycubic's firmware 1.0.5.2 for the V2 and with a storage of its own. Both keep what they have
stored. Klipper on the server is the same for both: it finds out which one is there and takes the config
for it, as with [real printers](../docs/architecture.md#which-printer-is-it). For the page "Setup" the other printer is a new
one with the same address: press "Accept the new key" there, and install once more.

- The **hardware** around the firmware is the V2's, as far as its firmware tells: another nozzle sensor, a knife that only
  cuts at its place, a nozzle that grows when it is hot, and heaters that fit Anycubic's PID values. What is from the firmware
  and what is assumed is in [k3m-v2.md](../docs/k3m-v2.md#the-emulated-v2). Whether that is true, only a real V2 can show.
- **Rinkhals** has no release for the V2 yet. The emulated one gets the release for the Kobra 3 Max with the files of
  [pull request #290](https://github.com/rinkhals-community/Rinkhals/pull/290), at the commit in `versions.env`. Do not put
  that on a real printer.
- Anycubic gives this firmware out on **Google Drive**. Should that not work, download the package in the
  browser and put it into the folder `emulator/firmware`, with any name that ends with `.swu`. It is taken if its SHA256 is the one in
  `versions.env`. The same works for the Kobra 3 Max and for Rinkhals.

## A printer with an earlier firmware

```sh
PRINTER_START=old docker compose up -d
```

This Kobra 3 Max starts with firmware 2.5.2.8 and Rinkhals 20261203_01, to try updates. It has a storage of its own as well, and keeps
what was updated. Like the real one it has two halves for the system, and starts from the one that the update has chosen.
The package comes from the mirror of the Rinkhals project, because Anycubic does not give this version out any more.

## Try

- **Touch the printer's screen**: "View: Screen", then click. It is the real user
  interface, with the filament box, preheating, and the Rinkhals menu.
- **Hand the printer over**: "Klipper takes over" starts the tunnel app on Rinkhals'
  web page, as its owner would. The Rinkhals menu on the printer's screen can do it too.
  The addresses are already set, also when Docker has given out others. Klipper on the
  server connects by itself. Home, heat, upload a G-code file and print. The printer's own
  screen keeps working: it shows and controls the print on the server.
- **Install the tunnel app from Mainsail**, as with a real printer: "Setup" in the menu. The
  address of the printer is `printer`, the user `root`, and the password `rockchip`,
  the default with Rinkhals. "Uninstall" there takes the app off again.
- **Pull the network cable** while it heats or prints, and watch how long the heaters
  stay on. Plug it in again, and Klipper connects by itself.
- **Plug in a second filament box**, or unplug the first: Klipper finds none, one or two by itself.
- **Unplug the filament box**, or switch the printer **off and on**.
- **Change the filament** from Klipper: open "ACE Pro" in Mainsail's menu. It shows the
  slots, loads and unloads them, and runs the dryer, see
  [ace/README.md](../ace/README.md). Other than on a real printer, the ACE is switched on from the
  start. Without Klipper, load a spool by hand with the button next to it. Nothing is
  printed without filament.
- **Update the tunnel app** after a change to this repo: `./printer-app/build-swu.sh`, drag
  `dist/lan-tunnel-k3m.swu` onto the page, then switch the tunnel off and on. A printer that
  is already installed keeps its version otherwise. The page "Setup" can do it too, after the
  server's containers were built again.
- **Print from a USB stick**: drag a G-code file onto the page. It is copied to an emulated
  stick, and the stick is plugged in. On the printer's screen: "Print", then the USB symbol.
  Leave "Leveling" on for the first print of a new printer. An update package (`.swu`) goes
  into the folder where the printer looks for updates, and the printer installs it.
- **Change to ACE 2 Pro** and back: both boxes are then of the other generation. Klipper and
  Anycubic's software find that out by themselves.
- **Clear the bed**, and give an empty slot of the filament box a **new spool**.

## Stop, continue, reset

```sh
docker compose down       # everything is kept
docker compose up -d      # goes on from there. After a restart of this computer, it does so by itself
docker compose down -v    # deletes everything, also Klipper's files and the download
```

Kept is what a real printer would keep without power: all it has stored (settings, files,
Rinkhals), where its axes stand, what lies on the bed, the spools, the USB stick, and
which cables are plugged in. It starts cold, and with GoKlipper.

**"Reset the printer"** in the 3D view makes it a new one that installs Rinkhals again. That
takes some minutes. Klipper on the server and the USB stick keep their files.

Three things are as on a real printer, and also apply to "Power cycle":

- Its Linux writes files to the storage with a delay of up to a minute. What it has not
  written yet is lost.
- In the first minutes, Moonraker in the printer reads all stored G-code files. The Rinkhals
  menu opens slowly then, and "Who controls it" can say that the printer is busy.
- If the power goes while Rinkhals is starting, Rinkhals stays off the next time. Then
  "Who controls it" keeps saying that the printer does not answer. To switch it on again,
  put an empty file with the name `.enable-rinkhals` on the USB stick, press "Power cycle",
  and delete the file afterwards. A reset also helps.

## What is real and what is not

| Part | Here |
|---|---|
| Kernel, system, `gklib`, `gkapi`, `K3SysUi`, Rinkhals, tunnel app | the original files, unchanged |
| Firmware of the two MCU boards | the original file, on an emulated Cortex-M |
| Klipper, Moonraker, Mainsail | the same containers as for a real printer |
| Printer's processor and chips (RV1106) | emulated in QEMU, see `printer/qemu/` |
| Motor drivers, sensors, strain gauge, accelerometer | emulated at their pins |
| Motion, heat, bed, filament | simple models. The Kobra 3 Max's numbers are made up, the V2's are [from its firmware or assumed](../docs/k3m-v2.md#the-emulated-v2) |
| Filament box (ACE Pro, ACE 2 Pro) | answers the known commands. Not the original firmware. Two ACE Pros have different USB serial numbers here: that is assumed, as GoKlipper only sees one of two with the same number |
| Wired network | a USB adapter with ASIX' name for its maker, but a simpler protocol |
| Wi-Fi, Bluetooth, camera, video encoder, AI | missing. The printer finds none |
| Anycubic's cloud | not reachable: the printer has no way to the internet |

So the emulator can show that the software fits together: starting, stopping, taking
over the MCUs, what a lost connection does, whether the heaters go off. It **cannot**
show print quality, real temperatures, wiring, whether your USB adapter works, or how
fast the printer's processor is.

The only things made for the emulator are the sizes of the storage's partitions, which
are not public, and the choice of the language, so that the printer does not ask for a
Wi-Fi that it cannot have.

## What it uses

At most 4.25 processor cores and 1.9 GB of memory, set in `emulator.yaml` and `server.yaml`.
The printer has a single core, so the speed of one core of your computer decides, not their
number. In a laptop's power-saving mode that core can be three times slower.

Is the computer too slow for the printer's processor, for example a laptop in
power-saving mode, then the whole printer runs in **slow motion** until it has caught up.
"Speed" in the 3D view shows it. Only while Klipper on the server has the printer, time
always runs normally, because that Klipper has a clock of its own.

The printer also waits when your disk is slow, and then all of it stands still for that moment. With Klipper on the
server, a quarter of a second can be enough for "Timer too close". `docker compose logs printer` names such moments. That
comes from the emulator and says nothing about a real printer. At GitHub the storage is therefore in memory, see `.github/workflows/ci.yml`.

## How it works

```
browser ── viewer ──┬── printer: QEMU ── serial lines ── MCU emulator ── motors, heaters, sensors
                    │               └─── USB ── filament box, network adapter, stick
                    └── Mainsail ── Moonraker ── Klipper ═══ tunnel over the network ═══╝
```

| Directory | Holds |
|---|---|
| `printer/firmware.py` | downloads the firmware and builds the storage of a new printer |
| `printer/start.py` | power, USB stick, network cable; starts QEMU as the boot loader would |
| `printer/qemu/` | the printer's chip as a QEMU machine |
| `printer/stick.py` | the USB sticks |
| `printer/ace.py` | the filament box, as an ACE Pro |
| `printer/ace2.py` | what is different in an ACE 2 Pro: its cable, addresses, messages, preloading |
| `printer/clock.py` | the clock they all share, and why it can be slow: `printer/qemu/clock.h` |
| `mcu/` | both MCU boards and the mechanics behind them |
| `viewer/` | the 3D view |

Anycubic's firmware is proprietary. It is not in this repo and not in the images: each
user downloads it, and it stays in a Docker volume on their computer. The password of
the package is read from Rinkhals' documentation at that moment.
