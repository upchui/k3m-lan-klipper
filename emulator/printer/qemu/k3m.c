/*
 * The computer of the Anycubic Kobra 3 Max: an RV1106 with 256 MB of memory,
 * eMMC, screen and touch panel. Everything is where the device tree of the
 * printer's firmware says, so that its kernel runs unchanged.
 *
 * Missing: camera, picture and AI processors, Ethernet, Wi-Fi and Bluetooth.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "qemu/units.h"
#include "qapi/error.h"
#include "exec/address-spaces.h"
#include "hw/arm/boot.h"
#include "hw/boards.h"
#include "hw/char/serial-mm.h"
#include "hw/i2c/i2c.h"
#include "hw/intc/arm_gic.h"
#include "hw/misc/unimp.h"
#include "hw/qdev-properties.h"
#include "hw/qdev-properties-system.h"
#include "hw/sd/sd.h"
#include "hw/usb/hcd-dwc3.h"
#include "system/blockdev.h"
#include "system/system.h"
#include "target/arm/cpu-qom.h"
#include "target/arm/cpu.h"
#include "target/arm/gtimer.h"
#include "rv1106.h"

#define INTERRUPTS 160

static DeviceState *gic;

/* Adds a device at an address, with the number of its interrupt or -1 */
static DeviceState *add(const char *name, DeviceState *dev, hwaddr address, int interrupt)
{
    object_property_add_child(qdev_get_machine(), name, OBJECT(dev));
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, address);
    if (interrupt >= 0) {
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0, qdev_get_gpio_in(gic, interrupt));
    }
    return dev;
}

static void add_regs(const char *name, hwaddr address, uint32_t size, const char *property)
{
    DeviceState *dev = qdev_new(TYPE_RV1106_REGS);

    qdev_prop_set_uint32(dev, "size", size);
    qdev_prop_set_bit(dev, "masked", property != NULL);
    qdev_prop_set_bit(dev, "clocks", property && !strcmp(property, "clocks"));
    add(name, dev, address, -1);
}

static void add_small(const char *kind, hwaddr address, int interrupt)
{
    DeviceState *dev = qdev_new(TYPE_RV1106_SMALL);

    qdev_prop_set_string(dev, "kind", kind);
    add(kind, dev, address, interrupt);
}

static void add_processor(MachineState *machine)
{
    Object *cpu = object_new(machine->cpu_type);
    SysBusDevice *bus;
    DeviceState *dev;

    object_property_set_int(cpu, "cntfrq", 24000000, &error_fatal);
    qdev_realize_and_unref(DEVICE(cpu), NULL, &error_fatal);

    gic = qdev_new(TYPE_ARM_GIC);
    qdev_prop_set_uint32(gic, "num-irq", INTERRUPTS + GIC_INTERNAL);
    qdev_prop_set_uint32(gic, "revision", 2);
    qdev_prop_set_uint32(gic, "num-cpu", 1);
    qdev_prop_set_bit(gic, "has-security-extensions", true);
    bus = SYS_BUS_DEVICE(gic);
    sysbus_realize_and_unref(bus, &error_fatal);
    sysbus_mmio_map(bus, 0, 0xff1f1000);
    sysbus_mmio_map(bus, 1, 0xff1f2000);
    dev = DEVICE(cpu);
    sysbus_connect_irq(bus, 0, qdev_get_gpio_in(dev, ARM_CPU_IRQ));
    sysbus_connect_irq(bus, 1, qdev_get_gpio_in(dev, ARM_CPU_FIQ));
    /* The kernel runs in secure mode and uses the timer of this mode only */
    qdev_connect_gpio_out(dev, GTIMER_SEC, qdev_get_gpio_in(gic, INTERRUPTS + 16 + 13));
    qdev_connect_gpio_out(dev, GTIMER_PHYS, qdev_get_gpio_in(gic, INTERRUPTS + 16 + 14));
}

static void k3m_init(MachineState *machine)
{
    static struct arm_boot_info boot;
    static const struct { hwaddr address; int interrupt; } uart[] = {
        { 0xff4a0000, 25 }, { 0xff4b0000, 26 }, { 0xff4c0000, 27 }, { 0xff4d0000, 28 },
    }, gpio[] = {
        { 0xff380000, 5 }, { 0xff530000, 7 }, { 0xff540000, 9 }, { 0xff550000, 11 },
        { 0xff560000, 13 },
    };
    MemoryRegion *memory = get_system_memory(), *sram = g_new(MemoryRegion, 1);
    MemoryRegion *dma = g_new(MemoryRegion, 1);
    DeviceState *dev, *pins[ARRAY_SIZE(gpio)];
    DriveInfo *drive = drive_get(IF_SD, 0, 0);

    add_processor(machine);
    memory_region_add_subregion(memory, 0, machine->ram);
    memory_region_init_ram(sram, NULL, "rv1106.sram", 256 * KiB, &error_fatal);
    memory_region_add_subregion(memory, 0xff6c0000, sram);
    /* What is missing reads as 0. "-d unimp" shows who asks. */
    create_unimplemented_device("rv1106", 0xff000000, 0xff0000);

    add_regs("settings", 0xff000000, 0x68000, "masked");
    add_regs("clocks", 0xff3a0000, 0x20000, "clocks");
    add_regs("pmu-pins", 0xff388000, 0x1000, "masked");
    add_regs("pins", 0xff538000, 0x40000, "masked");
    add_regs("usb-phy", 0xff3e0000, 0x8000, NULL);
    add_small("adc", 0xff3c0000, 62);
    add_small("otp", 0xff3d0000, -1);
    add_small("rng", 0xff448000, 17);
    add("pwm", qdev_new(TYPE_RV1106_PWM), 0xff350000, -1);
    for (int i = 0; i < ARRAY_SIZE(gpio); i++) {
        g_autofree char *name = g_strdup_printf("gpio%d", i);
        pins[i] = add(name, qdev_new(TYPE_RV1106_GPIO), gpio[i].address, gpio[i].interrupt);
    }
    for (int i = 0; i < ARRAY_SIZE(uart); i++) {
        serial_mm_init(memory, uart[i].address, 2, qdev_get_gpio_in(gic, uart[i].interrupt),
                       1500000, serial_hd(i), DEVICE_LITTLE_ENDIAN);
    }

    /* The kernel waits for the DMA controller before it starts the serial ports.
     * This one has no request lines for them, so it copies the bytes itself. */
    dev = qdev_new("pl330");
    qdev_prop_set_uint8(dev, "num_periph_req", 0);
    object_property_set_link(OBJECT(dev), "memory", OBJECT(memory), &error_fatal);
    add("dma", dev, 0xff420000, 79);
    /* The kernel looks for its name at the end of 16 kB */
    memory_region_init_alias(dma, NULL, "dma-end", sysbus_mmio_get_region(SYS_BUS_DEVICE(dev), 0),
                             0, 4 * KiB);
    memory_region_add_subregion(memory, 0xff423000, dma);
    for (int i = 0; i < 8; i++) {
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), i + 1, qdev_get_gpio_in(gic, 63 + i));
    }

    dev = add("emmc", qdev_new(TYPE_RV1106_MMC), 0xffa90000, 48);
    if (drive) {
        DeviceState *card = qdev_new(TYPE_EMMC);
        qdev_prop_set_drive_err(card, "drive", blk_by_legacy_dinfo(drive), &error_fatal);
        qdev_realize_and_unref(card, qdev_get_child_bus(dev, "sd-bus"), &error_fatal);
    }
    add("wifi", qdev_new(TYPE_RV1106_MMC), 0xffaa0000, 52);   /* no module behind it */

    add("screen", qdev_new(TYPE_RV1106_VOP), 0xff990000, 89);
    dev = add("i2c", qdev_new(TYPE_RV1106_I2C), 0xff470000, 22);
    dev = DEVICE(i2c_slave_create_simple(I2C_BUS(qdev_get_child_bus(dev, "i2c")),
                                         TYPE_XPT7603, 0x48));
    qdev_connect_gpio_out(dev, 0, qdev_get_gpio_in(pins[0], 1));

    dev = qdev_new(TYPE_USB_DWC3);
    object_property_set_uint(OBJECT(dev), "slots", 64, &error_fatal);   /* devices */
    add("usb-controller", dev, 0xffb00000, -1);
    sysbus_connect_irq(SYS_BUS_DEVICE(&USB_DWC3(dev)->sysbus_xhci), 0, qdev_get_gpio_in(gic, 54));

    boot.ram_size = machine->ram_size;
    boot.secure_boot = true;
    boot.psci_conduit = QEMU_PSCI_CONDUIT_DISABLED;
    arm_load_kernel(ARM_CPU(first_cpu), machine, &boot);
}

static void set_clock(Object *machine, const char *path, Error **errp)
{
    rv1106_clock_open(path);
}

static void set_real_time(Object *machine, bool on, Error **errp)
{
    rv1106_clock_set_real_time(on);
}

static void k3m_machine_init(MachineClass *mc)
{
    ObjectClass *class = OBJECT_CLASS(mc);

    object_class_property_add_str(class, "clock", NULL, set_clock);
    object_class_property_add_bool(class, "real-time", NULL, set_real_time);
    mc->desc = "Anycubic Kobra 3 Max (RV1106, Cortex-A7)";
    mc->init = k3m_init;
    mc->block_default_type = IF_SD;
    mc->default_cpu_type = ARM_CPU_TYPE_NAME("cortex-a7");
    mc->default_ram_size = 256 * MiB;
    mc->default_ram_id = "k3m.ram";
    mc->no_parallel = true;
}

DEFINE_MACHINE("k3m", k3m_machine_init)
