#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)

command -v docker >/dev/null || { echo "docker is required" >&2; exit 2; }

# Root hosts keep state under /data per the homelab convention. A host without
# writable /data and without passwordless sudo falls back to the user's state
# directory; the compose file follows OBS_STATE_DIR.
state=${OBS_STATE_DIR:-}
if [ -z "$state" ]; then
  if [ "$(id -u)" -eq 0 ]; then
    state=/data/observability-agent
    install -d -m 0755 "$state"
  elif mkdir -p /data/observability-agent 2>/dev/null; then
    state=/data/observability-agent
  else
    state="$HOME/.local/state/observability-agent"
  fi
fi
mkdir -p "$state" "$state/textfile"
export OBS_STATE_DIR=$state

# Per-host settings persist in agent.env, so a later plain re-run keeps them.
# Precedence: argument / environment, then agent.env. Addresses have no default:
# LOKI_ADDR and PROM_ADDR are required on first install.
settings="$state/agent.env"
saved_host=''; saved_loki=''; saved_prom=''; saved_extras=''
if [ -f "$settings" ]; then
  saved_host=$(sed -n 's/^AGENT_HOST=//p' "$settings")
  saved_loki=$(sed -n 's/^LOKI_ADDR=//p' "$settings")
  saved_prom=$(sed -n 's/^PROM_ADDR=//p' "$settings")
  saved_extras=$(sed -n 's/^ALLOY_EXTRAS=//p' "$settings")
fi
host=${1:-${saved_host:-$(hostname -s)}}
if [ "$#" -gt 0 ]; then shift; fi
extras=${ALLOY_EXTRAS:-${*:-$saved_extras}}
loki=${LOKI_ADDR:-${saved_loki:-}}
prom=${PROM_ADDR:-${saved_prom:-}}
[ -n "$loki" ] || { echo "set LOKI_ADDR (host:port)" >&2; exit 2; }
[ -n "$prom" ] || { echo "set PROM_ADDR (host:port)" >&2; exit 2; }
for extra in $extras; do
  if [ ! -f "$here/hosts/$extra.alloy" ]; then
    echo "unknown alloy extra: $extra (expected hosts/$extra.alloy)" >&2
    exit 2
  fi
done
printf 'AGENT_HOST=%s\nLOKI_ADDR=%s\nPROM_ADDR=%s\nALLOY_EXTRAS=%s\n' \
  "$host" "$loki" "$prom" "$extras" > "$settings"
echo "agent: host=$host loki=$loki prom=$prom extras=${extras:-none} (saved in $settings)"

# hosts/<extra>.alloy adds host-specific scrapes (for example traefik, gpu).
{
  sed -e "s|__HOST__|${host}|g" \
      -e "s|__LOKI__|${loki}|g" \
      -e "s|__PROM__|${prom}|g" \
      "$here/config.alloy.tmpl"
  for extra in $extras; do
    printf '\n'
    cat "$here/hosts/$extra.alloy"
  done
} > "$state/config.alloy"
chmod 0644 "$state/config.alloy"

docker run --rm \
  -v "$state/config.alloy:/etc/alloy/config.alloy:ro" \
  grafana/alloy:v1.22.0 validate /etc/alloy/config.alloy

docker compose -p observability-agent -f "$here/compose.yaml" up -d --force-recreate
docker compose -p observability-agent -f "$here/compose.yaml" ps
