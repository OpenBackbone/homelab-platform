#!/bin/sh
# Install the verified native EasyTier release, private config and systemd unit.
set -eu

[ "$(id -u)" = 0 ] || { echo 'Run as root on the target host.' >&2; exit 1; }
[ "$(uname -s)" = Linux ] && [ "$(uname -m)" = aarch64 ] || {
    echo 'Run on Linux aarch64.' >&2; exit 1;
}
[ $# = 2 ] || { echo 'Usage: install-root.sh RELEASE_DIRECTORY PRIVATE_CONFIG' >&2; exit 2; }
script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
release=$(CDPATH='' cd -- "$1" && pwd)
config=$2
target=/etc/easytier/mesh.toml
unit=/etc/systemd/system/easytier.service

test -s "$config"
test -x "$release/easytier-core"
test -x "$release/easytier-cli"
"$release/easytier-core" --version | grep -q '^easytier-core 2\.6\.4-'
if grep -q 'CHANGE_ME' "$config"; then
    echo 'Replace the network secret before installing.' >&2
    exit 1
fi
"$release/easytier-core" --config-file "$config" --no-listener --check-config >/dev/null

for path in "$target" "$unit" /usr/local/bin/easytier-core /usr/local/bin/easytier-cli; do
    if [ -e "$path" ]; then
        echo "Already exists; review before updating: $path" >&2
        exit 1
    fi
done

install -d -m 755 /usr/local/bin
install -d -m 700 /etc/easytier
install -m 755 "$release/easytier-core" /usr/local/bin/easytier-core
install -m 755 "$release/easytier-cli" /usr/local/bin/easytier-cli
install -m 600 "$config" "$target"
install -m 644 "$script_dir/easytier.service" "$unit"
systemctl daemon-reload
systemctl enable --now easytier.service
echo 'EasyTier installed and started.'
