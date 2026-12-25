#!/bin/sh
# Get one pinned commit of a git repository: fetch.sh REPO COMMIT DIR
set -eu
git init -q "$3"
git -C "$3" fetch -q --depth 1 "$1" "$2"
git -C "$3" -c advice.detachedHead=false checkout -q FETCH_HEAD
test "$(git -C "$3" rev-parse HEAD)" = "$2"
