# Mainsail, plus the way to Moonraker and ACEPRO's dashboard at /ace/ace.html.
# Build context: the root of this repo. All versions come from versions.env.
ARG PYTHON_BUILD_IMAGE
ARG MAINSAIL_IMAGE

FROM ${PYTHON_BUILD_IMAGE} AS fetch
ARG ACEPRO_REPO ACEPRO_COMMIT
COPY docker/fetch.sh /usr/local/bin/
RUN fetch.sh "$ACEPRO_REPO" "$ACEPRO_COMMIT" /src/acepro

FROM ${MAINSAIL_IMAGE}
COPY --from=fetch /src/acepro/ace_status_integration/web/ /usr/share/nginx/html/ace/
COPY docker/mainsail/moonraker.conf /etc/nginx/extra-conf.d/
