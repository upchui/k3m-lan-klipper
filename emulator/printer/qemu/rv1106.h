/*
 * Rockchip RV1106, the chip of the Kobra 3 Max's computer.
 *
 * Rockchip publishes no manual with the registers. They are taken from its
 * Linux drivers: https://github.com/rockchip-linux/kernel, branch develop-5.10.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef RV1106_H
#define RV1106_H

#define TYPE_RV1106_REGS  "rv1106-regs"
#define TYPE_RV1106_SMALL "rv1106-small"
#define TYPE_RV1106_GPIO  "rv1106-gpio"
#define TYPE_RV1106_PWM   "rv1106-pwm"
#define TYPE_RV1106_MMC   "rv1106-mmc"
#define TYPE_RV1106_VOP   "rv1106-vop"
#define TYPE_RV1106_I2C   "rv1106-i2c"
#define TYPE_XPT7603      "xpt7603"

void rv1106_clock_open(const char *path);
void rv1106_clock_set_real_time(bool on);

/* Most registers have 16 bits. The upper half of what is written says which
 * of them change, so that no driver has to read before it writes. */
static inline uint32_t rv1106_masked(uint32_t old, uint32_t value)
{
    uint32_t mask = value >> 16;

    return (old & ~mask) | (value & mask);
}

#endif
