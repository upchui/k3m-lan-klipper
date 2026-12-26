/*
 * RV1106: the part that sends the picture to the screen, called VOP. See
 * drivers/gpu/drm/rockchip/rockchip_drm_vop.c and rk3366_lit in
 * rockchip_vop_reg.c.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "qemu/timer.h"
#include "exec/address-spaces.h"
#include "hw/irq.h"
#include "hw/sysbus.h"
#include "ui/console.h"
#include "hw/display/framebuffer.h"
#include "rv1106.h"

#define WIDTH  480
#define HEIGHT 272
#define FRAME  (560 * 312 * 1000000000ull / 10416666)   /* ns, blanking included */

OBJECT_DECLARE_SIMPLE_TYPE(Vop, RV1106_VOP)

struct Vop {
    SysBusDevice parent_obj;
    MemoryRegion mem;
    MemoryRegionSection ram;
    QemuConsole *console;
    QEMUTimer frame;
    qemu_irq irq;
    bool redraw;
    uint32_t raw, r[0x1000 / 4];
};

enum { V_SYSTEM = 0x18, V_INT_ON = 0x34, V_INT_CLEAR = 0x38, V_INT = 0x3c, V_FORMAT = 0x90,
       V_STRIDE = 0x98, V_ADDRESS = 0xa0, V_SIZE = 0xa4 };

enum { INT_FRAME = 1 << 0, INT_FRAME_NEW = 1 << 1, INT_LINE = 1 << 3, INT_LINE2 = 1 << 4,
       INT_STOPPED = 1 << 8 };

static void update(Vop *s)
{
    qemu_set_irq(s->irq, (s->raw & s->r[V_INT_ON / 4]) != 0);
}

static void frame(void *opaque)
{
    Vop *s = opaque;

    s->raw |= INT_FRAME | INT_FRAME_NEW | INT_LINE | INT_LINE2;
    update(s);
    /* The kernel asks for this only while something changes */
    if (s->r[V_INT_ON / 4] & (INT_FRAME | INT_FRAME_NEW | INT_LINE | INT_LINE2)) {
        timer_mod(&s->frame, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + FRAME);
    }
}

static uint64_t vop_read(void *opaque, hwaddr a, unsigned size)
{
    Vop *s = opaque;

    return a == V_INT ? (s->raw & s->r[V_INT_ON / 4]) | s->raw << 16 : s->r[a / 4];
}

static void vop_write(void *opaque, hwaddr a, uint64_t v, unsigned size)
{
    Vop *s = opaque;

    switch (a) {
    case V_INT_CLEAR:
        s->raw &= ~(v & v >> 16);
        break;
    case V_INT_ON:
        s->r[a / 4] = rv1106_masked(s->r[a / 4], v);
        if (s->r[a / 4] && !timer_pending(&s->frame)) {
            timer_mod(&s->frame, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + FRAME);
        }
        break;
    case V_SYSTEM:
        if (v & 2 && !(s->r[a / 4] & 2)) {
            s->raw |= INT_STOPPED;
        }
        /* fall through */
    default:
        s->redraw |= s->r[a / 4] != v;
        s->r[a / 4] = v;
    }
    update(s);
}

static const MemoryRegionOps vop_ops = {
    .read = vop_read,
    .write = vop_write,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void draw_32(void *opaque, uint8_t *to, const uint8_t *from, int width, int pitch)
{
    memcpy(to, from, width * 4);
}

static void draw_24(void *opaque, uint8_t *to, const uint8_t *from, int width, int pitch)
{
    for (; width--; to += 4, from += 3) {
        *(uint32_t *)to = from[0] | from[1] << 8 | from[2] << 16;
    }
}

static void draw_16(void *opaque, uint8_t *to, const uint8_t *from, int width, int pitch)
{
    for (; width--; to += 4, from += 2) {
        uint32_t p = lduw_le_p(from);
        *(uint32_t *)to = (p & 0xf800) << 8 | (p & 0x7e0) << 5 | (p & 0x1f) << 3;
    }
}

static void vop_update_display(void *opaque)
{
    static const struct { drawfn draw; int bytes; } formats[8] = {
        { draw_32, 4 }, { draw_24, 3 }, { draw_16, 2 },
    };
    Vop *s = opaque;
    DisplaySurface *surface = qemu_console_surface(s->console);
    uint32_t control = s->r[V_FORMAT / 4], format = control >> 4 & 7;
    int width = MIN((s->r[V_SIZE / 4] & 0xfff) + 1, WIDTH);
    int height = MIN((s->r[V_SIZE / 4] >> 16 & 0xfff) + 1, HEIGHT);
    int stride = (s->r[V_STRIDE / 4] & 0x1fff) * 4, first = 0, last = 0;

    if (!(control & 1) || s->r[V_SYSTEM / 4] & 2 || !formats[format].draw || !stride) {
        if (s->redraw) {
            memset(surface_data(surface), 0, surface_stride(surface) * HEIGHT);
            dpy_gfx_update(s->console, 0, 0, WIDTH, HEIGHT);
            s->redraw = false;
        }
        return;
    }
    if (s->redraw) {
        framebuffer_update_memory_section(&s->ram, get_system_memory(),
                                          s->r[V_ADDRESS / 4], height, stride);
    }
    framebuffer_update_display(surface, &s->ram, width, height, stride,
                               surface_stride(surface), 0, s->redraw,
                               formats[format].draw, s, &first, &last);
    s->redraw = false;
    if (first >= 0) {
        dpy_gfx_update(s->console, 0, first, width, last - first + 1);
    }
}

static void vop_invalidate(void *opaque)
{
    Vop *s = opaque;

    s->redraw = true;
}

static const GraphicHwOps vop_graphics = {
    .invalidate = vop_invalidate,
    .gfx_update = vop_update_display,
};

static void vop_reset(DeviceState *dev)
{
    Vop *s = RV1106_VOP(dev);

    timer_del(&s->frame);
    memset(s->r, 0, sizeof(s->r));
    s->raw = 0;
    s->redraw = true;
    qemu_irq_lower(s->irq);
}

static void vop_realize(DeviceState *dev, Error **errp)
{
    Vop *s = RV1106_VOP(dev);

    memory_region_init_io(&s->mem, OBJECT(s), &vop_ops, s, TYPE_RV1106_VOP, sizeof(s->r));
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq);
    timer_init_ns(&s->frame, QEMU_CLOCK_VIRTUAL, frame, s);
    s->console = graphic_console_init(dev, 0, &vop_graphics, s);
    qemu_console_resize(s->console, WIDTH, HEIGHT);
}

static void vop_class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = vop_realize;
    device_class_set_legacy_reset(dc, vop_reset);
}

static const TypeInfo types[] = {
    { .name = TYPE_RV1106_VOP, .parent = TYPE_SYS_BUS_DEVICE,
      .instance_size = sizeof(Vop), .class_init = vop_class_init },
};
DEFINE_TYPES(types)
