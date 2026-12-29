# The printer's computer as a virtual machine: QEMU with the hardware from
# qemu/. Anycubic's firmware is not in this image, see firmware.py.
# Build context: the root of this repo.
ARG DEBIAN_SIM_IMAGE
ARG PYTHON_RUN_IMAGE

FROM ${PYTHON_RUN_IMAGE} AS qemu
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
    bison bzip2 flex gcc libc6-dev libfdt-dev libglib2.0-dev libpixman-1-dev \
    libusbredirparser-dev make ninja-build patch pkg-config xz-utils zlib1g-dev
ARG EMULATOR_QEMU_URL EMULATOR_QEMU_SHA256
ADD --checksum=sha256:${EMULATOR_QEMU_SHA256} ${EMULATOR_QEMU_URL} /qemu.tar.xz
RUN mkdir -p /qemu/build && tar xf /qemu.tar.xz -C /qemu --strip-components=1 --exclude='*/roms/*'
WORKDIR /qemu/build
COPY emulator/printer/qemu/ /qemu/hw/arm/rv1106/
RUN cd .. \
 && patch -p1 < hw/arm/rv1106/qemu.patch \
 && mv hw/arm/rv1106/k3m.mak configs/devices/arm-softmmu/ \
 && echo "source rv1106/Kconfig" >> hw/arm/Kconfig \
 && sed -i "s/^hw_arch += .*/subdir('rv1106')\n&/" hw/arm/meson.build
RUN ../configure --target-list=arm-softmmu --without-default-features --without-default-devices \
        --with-devices-arm=k3m --enable-tcg --enable-vnc --enable-pixman --enable-usb-redir \
        --enable-fdt=system --enable-tools --disable-docs \
 && nice ninja -j4 qemu-system-arm qemu-img qemu-io \
 && strip qemu-system-arm qemu-img qemu-io

FROM ${PYTHON_RUN_IMAGE} AS mcu
RUN apt-get update \
 && apt-get install -y --no-install-recommends gcc libc6-dev libunicorn-dev
COPY emulator/mcu/ emulator/printer/qemu/clock.h /src/
RUN gcc -O2 -Wall -o /mcu /src/mcu.c /src/devices.c -lunicorn -lpthread -lm -lutil

# Our app as the package that goes on the USB stick, see printer-app/build-swu.sh
FROM ${DEBIAN_SIM_IMAGE} AS app
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates git zip
ARG RINKHALS_APPS_REPO RINKHALS_APPS_COMMIT
COPY docker/fetch.sh /usr/local/bin/
RUN fetch.sh "$RINKHALS_APPS_REPO" "$RINKHALS_APPS_COMMIT" /src && ln -s /src/build /build
COPY printer-app/90-lan-tunnel-k3m/ /app/90-lan-tunnel-k3m/
RUN KOBRA_MODEL_CODE=K3M sh /build/build-swu.sh /app/90-lan-tunnel-k3m /app.swu

FROM ${PYTHON_RUN_IMAGE}
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
    device-tree-compiler e2fsprogs iproute2 libfdt1 libglib2.0-0t64 libpixman-1-0 \
    libunicorn2t64 libusbredirparser1t64 mtools tini unzip zip zlib1g \
 && rm -rf /var/lib/apt/lists/*
COPY --from=qemu /qemu/build/qemu-system-arm /qemu/build/qemu-img /qemu/build/qemu-io /usr/local/bin/
COPY --from=qemu /qemu/pc-bios/keymaps/en-us /usr/local/share/qemu/keymaps/
COPY --from=mcu /mcu /emulator/
COPY --from=app /app.swu /emulator/
COPY emulator/printer/*.py emulator/viewer/world.py /emulator/
ENTRYPOINT ["tini", "--", "python3", "-u", "/emulator/start.py"]
