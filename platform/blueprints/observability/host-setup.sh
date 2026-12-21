#!/usr/bin/env bash
# One-time base setup for the observability host. Run as root.
set -euo pipefail

[[ ${EUID} -eq 0 ]] || { echo "run as root" >&2; exit 2; }
. /etc/os-release

apt-get update
apt-get install -y ca-certificates curl gnupg jq

install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker

install -d -m 0755 /data/observability /data/observability-agent

ufw default deny incoming
ufw default allow outgoing
ufw allow from "${LAN_CIDR:?set LAN_CIDR}" to any port 22 proto tcp
ufw allow from "${MESH_CIDR:?set MESH_CIDR}" to any port 22 proto tcp
ufw allow from "${LAN_CIDR:?set LAN_CIDR}" to any port 3000 proto tcp
ufw allow from "${MESH_CIDR:?set MESH_CIDR}" to any port 3000 proto tcp
ufw --force enable

docker --version
docker compose version
ufw status verbose
