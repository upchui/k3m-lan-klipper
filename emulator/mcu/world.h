// The printer outside its MCUs: motors, heaters, sensors, filament.
//
// Both emulated MCUs work on one struct world. It lies in a shared memory file,
// where the viewer reads it and can change what a hand could change.
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#ifndef WORLD_H
#define WORLD_H

#include <stdint.h>

#define WORLD_MAGIC 0x4d334b05 // change it with the layout, viewer/world.py checks it
#define PATH_POINTS (1 << 19)

enum { AX_X, AX_Y, AX_Y1, AX_Z, AX_E, NUM_AXES };

struct axis {
    double pos;          // mm, where the carriage really is
    double min, max;     // mm, mechanical ends
    double lost;         // mm that the motor turned against an end
    int64_t steps;       // edges the driver acted on
    int32_t enabled, stalled;
};

struct heater {
    double temp;         // of the heater block or bed, C
    double duty;         // smoothed, 0..1
    double last_on;      // CLOCK_MONOTONIC, s
    int32_t on;          // the pin, right now
    int32_t pad;
};

// color: 0 when it only travelled here, else 1 + 0xRRGGBB, which a float can hold
struct path_point { float x, y, z, color; };

struct mcu_state {
    double time, lag, load; // s of MCU time, s behind the clock, share of time not idle
    uint32_t resets, running;
    uint32_t rx_bytes, tx_bytes;
};

struct world {
    uint32_t magic, size;
    struct axis axis[NUM_AXES];
    struct heater bed, nozzle;
    double part_fan, nozzle_fan, board_fan; // 0..1
    double strain;       // mm that the nozzle is pressed into the bed
    double max_strain;   // the worst since power on
    double pressure;     // in the nozzle, as mm of filament that are pushed together there
    double softness;     // s, how much of it a flow of 1 mm/s needs: the right pressure advance
    double flow_force;   // counts of the strain gauge for this flow
    int32_t probe_wire;  // nozzle MCU PA7 -> main MCU PB15
    int32_t filament;    // written by the ACE and the viewer: is some in the head
    double fed;          // mm that the ACE has pushed, for its model
    struct mcu_state mcu[2];
    uint32_t path_head;  // number of points ever written
    uint32_t color;      // of the filament in the head, 0xRRGGBB, written by the ACE
    struct path_point path[PATH_POINTS];
};

// The Kobra 3 Max V2 has more, behind the same in the same file
struct world_v2 {
    struct world common;
    uint32_t cuts;       // how often the filament was cut
    int32_t knife;       // is pressed in, right now
};

extern struct world *world;

#endif
