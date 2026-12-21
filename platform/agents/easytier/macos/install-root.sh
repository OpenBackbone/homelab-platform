#!/bin/bash
# Install the verified native EasyTier release, private config, and root daemon.
set -euo pipefail

[[ $(id -u) == 0 && $(uname -s) == Darwin && $(uname -m) == arm64 ]] || {
    echo 'Run as root on Apple Silicon macOS.' >&2; exit 1;
}
[[ $# == 2 ]] || { echo 'Usage: install-root.sh RELEASE_DIRECTORY PRIVATE_CONFIG' >&2; exit 2; }
script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
release=$(CDPATH='' cd -- "$1" && pwd)
config=$2
target=/usr/local/etc/easytier/mesh.toml
daemon=/Library/LaunchDaemons/io.homelab.easytier.plist

test -s "$config"
test -x "$release/easytier-core"
test -x "$release/easytier-cli"
"$release/easytier-core" --version | grep -q '^easytier-core 2\.6\.4-'
if grep -q 'CHANGE_ME' "$config"; then echo 'Replace the network secret before installing.' >&2; exit 1; fi
"$release/easytier-core" --config-file "$config" --no-listener --check-config >/dev/null
plutil -lint "$script_dir/io.homelab.easytier.plist"

# Initial installation only: never replace an existing unmanaged deployment.
for path in "$target" "$daemon" /usr/local/bin/easytier-core /usr/local/bin/easytier-cli; do
    if [[ -e "$path" || -L "$path" ]]; then
        echo "Already exists; review before updating: $path" >&2; exit 1
    fi
done
install -d -o root -g wheel -m 755 /usr/local/bin
install -d -o root -g wheel -m 700 /usr/local/etc/easytier
install -o root -g wheel -m 755 "$release/easytier-core" /usr/local/bin/easytier-core
install -o root -g wheel -m 755 "$release/easytier-cli" /usr/local/bin/easytier-cli
install -o root -g wheel -m 600 "$config" "$target"
install -o root -g wheel -m 644 "$script_dir/io.homelab.easytier.plist" "$daemon"
if [[ ! -e /var/log/easytier.log ]]; then
    install -o root -g wheel -m 600 /dev/null /var/log/easytier.log
fi
/usr/libexec/ApplicationFirewall/socketfilterfw --add /usr/local/bin/easytier-core
/usr/libexec/ApplicationFirewall/socketfilterfw --unblockapp /usr/local/bin/easytier-core
launchctl bootstrap system "$daemon"
echo 'EasyTier installed.'
