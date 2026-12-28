#!/bin/sh
# Build the installable package dist/lan-tunnel-k3m.swu, on your computer.
# Needs Docker. Uses the packaging scripts of Rinkhals.Apps, pinned in
# versions.env. The model code only chooses the password of the package, which is the same for the
# Kobra 3 Max and the V2: one package for both. This only creates the file, it does not touch a printer.
set -eu
cd "$(dirname "$0")/.."
# shellcheck source=versions.env
. ./versions.env
mkdir -p dist

docker run --rm \
    -v "$PWD/printer-app/90-lan-tunnel-k3m:/app/90-lan-tunnel-k3m:ro" \
    -v "$PWD/docker/fetch.sh:/usr/local/bin/fetch.sh:ro" \
    -v "$PWD/dist:/out" \
    -e KOBRA_MODEL_CODE=K3M -e OWNER="$(id -u):$(id -g)" \
    -e REPO="$RINKHALS_APPS_REPO" -e COMMIT="$RINKHALS_APPS_COMMIT" \
    "$DEBIAN_SIM_IMAGE" sh -euc '
        { apt-get update && apt-get install -y --no-install-recommends ca-certificates git zip; } > /dev/null 2>&1
        fetch.sh "$REPO" "$COMMIT" /src
        ln -s /src/build /build
        sh /build/build-swu.sh /app/90-lan-tunnel-k3m /tmp/dist/lan-tunnel-k3m.swu > /dev/null
        install -o "${OWNER%:*}" -g "${OWNER#*:}" -m 644 /tmp/dist/lan-tunnel-k3m.swu /out/'
echo "dist/lan-tunnel-k3m.swu"
