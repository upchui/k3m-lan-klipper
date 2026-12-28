# A stand-in for the printer: two simulated MCUs on /dev/ttyS3 and /dev/ttyS0,
# a fake GoKlipper that holds them, a fake ACE Pro, and the tools that the real
# printer has: Rinkhals' own tools.sh, BusyBox, jq and socat 1.7.4.4.
# The app under test is the real one from printer-app/.
# Build context: the root of this repo.
ARG DEBIAN_SIM_IMAGE
ARG BUSYBOX_SIM_IMAGE
ARG BUSYBOX_SH_IMAGE

FROM ${BUSYBOX_SIM_IMAGE} AS busybox
FROM ${BUSYBOX_SH_IMAGE} AS busybox-sh

FROM ${DEBIAN_SIM_IMAGE} AS build
ARG KLIPPER_REPO KLIPPER_COMMIT RINKHALS_REPO RINKHALS_COMMIT ACEPRO_REPO ACEPRO_COMMIT
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates gcc git libc6-dev make patch python3
COPY docker/fetch.sh /usr/local/bin/
RUN fetch.sh "$KLIPPER_REPO" "$KLIPPER_COMMIT" /src/klipper \
 && fetch.sh "$RINKHALS_REPO" "$RINKHALS_COMMIT" /src/rinkhals \
 && fetch.sh "$ACEPRO_REPO" "$ACEPRO_COMMIT" /src/acepro
# From a firmware that the Klipper fork builds for Kobra boards. Which firmware
# the Kobra 3 Max has is an open question.
COPY tests/sim/extract-dict.py /src/
RUN python3 /src/extract-dict.py /src/klipper/mcu_build/2.0.12/firmware_v2.0.12_20260907.bin /src/kobra.dict
COPY tests/sim/mcu/ /src/mcu/
RUN cd /src/klipper \
 && patch -p1 < /src/mcu/linux.patch \
 && cp /src/mcu/gpio.c /src/mcu/gpio.h src/linux/ \
 && cp /src/mcu/tmcuart.c /src/mcu/sensor_cs1237.c src/ \
 && echo CONFIG_MACH_LINUX=y > .config \
 && make olddefconfig \
 && make -j4

FROM ${DEBIAN_SIM_IMAGE}
RUN apt-get update \
 && apt-get install -y --no-install-recommends dropbear-bin iproute2 jq python3 socat tini unzip \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /src/klipper/out/klipper.elf /sim/mcu
COPY --from=build /src/rinkhals/files/3-rinkhals/tools.sh /useremain/rinkhals/test/tools.sh
# For test_config.py
COPY --from=build /src/kobra.dict /src/acepro/config/ /sim/reference/
COPY --from=busybox /bin/busybox /sim/busybox
COPY --from=busybox-sh /bin/busybox /sim/busybox-sh
COPY tests/sim/printer/ emulator/printer/ace.py emulator/printer/ace2.py /sim/
COPY printer-app/90-lan-tunnel-k3m/ /useremain/home/rinkhals/apps/90-lan-tunnel-k3m/
RUN /sim/install.sh
ENTRYPOINT ["tini", "-g", "--", "/sim/boot.sh"]
