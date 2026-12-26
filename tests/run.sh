#!/bin/sh
# Runs every test, without a printer: tests/run.sh
#
# Needs Docker with Compose 2.20 or newer, and Python 3.9 or newer. The first
# run builds all images and takes much longer than the next ones.
set -eu
cd "$(dirname "$0")/.."
. ./versions.env

echo "== shellcheck"
# shellcheck disable=SC2046
docker run --rm -v "$PWD:/repo:ro" -w /repo "$SHELLCHECK_IMAGE" -x \
    $(grep -rlIE '^#!/bin/(ba)?sh' --exclude-dir=.git --exclude-dir=dist --exclude='*.py' .)

echo "== build"
# Placeholders: the settings are only needed to read the Compose files
PRINTER_IP=192.0.2.10 SUBNET=192.0.2.0/24 WEB_BIND=127.0.0.1 TRUSTED_CLIENTS=192.0.2.0/24 \
    docker compose --progress quiet --env-file versions.env \
    -f docker/stack.yaml -f tests/compose.yaml build
# What a user runs reads the same files in another way, see docker/compose.yaml
PRINTER_IP=192.0.2.10 WEB_BIND=127.0.0.1 TRUSTED_CLIENTS=192.0.2.0/24 \
    docker compose -f docker/compose.yaml config --quiet
docker compose -f emulator/compose.yaml config --quiet

echo "== tests"
PYTHONDONTWRITEBYTECODE=1 python3 tests/run.py
