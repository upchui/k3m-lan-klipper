# Moonraker with ACEPRO's status component.
# Build context: the root of this repo. All versions come from versions.env.
ARG PYTHON_BUILD_IMAGE
ARG PYTHON_RUN_IMAGE

FROM ${PYTHON_BUILD_IMAGE} AS build
ARG MOONRAKER_REPO MOONRAKER_COMMIT ACEPRO_REPO ACEPRO_COMMIT
COPY docker/fetch.sh /usr/local/bin/
RUN fetch.sh "$MOONRAKER_REPO" "$MOONRAKER_COMMIT" /opt/moonraker \
 && fetch.sh "$ACEPRO_REPO" "$ACEPRO_COMMIT" /src/acepro
COPY docker/moonraker/constraints.txt /src/
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir -c /src/constraints.txt \
        -r /opt/moonraker/scripts/moonraker-requirements.txt
COPY docker/moonraker/k3m_setup.py docker/moonraker/k3m_lanes.py docker/moonraker/k3m_updates.py docker/moonraker/k3m_printer.py /src/
RUN cp /src/acepro/ace_status_integration/moonraker/ace_status.py /src/k3m_setup.py /src/k3m_lanes.py \
        /src/k3m_updates.py /src/k3m_printer.py \
        /opt/moonraker/moonraker/components/ \
 && echo "$MOONRAKER_COMMIT" | cut -c1-8 > /opt/moonraker/moonraker/.version \
 && rm -rf /opt/moonraker/.git \
 && /opt/venv/bin/python -m compileall -q /opt/moonraker/moonraker

FROM ${PYTHON_RUN_IMAGE}
RUN apt-get update \
 && apt-get install -y --no-install-recommends iproute2 libsodium23 tini \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/venv /opt/venv
COPY --from=build /opt/moonraker /opt/moonraker
COPY docker/moonraker/moonraker.conf docker/moonraker/navi.json /opt/default-config/
COPY docker/moonraker/entrypoint.sh docker/moonraker/prepare.py /usr/local/bin/
ENV HOME=/opt
RUN useradd --uid 1000 --home-dir /opt --no-create-home moonraker \
 && mkdir -p /opt/printer_data/config /opt/printer_data/gcodes /opt/printer_data/logs \
             /opt/printer_data/run /opt/printer_data/database /opt/printer_data/K3MV2 \
 && mkdir -p /opt/klipper/config /opt/klipper/docs \
 && chown -R moonraker: /opt/printer_data
# /opt/klipper: Klipper names these paths, Moonraker warns when they are missing
USER moonraker
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s \
    CMD ["/opt/venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7125/server/info', timeout=5)"]
# The commit, from GitHub Actions. At the end, because it is another one each time
ARG K3M_REVISION=
ENV K3M_REVISION=${K3M_REVISION}
ENTRYPOINT ["tini", "--", "entrypoint.sh"]
