// The Kobra 3 Max or the V2 around its two MCUs, as far as its firmware can see it.
//
// Pins, driver addresses and distances are those of Anycubic's printer.cfg, and the same in both. The
// models are simple, but they react to what the firmware really does with the
// pins: a motor turns by the edges on its step pin and by what was written to
// its driver, a heater warms while its pin is high.
//
// Not modelled: torque, friction, vibration, electrical faults.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "devices.h"
#include "world.h"

static const struct model models[] = {
    {
        .name = "K3M", .world_size = sizeof(struct world),
        .gauge = 600000, .flow_force = 10000,
        // About 60 W: 5 C/s when cold, 300 C with some reserve
        .nozzle = { .heat = 5, .loss = 0.012, .fan = 0.006 },
        .bed = { .heat = 0.6, .loss = 0.0035 },
    },
    // Where each value comes from is in docs/k3m-v2.md, "The emulated V2"
    {
        .name = "K3MV2", .world_size = sizeof(struct world_v2),
        // The firmware takes 1200 counts for a touch, not 2000. Assumed: because its gauge gives that
        // much less, so that the nozzle presses as lightly as before
        .gauge = 600000 * 1200. / 2000, .flow_force = 10000 * 1200. / 2000,
        // GoKlipper reckons with (T - 140) * expansion_factor / 80
        .nozzle_growth = 0.045 / 80,
        // With these, a calibration finds about the PID values of the firmware, and with those it gets hot
        // and stays hot as a real Kobra 3 Max does
        .nozzle = { .heat = 5.43, .loss = 0.0069, .fan = 0.0035, .delay = 1.2, .lag = 2 },
        .bed = { .heat = 0.319, .loss = 0.0013, .delay = 3.5, .lag = 4 },
        .knife = 471.2,
    },
};
const struct model *model = models;

const struct model *
model_named(const char *name)
{
    for (int i = 0; i < sizeof(models) / sizeof(models[0]); i++)
        if (!strcmp(models[i].name, name))
            return &models[i];
    return NULL;
}

double
wall_time(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

/****************************************************************
 * TMC2209 stepper drivers, registers over a one-wire UART
 ****************************************************************/

enum { TMC_GCONF = 0x00, TMC_IFCNT = 0x02, TMC_IOIN = 0x06, TMC_SGTHRS = 0x40,
       TMC_SG_RESULT = 0x41, TMC_CHOPCONF = 0x6c, TMC_DRV_STATUS = 0x6f };

struct driver {
    int uart_address, step_pin, dir_pin, enable_pin, diag_pin;
    int axis;
    int forward;            // level of the dir pin that moves to larger positions
    double rotation_distance;
    uint32_t regs[128];
    int step_level, dir_level, disabled;
    uint64_t stall_until;
};

struct tmc_uart {
    int pin;
    uint64_t changed;       // when the line got its level
    uint64_t done;          // up to here it has been turned into bits
    uint64_t bit_time;
    uint64_t start;         // of a message
    int span;               // bits from there to the last change of the line
    double reply_bit;       // the bit time for replies
    int edges;              // seen since then, while the bit time is not known
    int level;
    int bits;               // position in the current byte, 0 = waiting for a start bit
    uint8_t cur, msg[8];
    int msg_len;
    uint8_t reply[8];
    uint64_t reply_at;      // 0 = no reply
};

/****************************************************************
 * CS1237: 24 bit ADC on the strain gauge of the hotend
 ****************************************************************/

struct strain_gauge {
    int data_pin, clock_pin;
    int clocks;             // of the current conversation
    int data_level;
    int32_t value;
    uint8_t config;
    uint64_t next_ready;    // a value is ready from here on
    uint64_t next_edge;     // the data line falls then
    int clock_level;
};

/****************************************************************
 * LIS2DW12: accelerometer on a software SPI
 ****************************************************************/

struct accel {
    int cs, sclk, mosi, miso;
    int cs_level, clk_level, mosi_level, bit, out_level;
    uint8_t in, out, addr;
    int is_read, have_addr;
    uint8_t regs[64];
    uint64_t fifo_start;
    uint32_t fifo_taken;
};

// Changes of a heater that have not reached its sensor yet
#define LATE_CHANGES 4096
struct late {
    struct { uint64_t at; int on; } change[LATE_CHANGES];
    uint32_t first, next;
    int on;                 // what has
    double around;          // the temperature that the sensor follows, 0: not known yet
};

struct board {
    int is_nozzle;
    double freq;
    int level[NUM_PINS], out[NUM_PINS];
    struct driver drivers[4];
    int num_drivers;
    struct tmc_uart uart;
    struct strain_gauge gauge;
    struct accel accel;
    uint64_t last_heat, last_flow, fan_since[NUM_PINS];
    double duty_sum[NUM_PINS];
    uint64_t duty_from;
    struct late late;
    // printed path
    double path_x, path_y, path_z, path_e;
};

static uint8_t
crc8(const uint8_t *data, int len)
{
    uint8_t crc = 0;
    for (int i = 0; i < len; i++) {
        uint8_t b = data[i];
        for (int j = 0; j < 8; j++, b >>= 1)
            crc = ((crc >> 7) ^ (b & 1)) ? (crc << 1) ^ 0x07 : crc << 1;
    }
    return crc;
}

static uint32_t
driver_read(struct driver *d, uint64_t now, int reg)
{
    switch (reg) {
    case TMC_IOIN:
        return 0x21u << 24 | (d->disabled ? 1 : 0);
    case TMC_SG_RESULT:
        return now < d->stall_until ? 0 : 300;
    case TMC_DRV_STATUS:
        return 1u << 31 | (d->regs[0x10] >> 8 & 0x1f) << 16; // standstill, IRUN
    default:
        return d->regs[reg];
    }
}

static void
uart_message(struct board *b, uint64_t now)
{
    struct tmc_uart *u = &b->uart;
    uint8_t *m = u->msg;
    int is_write = m[2] & 0x80, reg = m[2] & 0x7f, len = is_write ? 8 : 4;
    if (u->msg_len < 4 || u->msg_len < len)
        return;
    u->msg_len = 0;
    if ((m[0] & 0x0f) != 5 || crc8(m, len - 1) != m[len - 1]) {
        fprintf(stderr, "emulator: a motor driver cannot read %02x %02x %02x %02x (bit %.1f us)\n",
                m[0], m[1], m[2], m[3], u->bit_time / b->freq * 1e6);
        return;
    }
    for (int i = 0; i < b->num_drivers; i++) {
        struct driver *d = &b->drivers[i];
        if (d->uart_address != m[1])
            continue;
        if (is_write) {
            d->regs[reg] = (uint32_t)m[3] << 24 | m[4] << 16 | m[5] << 8 | m[6];
            d->regs[TMC_IFCNT] = (d->regs[TMC_IFCNT] + 1) & 0xff;
        } else {
            uint32_t v = driver_read(d, now, reg);
            uint8_t r[8] = { 0x05, 0xff, reg, v >> 24, v >> 16, v >> 8, v };
            r[7] = crc8(r, 7);
            memcpy(u->reply, r, 8);
            // While motors run, edges come some microseconds late. Four bits are enough
            // to read a message, but the reply is 80 bits long: measure the whole message
            u->reply_bit = (double)(u->changed - u->start) / u->span;
            // 8 bits after the middle of the stop bit, where a driver has read it. The
            // firmware reads the reply in step with its request, so half a bit counts:
            // without it, it would look exactly when the line changes
            u->reply_at = u->changed + (47.5 - u->span) * u->reply_bit;
        }
    }
}

// The line had one level for some time: turn that into bits
static void
uart_flush(struct board *b, uint64_t now)
{
    struct tmc_uart *u = &b->uart;
    if (!u->msg_len && !u->bits)
        return;
    int n = (now - u->done + u->bit_time / 2) / u->bit_time;
    int pause = now - u->changed > 40 * u->bit_time;
    if (n > 10)
        n = 10; // at most a byte can end in a pause
    u->done += n * u->bit_time;
    while (n--) {
        if (!u->bits) {
            if (!u->level) // start bit
                u->bits = 1, u->cur = 0;
        } else if (u->bits <= 8) {
            u->cur |= u->level << (u->bits - 1);
            u->bits++;
        } else {
            u->bits = 0;
            if (u->level) { // stop bit
                u->msg[u->msg_len++] = u->cur;
                uart_message(b, now);
                if (u->msg_len >= 8)
                    u->msg_len = 0;
            } else {
                u->msg_len = 0;
            }
        }
    }
    if (pause)
        u->msg_len = u->bits = 0;
}

// A message begins with 0 1 0 1 0: the first four of these bits tell the bit time
static void
uart_sync(struct board *b, uint64_t now, int level)
{
    struct tmc_uart *u = &b->uart;
    if (!level && (!u->edges || now - u->start > b->freq / 2000)) {
        u->start = now;
        u->edges = 1;
    } else if (u->edges && ++u->edges == 5) {
        u->bit_time = (now - u->start) / 4;
        u->span = 4;
        u->bits = 4;
        u->cur = 5;
        u->edges = 0;
    }
}

static void
uart_pin_changed(struct board *b, uint64_t now, int out, int level)
{
    struct tmc_uart *u = &b->uart;
    if (!out)
        level = 1;
    if (level == u->level)
        return;
    if (u->bit_time)
        u->span += (now - u->changed + u->bit_time / 2) / u->bit_time;
    uart_flush(b, now);
    if (!u->msg_len && !u->bits)
        uart_sync(b, now, level);
    u->level = level;
    u->changed = u->done = now;
    if (!level)
        u->reply_at = 0;
}

static int
uart_read(struct board *b, uint64_t now)
{
    struct tmc_uart *u = &b->uart;
    if (!u->reply_at)
        uart_flush(b, now);
    if (!u->reply_at || now < u->reply_at)
        return 1;
    uint64_t bit = (now - u->reply_at) / u->reply_bit;
    if (bit >= 80)
        return 1;
    int pos = bit % 10;
    return pos == 0 ? 0 : pos == 9 ? 1 : u->reply[bit / 10] >> (pos - 1) & 1;
}

/****************************************************************
 * Mechanics
 ****************************************************************/

// Height of the bed's surface: warped a little, as they are
static double
bed_height(double x, double y)
{
    double u = (x - 210) / 210, v = (y - 210) / 210;
    return 0.12 * u * u - 0.08 * v * v + 0.05 * u * v;
}

static void
update_strain(void)
{
    double x = world->axis[AX_X].pos, y = world->axis[AX_Y].pos;
    double press = 0;
    if (x > -5 && x < 425 && y > -5 && y < 425)
        press = bed_height(x, y) - world->axis[AX_Z].pos
                + model->nozzle_growth * (world->nozzle.temp - 25);
    world->strain = press > 0 ? press : 0;
    if (world->strain > world->max_strain)
        world->max_strain = world->strain;
}

// What the extruder pushes in does not leave the nozzle at once: it is pressed together
// first, and flows the faster the higher the pressure is. That is what pressure advance
// makes up for, and with the right value the flow follows the extruder without delay.
static void
update_pressure(struct board *b, uint64_t now)
{
    double dt = (now - b->last_flow) / b->freq;
    b->last_flow = now;
    world->pressure *= exp(-dt / world->softness);
}

// The head presses the knife against the end of its axis. Homing is right to some hundredths of a
// millimeter, so a little less is enough. To cut again, the knife has to come out first
static void
update_knife(void)
{
    struct world_v2 *w = (struct world_v2 *)world;
    double in = world->axis[AX_X].pos - (model->knife - 0.1);
    if (!w->knife && in >= 0) {
        w->knife = 1;
        w->cuts++;
    } else if (w->knife && in < -1) {
        w->knife = 0;
    }
}

static void
driver_step(struct board *b, uint64_t now, struct driver *d)
{
    struct axis *a = &world->axis[d->axis];
    if (d->disabled)
        return;
    int mres = d->regs[TMC_CHOPCONF] >> 24 & 0x0f;
    double dist = d->rotation_distance / (200 * 256) * (1 << (mres > 8 ? 8 : mres));
    if (d->dir_level != d->forward)
        dist = -dist;
    a->steps++;
    double pos = a->pos + dist;
    if (pos < a->min || pos > a->max) {
        // Against the end: the motor slips and StallGuard sees it
        a->lost += fabs(dist);
        if (d->regs[TMC_SGTHRS] & 0xff)
            d->stall_until = now + b->freq * 0.02;
        return;
    }
    a->pos = pos;
    if (d->axis == AX_Z)
        update_strain();
    if (d->axis == AX_X && model->knife)
        update_knife();
    if (d->axis == AX_E && world->filament && world->nozzle.temp > 150) {
        update_pressure(b, now);
        world->pressure = fmax(0, world->pressure + dist);
    }
}

/****************************************************************
 * Strain gauge and accelerometer
 ****************************************************************/

#define GAUGE_RATE 1280 // speed bits of register 0x3c

static void
gauge_clock(struct board *b, uint64_t now, int level)
{
    struct strain_gauge *g = &b->gauge;
    if (level == g->clock_level)
        return;
    g->clock_level = level;
    if (!level)
        return;
    // A reader stops after 27 clocks. 46 are only used to write the register.
    if (g->clocks >= 27 && now >= g->next_ready)
        g->clocks = 0;
    if (!g->clocks) {
        update_strain();
        // Pressing makes the value fall, by an amount that the firmware's
        // thresholds are made for. A few counts of noise on top. The value at
        // rest has to stay below about 100000: the firmware starts its filters
        // from 0 and takes a larger step for a touch. A flow pushes the nozzle down,
        // the bed pushes it up.
        update_pressure(b, now);
        double v = 20000 - model->gauge * world->strain + (rand() % 121 - 60)
                   + world->flow_force * world->pressure / world->softness;
        g->value = v < -8300000 ? -8300000 : v;
    }
    g->clocks++;
    if (g->clocks <= 24)
        g->data_level = g->value >> (24 - g->clocks) & 1;
    else
        g->data_level = 1;
    if (g->clocks == 27)
        g->next_ready = g->next_edge = now + b->freq / GAUGE_RATE;
    if (g->clocks >= 46)
        g->clocks = 0;
}

static int
gauge_read(struct board *b, uint64_t now)
{
    struct strain_gauge *g = &b->gauge;
    if (g->clocks >= 27 && now >= g->next_ready)
        g->clocks = 0;
    if (!g->clocks)
        return now < g->next_ready;
    return g->data_level;
}

static uint8_t
accel_register(struct board *b, uint64_t now, uint8_t addr)
{
    struct accel *a = &b->accel;
    uint32_t have = (now - a->fifo_start) / b->freq * 1600 - a->fifo_taken;
    int16_t g = 16384 + (rand() % 65 - 32) * 4, n = (rand() % 65 - 32) * 4;
    switch (addr) {
    case 0x0f: return 0x44;                       // WHO_AM_I
    case 0x28: case 0x2a: return n;               // X and Y
    case 0x29: case 0x2b: return n >> 8;
    case 0x2c: return g;                          // Z: 1 g
    case 0x2d: a->fifo_taken++; return g >> 8;
    case 0x2f: return have > 32 ? 32 : have;      // FIFO_SAMPLES
    default: return a->regs[addr & 0x3f];
    }
}

static void
accel_pin_changed(struct board *b, uint64_t now, int pin, int level)
{
    struct accel *a = &b->accel;
    if (pin == a->cs) {
        if (level != a->cs_level) {
            a->cs_level = level;
            a->bit = a->have_addr = 0;
            a->in = a->out = 0;
        }
    } else if (pin == a->mosi) {
        a->mosi_level = level;
    } else if (pin == a->sclk && level != a->clk_level) {
        a->clk_level = level;
        if (a->cs_level)
            return;
        if (!level) {
            a->out_level = a->out >> 7;
            a->out <<= 1;
            return;
        }
        a->in = a->in << 1 | a->mosi_level;
        if (++a->bit < 8)
            return;
        a->bit = 0;
        if (!a->have_addr) {
            a->have_addr = 1;
            a->is_read = a->in >> 7;
            a->addr = a->in & 0x3f;
        } else if (!a->is_read) {
            if (a->addr == 0x2e)
                a->fifo_start = now, a->fifo_taken = 0;
            a->regs[a->addr++ & 0x3f] = a->in;
        }
        if (a->is_read)
            a->out = accel_register(b, now, a->addr++);
    }
}

/****************************************************************
 * Heat
 ****************************************************************/

static double
steinhart_ohms(const double t[3], const double r[3], double temp)
{
    double it[3], l[3];
    for (int i = 0; i < 3; i++)
        it[i] = 1 / (t[i] + 273.15), l[i] = log(r[i]);
    double c3 = ((it[0] - it[1]) - (it[0] - it[2]) * (l[0] - l[1]) / (l[0] - l[2]))
        / ((pow(l[0], 3) - pow(l[1], 3))
           - (pow(l[0], 3) - pow(l[2], 3)) * (l[0] - l[1]) / (l[0] - l[2]));
    double c2 = ((it[0] - it[1]) - c3 * (pow(l[0], 3) - pow(l[1], 3))) / (l[0] - l[1]);
    double c1 = it[0] - c2 * l[0] - c3 * pow(l[0], 3);
    double lo = log(1), hi = log(1e8), want = 1 / (temp + 273.15);
    for (int i = 0; i < 60; i++) {
        double m = (lo + hi) / 2;
        if (c1 + c2 * m + c3 * m * m * m < want)
            lo = m;
        else
            hi = m;
    }
    return exp(lo);
}

// The nozzle's thermistor, from Klipper's table for the K3M
static double
nozzle_ohms(double temp)
{
    static const double table[][2] = {
        {0, 947500}, {10, 559700}, {20, 340700}, {25, 268600}, {30, 213100},
        {40, 136800}, {50, 89800}, {60, 60250}, {70, 41230}, {80, 28750},
#include "thermistor.inc"
    };
    int n = sizeof(table) / sizeof(table[0]), i = 0;
    while (i < n - 2 && temp > table[i + 1][0])
        i++;
    // log R over 1/T is nearly straight
    double x0 = 1 / (table[i][0] + 273.15), x1 = 1 / (table[i + 1][0] + 273.15);
    double f = (1 / (temp + 273.15) - x0) / (x1 - x0);
    return exp(log(table[i][1]) + f * (log(table[i + 1][1]) - log(table[i][1])));
}

static void
warm(double *temp, int on, double dt, double rate, double loss)
{
    // Exact for a constant input, so it stays stable after a long pause
    double end = 25 + (on ? rate / loss : 0);
    *temp = end + (*temp - end) * exp(-loss * dt);
}

static void
update_heater(struct board *b, uint64_t now, struct heater *h, const struct heating *m)
{
    double dt = (now - b->last_heat) / b->freq;
    double loss = m->loss + m->fan * world->part_fan;
    if (!m->delay) {
        warm(&h->temp, h->on, dt, m->heat, loss);
    } else {
        // The heat needs some time to get to the sensor, and the sensor needs some to follow
        struct late *l = &b->late;
        uint64_t from = b->last_heat, late = m->delay * b->freq;
        if (!l->around)
            l->around = h->temp;
        for (; l->first != l->next; l->first++) {
            uint64_t at = l->change[l->first % LATE_CHANGES].at + late;
            if (at > now)
                break;
            warm(&l->around, l->on, (at - from) / b->freq, m->heat, loss);
            from = at;
            l->on = l->change[l->first % LATE_CHANGES].on;
        }
        warm(&l->around, l->on, (now - from) / b->freq, m->heat, loss);
        h->temp += (l->around - h->temp) * (1 - exp(-dt / m->lag));
    }
    h->duty += (h->on - h->duty) * (1 - exp(-dt / 0.5));
    if (h->on)
        h->last_on = wall_time();
}

static void
update_heat(struct board *b, uint64_t now)
{
    if (b->is_nozzle)
        update_heater(b, now, &world->nozzle, &model->nozzle);
    else
        update_heater(b, now, &world->bed, &model->bed);
    b->last_heat = now;
}

static void
switch_heater(struct board *b, uint64_t now, struct heater *h, int on)
{
    struct late *l = &b->late;
    update_heat(b, now);
    if (on != h->on && (b->is_nozzle ? model->nozzle : model->bed).delay) {
        if (l->next - l->first == LATE_CHANGES) // no room: the oldest one a little early
            l->on = l->change[l->first++ % LATE_CHANGES].on;
        l->change[l->next % LATE_CHANGES].at = now;
        l->change[l->next++ % LATE_CHANGES].on = on;
    }
    h->on = on;
}

/****************************************************************
 * Interface to the MCU
 ****************************************************************/

struct board *
board_new(int is_nozzle, uint32_t clock_freq)
{
    struct board *b = calloc(1, sizeof(*b));
    b->is_nozzle = is_nozzle;
    b->freq = clock_freq;
    board_power_on(b);
    return b;
}

void
board_power_on(struct board *b)
{
    int is_nozzle = b->is_nozzle;
    double freq = b->freq;
    memset(b, 0, sizeof(*b));
    b->is_nozzle = is_nozzle;
    b->freq = freq;
    static const struct driver main_drivers[] = {
        { 3, PIN('A', 5), PIN('A', 4), PIN('C', 3), PIN('A', 6), AX_X, 1, 32 },
        { 1, PIN('C', 4), PIN('A', 7), PIN('C', 3), PIN('C', 5), AX_Y, 1, 48 },
        { 0, PIN('C', 8), PIN('C', 7), PIN('C', 3), PIN('B', 5), AX_Y1, 1, 48 },
        { 2, PIN('C', 9), PIN('B', 1), PIN('C', 3), -1, AX_Z, 1, 8 },
    };
    static const struct driver nozzle_drivers[] = {
        { 0, PIN('A', 12), PIN('A', 11), PIN('C', 13), -1, AX_E, 0, 4.604715 },
    };
    b->num_drivers = is_nozzle ? 1 : 4;
    memcpy(b->drivers, is_nozzle ? nozzle_drivers : main_drivers
           , b->num_drivers * sizeof(struct driver));
    for (int i = 0; i < b->num_drivers; i++) {
        b->drivers[i].disabled = 1;
        b->drivers[i].regs[TMC_CHOPCONF] = 0x10000053;
        b->drivers[i].regs[TMC_GCONF] = 0x101;
    }
    b->uart.pin = PIN('A', 3);
    b->uart.level = 1;
    b->gauge = (struct strain_gauge){
        is_nozzle ? PIN('A', 6) : -1, is_nozzle ? PIN('A', 5) : -1 };
    b->accel = is_nozzle
        ? (struct accel){ PIN('B', 12), PIN('B', 13), PIN('B', 15), PIN('B', 14) }
        : (struct accel){ PIN('A', 15), PIN('C', 10), PIN('C', 12), PIN('C', 11) };
    b->accel.cs_level = 1;
    for (int i = 0; i < NUM_PINS; i++)
        b->level[i] = -1;
}

static struct heater *
heater_of(struct board *b, int pin)
{
    if (b->is_nozzle)
        return pin == PIN('B', 8) ? &world->nozzle : NULL;
    return pin == PIN('A', 0) ? &world->bed : NULL;
}

static double *
fan_of(struct board *b, int pin)
{
    if (b->is_nozzle)
        return pin == PIN('B', 6) ? &world->part_fan
            : pin == PIN('B', 9) ? &world->nozzle_fan : NULL;
    return pin == PIN('B', 0) ? &world->board_fan : NULL;
}

void
board_pin_changed(struct board *b, uint64_t now, int pin, int out, int level)
{
    if (b->level[pin] == level && b->out[pin] == out)
        return;
    int was = b->out[pin] ? b->level[pin] : 0;
    b->level[pin] = level;
    b->out[pin] = out;
    if (pin == b->uart.pin) {
        uart_pin_changed(b, now, out, level);
        return;
    }
    for (int i = 0; i < b->num_drivers; i++) {
        struct driver *d = &b->drivers[i];
        if (pin == d->enable_pin) {
            // Low switches the motor on. A pin that is not driven leaves it off.
            d->disabled = !out || level;
            world->axis[d->axis].enabled = !d->disabled;
        }
        if (!out)
            continue;
        if (pin == d->dir_pin)
            d->dir_level = level;
        if (pin == d->step_pin && level != d->step_level) {
            d->step_level = level;
            if (level || d->regs[TMC_CHOPCONF] >> 29 & 1) // rising, or both edges
                driver_step(b, now, d);
        }
    }
    struct heater *h = heater_of(b, pin);
    if (h)
        switch_heater(b, now, h, out && level);
    if (fan_of(b, pin)) {
        b->duty_sum[pin] += was * (double)(now - b->fan_since[pin]);
        b->fan_since[pin] = now;
    }
    if (pin == b->gauge.clock_pin && out)
        gauge_clock(b, now, level);
    if (out)
        accel_pin_changed(b, now, pin, level);
    if (b->is_nozzle && pin == PIN('A', 7))
        world->probe_wire = out && level;
}

int
board_read_pin(struct board *b, uint64_t now, int pin)
{
    if (b->out[pin])
        return b->level[pin];
    if (pin == b->uart.pin)
        return uart_read(b, now);
    if (pin == b->gauge.data_pin)
        return gauge_read(b, now);
    if (pin == b->accel.miso)
        return b->accel.out_level;
    for (int i = 0; i < b->num_drivers; i++)
        if (pin == b->drivers[i].diag_pin)
            return now < b->drivers[i].stall_until;
    if (!b->is_nozzle && pin == PIN('B', 15))
        return world->probe_wire;
    if (b->is_nozzle && pin == PIN('B', 0))
        return !world->filament;
    if (b->is_nozzle && pin == PIN('A', 1))
        // Encoder wheel, only turns with filament. High when there is none
        return !world->filament || (int64_t)floor(world->axis[AX_E].pos / 0.93266) & 1;
    if (b->is_nozzle && pin == PIN('B', 1) && model->knife)
        return ((struct world_v2 *)world)->knife;
    return b->level[pin] == 1;
}

int
board_read_adc(struct board *b, uint64_t now, int pin)
{
    double ohms, noise = (rand() % 5 - 2) * 0.3;
    update_heat(b, now);
    if (b->is_nozzle && pin == PIN('A', 0)) {
        ohms = nozzle_ohms(world->nozzle.temp);
    } else if (!b->is_nozzle && pin == PIN('C', 0)) {
        static const double t[3] = { 25, 150, 250 }, r[3] = { 100000, 1770, 230 };
        ohms = steinhart_ohms(t, r, world->bed.temp);
    } else if (!b->is_nozzle && pin == PIN('C', 1)) {
        return 2048; // supply voltage of the bed
    } else if (!b->is_nozzle && pin == PIN('A', 1)) {
        return world->bed.on ? 1200 : 30; // current of the bed
    } else {
        return 0;
    }
    double v = 4095 * ohms / (ohms + 4700) + noise + 0.5;
    return v < 0 ? 0 : v > 4095 ? 4095 : v;
}

// Only the strain gauge: its data line falls when a value is ready. If nobody
// reads the value, the line goes up for a moment and falls with the next one.
uint64_t
board_next_edge(struct board *b)
{
    return b->is_nozzle ? b->gauge.next_edge : UINT64_MAX;
}

// The edge is over. Returns whether the MCU can have seen it.
int
board_pass_edge(struct board *b, uint64_t now)
{
    struct strain_gauge *g = &b->gauge;
    uint64_t period = b->freq / GAUGE_RATE;
    g->next_edge += ((now - g->next_edge) / period + 1) * period;
    return !b->out[g->data_pin] && (!g->clocks || g->clocks >= 27);
}

// Append to the printed path when the head has moved
static void
update_path(struct board *b)
{
    double x = world->axis[AX_X].pos, y = world->axis[AX_Y].pos;
    double z = world->axis[AX_Z].pos, e = world->axis[AX_E].pos;
    double d = fabs(x - b->path_x) + fabs(y - b->path_y) + fabs(z - b->path_z);
    if (d < 0.4)
        return;
    int prints = e > b->path_e + 1e-3 && world->nozzle.temp > 150 && world->filament;
    struct path_point p = { x, y, z, prints ? 1 + world->color : 0 };
    uint32_t head = __atomic_load_n(&world->path_head, __ATOMIC_RELAXED);
    struct path_point *last = &world->path[(head - 1) % PATH_POINTS];
    // While travelling only the last point counts
    if (!prints && head && !last->color && z == last->z)
        head--;
    world->path[head % PATH_POINTS] = p;
    __atomic_store_n(&world->path_head, head + 1, __ATOMIC_RELEASE);
    b->path_x = x, b->path_y = y, b->path_z = z;
    b->path_e = e > b->path_e || !prints ? e : b->path_e;
}

void
board_tick(struct board *b, uint64_t now)
{
    if (now - b->last_heat > b->freq / 200)
        update_heat(b, now);
    for (int i = 0; i < b->num_drivers; i++)
        world->axis[b->drivers[i].axis].stalled = now < b->drivers[i].stall_until;
    if (now - b->duty_from > b->freq / 5) {
        for (int pin = 0; pin < NUM_PINS; pin++) {
            double *fan = fan_of(b, pin);
            if (!fan)
                continue;
            if (b->out[pin] && b->level[pin])
                b->duty_sum[pin] += now - b->fan_since[pin];
            b->fan_since[pin] = now;
            *fan = b->duty_sum[pin] / (now - b->duty_from);
            b->duty_sum[pin] = 0;
        }
        b->duty_from = now;
    }
    if (!b->is_nozzle)
        update_path(b);
}
