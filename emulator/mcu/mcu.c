// Runs the Kobra 3 Max's own MCU firmware: an STM32F103 on Unicorn, with the
// peripherals that Klipper uses, in step with the clock they share with the printer.
//
//   mcu FIRMWARE WORLD_FILE CLOCK_FILE MAIN_PORT NOZZLE_PORT
//
// Starts two of them, main and nozzle, that share one world (world.h). A port
// is a unix socket that QEMU offers for a serial line of the printer, or "pty:"
// and a path for a link to a new PTY.
//
// Signals: SIGUSR1 cuts the power of the MCUs and turns it on again.
//
// Simplified: an instruction takes about as long as on the chip, not exactly.
// The bootloader is not part of Anycubic's download, so a reset starts the
// firmware directly.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <pty.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <termios.h>
#include <time.h>
#include <unicorn/unicorn.h>
#include <unistd.h>
#include "clock.h"
#include "devices.h"
#include "world.h"

#define FLASH_BASE 0x08000000
#define FLASH_SIZE 0x80000
#define APP_BASE 0x08008000
#define RAM_BASE 0x20000000
#define RAM_SIZE 0x10000
#define IRQ_RETURN 0x1ffff000 // interrupt handlers return to here
#define NEVER UINT64_MAX

#define EXC_SYSTICK 15
#define EXC_IRQ0 16
#define IRQ_EXTI9_5 23
#define IRQ_USART1 37
#define NUM_EXC (16 + 68)

struct fifo { uint8_t data[1 << 16]; uint32_t head, tail; };

struct mcu {
    const char *name, *port;
    int index;
    uc_engine *uc;
    struct board *board;
    uint8_t *flash, *ram;
    uint32_t freq;

    uint64_t cyc;           // clock cycles since power on
    uint64_t stop_at;       // look up from the code at this time
    int waiting;            // the CPU sleeps in WFI
    int reset;

    uint8_t pending[NUM_EXC], enabled[NUM_EXC], prio[NUM_EXC];
    int num_pending;
    int active[8], num_active;
    uint32_t vtor;

    uint32_t st_ctrl, st_load;
    uint64_t st_deadline;
    uint64_t cyccnt_base;

    uint32_t rcc[16], afio[8], exti[6], flash_cr;
    struct { uint32_t cr[2], odr; } gpio[7];

    int fd;
    uint32_t us_cr1, us_brr;
    uint8_t us_dr, us_rxne;
    uint64_t rx_next, tx_free, tx_shift;
    struct fifo rx, tx;

    uint32_t adc_cr2, adc_sqr3, adc_sr;
    uint64_t adc_done;

    uint64_t idle, next_tick, next_wall, stat_from, next_poll;
    double started;
};

struct world *world;
static struct shared_clock *shared_clock;
static volatile sig_atomic_t power_cycles;

/****************************************************************
 * Interrupts
 ****************************************************************/

static void
set_pending(struct mcu *m, int exc)
{
    if (!m->pending[exc]) {
        m->pending[exc] = 1;
        m->num_pending++;
        m->stop_at = 0;
    }
}

static void
clear_pending(struct mcu *m, int exc)
{
    if (m->pending[exc]) {
        m->pending[exc] = 0;
        m->num_pending--;
    }
}

// The USART holds its interrupt line for as long as there is a reason
static void
update_usart_irq(struct mcu *m)
{
    int line = (m->us_rxne && m->us_cr1 & 0x20)
        || (m->us_cr1 & 0x80 && m->cyc >= m->tx_free);
    if (line)
        set_pending(m, EXC_IRQ0 + IRQ_USART1);
    else
        clear_pending(m, EXC_IRQ0 + IRQ_USART1);
}

static uint32_t
reg_read(struct mcu *m, int reg)
{
    uint32_t v = 0;
    uc_reg_read(m->uc, reg, &v);
    return v;
}

static void
reg_write(struct mcu *m, int reg, uint32_t v)
{
    uc_reg_write(m->uc, reg, &v);
}

static uint32_t
mem32(struct mcu *m, uint32_t addr)
{
    uint32_t v = 0;
    uc_mem_read(m->uc, addr, &v, 4);
    return v;
}

static int
next_exception(struct mcu *m)
{
    int best = 0, best_prio = 256;
    for (int i = 0; i < m->num_active; i++)
        if (m->prio[m->active[i]] < best_prio)
            best_prio = m->prio[m->active[i]];
    for (int e = EXC_SYSTICK; e < NUM_EXC; e++)
        if (m->pending[e] && (m->enabled[e] || e == EXC_SYSTICK)
            && m->prio[e] < best_prio)
            best = e, best_prio = m->prio[e];
    return best;
}

// Returns whether the CPU went into a handler
static int
enter_exception(struct mcu *m)
{
    if (!m->num_pending)
        return 0;
    int exc = next_exception(m);
    if (!exc)
        return 0;
    m->waiting = 0; // WFI ends even when PRIMASK holds the handler back
    if (reg_read(m, UC_ARM_REG_PRIMASK) & 1)
        return 0;
    uint32_t xpsr = reg_read(m, UC_ARM_REG_XPSR);
    if (xpsr & 0x0600fc00)
        return 0; // in the middle of an IT block
    static const int regs[] = { UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
        UC_ARM_REG_R3, UC_ARM_REG_R12, UC_ARM_REG_LR, UC_ARM_REG_PC };
    uint32_t frame[8], sp = reg_read(m, UC_ARM_REG_SP) - 32;
    for (int i = 0; i < 7; i++)
        frame[i] = reg_read(m, regs[i]);
    frame[7] = xpsr;
    uc_mem_write(m->uc, sp, frame, 32);
    reg_write(m, UC_ARM_REG_SP, sp);
    reg_write(m, UC_ARM_REG_LR, IRQ_RETURN | 1);
    reg_write(m, UC_ARM_REG_PC, mem32(m, m->vtor + exc * 4) | 1);
    clear_pending(m, exc);
    m->active[m->num_active++] = exc;
    m->cyc += 12;
    return 1;
}

static void
leave_exception(struct mcu *m)
{
    static const int regs[] = { UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
        UC_ARM_REG_R3, UC_ARM_REG_R12, UC_ARM_REG_LR };
    uint32_t frame[8], sp = reg_read(m, UC_ARM_REG_SP);
    uc_mem_read(m->uc, sp, frame, 32);
    for (int i = 0; i < 6; i++)
        reg_write(m, regs[i], frame[i]);
    reg_write(m, UC_ARM_REG_SP, sp + 32);
    reg_write(m, UC_ARM_REG_XPSR, frame[7]);
    reg_write(m, UC_ARM_REG_PC, frame[6] | 1);
    m->num_active--;
    m->cyc += 12;
    update_usart_irq(m);
}

/****************************************************************
 * Peripherals
 ****************************************************************/

static void
gpio_apply(struct mcu *m, int port, uint32_t pins)
{
    while (pins) {
        int n = __builtin_ctz(pins);
        pins &= pins - 1;
        int cfg = m->gpio[port].cr[n >> 3] >> (n & 7) * 4 & 0xf;
        int odr = m->gpio[port].odr >> n & 1;
        // Open drain lets go of a high line
        int out = (cfg & 3) && !(cfg & 8) && !(cfg & 4 && odr);
        int pull = cfg == 8 ? odr : cfg & 4 && cfg & 3 ? 1 : 0;
        board_pin_changed(m->board, m->cyc, port * 16 + n, out, out ? odr : pull);
    }
}

static uint32_t
gpio_read(struct mcu *m, int port, uint32_t off)
{
    if (off == 0 || off == 4)
        return m->gpio[port].cr[off / 4];
    if (off == 0x0c)
        return m->gpio[port].odr;
    if (off != 8)
        return 0;
    uint32_t v = 0;
    for (int n = 0; n < 16; n++)
        v |= (uint32_t)board_read_pin(m->board, m->cyc, port * 16 + n) << n;
    return v;
}

static void
gpio_write(struct mcu *m, int port, uint32_t off, uint32_t v)
{
    uint32_t old = m->gpio[port].odr, odr = old, pins = 0;
    if (off == 0 || off == 4) {
        uint32_t diff = m->gpio[port].cr[off / 4] ^ v;
        m->gpio[port].cr[off / 4] = v;
        for (int i = 0; i < 8; i++)
            if (diff >> i * 4 & 0xf)
                pins |= 1u << (i + off * 2);
    } else if (off == 0x0c) {
        odr = v & 0xffff;
    } else if (off == 0x10) {
        odr = (old & ~(v >> 16)) | (v & 0xffff);
    } else if (off == 0x14) {
        odr = old & ~v;
    }
    m->gpio[port].odr = odr;
    gpio_apply(m, port, pins | (odr ^ old));
    m->stop_at = 0; // the time of the next edge may have changed
}

static uint64_t
byte_cycles(struct mcu *m)
{
    // BRR counts in periods of the peripheral clock, half the CPU's
    return (m->us_brr ? m->us_brr : 1) * 10 * 2;
}

static uint32_t
usart_read(struct mcu *m, uint32_t off)
{
    switch (off) {
    case 0x00:
        return (m->us_rxne ? 0x20 : 0) | (m->cyc >= m->tx_free ? 0x80 : 0)
            | (m->cyc >= m->tx_shift ? 0x40 : 0);
    case 0x04:
        m->us_rxne = 0;
        update_usart_irq(m);
        return m->us_dr;
    case 0x08: return m->us_brr;
    case 0x0c: return m->us_cr1;
    }
    return 0;
}

static void
usart_write(struct mcu *m, uint32_t off, uint32_t v)
{
    if (off == 0x04) {
        struct fifo *f = &m->tx;
        if (f->head - f->tail < sizeof(f->data))
            f->data[f->head++ % sizeof(f->data)] = v;
        // One byte in the shift register, one waits
        uint64_t start = m->cyc > m->tx_shift ? m->cyc : m->tx_shift;
        m->tx_free = start;
        m->tx_shift = start + byte_cycles(m);
        world->mcu[m->index].tx_bytes++;
    } else if (off == 0x08) {
        m->us_brr = v;
    } else if (off == 0x0c) {
        m->us_cr1 = v;
    }
    update_usart_irq(m);
    m->stop_at = 0;
}

static const int adc_pins[] = {
    PIN('A', 0), PIN('A', 1), PIN('A', 2), PIN('A', 3), PIN('A', 4), PIN('A', 5),
    PIN('A', 6), PIN('A', 7), PIN('B', 0), PIN('B', 1), PIN('C', 0), PIN('C', 1),
    PIN('C', 2), PIN('C', 3), PIN('C', 4), PIN('C', 5) };

static uint64_t
periph_read(uc_engine *uc, uint64_t off, unsigned size, void *user)
{
    struct mcu *m = user;
    uint32_t a = off & ~3, page = a >> 10, reg = a & 0x3ff, v = 0;
    if (page >= 0x42 && page <= 0x48) {                     // GPIO A-G
        v = gpio_read(m, page - 0x42, reg);
    } else if (page == 0x4e) {                              // USART1
        v = usart_read(m, reg);
    } else if (page == 0x49) {                              // ADC1
        if (reg == 0)
            v = m->adc_sr | (m->adc_sr & 0x10 && m->cyc >= m->adc_done ? 2 : 0);
        else if (reg == 8)
            v = m->adc_cr2;
        else if (reg == 0x34)
            v = m->adc_sqr3;
        else if (reg == 0x4c)
            v = (m->adc_sqr3 & 0x1f) < 16
                ? board_read_adc(m->board, m->cyc, adc_pins[m->adc_sqr3 & 0xf]) : 1700;
    } else if (page == 0x40) {                              // AFIO
        v = m->afio[reg / 4 & 7];
    } else if (page == 0x41) {                              // EXTI
        v = reg < 24 ? m->exti[reg / 4] : 0;
    } else if (page == 0x84) {                              // RCC
        v = reg < 64 ? m->rcc[reg / 4] : 0;
        if (reg == 0)
            v |= (v & 0x01010001) << 1;                     // clocks are ready at once
        if (reg == 4)
            v = (v & ~0xc) | (v & 3) << 2;
    } else if (page == 0x88) {                              // flash controller
        v = reg == 0x10 ? m->flash_cr : 0;                  // never busy
    }
    return v >> (off & 3) * 8;
}

static void
periph_write(uc_engine *uc, uint64_t off, unsigned size, uint64_t value, void *user)
{
    struct mcu *m = user;
    uint32_t a = off & ~3, page = a >> 10, reg = a & 0x3ff, v = value;
    if (size < 4)
        v <<= (off & 3) * 8;
    if (page >= 0x42 && page <= 0x48) {
        gpio_write(m, page - 0x42, reg, v);
    } else if (page == 0x4e) {
        usart_write(m, reg, v);
    } else if (page == 0x49) {
        if (reg == 0) {
            m->adc_sr &= v;
        } else if (reg == 8) {
            m->adc_cr2 = v & ~0x40000c;                     // calibrated at once
            if (v & 0x400000) {
                m->adc_sr |= 0x10;
                m->adc_done = m->cyc + m->freq / 1000000 * 9;
            }
        } else if (reg == 0x34) {
            m->adc_sqr3 = v;
        }
    } else if (page == 0x40) {
        m->afio[reg / 4 & 7] = v;
    } else if (page == 0x41 && reg < 24) {
        if (reg == 0x14)
            m->exti[5] &= ~v;                               // write 1 to clear
        else
            m->exti[reg / 4] = v;
        m->stop_at = 0;
    } else if (page == 0x84 && reg < 64) {
        m->rcc[reg / 4] = v;
    } else if (page == 0x88 && reg == 0x10) {
        m->flash_cr = v;
    } else if (page == 0x88 && reg == 0x14 && m->flash_cr & 2) { // erase a page
        if (v >= FLASH_BASE && v < FLASH_BASE + FLASH_SIZE)
            memset(m->flash + ((v - FLASH_BASE) & ~0x7ff), 0xff, 0x800);
    }
}

static uint64_t
system_read(uc_engine *uc, uint64_t off, unsigned size, void *user)
{
    struct mcu *m = user;
    uint32_t a = off & ~3, v = 0;
    if (a == 0x1004) {                                      // DWT_CYCCNT
        v = m->cyc - m->cyccnt_base;
        m->cyc += 2;
    } else if (a == 0xe010) {                               // SysTick
        v = m->st_ctrl;
    } else if (a == 0xe014) {
        v = m->st_load;
    } else if (a == 0xe018) {
        v = m->st_deadline == NEVER || m->st_deadline < m->cyc
            ? 0 : m->st_deadline - m->cyc;
    } else if (a >= 0xe400 && a < 0xe400 + 240) {
        for (int i = 0; i < 4; i++)
            if (EXC_IRQ0 + (a - 0xe400) + i < NUM_EXC)
                v |= m->prio[EXC_IRQ0 + (a - 0xe400) + i] << i * 8;
    } else if (a == 0xed00) {
        v = 0x411fc231;                                     // Cortex-M3
    } else if (a == 0xed08) {
        v = m->vtor;
    }
    return v >> (off & 3) * 8;
}

static void
system_write(uc_engine *uc, uint64_t off, unsigned size, uint64_t value, void *user)
{
    struct mcu *m = user;
    uint32_t v = value;
    if (off == 0x1004) {
        m->cyccnt_base = m->cyc - v;
    } else if (off == 0xe010) {
        m->st_ctrl = v;
    } else if (off == 0xe014) {
        m->st_load = v & 0xffffff;
    } else if (off == 0xe018) {
        m->st_deadline = m->st_load ? m->cyc + m->st_load + 1 : NEVER;
        m->stop_at = 0;
    } else if (off >= 0xe100 && off < 0xe10c) {
        for (int i = 0; i < 32; i++)
            if (v >> i & 1 && EXC_IRQ0 + (off - 0xe100) * 8 + i < NUM_EXC)
                m->enabled[EXC_IRQ0 + (off - 0xe100) * 8 + i] = 1;
        m->stop_at = 0;
    } else if (off >= 0xe180 && off < 0xe18c) {
        for (int i = 0; i < 32; i++)
            if (v >> i & 1 && EXC_IRQ0 + (off - 0xe180) * 8 + i < NUM_EXC)
                m->enabled[EXC_IRQ0 + (off - 0xe180) * 8 + i] = 0;
    } else if (off >= 0xe400 && off < 0xe400 + 240) {
        for (unsigned i = 0; i < size; i++)
            if (EXC_IRQ0 + (off - 0xe400) + i < NUM_EXC)
                m->prio[EXC_IRQ0 + (off - 0xe400) + i] = v >> i * 8;
    } else if (off >= 0xed18 && off < 0xed24) {             // system handlers 4-15
        for (unsigned i = 0; i < size; i++)
            m->prio[4 + (off - 0xed18) + i] = v >> i * 8;
    } else if (off == 0xed04) {
        if (v & 1 << 26)
            set_pending(m, EXC_SYSTICK);
        if (v & 1 << 25)
            clear_pending(m, EXC_SYSTICK);
    } else if (off == 0xed08) {
        m->vtor = v;
    } else if (off == 0xed0c && v >> 16 == 0x05fa && v & 4) {
        m->reset = 1;
        m->stop_at = 0;
        uc_emu_stop(uc);
    }
}

/****************************************************************
 * Serial line
 ****************************************************************/

static int
open_port(struct mcu *m)
{
    if (!strncmp(m->port, "pty:", 4)) {
        int fd, slave;
        struct termios t;
        memset(&t, 0, sizeof(t));
        cfmakeraw(&t);
        if (openpty(&fd, &slave, NULL, &t, NULL))
            return -1;
        char name[64];
        unlink(m->port + 4);
        if (ttyname_r(slave, name, sizeof(name)) || symlink(name, m->port + 4))
            perror(m->port);
        fcntl(fd, F_SETFL, O_NONBLOCK);
        return fd; // the slave stays open, so that nobody else has to be there
    }
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    struct sockaddr_un addr = { .sun_family = AF_UNIX };
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", m->port);
    if (connect(fd, (void *)&addr, sizeof(addr))) {
        close(fd);
        return -1;
    }
    return fd;
}

static void
close_port(struct mcu *m)
{
    close(m->fd);
    m->fd = -1;
}

static void
move_bytes(struct mcu *m)
{
    struct fifo *f = &m->tx;
    if (m->fd < 0) {
        // Nobody listens: the wire does not care
        f->tail = f->head;
        if (m->cyc < m->next_poll)
            return;
        m->next_poll = m->cyc + m->freq / 5;
        m->fd = open_port(m);
        if (m->fd < 0)
            return;
    }
    while (f->tail != f->head) {
        uint32_t t = f->tail % sizeof(f->data), n = f->head - f->tail;
        if (n > sizeof(f->data) - t)
            n = sizeof(f->data) - t;
        ssize_t ret = write(m->fd, f->data + t, n);
        if (ret <= 0) {
            if (ret < 0 && errno == EAGAIN)
                break;
            close_port(m);
            return;
        }
        f->tail += ret;
    }
    f = &m->rx;
    uint32_t h = f->head % sizeof(f->data), space = sizeof(f->data) - (f->head - f->tail);
    if (space > sizeof(f->data) - h)
        space = sizeof(f->data) - h;
    if (!space)
        return;
    ssize_t ret = read(m->fd, f->data + h, space);
    if (!ret || (ret < 0 && errno != EAGAIN && errno != EIO)) {
        close_port(m);
    } else if (ret > 0) {
        if (f->head == f->tail && m->rx_next < m->cyc)
            m->rx_next = m->cyc + byte_cycles(m);
        f->head += ret;
    }
}

/****************************************************************
 * Running
 ****************************************************************/

static void
block_hook(uc_engine *uc, uint64_t addr, uint32_t size, void *user)
{
    struct mcu *m = user;
    // Instructions are 2 or 4 bytes long and mostly take a cycle, a jump two more
    m->cyc += size / 2 + 2;
    if (m->cyc >= m->stop_at || addr == IRQ_RETURN)
        uc_emu_stop(uc);
}

static void
start_cpu(struct mcu *m)
{
    memset(m->pending, 0, sizeof(m->pending));
    memset(m->enabled, 0, sizeof(m->enabled));
    memset(m->prio, 0, sizeof(m->prio));
    m->num_pending = m->num_active = 0;
    m->vtor = APP_BASE;
    m->st_ctrl = m->st_load = 0;
    m->st_deadline = NEVER;
    m->us_cr1 = m->us_rxne = 0;
    m->tx_free = m->tx_shift = 0;
    m->rx.tail = m->rx.head;
    m->adc_sr = m->adc_cr2 = 0;
    memset(m->rcc, 0, sizeof(m->rcc));
    memset(m->exti, 0, sizeof(m->exti));
    for (int port = 0; port < 7; port++) {
        // All pins listen and float: heaters and motors are off
        m->gpio[port].cr[0] = m->gpio[port].cr[1] = 0x44444444;
        m->gpio[port].odr = 0;
        gpio_apply(m, port, 0xffff);
    }
    m->waiting = m->reset = 0;
    reg_write(m, UC_ARM_REG_XPSR, 1 << 24);
    reg_write(m, UC_ARM_REG_PRIMASK, 0);
    reg_write(m, UC_ARM_REG_SP, mem32(m, APP_BASE));
    reg_write(m, UC_ARM_REG_LR, 0xffffffff);
    reg_write(m, UC_ARM_REG_PC, mem32(m, APP_BASE + 4) | 1);
    world->mcu[m->index].resets++;
}

// Everything that is due at m->cyc. Returns when to look again.
static uint64_t
run_events(struct mcu *m)
{
    uint64_t next = NEVER;
    if (m->cyc >= m->next_wall) {
        m->next_wall = m->cyc + m->freq / 8000;
        move_bytes(m);
    }
    if (m->cyc >= m->next_tick) {
        m->next_tick = m->cyc + m->freq / 1000;
        board_tick(m->board, m->cyc);
    }
    if (m->st_deadline != NEVER) {
        if (m->cyc >= m->st_deadline) {
            m->st_deadline = m->st_load ? m->cyc + m->st_load + 1 : NEVER;
            if (m->st_ctrl & 2)
                set_pending(m, EXC_SYSTICK);
        }
        next = m->st_deadline;
    }
    struct fifo *f = &m->rx;
    if (f->head != f->tail && m->us_cr1 & 4) {
        if (m->cyc >= m->rx_next && !m->us_rxne) {
            // A real USART would lose the old byte when the CPU is late. That is
            // left out: this computer being busy must not look like it.
            m->us_dr = f->data[f->tail++ % sizeof(f->data)];
            m->us_rxne = 1;
            m->rx_next = m->rx_next + byte_cycles(m) > m->cyc
                ? m->rx_next + byte_cycles(m) : m->cyc + byte_cycles(m) / 2;
            world->mcu[m->index].rx_bytes++;
        }
        if (!m->us_rxne && m->rx_next < next)
            next = m->rx_next;
    }
    if (m->us_cr1 & 0x80 && m->tx_free > m->cyc && m->tx_free < next)
        next = m->tx_free;
    update_usart_irq(m);
    if (m->cyc >= board_next_edge(m->board)
        && board_pass_edge(m->board, m->cyc) && m->exti[3] & 0x40) {
        m->exti[5] |= 0x40;
        if (m->exti[0] & 0x40)
            set_pending(m, EXC_IRQ0 + IRQ_EXTI9_5);
    }
    if (m->exti[0] & 0x40 && board_next_edge(m->board) < next)
        next = board_next_edge(m->board);
    if (m->next_wall < next)
        next = m->next_wall;
    return next;
}

static double
now(void)
{
    return shared_clock_ns(shared_clock) * 1e-9;
}

// Stay in step with the shared clock
static void
sync_time(struct mcu *m)
{
    double ahead = (double)m->cyc / m->freq - (now() - m->started);
    world->mcu[m->index].lag = -ahead;
    if (ahead < -1) {
        // This computer had no time for us. Go on from here.
        m->started -= ahead;
        return;
    }
    if (ahead <= 0.0001)
        return;
    int64_t wait = shared_clock_wait(shared_clock, ahead * 1e9);
    struct timespec ts = { wait / 1000000000, wait % 1000000000 };
    struct pollfd p = { m->fd, POLLIN, 0 };
    if (m->fd >= 0 && m->rx.head == m->rx.tail)
        ppoll(&p, 1, &ts, NULL);
    else
        nanosleep(&ts, NULL);
}

static void
run(struct mcu *m)
{
    int seen_power = power_cycles;
    m->started = now();
    m->fd = -1;
    start_cpu(m);
    for (;;) {
        if (seen_power != power_cycles) {
            seen_power = power_cycles;
            board_power_on(m->board);
            // Not behind Unicorn's back: it may know code from there. Making it
            // forget all code instead takes a gigabyte of memory.
            static const uint8_t zeros[RAM_SIZE];
            uc_mem_write(m->uc, RAM_BASE, zeros, RAM_SIZE);
            m->reset = 1;
        }
        if (m->reset)
            start_cpu(m);
        uint64_t next = run_events(m);
        enter_exception(m);
        if (m->waiting) {
            // Nothing to do until the next event
            if (next > m->cyc) {
                m->idle += next - m->cyc;
                m->cyc = next;
            }
            sync_time(m);
        } else {
            m->stop_at = next;
            uint32_t pc = reg_read(m, UC_ARM_REG_PC);
            uc_err err = uc_emu_start(m->uc, pc | 1, 0xffffffff, 0, 0);
            pc = reg_read(m, UC_ARM_REG_PC);
            if ((pc & ~1) == IRQ_RETURN) {
                leave_exception(m);
            } else if (err) {
                fprintf(stderr, "%s MCU: %s at %08x, stopped\n", m->name
                        , uc_strerror(err), pc);
                world->mcu[m->index].running = 0;
                return;
            } else {
                // WFI is 0xbf30, and the CPU stands behind it
                uint16_t op = 0;
                uc_mem_read(m->uc, (pc & ~1) - 2, &op, 2);
                m->waiting = op == 0xbf30 && m->cyc < m->stop_at;
            }
        }
        if (m->cyc - m->stat_from > m->freq) {
            struct mcu_state *s = &world->mcu[m->index];
            s->load = 1 - (double)m->idle / (m->cyc - m->stat_from);
            s->time = (double)m->cyc / m->freq;
            s->running = 1;
            m->idle = 0;
            m->stat_from = m->cyc;
            sync_time(m);
        }
    }
}

static void
check(uc_err err, const char *what)
{
    if (err) {
        fprintf(stderr, "%s: %s\n", what, uc_strerror(err));
        exit(1);
    }
}

static void *
mcu_thread(void *arg)
{
    struct mcu *m = arg;
    uc_engine *uc;
    check(uc_open(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS, &uc), "uc_open");
    m->uc = uc;
    check(uc_ctl_set_cpu_model(uc, UC_CPU_ARM_CORTEX_M3), "Cortex-M3");
    check(uc_mem_map_ptr(uc, FLASH_BASE, FLASH_SIZE, UC_PROT_ALL, m->flash), "flash");
    check(uc_mem_map_ptr(uc, RAM_BASE, RAM_SIZE, UC_PROT_ALL, m->ram), "ram");
    check(uc_mem_map(uc, IRQ_RETURN, 0x1000, UC_PROT_ALL), "return page");
    uint16_t loop = 0xe7fe;
    uc_mem_write(uc, IRQ_RETURN, &loop, 2);
    check(uc_mmio_map(uc, 0x40000000, 0x24000, periph_read, m, periph_write, m), "mmio");
    check(uc_mmio_map(uc, 0xe0000000, 0x100000, system_read, m, system_write, m), "scb");
    uc_hook hook;
    check(uc_hook_add(uc, &hook, UC_HOOK_BLOCK, block_hook, m, 1, 0), "hook");
    run(m);
    return NULL;
}

static void
on_power_cycle(int sig)
{
    power_cycles++;
}

static struct world *
map_world(int fd, size_t size)
{
    void *map = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    return map == MAP_FAILED ? NULL : map;
}

// Where the axes stand and what lies on the bed also stays without power
static void
keep_from(const char *last)
{
    struct stat st;
    int fd = open(last, O_RDWR);
    if (fd < 0)
        return;
    if (fstat(fd, &st) || st.st_size < sizeof(*world)) {
        close(fd);
        return;
    }
    struct world *old = map_world(fd, sizeof(*world));
    if (!old)
        return;
    if (old->magic == WORLD_MAGIC && old->size == st.st_size) {
        for (int i = AX_X; i <= AX_Z; i++)
            world->axis[i].pos = old->axis[i].pos;
        memcpy(world->path, old->path, sizeof(world->path));
        world->path_head = old->path_head;
    }
    munmap(old, sizeof(*old));
}

int
main(int argc, char **argv)
{
    if (argc != 7 || !(model = model_named(argv[6]))) {
        fprintf(stderr, "Usage: %s FIRMWARE WORLD_FILE CLOCK_FILE MAIN_PORT NOZZLE_PORT K3M|K3MV2\n",
                argv[0]);
        return 1;
    }
    static uint8_t image[FLASH_SIZE];
    FILE *f = fopen(argv[1], "rb");
    size_t len = f ? fread(image, 1, FLASH_BASE + FLASH_SIZE - APP_BASE, f) : 0;
    if (len < 1024) {
        fprintf(stderr, "%s: no firmware\n", argv[1]);
        return 1;
    }
    fclose(f);

    shared_clock = shared_clock_open(argv[3]);
    if (!shared_clock) {
        perror(argv[3]);
        return 1;
    }

    // The new file takes the place of the last one when it is complete
    char part[256];
    snprintf(part, sizeof(part), "%s.part", argv[2]);
    int fd = open(part, O_RDWR | O_CREAT | O_TRUNC, 0666);
    if (fd < 0 || ftruncate(fd, model->world_size) || !(world = map_world(fd, model->world_size))) {
        perror(part);
        return 1;
    }
    // The bed prints from 0 to 420, the ends are a little outside
    world->axis[AX_X] = (struct axis){ 120, -28, 480 };
    world->axis[AX_Y] = (struct axis){ 150, -5.5, 442 };
    world->axis[AX_Y1] = world->axis[AX_Y];
    world->axis[AX_Z] = (struct axis){ 30, -2.5, 505 };
    world->axis[AX_E] = (struct axis){ 0, -1e12, 1e12 };
    world->bed.temp = world->nozzle.temp = 25;
    world->filament = 1;
    world->softness = 0.035;
    world->flow_force = model->flow_force;
    world->size = model->world_size;
    keep_from(argv[2]);

    signal(SIGPIPE, SIG_IGN);
    signal(SIGUSR1, on_power_cycle);
    pthread_t threads[2];
    static struct mcu mcus[2];
    for (int i = 0; i < 2; i++) {
        struct mcu *m = &mcus[i];
        m->name = i ? "nozzle" : "main";
        m->index = i;
        m->port = argv[4 + i];
        m->freq = 72000000;
        m->flash = aligned_alloc(0x1000, FLASH_SIZE);
        m->ram = aligned_alloc(0x1000, RAM_SIZE);
        memset(m->flash, 0xff, FLASH_SIZE);
        memset(m->ram, 0, RAM_SIZE);
        memcpy(m->flash + APP_BASE - FLASH_BASE, image, len);
        m->board = board_new(i, m->freq);
    }
    __atomic_store_n(&world->magic, WORLD_MAGIC, __ATOMIC_RELEASE);
    if (rename(part, argv[2])) {
        perror(argv[2]);
        return 1;
    }
    for (int i = 0; i < 2; i++)
        pthread_create(&threads[i], NULL, mcu_thread, &mcus[i]);
    for (int i = 0; i < 2; i++)
        pthread_join(threads[i], NULL);
    return 1;
}
