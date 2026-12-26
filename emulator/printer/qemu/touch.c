/*
 * RV1106: the I2C controller (drivers/i2c/busses/i2c-rk3x.c) and the touch
 * chip on it. The driver of the chip, an XPT7603, is not published. What it
 * asks for was read from the printer's kernel.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "hw/i2c/i2c.h"
#include "hw/irq.h"
#include "hw/sysbus.h"
#include "ui/input.h"
#include "rv1106.h"

OBJECT_DECLARE_SIMPLE_TYPE(I2c, RV1106_I2C)

struct I2c {
    SysBusDevice parent_obj;
    MemoryRegion mem;
    qemu_irq irq;
    I2CBus *bus;
    uint32_t r[0x300 / 4];
};

enum { I_CONTROL = 0x00, I_READ_ADDRESS = 0x08, I_READ_REGISTER = 0x0c, I_WRITE_COUNT = 0x10,
       I_READ_COUNT = 0x14, I_INT_ON = 0x18, I_INT = 0x1c, I_WRITE_DATA = 0x100,
       I_READ_DATA = 0x200 };

enum { ON = 1 << 0, START = 1 << 3, STOP = 1 << 4 };

enum { INT_WRITTEN = 1 << 2, INT_READ = 1 << 3, INT_START = 1 << 4, INT_STOP = 1 << 5,
       INT_REFUSED = 1 << 6 };

static uint8_t byte(uint32_t *r, int n)
{
    return r[n / 4] >> (n % 4 * 8);
}

static void write_bytes(I2c *s, int count)
{
    uint32_t *data = s->r + I_WRITE_DATA / 4;
    int refused = 0;

    for (int i = 0; i < MIN(count, 32); i++) {
        if (!i && s->r[I_CONTROL / 4] & START && !i2c_bus_busy(s->bus)) {
            refused |= i2c_start_transfer(s->bus, byte(data, 0) >> 1, byte(data, 0) & 1);
        } else {
            refused |= i2c_send(s->bus, byte(data, i));
        }
    }
    s->r[I_INT / 4] |= INT_WRITTEN | (refused ? INT_REFUSED : 0);
}

static void read_bytes(I2c *s, int count)
{
    uint32_t address = s->r[I_READ_ADDRESS / 4], reg = s->r[I_READ_REGISTER / 4];
    uint32_t *data = s->r + I_READ_DATA / 4;

    if ((s->r[I_CONTROL / 4] >> 1 & 3) == 1) {   /* first says which register it wants */
        int refused = 0;
        i2c_end_transfer(s->bus);
        if (reg >> 24) {
            refused |= i2c_start_send(s->bus, address >> 1 & 0x7f);
            for (int i = 0; i < 3 && reg & 1 << (24 + i); i++) {
                refused |= i2c_send(s->bus, reg >> (i * 8));
            }
        }
        refused |= i2c_start_recv(s->bus, address >> 1 & 0x7f);
        if (refused) {
            s->r[I_INT / 4] |= INT_REFUSED;
            return;
        }
    }
    memset(data, 0, 32);
    for (int i = 0; i < MIN(count, 32); i++) {
        data[i / 4] |= (uint32_t)i2c_recv(s->bus) << (i % 4 * 8);
    }
    s->r[I_INT / 4] |= INT_READ;
}

static uint64_t i2c_read(void *opaque, hwaddr a, unsigned size)
{
    I2c *s = opaque;

    return a < sizeof(s->r) ? s->r[a / 4] : 0;
}

static void i2c_write(void *opaque, hwaddr a, uint64_t v, unsigned size)
{
    I2c *s = opaque;

    if (a >= sizeof(s->r)) {
        return;
    }
    if (a == I_INT) {
        s->r[a / 4] &= ~v;
    } else {
        s->r[a / 4] = v;
    }
    switch (a) {
    case I_CONTROL:
        if (!(v & ON) || v & STOP) {
            i2c_end_transfer(s->bus);
        }
        if (v & ON && v & (START | STOP)) {
            s->r[I_INT / 4] |= v & STOP ? INT_STOP : INT_START;
        }
        break;
    case I_WRITE_COUNT:
        write_bytes(s, v);
        break;
    case I_READ_COUNT:
        read_bytes(s, v);
        break;
    }
    qemu_set_irq(s->irq, (s->r[I_INT / 4] & s->r[I_INT_ON / 4]) != 0);
}

static const MemoryRegionOps i2c_ops = {
    .read = i2c_read,
    .write = i2c_write,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void i2c_reset(DeviceState *dev)
{
    I2c *s = RV1106_I2C(dev);

    memset(s->r, 0, sizeof(s->r));
    qemu_irq_lower(s->irq);
}

static void i2c_init(Object *obj)
{
    I2c *s = RV1106_I2C(obj);

    memory_region_init_io(&s->mem, obj, &i2c_ops, s, TYPE_RV1106_I2C, 0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq);
    s->bus = i2c_init_bus(DEVICE(s), "i2c");
}

static void i2c_class_init(ObjectClass *klass, void *data)
{
    device_class_set_legacy_reset(DEVICE_CLASS(klass), i2c_reset);
}

/*
 * A resistive touch panel: the chip measures voltages with 12 bits. 0xc0 asks
 * for X, 0xd0 for Y, 0xe0 and 0xf0 for how firmly the layers touch. Its
 * interrupt line is low as long as they do.
 */
OBJECT_DECLARE_SIMPLE_TYPE(Touch, XPT7603)

struct Touch {
    I2CSlave parent_obj;
    qemu_irq pen;
    int x, y;            /* where the pointer is, 0 to 0x7fff */
    bool down;
    uint8_t ask, bytes;
};

/* The panel does not measure from edge to edge. This undoes /etc/pointercal in
 * the printer's firmware, with which its programs turn what the kernel reports
 * into points of the screen. */
static void panel(Touch *s, int *x, int *y)
{
    static const double a = 69649, b = -1105, c = -505187, d = -518, e = -73380, f = 18838566;
    double u = s->x * 480.0 / 0x8000 * 65536 - c, v = s->y * 272.0 / 0x8000 * 65536 - f;

    *x = (u * e - v * b) / (a * e - b * d) * 4096 / 480 + 4;
    *y = (v * a - u * d) / (a * e - b * d) * 4096 / 272 + 7;
}

static uint8_t touch_receive(I2CSlave *i2c)
{
    Touch *s = XPT7603(i2c);
    int x, y, v = 0;

    panel(s, &x, &y);
    switch (s->ask >> 4) {
    case 0xc:
        v = x;
        break;
    case 0xd:
        v = y;
        break;
    case 0xe:
        v = 1000;
        break;
    case 0xf:
        v = 1300;
        break;
    }
    v = MIN(MAX(v, 0), 4095);
    return s->bytes++ & 1 ? v << 4 : v >> 4;
}

static int touch_send(I2CSlave *i2c, uint8_t v)
{
    XPT7603(i2c)->ask = v;
    return 0;
}

static int touch_event(I2CSlave *i2c, enum i2c_event event)
{
    XPT7603(i2c)->bytes = 0;
    return 0;
}

static void touch_input(DeviceState *dev, QemuConsole *console, InputEvent *event)
{
    Touch *s = XPT7603(dev);

    if (event->type == INPUT_EVENT_KIND_ABS) {
        InputMoveEvent *move = event->u.abs.data;
        *(move->axis == INPUT_AXIS_X ? &s->x : &s->y) = move->value;
    } else if (event->u.btn.data->button == INPUT_BUTTON_LEFT) {
        s->down = event->u.btn.data->down;
    }
}

static void touch_sync(DeviceState *dev)
{
    Touch *s = XPT7603(dev);

    qemu_set_irq(s->pen, !s->down);
}

static const QemuInputHandler touch_handler = {
    .name = "Touch panel",
    .mask = INPUT_EVENT_MASK_BTN | INPUT_EVENT_MASK_ABS,
    .event = touch_input,
    .sync = touch_sync,
};

static void touch_reset(DeviceState *dev)
{
    touch_sync(dev);
}

static void touch_realize(DeviceState *dev, Error **errp)
{
    qdev_init_gpio_out(dev, &XPT7603(dev)->pen, 1);
    qemu_input_handler_register(dev, &touch_handler);
}

static void touch_class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);
    I2CSlaveClass *ic = I2C_SLAVE_CLASS(klass);

    dc->realize = touch_realize;
    device_class_set_legacy_reset(dc, touch_reset);
    ic->event = touch_event;
    ic->send = touch_send;
    ic->recv = touch_receive;
}

static const TypeInfo types[] = {
    { .name = TYPE_RV1106_I2C, .parent = TYPE_SYS_BUS_DEVICE, .instance_size = sizeof(I2c),
      .instance_init = i2c_init, .class_init = i2c_class_init },
    { .name = TYPE_XPT7603, .parent = TYPE_I2C_SLAVE,
      .instance_size = sizeof(Touch), .class_init = touch_class_init },
};
DEFINE_TYPES(types)
