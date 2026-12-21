#!/bin/sh
# Keep the public-server configuration mirror timer and script installed.
set -eu
cd "$(dirname "$0")/.."

if [ -f .env ]; then
    [ -d /data/dpanel ] || install -d -m 700 /data/dpanel
    install -m 600 .env /data/dpanel/sync.env
fi

install -d -m 755 /usr/local/lib/homelab/dpanel
if ! cmp -s sync-public.sh /usr/local/lib/homelab/dpanel/sync-public.sh; then
    install -m 755 sync-public.sh /usr/local/lib/homelab/dpanel/sync-public.sh
    changed=1
fi
for unit in dpanel-public-sync.service dpanel-public-sync.timer; do
    if ! cmp -s "$unit" "/etc/systemd/system/$unit"; then
        install -m 644 "$unit" /etc/systemd/system/
        changed=1
    fi
done
if [ "${changed:-0}" = 1 ]; then
    systemctl daemon-reload
fi
systemctl enable --now -q dpanel-public-sync.timer
