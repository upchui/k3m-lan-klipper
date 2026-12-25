#!/bin/sh
# Adapt the kernel source in the current directory to the emulated printer. Every
# change is checked: a sed that finds nothing would go unnoticed.
set -eu

replace() { # FILE OLD NEW
    grep -qF -- "$2" "$1" || { echo "patch.sh: '$2' is not in $1" >&2; exit 1; }
    sed -i "s|$(printf %s "$2" | sed 's/[][\.*^$|]/\\&/g')|$3|" "$1"
}

# The serial console of the printer is ttyFIQ0
replace drivers/tty/serial/amba-pl011.c '.dev_name		= "ttyAMA"' '.dev_name		= "ttyFIQ"'
replace drivers/tty/serial/amba-pl011.c '.name		= "ttyAMA"' '.name		= "ttyFIQ"'

# QEMU's serial card has a clock for 115200 baud. The MCUs use 576000, and
# printer/start.py gives the card a faster clock.
sed -i '/^	\[pbn_b0_4_115200\] = {/,/^	}/s/115200,/4608000,/' drivers/tty/serial/8250/8250_pci.c
grep -q 4608000 drivers/tty/serial/8250/8250_pci.c

# QEMU has an SD card where the printer has an eMMC. The printer's udev rules
# would mount every partition of an SD card.
replace drivers/mmc/core/bus.c 'return sprintf(buf, "SD\\n");' 'return sprintf(buf, "MMC\\\\n");'

# Buzzer, backlight, touch panel
cp "$(dirname "$0")/k3m-board.c" drivers/input/touchscreen/
echo 'obj-y += k3m-board.o' >> drivers/input/touchscreen/Makefile
replace drivers/virtio/virtio_input.c '#include <linux/input/mt.h>' '#include <linux/input/mt.h>\
void k3m_touch_setup(struct input_dev *dev);\
void k3m_touch_event(struct input_dev *dev, unsigned int type, unsigned int code, int value);'
replace drivers/virtio/virtio_input.c '		input_event(vi->idev,' '		k3m_touch_event(vi->idev,'
replace drivers/virtio/virtio_input.c '	virtio_device_ready(vdev);' '	k3m_touch_setup(vi->idev);\
	virtio_device_ready(vdev);'
