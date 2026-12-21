#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
host=${1:-$(scutil --get LocalHostName | tr 'A-Z' 'a-z')}
prom=${PROM_ADDR:-}
[ -n "$prom" ] || { echo "set PROM_ADDR (host:port)" >&2; exit 2; }

brew_bin=$(command -v brew || true)
if [ -z "$brew_bin" ]; then
  for candidate in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    [ -x "$candidate" ] && brew_bin=$candidate && break
  done
fi
[ -n "$brew_bin" ] || { echo "Homebrew is required" >&2; exit 2; }

if ! "$brew_bin" list grafana/grafana/alloy >/dev/null 2>&1; then
  "$brew_bin" install grafana/grafana/alloy
fi

prefix=$("$brew_bin" --prefix)
state="$prefix/var/lib/alloy"
config="$prefix/etc/alloy/config.alloy"

mkdir -p "$state/textfile" "$(dirname "$config")"

sed -e "s|__HOST__|${host}|g" \
    -e "s|__PROM__|${prom}|g" \
    -e "s|__TEXTFILE_DIR__|${state}/textfile|g" \
    "$here/config.macos.alloy.tmpl" > "$config"

"$prefix/bin/alloy" validate "$config"
"$brew_bin" services restart grafana/grafana/alloy
sleep 3
"$brew_bin" services list | grep -E "^alloy" || true
