# Network limits, measured in simulation

Made by `tests/network_limits.py`. Do not edit.

A simulated print of 25 seconds runs through the complete tunnel while
`tc netem` disturbs the network. "Stops" means that Klipper shut down. Every
case ran 3 times.

What is real here: Klipper, both `socat` ends with the options that the app
uses, TCP, and the limits that Anycubic's MCU firmware v1.4.41 reports to Klipper
(a receive window of 4096 bytes, 576000 baud). What is simulated: the MCUs, the prints and
the network. **Nothing here was measured on a printer.** Take the values as an
upper limit: the real MCU and the printer's slow CPU can only make it worse.

## Delay: print with much short infill

| Round trip | Result | Klipper's message |
|---|---|---|
| 2 ms | ok |  |
| 5 ms | ok |  |
| 10 ms | ok |  |
| 20 ms | ok |  |
| 40 ms | ok |  |
| 60 ms | ok |  |
| 80 ms | ok |  |
| 100 ms | ok |  |
| 120 ms | ok |  |
| 160 ms | **stops** | MCU 'mcu' shutdown: Timer too close |

## Delay: print with long smooth walls

| Round trip | Result | Klipper's message |
|---|---|---|
| 40 ms | ok |  |
| 80 ms | ok |  |
| 120 ms | ok |  |
| 160 ms | ok |  |
| 200 ms | ok |  |

## Delay: homing X, Y and Z

| Round trip | Result | Klipper's message |
|---|---|---|
| 20 ms | ok |  |
| 60 ms | ok |  |
| 100 ms | ok |  |
| 200 ms | **stops** | Error during homing stepper_x: Communication timeout during homing |
| 300 ms | **stops** | Error during homing stepper_x: Communication timeout during homing, MCU 'mcu' shutdown: Timer too close |

## Jitter (infill)

| Round trip, standard deviation per direction | Result | Klipper's message |
|---|---|---|
| 4 ms, 1 ms | ok |  |
| 10 ms, 5 ms | ok |  |
| 20 ms, 5 ms | ok |  |
| 20 ms, 10 ms | ok |  |
| 40 ms, 10 ms | ok |  |
| 60 ms, 20 ms | ok |  |

## Random packet loss (infill, 1 ms round trip)

| Loss per direction | Result | Klipper's message |
|---|---|---|
| 0.1 % | ok |  |
| 1 % | ok |  |
| 2 % | ok |  |
| 5 % | **stops 1 of 3 times** | MCU 'mcu' shutdown: Timer too close |
| 10 % | **stops** | MCU 'mcu' shutdown: Timer too close |

## One interruption during the print (infill)

| Length | Result | Klipper's message |
|---|---|---|
| 0.1 s | ok |  |
| 0.2 s | ok |  |
| 0.3 s | **stops 1 of 3 times** | MCU 'nozzle_mcu' shutdown: Timer too close |
| 0.4 s | **stops** | MCU 'mcu' shutdown: Timer too close, MCU 'nozzle_mcu' shutdown: Timer too close |
| 0.5 s | **stops** | MCU 'mcu' shutdown: Timer too close |
| 1 s | **stops** | MCU 'mcu' shutdown: Timer too close, MCU 'nozzle_mcu' shutdown: Timer too close |
| 3 s | **stops** | MCU 'mcu' shutdown: Timer too close, MCU 'nozzle_mcu' shutdown: Timer too close |
| 5 s | **stops** | Lost communication with MCU 'mcu' |

The infill print sends 5.2 kB/s to the main MCU, the walls 2.4 kB/s.
