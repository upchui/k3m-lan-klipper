// Simulated TMC2209 drivers: replaces src/tmcuart.c.
//
// Keeps the commands and responses of the original, but answers from a table
// of registers instead of bit-banging a pin.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <string.h> // memset
#include "basecmd.h" // oid_alloc
#include "board/irq.h" // irq_disable
#include "board/misc.h" // timer_read_time
#include "command.h" // DECL_COMMAND
#include "sched.h" // DECL_TASK

#define REG_IFCNT 0x02
#define REG_IOIN 0x06

struct tmcuart_s {
    struct timer timer;
    uint8_t busy, report, read_len;
    uint8_t data[10];
    uint32_t regs[4][128];
};
static struct task_wake tmcuart_wake;

static uint8_t
crc8(uint8_t *data, int len)
{
    uint8_t crc = 0;
    for (int i = 0; i < len; i++) {
        uint8_t b = data[i];
        for (int j = 0; j < 8; j++, b >>= 1)
            crc = ((crc >> 7) ^ (b & 1)) ? (crc << 1) ^ 0x07 : crc << 1;
    }
    return crc;
}

// Each byte travels as 10 bits: a low start bit, 8 data bits, a high stop bit
static void
unpack(uint8_t *bits, uint8_t *out, int len)
{
    for (int i = 0; i < len; i++) {
        out[i] = 0;
        for (int j = 0; j < 8; j++) {
            int pos = i * 10 + 1 + j;
            out[i] |= ((bits[pos >> 3] >> (pos & 7)) & 1) << j;
        }
    }
}

static void
pack(uint8_t *in, uint8_t *bits, int len)
{
    memset(bits, 0, (len * 10 + 7) / 8);
    for (int i = 0; i < len; i++)
        for (int j = 0; j < 9; j++) {
            int pos = i * 10 + 1 + j;
            if (j == 8 || (in[i] >> j) & 1)
                bits[pos >> 3] |= 1 << (pos & 7);
        }
}

static uint_fast8_t
tmcuart_done(struct timer *timer)
{
    struct tmcuart_s *t = container_of(timer, struct tmcuart_s, timer);
    t->report = 1;
    sched_wake_task(&tmcuart_wake);
    return SF_DONE;
}

void
command_config_tmcuart(uint32_t *args)
{
    struct tmcuart_s *t = oid_alloc(args[0], command_config_tmcuart
                                    , sizeof(*t));
    t->timer.func = tmcuart_done;
    for (int i = 0; i < 4; i++)
        t->regs[i][REG_IOIN] = 0x21 << 24; // TMC2209 version
}
DECL_COMMAND(command_config_tmcuart,
             "config_tmcuart oid=%c rx_pin=%u pull_up=%c"
             " tx_pin=%u bit_time=%u");

void
command_tmcuart_send(uint32_t *args)
{
    struct tmcuart_s *t = oid_lookup(args[0], command_config_tmcuart);
    if (t->busy)
        return;
    uint8_t write_len = args[1], *write = command_decode_ptr(args[2]), msg[8];
    t->read_len = args[3];
    int msg_len = write_len * 8 / 10;
    if (msg_len > 8 || t->read_len > sizeof(t->data))
        shutdown("tmcuart data too large");
    unpack(write, msg, msg_len);
    uint32_t *regs = t->regs[msg[1] & 3];
    uint8_t reg = msg[2] & 0x7f;
    if (msg_len == 8 && (msg[2] & 0x80)) {
        regs[reg] = (msg[3] << 24) | (msg[4] << 16) | (msg[5] << 8) | msg[6];
        regs[REG_IFCNT] = (regs[REG_IFCNT] + 1) & 0xff;
    } else if (t->read_len) {
        uint32_t v = regs[reg];
        uint8_t reply[8] = { 0x05, 0xff, reg, v >> 24, v >> 16, v >> 8, v };
        reply[7] = crc8(reply, 7);
        pack(reply, t->data, 8);
    }
    t->busy = 1;
    irq_disable();
    // About what 12 bytes take at 40000 baud
    t->timer.waketime = timer_read_time() + timer_from_us(3000);
    sched_add_timer(&t->timer);
    irq_enable();
}
DECL_COMMAND(command_tmcuart_send, "tmcuart_send oid=%c write=%*s read=%c");

void
tmcuart_task(void)
{
    if (!sched_check_wake(&tmcuart_wake))
        return;
    uint8_t oid;
    struct tmcuart_s *t;
    foreach_oid(oid, t, command_config_tmcuart) {
        if (!t->report)
            continue;
        t->report = t->busy = 0;
        sendf("tmcuart_response oid=%c read=%*s", oid, t->read_len, t->data);
    }
}
DECL_TASK(tmcuart_task);

void
tmcuart_shutdown(void)
{
    uint8_t oid;
    struct tmcuart_s *t;
    foreach_oid(oid, t, command_config_tmcuart)
        t->report = t->busy = 0;
}
DECL_SHUTDOWN(tmcuart_shutdown);
