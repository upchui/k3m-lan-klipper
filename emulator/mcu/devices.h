// What is soldered or plugged to the pins of an MCU, see devices.c
#ifndef DEVICES_H
#define DEVICES_H

#include <stdint.h>

#define PIN(port, num) (((port) - 'A') * 16 + (num))
#define NUM_PINS (7 * 16)

struct board;

// A heater: C/s when it is cold, the share of the difference to the room that it loses per s, and more by the part
// fan. The heat reaches the sensor after "delay" s, and the sensor follows with a time constant of "lag" s
struct heating {
    double heat, loss, fan, delay, lag;
};

// What is not the same in the two printers, see devices.c
struct model {
    const char *name;
    unsigned int world_size;
    double gauge;                   // counts of the strain gauge for 1 mm that the nozzle is pressed into the bed
    double flow_force;              // counts for a flow of 1 mm/s, see world.h
    double nozzle_growth;           // mm that the nozzle gets longer with each C
    struct heating nozzle, bed;
    double knife;                   // X where the filament is cut. 0: not emulated
};
extern const struct model *model;
const struct model *model_named(const char *name);

struct board *board_new(int is_nozzle, uint32_t clock_freq);
void board_power_on(struct board *b);
// The MCU drives a pin (out: 1) or only listens (out: 0, level: its pull-up)
void board_pin_changed(struct board *b, uint64_t now, int pin, int out, int level);
int board_read_pin(struct board *b, uint64_t now, int pin);
int board_read_adc(struct board *b, uint64_t now, int pin);
// Called about every millisecond of MCU time
void board_tick(struct board *b, uint64_t now);
// Next time a device pulls PA6 low by itself, UINT64_MAX for never
uint64_t board_next_edge(struct board *b);
int board_pass_edge(struct board *b, uint64_t now);

double wall_time(void);

#endif
