/*
 * RV1106: the controller of the eMMC and of the Wi-Fi module, a "DesignWare
 * Mobile Storage Host". See drivers/mmc/host/dw_mmc.c.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "qemu/bswap.h"
#include "hw/irq.h"
#include "hw/sd/sd.h"
#include "hw/sysbus.h"
#include "system/dma.h"
#include "rv1106.h"

OBJECT_DECLARE_SIMPLE_TYPE(Mmc, RV1106_MMC)

struct Mmc {
    SysBusDevice parent_obj;
    MemoryRegion mem;
    qemu_irq irq;
    SDBus bus;
    uint32_t left;       /* bytes to come through the FIFO */
    bool writing;
    uint32_t r[0x200 / 4];
};

enum { CONTROL = 0x00, INT_MASK = 0x24, ARGUMENT = 0x28, COMMAND = 0x2c, RESPONSE = 0x30,
       INT_MASKED = 0x40, INT_RAW = 0x44, STATUS = 0x48, BLOCK_SIZE = 0x1c, BYTES = 0x20,
       VERSION = 0x6c, CONFIGURATION = 0x70, BUS_MODE = 0x80, DESCRIPTORS = 0x88,
       DMA_STATUS = 0x8c, DMA_INT = 0x90, FIFO = 0x200 };

enum { INT_CMD_DONE = 1 << 2, INT_DATA_OVER = 1 << 3, INT_WANTS_DATA = 1 << 4,
       INT_HAS_DATA = 1 << 5, INT_NO_RESPONSE = 1 << 8, INT_AUTO_STOP = 1 << 14 };

enum { CMD_RESPONSE = 1 << 6, CMD_LONG = 1 << 7, CMD_DATA = 1 << 9, CMD_WRITE = 1 << 10,
       CMD_AUTO_STOP = 1 << 12, CMD_CLOCK_ONLY = 1 << 21, CMD_START = 1u << 31 };

static void update(Mmc *s)
{
    bool level = (s->r[INT_RAW / 4] & s->r[INT_MASK / 4] && s->r[CONTROL / 4] & 1 << 4)
                 || s->r[DMA_STATUS / 4] & s->r[DMA_INT / 4] & 0x337;

    qemu_set_irq(s->irq, level);
}

/* From descriptor to descriptor, each with up to 4 kB */
static void transfer(Mmc *s, uint32_t left, bool writing)
{
    uint32_t address = s->r[DESCRIPTORS / 4];
    g_autofree uint8_t *data = g_malloc(0x2000);
    int64_t took = g_get_monotonic_time();

    while (left) {
        uint32_t d[4], n;
        dma_memory_read(&address_space_memory, address, d, 16, MEMTXATTRS_UNSPECIFIED);
        if (!(le32_to_cpu(d[0]) & 1u << 31)) {
            break;   /* not ready */
        }
        n = MIN(left, le32_to_cpu(d[1]) & 0x1fff);
        if (writing) {
            dma_memory_read(&address_space_memory, le32_to_cpu(d[2]), data, n,
                            MEMTXATTRS_UNSPECIFIED);
            sdbus_write_data(&s->bus, data, n);
        } else {
            sdbus_read_data(&s->bus, data, n);
            dma_memory_write(&address_space_memory, le32_to_cpu(d[2]), data, n,
                             MEMTXATTRS_UNSPECIFIED);
        }
        left -= n;
        d[0] &= cpu_to_le32(~(1u << 31));
        dma_memory_write(&address_space_memory, address, d, 4, MEMTXATTRS_UNSPECIFIED);
        if (le32_to_cpu(d[0]) & 1 << 2) {
            break;   /* the last one */
        }
        address = le32_to_cpu(d[0]) & 1 << 4 ? le32_to_cpu(d[3]) : address + 16;
    }
    s->r[DMA_STATUS / 4] |= 1 << 8 | (writing ? 1 : 2);
    /* The whole printer waits for it, also the lines to the MCUs */
    took = g_get_monotonic_time() - took;
    if (took > 100000) {
        fprintf(stderr, "emulator: %.2f s for %s the storage\n", took / 1e6,
                writing ? "writing to" : "reading from");
    }
}

static void data_over(Mmc *s)
{
    s->r[INT_RAW / 4] |= INT_DATA_OVER;
    if (s->r[COMMAND / 4] & CMD_AUTO_STOP) {
        SDRequest request = { .cmd = 12 };
        uint8_t answer[16];
        sdbus_do_command(&s->bus, &request, answer);
        s->r[INT_RAW / 4] |= INT_AUTO_STOP;
    }
}

static void command(Mmc *s, uint32_t v)
{
    SDRequest request = { .cmd = v & 0x3f, .arg = s->r[ARGUMENT / 4] };
    uint32_t *response = s->r + RESPONSE / 4;
    uint8_t answer[16] = {};
    int n;

    if (v & CMD_CLOCK_ONLY) {
        return;
    }
    n = sdbus_do_command(&s->bus, &request, answer);
    s->r[INT_RAW / 4] |= INT_CMD_DONE;
    if (v & CMD_RESPONSE) {
        if (n != (v & CMD_LONG ? 16 : 4)) {
            s->r[INT_RAW / 4] |= INT_NO_RESPONSE;
            return;
        }
        for (int i = 0; i < n / 4; i++) {
            response[i] = ldl_be_p(answer + n - 4 - i * 4);
        }
    }
    if (v & CMD_DATA) {
        uint32_t bytes = s->r[BYTES / 4];
        bool writing = v & CMD_WRITE;
        if (s->r[CONTROL / 4] & 1 << 25 && s->r[BUS_MODE / 4] & 1 << 7) {
            transfer(s, bytes, writing);
            data_over(s);
        } else {
            s->left = bytes;
            s->writing = writing;
            s->r[INT_RAW / 4] |= writing ? INT_WANTS_DATA : INT_HAS_DATA | INT_DATA_OVER;
        }
    }
}

static uint64_t mmc_read(void *opaque, hwaddr a, unsigned size)
{
    Mmc *s = opaque;
    uint32_t v = 0;

    if (a >= FIFO) {
        if (s->left && !s->writing) {
            sdbus_read_data(&s->bus, &v, MIN(s->left, 4));
            s->left -= MIN(s->left, 4);
        }
        return le32_to_cpu(v);
    }
    switch (a) {
    case INT_MASKED:
        return s->r[INT_RAW / 4] & s->r[INT_MASK / 4];
    case STATUS:   /* how many words are in the FIFO, which has 256 */
        return s->left && !s->writing ? MIN(DIV_ROUND_UP(s->left, 4), 256) << 17 : 1 << 2;
    case VERSION:
        return 0x5342270a;
    case CONFIGURATION:   /* 32 bits wide, with its own DMA */
        return 1 << 7;
    }
    return s->r[a / 4];
}

static void mmc_write(void *opaque, hwaddr a, uint64_t v, unsigned size)
{
    Mmc *s = opaque;

    if (a >= FIFO) {
        if (s->left && s->writing) {
            uint32_t word = cpu_to_le32(v);
            sdbus_write_data(&s->bus, &word, MIN(s->left, 4));
            s->left -= MIN(s->left, 4);
            if (!s->left) {
                data_over(s);
                update(s);
            }
        }
        return;
    }
    switch (a) {
    case CONTROL:
        if (v & 7) {
            s->left = 0;
        }
        s->r[a / 4] = v & ~7;   /* the resets are done at once */
        break;
    case BUS_MODE:
        s->r[a / 4] = v & ~1;
        break;
    case INT_RAW:
        s->r[a / 4] &= ~v;
        if (s->left && s->writing) {
            s->r[a / 4] |= INT_WANTS_DATA;
        }
        break;
    case DMA_STATUS:
        s->r[a / 4] &= ~v;
        break;
    case COMMAND:
        s->r[a / 4] = v & ~CMD_START;
        if (v & CMD_START) {
            command(s, v);
        }
        break;
    default:
        s->r[a / 4] = v;
    }
    update(s);
}

static const MemoryRegionOps mmc_ops = {
    .read = mmc_read,
    .write = mmc_write,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void mmc_reset(DeviceState *dev)
{
    Mmc *s = RV1106_MMC(dev);

    memset(s->r, 0, sizeof(s->r));
    s->r[0x4c / 4] = 255 << 16;   /* the size of the FIFO */
    s->left = 0;
    qemu_irq_lower(s->irq);
}

static void mmc_init(Object *obj)
{
    Mmc *s = RV1106_MMC(obj);

    memory_region_init_io(&s->mem, obj, &mmc_ops, s, TYPE_RV1106_MMC, 0x4000);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq);
    qbus_init(&s->bus, sizeof(s->bus), TYPE_SD_BUS, DEVICE(s), "sd-bus");
}

static void mmc_class_init(ObjectClass *klass, void *data)
{
    device_class_set_legacy_reset(DEVICE_CLASS(klass), mmc_reset);
}

static const TypeInfo types[] = {
    { .name = TYPE_RV1106_MMC, .parent = TYPE_SYS_BUS_DEVICE, .instance_size = sizeof(Mmc),
      .instance_init = mmc_init, .class_init = mmc_class_init },
};
DEFINE_TYPES(types)
