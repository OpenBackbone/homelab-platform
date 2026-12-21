#!/bin/sh
set -eu

script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$script_dir"

docker compose config --quiet
exec docker compose up -d --wait --wait-timeout 90 "$@"
