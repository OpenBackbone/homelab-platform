#!/bin/sh
# Install or update the Otti agent binary, host config template and unit.
#
# Usage:
#   sudo ./install-agent.sh <host> [--binary PATH] [--config-dir PATH] [--join-token-file PATH] [--force]
#
# <host> must match a host config rendered from config/hosts.yaml. By default
# the config is read from hosts/<host>.yaml; pass --config-dir to point at
# rendered outputs (for example otti-agent/hosts). With --join-token-file,
# the single-use token is added to the host-local config and the service is
# enabled and started for first enrollment. Without it, the config is installed
# without a token and the operator starts the service after editing the config.
set -eu

usage() {
  cat <<'EOF'
Usage: sudo ./install-agent.sh <host> [options]

Options:
  --binary PATH            Install this otti-agent binary at /usr/local/bin/otti-agent
  --config-dir PATH        Directory holding <host>.yaml host configs (default: hosts)
  --join-token-file PATH   Append the token from this root-only file to the host
                           config for first enrollment, then start the service
  --force                  Overwrite an existing config file
  --help                   Show this help

Host configs are rendered from config/hosts.yaml. Never commit join tokens.
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)

host=''
binary=''
config_dir=''
join_token_file=''
force=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --help|-h)
      usage
      exit 0
      ;;
    --binary)
      [ "$#" -ge 2 ] || die "--binary needs a path"
      binary=$2
      shift 2
      ;;
    --config-dir)
      [ "$#" -ge 2 ] || die "--config-dir needs a path"
      config_dir=$2
      shift 2
      ;;
    --join-token-file)
      [ "$#" -ge 2 ] || die "--join-token-file needs a path"
      join_token_file=$2
      shift 2
      ;;
    --force)
      force=1
      shift
      ;;
    -*)
      die "unknown option: $1"
      ;;
    *)
      [ -z "$host" ] || die "unexpected argument: $1"
      host=$1
      shift
      ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"
[ -n "$host" ] || die "missing host id (see usage)"
case "$host" in
  *[!a-z0-9-]*) die "invalid host id: $host" ;;
esac

[ -n "$config_dir" ] || config_dir=$here/hosts
template=$config_dir/$host.yaml
[ -f "$template" ] || die "missing host config: $template"

case "$(uname -s)" in
  Linux)
    platform=linux
    config_dir=/etc/otti
    config_file=$config_dir/agent.yaml
    unit_src=$here/units/otti-agent.service
    unit_dst=/etc/systemd/system/otti-agent.service
    ;;
  Darwin)
    platform=darwin
    config_dir=/usr/local/etc/otti
    config_file=$config_dir/agent.yaml
    unit_src=$here/units/io.openbackbone.otti-agent.plist
    unit_dst=/Library/LaunchDaemons/io.openbackbone.otti-agent.plist
    ;;
  *)
    die "unsupported operating system: $(uname -s)"
    ;;
esac

[ -f "$unit_src" ] || die "missing unit file: $unit_src"

if [ -n "$binary" ]; then
  [ -f "$binary" ] || die "binary not found: $binary"
  [ -x "$binary" ] || die "binary is not executable: $binary"
  if [ "$binary" != /usr/local/bin/otti-agent ]; then
    install -d -m 0755 /usr/local/bin
    install -m 0755 "$binary" /usr/local/bin/otti-agent
  fi
elif [ ! -x /usr/local/bin/otti-agent ]; then
  die "otti-agent is not installed; pass --binary PATH from the verified release archive"
fi

if [ -e "$config_file" ] && [ "$force" -ne 1 ]; then
  die "$config_file already exists; pass --force to replace it"
fi

token=''
if [ -n "$join_token_file" ]; then
  [ -r "$join_token_file" ] || die "join token file is not readable: $join_token_file"
  token=$(tr -d '\r\n' < "$join_token_file")
  [ -n "$token" ] || die "join token file is empty"
  case "$token" in
    *[!A-Za-z0-9_-]*) die "join token file must contain a single token without whitespace" ;;
  esac
fi

tmp=''
cleanup() {
  if [ -n "$tmp" ]; then
    rm -f "$tmp"
  fi
}
trap cleanup 0 1 2 15

tmp=$(mktemp "${TMPDIR:-/tmp}/otti-agent.XXXXXX")
cat "$template" > "$tmp"
if [ -n "$token" ]; then
  printf 'join_token: %s\n' "$token" >> "$tmp"
fi

install -d -m 0755 "$config_dir"
install -m 0600 "$tmp" "$config_file"
install -d -m 0755 "$(dirname -- "$unit_dst")"
install -m 0644 "$unit_src" "$unit_dst"

started=0
case "$platform" in
  linux)
    systemctl daemon-reload
    if systemctl is-active --quiet otti-agent; then
      systemctl restart otti-agent
      started=1
    elif [ -n "$token" ]; then
      systemctl enable --now otti-agent
      started=1
    fi
    ;;
  darwin)
    was_loaded=0
    if launchctl print system/io.openbackbone.otti-agent >/dev/null 2>&1; then
      was_loaded=1
      launchctl bootout system/io.openbackbone.otti-agent
      # bootout finishes asynchronously; bootstrap fails while the old job is still loaded.
      wait_count=0
      while launchctl print system/io.openbackbone.otti-agent >/dev/null 2>&1; do
        wait_count=$((wait_count + 1))
        [ "$wait_count" -lt 20 ] || die "timed out waiting for launchd to unload otti-agent"
        sleep 0.2
      done
    fi
    if [ -n "$token" ] || [ "$was_loaded" -eq 1 ]; then
      launchctl bootstrap system "$unit_dst"
      started=1
    fi
    ;;
esac

if [ "$started" -eq 1 ] && [ -n "$token" ]; then
  printf 'Installed otti-agent for %s and started enrollment.\n' "$host"
  printf 'After the collect token appears, remove the join_token line from %s and restart the agent.\n' "$config_file"
elif [ "$started" -eq 1 ]; then
  printf 'Installed otti-agent files for %s and restarted the active service.\n' "$host"
else
  printf 'Installed otti-agent files for %s without a join token.\n' "$host"
  case "$platform" in
    linux)
      printf 'Add join_token to %s (mode 0600), then: sudo systemctl daemon-reload && sudo systemctl enable --now otti-agent\n' "$config_file"
      ;;
    darwin)
      printf 'Add join_token to %s (mode 0600), then: sudo launchctl bootstrap system %s\n' "$config_file" "$unit_dst"
      ;;
  esac
fi
