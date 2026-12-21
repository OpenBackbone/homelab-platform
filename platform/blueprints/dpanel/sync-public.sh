#!/bin/sh
set -eu

# Run on the workload host. The public host remains the configuration source.
umask 077
state=/data/dpanel
edge_name=${DPANEL_REMOTE_NAME:-edge}
mirror="$state/remote/$edge_name/config"
identity="$state/sync/${edge_name}_ed25519"
trust="$state/sync/known_hosts"

test -s "$identity"
test -s "$trust"
mkdir -p "$mirror"
exec 9>/run/lock/dpanel-public-sync.lock
flock -n 9 || exit 0

# The remote key is restricted to rrsync -ro on the public configuration
# directory. Its paths are relative to that directory. Mirror only Compose and
# environment files, excluding Git history. Delayed updates replace files
# atomically inside the existing mounted folder.
exec rsync -rt --links --safe-links --delete-delay --delay-updates \
    --timeout=30 --chmod=Du=rwx,Dgo=,Fu=rw,Fgo= \
    -e "ssh -i $identity -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$trust -o ConnectTimeout=10 -o ServerAliveInterval=10 -o ServerAliveCountMax=3" \
    --exclude='.git/' \
    --include='*/' \
    --include='compose.yaml' --include='compose.yml' \
    --include='docker-compose.yaml' --include='docker-compose.yml' \
    --include='.env' \
    --exclude='*' \
    "${DPANEL_SYNC_TARGET:?set DPANEL_SYNC_TARGET}" "$mirror/"
