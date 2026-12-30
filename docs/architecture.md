# Architecture

```
Printer                                   Server (Docker)
                                          +- container klipper ---------------------+
 main MCU --ttyS3-- socat :7003 ---LAN------ tunnel.sh -- /run/k3m/mcu --------+     |
 nozzle MCU -ttyS0- socat :7005 ---LAN------ tunnel.sh -- /run/k3m/nozzle_mcu -+- Klipper
 ACE Pro --ttyACM*- ace-relay :7010 -LAN---- tunnel.sh -- /run/k3m/ace --------+     |
 second ACE --------- ace-relay :7011 -LAN-- tunnel.sh -- /run/k3m/ace2 -------+     |
 ACE 2 Pro (1 or 2) - ace-relay :7012 -LAN-- tunnel.sh -- /run/k3m/ace-bus ----+     |
 screen --- gkapi - socat :7020 ---LAN------ screen ---- Klipper's API socket -+     |
 print files --- files.py :7021 ---LAN------ screen ---- G-code folder               |
                                          +--------------------------|-------------+
                                            socket and files in shared volumes
                                          +- container moonraker ----|-------------+
                                          +--------------------------|-------------+
                       browser, slicer ------ container mainsail (nginx), only published port
```

## Printer side

`printer-app/90-lan-tunnel-k3m/app.sh` is modelled on `lan-tunneled-klipper` from
Rinkhals.Apps, which is for the Kobra S1 only.

- **Start:** check model, address and ports. Then, in the background, end `gklib`,
  check again that nobody has the MCU ports open, and start one `socat` per port.
  In the background because Rinkhals gives an app 5 seconds to start and `gklib`
  can take longer to end.
- **Only the server.** `socat` refuses every other address. Another device could take that address, and
  other programs on the server have it too, so `door.py` then asks for the key of this
  installation, in both directions. The key itself is never sent. After that `socat` has the connection to itself, so
  there is no extra delay. It proves who connects, but does not encrypt: a device that can change
  the traffic between both is not kept out.
- **One connection per port.** A second client waits, so two Klippers cannot talk to
  one MCU.
- **All or nothing:** if one listener dies, the app closes everything.
- **Stop:** it ends exactly the process group it has started, then starts `gklib` the
  way Rinkhals' `start.sh` does, unless something else uses an MCU port.
- The **ACE** changes its device name when it reconnects. So `ace-relay.sh` looks it
  up by USB id for every connection.

## Which printer is it?

There is a config for each model, the Kobra 3 Max (`K3M`) and the Kobra 3 Max V2 (`K3MV2`), and a wrong one
could break the printer. What is different is in its [profile](k3m-v2.md#what-klipper-gets-of-it), `printer_profile.cfg`. Nobody chooses: `docker/klipper/model.py` asks the printer before **each** connection to one
of its MCUs, over port 7021.

| The printer says | Then |
|---|---|
| the model that Klipper has the config for | the line is opened |
| the other one | Klipper ends, starts again with the config for that model, and gets the line then |
| an unknown model, none, or two that contradict each other | Klipper gets no line. It stays at "startup", and Mainsail shows why |
| nothing, because its app is older than 0.9.0 | a server that was in use before that goes on with the Kobra 3 Max. Those apps ran on nothing else. After the printer has said a model once, or on a new server, Klipper gets no line |

What counts is `modelId` in Anycubic's own `api.cfg`, and `device_type` in its `printer.cfg` must not contradict.
Rinkhals' `KOBRA_MODEL_CODE` does not count: one that was made for the K3M would call a V2 so too. For the same reason, the
last row has a gap: an old app on a V2 with such a Rinkhals looks like a Kobra 3 Max. An update of the app closes it.

The answer is good for 10 seconds, because both MCUs connect at the same time.

**The data.** Everything of the Kobra 3 Max stays where it has always been. The V2 has the same folders once more in
`K3MV2`: the config with `SAVE_CONFIG`, `saved_variables.cfg` and the calibrations, the print files, the logs, the database of
Moonraker, and what is known about the filament boxes. They come with the first V2. Nothing is moved or copied between the
two, so each printer finds its own again.

**Mainsail** follows. Its settings, the printer's name and the history are in Moonraker's database. So
[k3m_printer.py](../docker/moonraker/k3m_printer.py) ends Moonraker when the model is another one, Docker starts it
again, and [prepare.py](../docker/moonraker/prepare.py) gives it the other folder. An open page notices it and loads
again. The macros and the size of the bed come from Klipper. The entry for the filament box in the menu has the name
of the generation that is in use.

**The same for both** is what belongs to the server: who may log in, the key for slicers, `moonraker-custom.conf`, and the
address and the key of the page "Setup". Otherwise a server with a login would be open after a swap of the printer.

## Server side

**Why the tunnel client is in the Klipper container.** `socat` turns the TCP
connection into a PTY, a serial port made of software. A PTY belongs to the
container that made it: its real device is in that container's `/dev/pts`, and a
link to it in a shared volume points to nothing, or to a wrong device, elsewhere.
A client container of its own would need `privileged` or the host's `/dev`. With
both in one container, no special rights are needed. Klipper runs as a normal user.

**The device exists only while the tunnel is up.** `tunnel.sh` connects first and
then makes the PTY. So for Klipper a missing tunnel looks like a USB cable that is
not plugged in, and it waits. In the other order Klipper finds a port that never
answers, and gives up with an error.

**Silent failures** are found on both ends by TCP keepalive and a limit for
unacknowledged data, after about 8 seconds. Klipper notices them earlier.

**Moonraker** has no published port. Only Mainsail's nginx reaches it and passes on
the real address of the client, which Moonraker compares with `TRUSTED_CLIENTS`.
What a client claims in its headers is thrown away.

**Data** is in `docker-data/`: config, G-code, logs, database, and in `K3MV2` the same for a V2. Defaults are copied only if a
file does not exist yet. Docker creates these folders for root, so the containers of Klipper
and Moonraker start as root, hand them over to their user 1000 and go on as that one. The
emulator and the tests use Docker's volumes instead.

**One command** starts and updates everything. GitHub builds the images at every push to `main`,
for x86-64 and for ARM64, runs the tests with them on a machine of each kind, and publishes exactly these at `ghcr.io/upchui/k3m-lan-klipper`, as
`latest` and under the number of the commit. `docker compose up -d` gets the newest ones, and
leaves the containers alone if nothing has changed. Without internet it takes the images that
are there. It only builds by itself if it can get none, for example on another processor. `docker compose up -d --build` builds from the files of the repo instead.

**Newer versions:** [k3m_updates.py](../docker/moonraker/k3m_updates.py) compares the commit of its own image with the
one that `latest` has at GitHub's registry, and the app's version on the printer with the one in
the container of Klipper. A small script in Mainsail's page shows the result as a banner.

## Setup page

```
browser -- nginx -- Moonraker (k3m_setup.py) -- run/setup.sock -- docker/klipper/setup -- SSH -- printer
```

- **In the Klipper container**, because the tunnel starts there. The app accepts one address
  only, and Docker or a router may change the one that the printer sees. At the SSH connection
  from this container, the printer says which one it is.
- **Moonraker** decides who may use it, by the same rules as for everything else
  (`TRUSTED_CLIENTS`, login).
- **On the printer** run three short scripts, `check.sh`, `install.sh` and `remove.sh`. They
  are sent over SSH, use the functions of Rinkhals' own `tools.sh`, and leave nothing but the
  app. The app comes from the image, so it always fits the server.
- **The settings of the server** are in `printer-connection.conf` in the config folder and go
  before those in `.env`. `tunnel.sh` reads them again for every connection, so no
  container has to restart.
- **The key of the tunnel** is in the volume `run`, not among the config files, which Mainsail shows. If
  the volume is deleted, install again on the page.
- **The password** is only stored if somebody presses "Save", and only after it has worked: in
  `printer-login.json` in the volume `run`, in plain text, readable for the user of the container only.
  Moonraker's answers contain the address, the port and the user, never the password. It is only used
  for that same address, port and user. `ssh` gets it from the memory of the program, not from its command line.
- **The key of the printer** is stored, and another key is refused until you accept it on the page.
- **Which versions the printer has** is what `watch.py` asks every six hours, with the saved login and
  `versions.sh`. `versions.py` compares them with Rinkhals' list of Anycubic's firmware and with the releases of
  Rinkhals. The rule: a new firmware only together with a release that supports the old and the new one. The result is in
  `run/updates.json`. There is no connection while Klipper or the printer's own software prints, and none if nobody
  answers that question. A wrong password or another key ends it until the login is saved again. "check_for_updates: False" in
  `moonraker-custom.conf` turns it off.
- **An update** begins with a click, in the dialog of Mainsail or on the page: `update.py`. It uses the saved login and the same
  steps as an installation. While it runs there is the file `/run/k3m/updating`, and Klipper starts no print, no matter who asks
  (`no-print-during-update.patch`). The dialog asks for the state of the job every second, so it is there again after the
  page was loaded anew.
- **Heater values:** the config has PID values that are not from this printer. The page reads
  the printer's own ones and puts them into `printer.cfg`, after a copy of the old file.

## The printer's screen

The screen is Anycubic's program `K3SysUi`. It talks to `gkapi`, and `gkapi` to GoKlipper,
through the socket `/tmp/unix_uds1`. Both keep running unchanged. While GoKlipper is
stopped, the app offers that socket and leads it to the server, where
`docker/klipper/screen` answers as GoKlipper would. It is one more client of Klipper,
beside Moonraker: prints do not depend on it, and Klipper cannot tell who has pressed
"pause".

- **Status:** GoKlipper's fields differ from Klipper's. `status.py` translates them, four
  times per second, and only what has changed is sent. Layers, percent and remaining time
  come from the comments and `M73` lines of the file, `gcode.py`.
- **Files:** the screen reads the folder of the printer itself. So the server puts a short
  form of its files there: previews and comments, nothing that moves or heats. They are in the printer's
  memory and gone when the tunnel closes. A file that is only on the printer is copied to
  the server before Klipper prints it.
- **Spools:** which spool to use for each colour is chosen on the screen, which writes that
  beside the file. The server then prints a copy with other `T` commands.
- **A print that was started in Mainsail:** `gkapi` tells the screen the name of a print only
  if it has started it. So the app asks `gkapi` to start the same file. This request comes
  back to the server, marked by `/./` in its path, and is answered but not carried out.
  The page of the print opens at the state "leveling", so the server reports this first. It
  also locks the buttons of the page, until "heating". So this comes before "printing".
- **A filament box that goes and comes back:** six seconds after the screen has seen a box come
  back, it sends "resume" if the print is paused then, no matter who has paused it. So during a
  print it sees no box go or come. The only exception is a pause that the ACE driver has made
  because of a box. A box counts when it has answered in the last 5 seconds, not when the driver
  calls it "connected": it says that as soon as there is a line.

- **Leveling:** the screen sends the state of this button when the page of a file opens, and
  when it is pressed. At first it is always on, and that is nobody's wish: then the switch in
  Mainsail decides. Off, or off and on again, counts for the next print from the screen only.
  "Flow-calibration" is off at first and only sent when it is pressed, so each press counts.
- **Errors:** the screen looks for certain words of GoKlipper in an error, other ones for each
  kind of request. It shows a window if it finds them, and else may wait forever. `words.py` puts
  them in front of Klipper's message. For homing there are none in the answer: that error is
  read in a line of the console, so the server sends one. Some windows stay until the printer is
  switched off. So these only come for errors where GoKlipper would show them too.

- **Bridge symbol:** the app paints it, `icon.py`, straight into the memory of the screen
  `/dev/fb0`, because `K3SysUi` has no place for something new. It only paints where the bar
  is black, beside the other symbols. The field of the temperatures reaches up to them, and
  `K3SysUi` paints it several times per second while a heater is on. So `icon.py` looks every
  3 ms and repairs it, mostly before the screen shows the next picture.

The protocol is not documented. It was read from what the programs of firmware 2.5.3.4
say to each other in the [emulated printer](../emulator/README.md). Another version may
need changes here.

## When the connection breaks

What happened in the simulation:

1. The MCU gets no more moves and stops with "Timer too close", or Klipper reports
   "Lost communication with MCU", or that it waited for an answer in vain. Either way
   Klipper is in the state "shutdown" and the print is over.
2. The MCUs switch the heaters off by themselves after about 3 seconds.
3. `reconnect.py` restarts Klipper, which then waits for the printer in the state
   "startup". Mainsail shows this as a notice, not as an error.
4. `tunnel.sh` reconnects as soon as the printer is back, and Klipper connects. It
   resets MCUs that are still in shutdown.
5. Klipper is ready, with targets at 0, axes not homed and no print running. If a print
   was lost, Mainsail shows a dialog that names the file.

**Nothing heats or moves by itself after that.** Only the messages of a lost or late
connection lead to a restart. Klipper stays stopped after an emergency stop, a fault of a
heater or sensor, or an error in the config, until a person acts.

Unchanged, Klipper gives up after 90 seconds without a printer, and does not touch an MCU
that is in shutdown. `docker/klipper/wait-for-printer.patch` changes both.

On a real printer the nozzle MCU was silent after every stop, also after an emergency stop. G-code that
waited for its answer then blocked every restart. `docker/klipper/restart-after-stop.patch`
restarts without waiting, and always with a reset of the main MCU, after which the nozzle MCU
answered again. A reset that reaches no MCU, because the line is gone, is made up for at the next
start, so that Mainsail shows no error on the way.
And if the connection ends again while Klipper connects, it waits forever for an
answer. `reconnect.py` notices that too, and restarts it once the connection has been
back for 3 seconds.

A print cannot survive this. The MCU plans only a fraction of a second ahead, and
its position is lost.

## Stopping a print while it prepares

`G9111`, the start command of Anycubic's slicer, heats, homes, wipes, measures the bed and
loads filament. For Klipper this is one macro, and it only cancels a print between two
commands of the file, so minutes later. `docker/klipper/cancel-while-preparing.patch` ends
the macro after its current step, and at once where it only waits for a temperature. No
movement and no change of the filament is cut short. If a print is to end at this very
moment, only the emergency stop does it.

## Network

Klipper sends commands ahead of time, but at most 12 blocks of 64 bytes before the
MCU has confirmed the first one. So the round trip limits the data rate: 768 bytes per
round trip are 6.4 kB/s at 120 ms and 4.8 kB/s at 160 ms. A print with much short infill
needed 5.2 kB/s. This is why such prints stopped at 160 ms in the simulation, and why the
delay matters more than the bandwidth. The Kobra firmware itself has room for 4096 bytes
and does not limit this. Values: [network-limits.md](network-limits.md).

A pause of the line is another matter. While a heater holds its temperature, Klipper has the next command for it
0.3 s before it is due, but kept it until 0.1 s before. `docker/klipper/send-earlier.patch` makes that 0.25 s,
Klipper's own value until November 2025. In simulation, a pause of 0.14 s could stop the MCU before, and 0.22 s do not
now. With Anycubic's firmware in the emulated printer it was 0.12 s before, and 0.24 s do not now, but 0.3 s still do.
`tests/network_limits.py` has the function that measures how far ahead the commands are.

Klipper also has to know the time of each MCU. It starts with the first answer after connecting, and if just this one is
3 to 10 ms late, its time is wrong by 0.1 to 0.3 s for about ten seconds. In one test on GitHub the time was wrong after
connecting, and homing right after it stopped the emulated printer with "Timer too close". None of 25 connections in the
log of a real printer had this. `docker/klipper/start-of-the-clock.patch` starts with the quickest of five answers.

Wi-Fi often stays far below that on average and still breaks prints, because a pause of
0.4 seconds is enough.

## Config

`config/build-config.sh` takes ACEPRO's K3M files at a pinned commit and applies
`config/patches/`. These patches are the complete list of changes: the two serial
devices, the G-code folder, the path and protocol of the ACE, the ACE switched off,
and the first tool of a print, which `docker/klipper/print_first_tool.py` reads from the
file when the start G-code does not name it. Purged filament is thrown off with the
positions and speeds of Anycubic's own config, because upstream's left it at the nozzle on a
real printer. The filament is cut with Anycubic's position and motor current as well. The
last move before a purge is always one to the left, from X457 to X445: the head takes the wiper
blade along, and otherwise the filament falls to the wrong side of it. What is too much for one blob of 150 mm is divided into equal parts, because a
small rest does not fall off. A print starts without the line at the front of the bed. How much is purged for a change of color
comes from `docker/klipper/color_purge.py`. It uses the formula of Anycubic's slicer for each
pair of colors, times the "Purge amount" of the ACE page. That is the same setting as "Purge
Volume" on the printer's screen. A test compares the result with upstream line by line.

An update changes the default, but the files in the config folder are the owner's. So
`docker/klipper/config_update.py` merges, each time the container starts with another default than before: the default that a
file comes from (kept in `.default-config`), the owner's file, and the new default. The part of SAVE_CONFIG is
left out of it. If both have changed the same lines, no file is touched, and the banner in Mainsail
says so. `config/earlier/` has the defaults from before there was `.default-config`; nothing has to be added there.

`restart_method: command` is upstream's setting and the only one possible: there is
no reset line, and the tunnel does not carry one.

**Calibration before a print** is in [print_calibration.py](../docker/klipper/print_calibration.py): four switches, and a file with
what was measured last. GoKlipper's own flow calibration lets the MCU's firmware judge the
measurements, and how it does that is not known. [flow_calibration.py](../docker/klipper/flow_calibration.py) reads the strain
gauge in the head and compares the pressure right after each change of speed with the settled one.

## ACE

See [ace/README.md](../ace/README.md) for the two ways and why this one.

**How many boxes** there are finds [ace_watch.py](../docker/klipper/ace_watch.py). A line exists for a moment also when no box is
behind it, so only an answer counts. On the printer, the box closer to it is the first one, and its
place in the USB tree is kept, so that the second does not take over its line while the first is away.

**ACE 2 Pro:** both generations have their own lines, so that nobody ever sends one the language of the
other. `ace_watch.py` writes `2 ace2` instead of `2` to `/run/k3m/ace-count`, and Klipper restarts with
the driver's other protocol. One or two boxes share the line. The driver's own handling of it waits until all boxes that it
expects are there, and starts over with all of them when one is missing.
[virtual-port.patch](../ace/virtual-port.patch) lets it go on with one, and looks for the other every 10 seconds.

## Pinned versions

All in [versions.env](../versions.env): Git commits and image digests. Python
packages are pinned in `docker/*/constraints.txt`. Klipper and the ACE driver are the
pair that the Rinkhals app "Klipper (vanilla)" ships for the K3M.

Debian packages (`socat`, `tini` and the like) come from the Debian release of the
pinned image, in the version that is current when you build.

## Tests

The simulated printer is a container with BusyBox `ash`, Rinkhals' `tools.sh`, the
real app, SSH with Rinkhals' default password, a stand-in for `gklib`, a simulated ACE, and
two Klipper MCUs built for Linux. Those have stand-ins for the parts a Kobra has: temperature sensors that
follow the heater, endstops, motor drivers and the strain gauge.

What this cannot show: timing of the real MCU, anything about Anycubic's MCU
firmware, electrical or mechanical behaviour, the printer's CPU load and its kernel.
