#!/usr/bin/env bash
# Install the native Alloy journal shipper on a host from this checkout.
# Run from a machine that can SSH to that host and to the host running the
# existing `alloy` container.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
host=${TARGET_HOST:-}
source_host=${ALLOY_SOURCE_HOST:-}
loki=${LOKI_ADDR:-}
agent_host=${AGENT_HOST:-journal-host}
alloy_version=v1.22.0
dry_run=0
ssh_opts=(-o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes)

usage() {
  cat <<'HELP'
Usage: deploy-journal-agent.sh [OPTIONS]

Copies the pinned Alloy binary from the existing `alloy` container on the
source host, installs /etc/alloy/config.alloy and alloy.service on the target
host, then restarts and checks alloy.service.

Options:
  --host HOST         Target SSH destination (or set TARGET_HOST)
  --source-host HOST  Host with the running `alloy` container (or set ALLOY_SOURCE_HOST)
  --dry-run           Validate local inputs and show what would be installed
  -h, --help          Show this help

Set LOKI_ADDR to the Loki host:port. Set AGENT_HOST to override the host
label written into the rendered config (default: journal-host).
HELP
}

while [ $# -gt 0 ]; do
  case "$1" in
    --host) host=$2; shift 2 ;;
    --source-host) source_host=$2; shift 2 ;;
    --dry-run) dry_run=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; usage; exit 2 ;;
  esac
done

for file in config.journal.alloy.tmpl alloy.service; do
  [ -f "$here/$file" ] || { echo "missing $here/$file" >&2; exit 2; }
done
[ -n "$loki" ] || { echo "set LOKI_ADDR (host:port)" >&2; exit 2; }

tmp_dir=$(mktemp -d)
trap 'rm -rf "$tmp_dir"' EXIT
rendered="$tmp_dir/config.alloy"
sed -e "s|__HOST__|${agent_host}|g" -e "s|__LOKI__|${loki}|g" \
  "$here/config.journal.alloy.tmpl" > "$rendered"

if [ -z "$host" ] || [ -z "$source_host" ]; then
  [ "$dry_run" -eq 1 ] || { echo "pass --host and --source-host (or set TARGET_HOST and ALLOY_SOURCE_HOST)" >&2; exit 2; }
fi

if [ "$dry_run" -eq 1 ]; then
  echo "dry run: would install Alloy ${alloy_version} on ${host} from ${source_host}"
  echo "would write /etc/alloy/config.alloy, /etc/systemd/system/alloy.service"
  echo "would enable and restart alloy.service"
  exit 0
fi

ssh "${ssh_opts[@]}" "$host" 'sudo -n true' 2>/dev/null || {
  echo "passwordless sudo on ${host} is required" >&2
  exit 2
}

# Directories and unprivileged service account.
ssh "${ssh_opts[@]}" "$host" 'set -euo pipefail
if ! id -u alloy >/dev/null 2>&1; then
  sudo useradd --system --home-dir /var/lib/alloy --shell /usr/sbin/nologin --user-group alloy
fi
sudo install -d -m 0755 /etc/alloy
sudo install -d -m 0750 -o alloy -g alloy /var/lib/alloy'

# Copy the pinned binary from the existing alloy container over LAN instead of
# re-downloading 180 MB from GitHub.
if ssh "${ssh_opts[@]}" "$host" \
  'test -x /usr/local/bin/alloy && /usr/local/bin/alloy --version 2>&1' \
  | grep -Fq "$alloy_version"; then
  echo "alloy ${alloy_version} already installed"
else
  ssh "${ssh_opts[@]}" "$source_host" 'sudo docker exec alloy /bin/alloy --version 2>&1' \
    | grep -Fq "$alloy_version" || {
      echo "expected alloy ${alloy_version} in container alloy on ${source_host}" >&2
      exit 1
    }
  ssh "${ssh_opts[@]}" "$source_host" 'sudo docker cp alloy:/bin/alloy - | gzip -1' \
    | ssh "${ssh_opts[@]}" "$host" 'set -euo pipefail
tmp=$(mktemp -d)
trap '\''rm -rf "$tmp"'\'' EXIT
tar -xzf - -C "$tmp"
sudo install -m 0755 "$tmp/alloy" /usr/local/bin/alloy
/usr/local/bin/alloy --version | head -n1'
fi

# Config and unit are installed from the checked-in templates.
ssh "${ssh_opts[@]}" "$host" \
  'sudo tee /etc/alloy/config.alloy >/dev/null && sudo chmod 0644 /etc/alloy/config.alloy' < "$rendered"
ssh "${ssh_opts[@]}" "$host" \
  'sudo tee /etc/systemd/system/alloy.service >/dev/null && sudo chmod 0644 /etc/systemd/system/alloy.service' \
  < "$here/alloy.service"

ssh "${ssh_opts[@]}" "$host" 'set -euo pipefail
/usr/local/bin/alloy validate --stability.level=experimental /etc/alloy/config.alloy
sudo systemctl daemon-reload
sudo systemctl enable alloy >/dev/null
sudo systemctl restart alloy
sleep 2
if ! systemctl is-active --quiet alloy; then
  sudo journalctl -u alloy -n 30 --no-pager >&2
  exit 1
fi
systemctl is-active alloy'
