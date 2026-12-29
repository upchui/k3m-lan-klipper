#!/bin/sh
# Runs every test, without a printer: tests/run.sh
#
# Needs Docker with Compose 2.20 or newer, and Python 3.9 or newer. The first
# run builds all images and takes much longer than the next ones.
#
# On GitHub, several machines share the work: one runs "tests/run.sh build", which ends before the
# tests, and each of the others a part of them, "tests/run.py 2/3".
set -eu
cd "$(dirname "$0")/.."
. ./versions.env

echo "== shellcheck"
# shellcheck disable=SC2046
docker run --rm -v "$PWD:/repo:ro" -w /repo "$SHELLCHECK_IMAGE" -x \
    $(grep -rlIE '^#!/bin/(ba)?sh' --exclude-dir=.git --exclude-dir=dist --exclude='*.py' .)

echo "== build as a user does"
# In the top folder and without any settings, also if this copy of the repo has an .env
docker compose --env-file /dev/null --progress quiet build

echo "== build for the tests"
# Placeholders: the settings are only needed to read the Compose files
PRINTER_IP=192.0.2.10 SERVER_IP=192.0.2.11 SUBNET=192.0.2.0/24 WEB_BIND=127.0.0.1 TRUSTED_CLIENTS=192.0.2.0/24 \
    docker compose --progress quiet --env-file versions.env \
    -f docker/stack.yaml -f tests/compose.yaml build
docker compose -f emulator/compose.yaml config --quiet

[ "${1:-}" != build ] || exit 0

echo "== tests"
PYTHONDONTWRITEBYTECODE=1 python3 tests/run.py
