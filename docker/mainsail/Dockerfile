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
COPY docker/mainsail/k3m/ /usr/share/nginx/html/k3m/
# The printer that is there, the banner and the dialog about updates, and the print speeds. Browsers keep index.html until its number in sw.js is another one
RUN cd /usr/share/nginx/html \
 && sed -i 's|</head>|<script src="/k3m/printer.js" defer></script><script src="/k3m/update-dialog.js" defer></script><script src="/k3m/updates.js" defer></script><script src="/k3m/speed.js" defer></script></head>|' index.html \
 && grep -q k3m/speed.js index.html \
 && old=$(sed -n 's/.*url:"index.html",revision:"\([0-9a-f]*\)".*/\1/p' sw.js) && [ -n "$old" ] \
 && sed -i "s/$old/$(md5sum index.html | cut -d " " -f 1)/" sw.js
COPY docker/mainsail/moonraker.conf /etc/nginx/extra-conf.d/
