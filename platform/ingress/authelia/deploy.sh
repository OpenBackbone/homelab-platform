#!/usr/bin/env bash
# Render the Authelia configuration with the OIDC signing key and start it.
#
# When the configuration declares OIDC clients it holds
# `key: OIDC_JWK_PLACEHOLDER`. The private key is generated once on the host
# and never enters Git, so the rendered copy lives beside the other secrets
# under /data and is what the container mounts. Without OIDC clients the
# configuration is copied unchanged and no signing key is required.
# Pass the rendered configuration path as the first argument or via
# AUTHELIA_CONFIG_SOURCE; it defaults to configuration.yml beside this script.
# AUTHELIA_STATE_DIR and AUTHELIA_RENDER_ONLY are test/debug overrides.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
source=${1:-${AUTHELIA_CONFIG_SOURCE:-$here/configuration.yml}}
state=${AUTHELIA_STATE_DIR:-/data/homelab-ingress/authelia}
key=$state/oidc-jwk.pem
rendered=$state/configuration.yml

[ -f "$source" ] || { echo "missing configuration source: $source" >&2; exit 2; }

if grep -q "OIDC_JWK_PLACEHOLDER" "$source"; then
  [ -s "$key" ] || { echo "missing OIDC signing key: $key" >&2; exit 2; }
  python3 - "$source" "$key" "$rendered" <<'PY'
import sys

source, key_path, out = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(source).read()
pem = [line.rstrip("\n") for line in open(key_path) if line.strip()]
block = "\n".join("          " + line for line in pem)
if "OIDC_JWK_PLACEHOLDER" not in text:
    raise SystemExit("configuration.yml has no OIDC_JWK_PLACEHOLDER")
open(out, "w").write(text.replace("OIDC_JWK_PLACEHOLDER", "|\n" + block))
PY
else
  cp "$source" "$rendered"
fi

if [[ "${AUTHELIA_RENDER_ONLY:-0}" == "1" ]]; then
  exit 0
fi

chown 65532:65532 "$rendered"
chmod 600 "$rendered"

docker compose -f "$here/compose.yaml" up -d --force-recreate
