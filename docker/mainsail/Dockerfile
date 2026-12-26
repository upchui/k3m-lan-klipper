# Mainsail, plus the way to Moonraker and ACEPRO's page for the ACE at /ace/ace.html,
# extended by ace/, and the page to set up the printer at /setup/. Mainsail shows both in its
# menu, see docker/moonraker/navi.json.
# Build context: the root of this repo. All versions come from versions.env.
ARG PYTHON_BUILD_IMAGE
ARG MAINSAIL_IMAGE

FROM ${PYTHON_BUILD_IMAGE} AS fetch
ARG ACEPRO_REPO ACEPRO_COMMIT
COPY docker/fetch.sh /usr/local/bin/
RUN fetch.sh "$ACEPRO_REPO" "$ACEPRO_COMMIT" /src/acepro
COPY docker/mainsail/ace/ /src/acepro/ace_status_integration/web/
RUN cd /src/acepro/ace_status_integration/web \
 && patch --fuzz=0 -p1 < ace.html.patch && rm ace.html.patch

FROM ${MAINSAIL_IMAGE}
COPY --from=fetch /src/acepro/ace_status_integration/web/ /usr/share/nginx/html/ace/
COPY docker/mainsail/setup/ /usr/share/nginx/html/setup/
COPY docker/mainsail/moonraker.conf /etc/nginx/extra-conf.d/
