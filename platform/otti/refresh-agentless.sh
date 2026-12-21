#!/bin/sh
# Refresh all enrolled agentless proxy devices from inventory.yaml.
#
# Runs on the host holding the ADB/SSH keys and the per-device collect tokens.
# Refresh uses the stored proxy collect tokens, never the admin token.
# Schedule it with cron or launchd.
set -eu

# cron and launchd start with a minimal PATH; Homebrew installs adb here.
PATH="${PATH}:/opt/homebrew/bin:/usr/local/bin"
export PATH

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
otti_bin=${OTTI_BIN:-otti}
server=${OTTI_SERVER:?set OTTI_SERVER (for example http://<otti-server>:8787)}
state_dir=${OTTI_STATE_DIR:-}
inventory=${OTTI_INVENTORY:-$here/inventory.yaml}

[ -r "$inventory" ] || die "inventory not readable: $inventory"
command -v "$otti_bin" >/dev/null 2>&1 || die "otti CLI not found: $otti_bin"

if [ -n "$state_dir" ]; then
  exec "$otti_bin" \
    --server "$server" \
    --state-dir "$state_dir" \
    refresh --all --inventory "$inventory" "$@"
fi
exec "$otti_bin" \
  --server "$server" \
  refresh --all --inventory "$inventory" "$@"
