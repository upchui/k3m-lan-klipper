// The parts of the Kobra 3 Max mainboard that QEMU does not have: buzzer (a PWM
// output), backlight and the resistive touch panel. Built into the kernel.
//
// What the software does with buzzer and backlight goes to the kernel log, where
// the emulator picks it up. Touches come from QEMU's tablet, see patch.sh.
//
// This file may be distributed under the terms of the GNU GPLv2 license.
#include <linux/backlight.h>
#include <linux/init.h>
#include <linux/input.h>
#include <linux/math64.h>
#include <linux/platform_device.h>
#include <linux/pwm.h>

/* Buzzer: pwmchip0, channel 0 */

static int k3m_pwm_apply(struct pwm_chip *chip, struct pwm_device *pwm,
			 const struct pwm_state *state)
{
	if (state->enabled != pwm->state.enabled)
		pr_info("k3m: buzzer %d %llu\n", state->enabled,
			state->period ? div64_u64(NSEC_PER_SEC, state->period) : 0);
	return 0;
}

static const struct pwm_ops k3m_pwm_ops = {
	.apply = k3m_pwm_apply,
	.owner = THIS_MODULE,
};

static struct pwm_chip k3m_pwm = {
	.ops = &k3m_pwm_ops,
	.base = 0,
	.npwm = 1,
};

/* Backlight */

static int k3m_backlight_update(struct backlight_device *bl)
{
	pr_info("k3m: backlight %d\n", backlight_is_blank(bl) ? 0 : bl->props.brightness);
	return 0;
}

static const struct backlight_ops k3m_backlight_ops = {
	.update_status = k3m_backlight_update,
};

static int k3m_probe(struct platform_device *pdev)
{
	static const struct backlight_properties props = {
		.type = BACKLIGHT_RAW, .max_brightness = 255, .brightness = 200,
	};
	struct backlight_device *bl;
	int ret;

	k3m_pwm.dev = &pdev->dev;
	ret = pwmchip_add(&k3m_pwm);
	if (ret)
		return ret;
	bl = devm_backlight_device_register(&pdev->dev, "backlight", &pdev->dev,
					    NULL, &k3m_backlight_ops, &props);
	return PTR_ERR_OR_ZERO(bl);
}

static struct platform_driver k3m_driver = {
	.driver = { .name = "k3m-board" },
	.probe = k3m_probe,
};

static int __init k3m_init(void)
{
	platform_driver_register(&k3m_driver);
	return PTR_ERR_OR_ZERO(platform_device_register_simple("k3m-board", -1, NULL, 0));
}
device_initcall(k3m_init);

/*
 * Touch panel. The original one, an XPT7603, is not calibrated. The firmware has
 * its calibration in tslib's pointercal and converts
 *   x = (A * raw_x + B * raw_y + C) / 65536,  y = (D * raw_x + E * raw_y + F) / 65536
 * So this does the opposite with the place on the screen.
 */
#define A 69649LL
#define B -1105LL
#define C -505187LL
#define D -518LL
#define E -73380LL
#define F 18838566LL

static int touch_x, touch_y, touch_down, touch_was_down;

// Turn QEMU's tablet into the touch panel, before it is registered
void k3m_touch_setup(struct input_dev *dev)
{
	if (!test_bit(ABS_X, dev->absbit))
		return;
	dev->name = "Xptek xpt7603 TouchScreen";
	bitmap_zero(dev->evbit, EV_CNT);
	bitmap_zero(dev->keybit, KEY_CNT);
	bitmap_zero(dev->relbit, REL_CNT);
	__clear_bit(INPUT_PROP_POINTER, dev->propbit);
	__set_bit(INPUT_PROP_DIRECT, dev->propbit);
	input_set_capability(dev, EV_KEY, BTN_TOUCH);
	input_set_abs_params(dev, ABS_X, 0, 480, 0, 0);
	input_set_abs_params(dev, ABS_Y, 0, 272, 0, 0);
	input_set_abs_params(dev, ABS_PRESSURE, 0, 255, 0, 0);
}

void k3m_touch_event(struct input_dev *dev, unsigned int type, unsigned int code, int value)
{
	if (type == EV_ABS && code == ABS_X) {
		touch_x = value * 480 / 32768;
	} else if (type == EV_ABS && code == ABS_Y) {
		touch_y = value * 272 / 32768;
	} else if (type == EV_KEY && code == BTN_LEFT) {
		touch_down = value;
	} else if (type == EV_SYN && (touch_down || touch_was_down)) {
		s64 x = touch_x * 65536LL - C, y = touch_y * 65536LL - F;

		if (touch_down) {
			input_report_abs(dev, ABS_X, div64_s64(E * x - B * y, A * E - B * D));
			input_report_abs(dev, ABS_Y, div64_s64(A * y - D * x, A * E - B * D));
		}
		input_report_abs(dev, ABS_PRESSURE, touch_down ? 200 : 0);
		input_report_key(dev, BTN_TOUCH, touch_down);
		input_sync(dev);
		touch_was_down = touch_down;
	}
}
