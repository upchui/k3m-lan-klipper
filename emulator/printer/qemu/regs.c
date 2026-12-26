/*
 * RV1106: clocks, settings, and the small devices that need little more than
 * registers.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "qemu/guest-random.h"
#include "qemu/bswap.h"
#include "hw/irq.h"
#include "hw/qdev-properties.h"
#include "hw/sysbus.h"
#include "system/runstate.h"
#include "rv1106.h"

/* Registers which keep what the driver writes ----------------------------- */

OBJECT_DECLARE_SIMPLE_TYPE(Regs, RV1106_REGS)

struct Regs {
    SysBusDevice parent_obj;
    MemoryRegion mem;
    uint32_t size, *r;
    bool masked, clocks;
};

#define PLL(n)     (0x10000 + (n) * 0x20)
#define PLL_MODE   0x10280
#define PLL_MODE2  0x1f280   /* of the memory's clock */
#define PLL_LOCK   (1 << 10)
#define PLL_OFF    (1 << 13)
#define RESET_1    0x10c08
#define RESET_2    0x10c0c
#define OS_REGS    0x20200   /* in the settings: survive a reboot */

static uint64_t regs_read(void *opaque, hwaddr a, unsigned size)
{
    Regs *s = opaque;
    uint32_t v = s->r[a / 4];

    if (s->clocks && a >= PLL(0) && a < PLL(4) && a % 0x20 == 4) {
        return v & PLL_OFF ? v : v | PLL_LOCK;
    }
    return v;
}

static void regs_write(void *opaque, hwaddr a, uint64_t v, unsigned size)
{
    Regs *s = opaque;

    if (s->clocks && ((a == RESET_1 && v == 0xfdb9) || (a == RESET_2 && v == 0xeca8))) {
        qemu_system_reset_request(SHUTDOWN_CAUSE_GUEST_RESET);
    }
    if (s->masked && v >> 16 && !(s->clocks && a >= PLL(0) && a < PLL(4) && a % 0x20 == 8)
        && !(!s->clocks && a >= OS_REGS && a < OS_REGS + 0x40)) {
        v = rv1106_masked(s->r[a / 4], v);
    }
    s->r[a / 4] = v;
}

static const MemoryRegionOps regs_ops = {
    .read = regs_read,
    .write = regs_write,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void regs_reset(DeviceState *dev)
{
    Regs *s = RV1106_REGS(dev);
    static const struct { int multiply, divide, divide2; } pll[4] = {
        { 92, 1, 2 },    /* 1104 MHz: processor */
        { 125, 3, 1 },   /* 1000 MHz */
        { 77, 1, 2 },    /* 924 MHz: memory */
        { 99, 1, 2 },    /* 1188 MHz */
    };

    for (uint32_t a = 0; a < s->size; a += 4) {
        if (!(s->masked && !s->clocks && a >= OS_REGS && a < OS_REGS + 0x40)) {
            s->r[a / 4] = 0;
        }
    }
    if (s->clocks) {   /* as the boot loader leaves them */
        for (int i = 0; i < 4; i++) {
            s->r[PLL(i) / 4] = pll[i].multiply | pll[i].divide2 << 12;
            s->r[PLL(i) / 4 + 1] = pll[i].divide | 1 << 6 | 1 << 12;
        }
        s->r[PLL_MODE / 4] = 0x15;
        s->r[PLL_MODE2 / 4] = 1;
    }
}

static void regs_realize(DeviceState *dev, Error **errp)
{
    Regs *s = RV1106_REGS(dev);

    s->r = g_new0(uint32_t, s->size / 4);
    memory_region_init_io(&s->mem, OBJECT(s), &regs_ops, s, TYPE_RV1106_REGS, s->size);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mem);
}

static const Property regs_properties[] = {
    DEFINE_PROP_UINT32("size", Regs, size, 0x1000),
    DEFINE_PROP_BOOL("masked", Regs, masked, false),
    DEFINE_PROP_BOOL("clocks", Regs, clocks, false),
};

static void regs_class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = regs_realize;
    device_class_set_legacy_reset(dc, regs_reset);
    device_class_set_props(dc, regs_properties);
}

/* Analog inputs, chip number, temperature, random numbers, ring oscillator --- */

OBJECT_DECLARE_SIMPLE_TYPE(Small, RV1106_SMALL)

struct Small {
    SysBusDevice parent_obj;
    MemoryRegion mem;
    qemu_irq irq;
    char *kind;
    uint32_t r[0x4000 / 4];
};

#define ADC_CONTROL     0x000
#define ADC_IRQ_ENABLE  0x104
#define ADC_IRQ         0x110
#define ADC_DATA        0x120

#define OTP_ADDRESS     0x104
#define OTP_DATA        0x124
#define OTP_STATUS      0x304

#define RNG_CONTROL     0x00
#define RNG_STATUS      0x04
#define RNG_IRQ_ENABLE  0x10
#define RNG_IRQ         0x14
#define RNG_DATA        0x20
#define RNG_VERSION     0xf0

static const uint8_t chip_number[128] = {
    [2] = 0x11, 0x06,
    [10] = 'K', '3', 'M', '-', 'E', 'M', 'U', 'L', 'A', 'T', 'O', 'R', '0', '0', '0', '1',
};

static uint64_t small_read(void *opaque, hwaddr a, unsigned size)
{
    Small *s = opaque;
    uint32_t v = s->r[a / 4];

    switch (s->kind[0]) {
    case 'o':   /* otp */
        if (a == OTP_STATUS) {
            v = 6;   /* done */
        } else if (a == OTP_DATA) {
            v = lduw_le_p(chip_number + (s->r[OTP_ADDRESS / 4] & 0x3f) * 2);
        }
        break;
    case 'r':   /* rng */
        if (a >= RNG_DATA && a < RNG_DATA + 0x20) {
            qemu_guest_getrandom_nofail(&v, 4);
        } else if (a == RNG_VERSION) {
            v = 0x46bc;
        } else if (a == RNG_STATUS) {
            v = 1 << 9;   /* seeded */
        }
        break;
    }
    return v;
}

static void small_write(void *opaque, hwaddr a, uint64_t v, unsigned size)
{
    Small *s = opaque;

    switch (s->kind[0]) {
    case 'a':   /* adc */
        if (a == ADC_IRQ) {
            s->r[a / 4] &= ~v;
        } else {
            s->r[a / 4] = v >> 16 ? rv1106_masked(s->r[a / 4], v) : v;
            if (a == ADC_CONTROL && s->r[0] & 1 << 4) {
                s->r[0] &= ~(1 << 4);
                s->r[ADC_DATA / 4 + (s->r[0] & 15)] = 1023;   /* pulled up, nothing connected */
                s->r[ADC_IRQ / 4] |= 1;
            }
        }
        qemu_set_irq(s->irq, s->r[ADC_IRQ / 4] & s->r[ADC_IRQ_ENABLE / 4] & 1);
        break;
    case 'r':
        if (a == RNG_IRQ) {
            s->r[a / 4] &= ~v;
        } else {
            s->r[a / 4] = v;
            if (a == RNG_CONTROL && v) {
                s->r[RNG_IRQ / 4] |= v == 1 ? 1 : 2;
            }
        }
        qemu_set_irq(s->irq, (s->r[RNG_IRQ / 4] & s->r[RNG_IRQ_ENABLE / 4]) != 0);
        break;
    default:
        s->r[a / 4] = v;
    }
}

static const MemoryRegionOps small_ops = {
    .read = small_read,
    .write = small_write,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void small_reset(DeviceState *dev)
{
    Small *s = RV1106_SMALL(dev);

    memset(s->r, 0, sizeof(s->r));
    qemu_irq_lower(s->irq);
}

static void small_realize(DeviceState *dev, Error **errp)
{
    Small *s = RV1106_SMALL(dev);

    memory_region_init_io(&s->mem, OBJECT(s), &small_ops, s, s->kind, sizeof(s->r));
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq);
}

static const Property small_properties[] = {
    DEFINE_PROP_STRING("kind", Small, kind),
};

static void small_class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = small_realize;
    device_class_set_legacy_reset(dc, small_reset);
    device_class_set_props(dc, small_properties);
}

/* Pins ------------------------------------------------------------------- */

OBJECT_DECLARE_SIMPLE_TYPE(Gpio, RV1106_GPIO)

struct Gpio {
    SysBusDevice parent_obj;
    MemoryRegion mem;
    qemu_irq irq;
    uint32_t in, edges, output;
    uint32_t r[0x80 / 4];
};

enum { G_OUT = 0x00, G_DIR = 0x08, G_IRQ_ON = 0x10, G_IRQ_MASK = 0x18, G_IRQ_EDGE = 0x20,
       G_IRQ_HIGH = 0x28, G_IRQ_BOTH = 0x30, G_IRQ_STATUS = 0x50, G_IRQ_RAW = 0x58,
       G_IRQ_CLEAR = 0x60, G_LEVEL = 0x70, G_VERSION = 0x78 };

/* 32 pins in two registers with 16 each */
static uint32_t pins(Gpio *s, int a)
{
    return (s->r[a / 4] & 0xffff) | s->r[a / 4 + 1] << 16;
}

static uint32_t gpio_raw(Gpio *s)
{
    uint32_t level = s->in ^ ~pins(s, G_IRQ_HIGH), edge = pins(s, G_IRQ_EDGE) | pins(s, G_IRQ_BOTH);

    return (level & ~edge) | (s->edges & edge);
}

static void gpio_update(Gpio *s)
{
    s->output = pins(s, G_OUT) & pins(s, G_DIR);
    qemu_set_irq(s->irq, (gpio_raw(s) & pins(s, G_IRQ_ON) & ~pins(s, G_IRQ_MASK)) != 0);
}

static void gpio_set(void *opaque, int n, int level)
{
    Gpio *s = opaque;
    uint32_t bit = 1u << n, old = s->in;

    s->in = level ? s->in | bit : s->in & ~bit;
    if (old != s->in && (pins(s, G_IRQ_BOTH) & bit || !(pins(s, G_IRQ_HIGH) & bit) == !level)) {
        s->edges |= bit;
    }
    gpio_update(s);
}

static uint64_t gpio_read(void *opaque, hwaddr a, unsigned size)
{
    Gpio *s = opaque;

    switch (a) {
    case G_IRQ_STATUS:
        return gpio_raw(s) & pins(s, G_IRQ_ON) & ~pins(s, G_IRQ_MASK);
    case G_IRQ_RAW:
        return gpio_raw(s);
    case G_LEVEL:
        return (s->in & ~pins(s, G_DIR)) | s->output;
    case G_VERSION:
        return 0x0101157c;
    }
    return s->r[a / 4];
}

static void gpio_write(void *opaque, hwaddr a, uint64_t v, unsigned size)
{
    Gpio *s = opaque;

    if ((a & ~4) == G_IRQ_CLEAR) {
        s->edges &= ~((v & v >> 16 & 0xffff) << (a & 4 ? 16 : 0));
    } else if (a < G_IRQ_STATUS) {
        s->r[a / 4] = rv1106_masked(s->r[a / 4], v);
    }
    gpio_update(s);
}

static const MemoryRegionOps gpio_ops = {
    .read = gpio_read,
    .write = gpio_write,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void gpio_reset(DeviceState *dev)
{
    Gpio *s = RV1106_GPIO(dev);

    memset(s->r, 0, sizeof(s->r));
    s->edges = 0;
    gpio_update(s);
}

static void gpio_init(Object *obj)
{
    Gpio *s = RV1106_GPIO(obj);

    memory_region_init_io(&s->mem, obj, &gpio_ops, s, TYPE_RV1106_GPIO, sizeof(s->r));
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq);
    qdev_init_gpio_in(DEVICE(s), gpio_set, 32);
    object_property_add_uint32_ptr(obj, "output", &s->output, OBJ_PROP_FLAG_READ);
}

static void gpio_class_init(ObjectClass *klass, void *data)
{
    device_class_set_legacy_reset(DEVICE_CLASS(klass), gpio_reset);
}

/* Four outputs with pulses: buzzer, backlight, core voltage --------------- */

OBJECT_DECLARE_SIMPLE_TYPE(Pwm, RV1106_PWM)

struct Pwm {
    SysBusDevice parent_obj;
    MemoryRegion mem;
    uint32_t period[4], duty[4];   /* ns, for whoever looks from outside */
    uint32_t r[16];
};

#define PWM_CLOCK 1188000000  /* as the kernel sees it: no divider is set */

static uint64_t pwm_read(void *opaque, hwaddr a, unsigned size)
{
    Pwm *s = opaque;

    return s->r[a / 4];
}

static void pwm_write(void *opaque, hwaddr a, uint64_t v, unsigned size)
{
    Pwm *s = opaque;
    int n = a / 16;
    uint32_t *r = s->r + n * 4;   /* count, period, duty, control */

    s->r[a / 4] = v;
    s->period[n] = r[3] & 1 ? (uint64_t)r[1] * 1000000000 / PWM_CLOCK : 0;
    s->duty[n] = r[3] & 1 ? (uint64_t)r[2] * 1000000000 / PWM_CLOCK : 0;
}

static const MemoryRegionOps pwm_ops = {
    .read = pwm_read,
    .write = pwm_write,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void pwm_reset(DeviceState *dev)
{
    Pwm *s = RV1106_PWM(dev);

    memset(s->r, 0, sizeof(s->r));
    memset(s->period, 0, sizeof(s->period));
    memset(s->duty, 0, sizeof(s->duty));
}

static void pwm_init(Object *obj)
{
    Pwm *s = RV1106_PWM(obj);

    memory_region_init_io(&s->mem, obj, &pwm_ops, s, TYPE_RV1106_PWM, sizeof(s->r));
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mem);
    for (int i = 0; i < 4; i++) {
        g_autofree char *period = g_strdup_printf("period%d", i);
        g_autofree char *duty = g_strdup_printf("duty%d", i);
        object_property_add_uint32_ptr(obj, period, &s->period[i], OBJ_PROP_FLAG_READ);
        object_property_add_uint32_ptr(obj, duty, &s->duty[i], OBJ_PROP_FLAG_READ);
    }
}

static void pwm_class_init(ObjectClass *klass, void *data)
{
    device_class_set_legacy_reset(DEVICE_CLASS(klass), pwm_reset);
}

static const TypeInfo types[] = {
    { .name = TYPE_RV1106_REGS, .parent = TYPE_SYS_BUS_DEVICE,
      .instance_size = sizeof(Regs), .class_init = regs_class_init },
    { .name = TYPE_RV1106_SMALL, .parent = TYPE_SYS_BUS_DEVICE,
      .instance_size = sizeof(Small), .class_init = small_class_init },
    { .name = TYPE_RV1106_GPIO, .parent = TYPE_SYS_BUS_DEVICE, .instance_size = sizeof(Gpio),
      .instance_init = gpio_init, .class_init = gpio_class_init },
    { .name = TYPE_RV1106_PWM, .parent = TYPE_SYS_BUS_DEVICE, .instance_size = sizeof(Pwm),
      .instance_init = pwm_init, .class_init = pwm_class_init },
};
DEFINE_TYPES(types)
