#!/bin/sh
# The selected llama.cpp model is a host file, not a container path. Refuse to
# start if it is missing so Compose does not fail with a less useful message.
set -eu
cd "$(dirname "$0")/.."

model=$(sed -n 's/^LLAMA_MODEL=//p' .env)
[ -n "$model" ] || {
    echo "LLAMA_MODEL is missing from .env" >&2
    exit 1
}
[ -f "/data/llama-cpp/$model" ] || {
    echo "/data/llama-cpp/$model is missing; download it first" >&2
    exit 1
}
