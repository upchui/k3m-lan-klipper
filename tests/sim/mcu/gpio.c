// Simulated pins for tests: replaces src/linux/gpio.c and src/linux/analog.c.
//
// Pins exist in memory only and carry the STM32-style names that the Kobra
// configs use. A crude model behind them makes a printer config usable:
//   SIM_HEATER=<heater pin>:<sensor pin>   one heater with a thermistor
//   SIM_AXES=<step>:<dir>:<level>:<endstop>:<steps>,...
//       the endstop triggers after <steps> steps with the dir pin at <level>
//   SIM_STATE=<file>                       heater state for the test scripts
//
// This proves nothing about the real boards.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <fcntl.h> // open
#include <math.h> // exp
#include <stdio.h> // snprintf
#include <stdlib.h> // getenv
#include <string.h> // strtok_r
#include <sys/mman.h> // mmap
#include <time.h> // clock_gettime
#include <unistd.h> // ftruncate
#include "command.h" // shutdown
#include "gpio.h" // gpio_out_write
#include "sched.h" // DECL_SHUTDOWN

#define PORT_PINS 16
#define NUM_PINS (7 * PORT_PINS)

// Same names and numbers as the Kobra firmware's dictionary
DECL_ENUMERATION_RANGE("pin", "PA0", 0 * PORT_PINS, PORT_PINS);
DECL_ENUMERATION_RANGE("pin", "PB0", 1 * PORT_PINS, PORT_PINS);
DECL_ENUMERATION_RANGE("pin", "PC0", 2 * PORT_PINS, PORT_PINS);
DECL_ENUMERATION_RANGE("pin", "PD0", 3 * PORT_PINS, PORT_PINS);
DECL_ENUMERATION_RANGE("pin", "PE0", 4 * PORT_PINS, PORT_PINS);
DECL_ENUMERATION_RANGE("pin", "PF0", 5 * PORT_PINS, PORT_PINS);
DECL_ENUMERATION_RANGE("pin", "PG0", 6 * PORT_PINS, PORT_PINS);

DECL_CONSTANT("ADC_MAX", 4095);
// The values that Anycubic's MCU firmware v1.4.41 reports. They make Klipper pace
// and window its messages the way it does on the real serial line.
DECL_CONSTANT("SERIAL_BAUD", 576000);
DECL_CONSTANT("RECEIVE_WINDOW", 4096);

struct axis {
    struct gpio_line *dir;
    uint8_t level;
    int32_t pos;
};
struct gpio_line {
    uint8_t state, is_heater;
    struct axis *step_of, *endstop_of;
};
static struct gpio_line lines[NUM_PINS];
static struct axis axes[4];

// Heater model: 25C ambient, 1 C/s at full power, 300s time constant
#define AMBIENT 25.
static double heat_temp = AMBIENT, heat_time, last_on_time;
static struct gpio_line *heater;
static int sensor_pin = -1;
static char *state_map;
static uint8_t is_setup, shut_down;

static double
now(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static void
write_state(void)
{
    if (state_map)
        snprintf(state_map, 128, "heater=%d temp=%.1f last_on=%.3f shutdown=%d\n"
                 , heater ? heater->state : 0, heat_temp, last_on_time
                 , shut_down);
}

static void
update_heat(void)
{
    double t = now(), dt = t - heat_time;
    heat_time = t;
    if (heater && heater->state) {
        heat_temp += dt;
        last_on_time = t;
    }
    heat_temp += (AMBIENT - heat_temp) * (dt / 300.);
}

static int
parse_pin(const char *s)
{
    if (!s || s[0] != 'P' || s[1] < 'A' || s[1] > 'G')
        return -1;
    int num = atoi(&s[2]);
    return num < 0 || num >= PORT_PINS ? -1 : (s[1] - 'A') * PORT_PINS + num;
}

static void
sim_setup(void)
{
    if (is_setup)
        return;
    is_setup = 1;
    heat_time = last_on_time = now();
    char buf[256], *save, *save2;
    char *env = getenv("SIM_HEATER");
    if (env) {
        snprintf(buf, sizeof(buf), "%s", env);
        int pin = parse_pin(strtok_r(buf, ":", &save));
        sensor_pin = parse_pin(strtok_r(NULL, ":", &save));
        if (pin >= 0) {
            heater = &lines[pin];
            heater->is_heater = 1;
        }
    }
    env = getenv("SIM_AXES");
    if (env) {
        snprintf(buf, sizeof(buf), "%s", env);
        int i = 0;
        char *item = strtok_r(buf, ",", &save);
        for (; item && i < 4; item = strtok_r(NULL, ",", &save), i++) {
            int step = parse_pin(strtok_r(item, ":", &save2));
            int dir = parse_pin(strtok_r(NULL, ":", &save2));
            char *level = strtok_r(NULL, ":", &save2);
            int endstop = parse_pin(strtok_r(NULL, ":", &save2));
            char *steps = strtok_r(NULL, ":", &save2);
            if (step < 0 || dir < 0 || endstop < 0 || !steps) {
                fprintf(stderr, "Bad SIM_AXES entry\n");
                exit(1);
            }
            axes[i] = (struct axis){ &lines[dir], atoi(level), atoi(steps) };
            lines[step].step_of = &axes[i];
            lines[endstop].endstop_of = &axes[i];
        }
    }
    env = getenv("SIM_STATE");
    int fd = env ? open(env, O_RDWR | O_CREAT | O_CLOEXEC, 0644) : -1;
    if (fd >= 0 && !ftruncate(fd, 128)) {
        void *p = mmap(NULL, 128, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        state_map = p == MAP_FAILED ? NULL : p;
    }
    write_state();
}

static struct gpio_line *
get_line(uint32_t pin)
{
    sim_setup();
    if (pin >= NUM_PINS)
        shutdown("Not a valid pin");
    return &lines[pin];
}


/****************************************************************
 * Digital pins
 ****************************************************************/

struct gpio_out
gpio_out_setup(uint32_t pin, uint8_t val)
{
    struct gpio_out g = { .line = get_line(pin) };
    gpio_out_reset(g, val);
    return g;
}

void
gpio_out_reset(struct gpio_out g, uint8_t val)
{
    gpio_out_write(g, val);
}

void
gpio_out_write(struct gpio_out g, uint8_t val)
{
    struct gpio_line *l = g.line;
    val = !!val;
    if (l->state == val)
        return;
    if (l->is_heater)
        update_heat();
    l->state = val;
    if (l->is_heater)
        write_state();
    struct axis *a = l->step_of;
    if (a)
        // Klipper steps on both edges here, so every change is one step
        a->pos += a->dir->state == a->level ? -1 : 1;
}

void
gpio_out_toggle_noirq(struct gpio_out g)
{
    gpio_out_write(g, !g.line->state);
}

void
gpio_out_toggle(struct gpio_out g)
{
    gpio_out_toggle_noirq(g);
}

struct gpio_in
gpio_in_setup(uint32_t pin, int8_t pull_up)
{
    return (struct gpio_in){ .line = get_line(pin) };
}

void
gpio_in_reset(struct gpio_in g, int8_t pull_up)
{
}

uint8_t
gpio_in_read(struct gpio_in g)
{
    struct axis *a = g.line->endstop_of;
    return a ? a->pos <= 0 : g.line->state;
}

// Runs with the other shutdown handlers, which set pins to their defaults
void
sim_shutdown(void)
{
    shut_down = 1;
    write_state();
}
DECL_SHUTDOWN(sim_shutdown);


/****************************************************************
 * Thermistors: 100k NTC, beta 3950, 4.7k pullup
 ****************************************************************/

struct gpio_adc
gpio_adc_setup(uint32_t pin)
{
    get_line(pin);
    return (struct gpio_adc){ .pin = pin };
}

uint32_t
gpio_adc_sample(struct gpio_adc g)
{
    return 0;
}

uint16_t
gpio_adc_read(struct gpio_adc g)
{
    double temp = AMBIENT;
    if ((int)g.pin == sensor_pin) {
        update_heat();
        write_state();
        temp = heat_temp;
    }
    double r = 100000. * exp(3950. * (1. / (temp + 273.15) - 1. / 298.15));
    return 4095. * r / (r + 4700.);
}

void
gpio_adc_cancel_sample(struct gpio_adc g)
{
}
