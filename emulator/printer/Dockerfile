# The printer's computer as a virtual machine: QEMU with a kernel of the
# printer's version. Anycubic's firmware is not in this image, see firmware.py.
# Build context: the root of this repo.
ARG DEBIAN_SIM_IMAGE
ARG PYTHON_RUN_IMAGE

FROM ${DEBIAN_SIM_IMAGE} AS kernel
RUN apt-get update \
 && apt-get install -y --no-install-recommends bc bison flex gcc libc6-dev make patch xz-utils \
    gcc-arm-linux-gnueabihf libgmp-dev libmpc-dev perl
ARG EMULATOR_KERNEL_URL EMULATOR_KERNEL_SHA256
ADD --checksum=sha256:${EMULATOR_KERNEL_SHA256} ${EMULATOR_KERNEL_URL} /linux.tar.xz
RUN mkdir /linux && tar xf /linux.tar.xz -C /linux --strip-components=1
WORKDIR /linux
COPY emulator/printer/kernel/ /k3m/
ENV ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-
# No more than 2 CPUs, like the emulator itself
RUN /k3m/patch.sh \
 && KCONFIG_ALLCONFIG=/k3m/config make -s allnoconfig \
 && sed -n 's/^\(CONFIG_[A-Z0-9_a-z]*=[ym]\)$/\1/p' /k3m/config | while read -r option; do \
        grep -qx "$option" .config || echo "not set: $option"; done | tee /missing \
 && test ! -s /missing \
 && nice -n 19 make -s -j2 zImage \
 && cp arch/arm/boot/zImage /zImage

FROM ${PYTHON_RUN_IMAGE} AS mcu
RUN apt-get update \
 && apt-get install -y --no-install-recommends gcc libc6-dev libunicorn-dev
COPY emulator/mcu/ /src/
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
    e2fsprogs iproute2 libunicorn2t64 mtools qemu-system-arm qemu-utils tini unzip \
 && rm -rf /var/lib/apt/lists/*
COPY --from=kernel /zImage /emulator/
COPY --from=mcu /mcu /emulator/
COPY --from=app /app.swu /emulator/
COPY emulator/printer/*.py emulator/viewer/world.py /emulator/
ENTRYPOINT ["tini", "-g", "--", "python3", "-u", "/emulator/start.py"]
