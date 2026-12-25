// What is soldered or plugged to the pins of an MCU, see devices.c
#ifndef DEVICES_H
#define DEVICES_H

#include <stdint.h>

#define PIN(port, num) (((port) - 'A') * 16 + (num))
#define NUM_PINS (7 * 16)

struct board;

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
