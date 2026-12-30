# Klipper with the Kobra modules and the ACE driver, plus socat for the tunnel.
# Build context: the root of this repo. All versions come from versions.env.
ARG PYTHON_BUILD_IMAGE
ARG PYTHON_RUN_IMAGE

FROM ${PYTHON_BUILD_IMAGE} AS build
ARG KLIPPER_REPO KLIPPER_COMMIT KLIPPER_VERSION
ARG ACEPRO_REPO ACEPRO_COMMIT
ARG MAINSAIL_CONFIG_REPO MAINSAIL_CONFIG_COMMIT
COPY docker/fetch.sh /usr/local/bin/
RUN fetch.sh "$KLIPPER_REPO" "$KLIPPER_COMMIT" /src/klipper \
 && fetch.sh "$ACEPRO_REPO" "$ACEPRO_COMMIT" /src/acepro \
 && fetch.sh "$MAINSAIL_CONFIG_REPO" "$MAINSAIL_CONFIG_COMMIT" /src/mainsail-config
COPY docker/klipper/constraints.txt /src/
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir -c /src/constraints.txt \
        -r /src/klipper/scripts/klippy-requirements.txt numpy
COPY ace/ /src/ace/
COPY docker/klipper/print_first_tool.py docker/klipper/print_calibration.py docker/klipper/flow_calibration.py docker/klipper/color_purge.py \
     docker/klipper/wait-for-printer.patch \
     docker/klipper/cancel-while-preparing.patch docker/klipper/restart-after-stop.patch \
     docker/klipper/no-flash-advice.patch docker/klipper/keep-changed-variables.patch \
     docker/klipper/printer-name.patch docker/klipper/settle-after-travel.patch \
     docker/klipper/no-print-during-update.patch docker/klipper/send-earlier.patch \
     docker/klipper/start-of-the-clock.patch /src/
RUN mkdir -p /opt/klipper \
 && cp -r /src/klipper/klippy /src/klipper/COPYING /opt/klipper/ \
 && echo "$KLIPPER_VERSION" > /opt/klipper/klippy/.version \
 && cp -r /src/acepro/extras/. /opt/klipper/klippy/extras/ \
 && cp /src/print_first_tool.py /src/print_calibration.py /src/flow_calibration.py /src/color_purge.py /opt/klipper/klippy/extras/ \
 && patch -d /opt/klipper/klippy/extras -p2 < /src/ace/virtual-port.patch \
 && patch -d /opt/klipper/klippy/extras -p2 < /src/ace/keep-changed-variables.patch \
 && patch -d /opt/klipper/klippy/extras -p2 < /src/settle-after-travel.patch \
 && patch -d /opt/klipper -p1 < /src/wait-for-printer.patch \
 && patch -d /opt/klipper -p1 < /src/cancel-while-preparing.patch \
 && patch -d /opt/klipper -p1 < /src/restart-after-stop.patch \
 && patch -d /opt/klipper -p1 < /src/no-flash-advice.patch \
 && patch -d /opt/klipper -p1 < /src/keep-changed-variables.patch \
 && patch -d /opt/klipper -p1 < /src/printer-name.patch \
 && patch -d /opt/klipper -p1 < /src/no-print-during-update.patch \
 && patch -d /opt/klipper -p1 < /src/send-earlier.patch \
 && patch -d /opt/klipper -p1 < /src/start-of-the-clock.patch \
 && /opt/venv/bin/python /opt/klipper/klippy/chelper/__init__.py \
 && /opt/venv/bin/python -m compileall -q /opt/klipper/klippy
COPY config/ /src/config/
RUN /src/config/build-config.sh /src/acepro /src/mainsail-config /opt/default-config

FROM ${PYTHON_RUN_IMAGE}
# tcpdump listens for the page "LIVE VIEW", without root
RUN apt-get update \
 && apt-get install -y --no-install-recommends libcap2-bin openssh-client socat tcpdump tini \
 && setcap cap_net_raw=ep "$(command -v tcpdump)" \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/venv /opt/venv
COPY --from=build /opt/klipper /opt/klipper
COPY --from=build /opt/default-config /opt/default-config
# For config_update.py: where the config of a server from before 2026-12-29 comes from
COPY config/earlier/ /opt/earlier-config/
COPY docker/klipper/tunnel.sh docker/klipper/entrypoint.sh docker/klipper/settings.sh \
     docker/klipper/healthcheck.py docker/klipper/model.py docker/klipper/reconnect.py docker/klipper/ace_watch.py docker/klipper/kobra_live.py docker/klipper/config_update.py /usr/local/bin/
COPY docker/klipper/screen/ /opt/screen/
COPY docker/klipper/setup/ /opt/setup/
COPY printer-app/90-lan-tunnel-k3m/ /opt/setup/app/
# HOME: ace_K3M.cfg keeps its state in ~/printer_data/config/saved_variables.cfg
ENV HOME=/opt
RUN useradd --uid 1000 --home-dir /opt --no-create-home klipper \
 && mkdir -p /run/k3m /opt/printer_data/config /opt/printer_data/gcodes \
             /opt/printer_data/logs /opt/printer_data/run /opt/printer_data/K3MV2 \
 && chown -R klipper: /run/k3m /opt/printer_data
USER klipper
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s \
    CMD ["/opt/venv/bin/python", "/usr/local/bin/healthcheck.py"]
# -g: also stop the tunnels
ENTRYPOINT ["tini", "-g", "--", "entrypoint.sh"]
