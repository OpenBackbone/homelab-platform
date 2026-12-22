# Otti agent deployments

This directory holds the Otti agent service units and install/refresh helpers.
Per-host agent configs and the agentless inventory are rendered from
`config/` into `otti-agent/hosts/<id>.yaml` and `otti-agent/inventory.yaml` by
`platform/render/render.py`. Runtime configs, tokens and state stay on their
hosts and are never committed. The deployment pipeline does not manage these
files; install them by hand with the runbook below.

## Declarations

Compose services under `platform/blueprints/`, any overlay `blueprints/` and
`platform/ingress/` carry Otti v0.3.0 `io.otti.*` labels using only:

- `io.otti.depends_on.<alias>.target` and optional `.note`
- `io.otti.route.<alias>.host`, `.via` and optional `.note`
- `io.otti.metadata.<key>`

Host configs may also set `otti.labels` in `config/hosts.yaml`; those
`io.otti.*` labels (excluding `io.otti.route.*`) render as top-level `labels`
on the host's agent config. Host dependency targets such as
`host:<device-id>` resolve any Otti node public ID or alias.

Every service declares `designation` and `access_scope` metadata. Host configs
also carry `grafana` metadata matching the Prometheus/Alloy `host` label.
Routes list their ingress chain in `via` (`caddy`, plus `authelia` for
`browser-mfa`, plus `traefik` where the route traverses it). The
`platform/ingress/` components carry their own declarations, so they are not
duplicated here. The Otti server has metadata only and no route for Otti
itself.

Each rendered host config declares the self subject node and its collectors
from `config/hosts.yaml`: Docker hosts declare a `docker` collector; hosts with
`monitoring.alloy: native` or host-local native services declare those under
`native_services`. Hosts that reach the Otti server over the LAN use its LAN
endpoint (`server_url: http://<otti-server-lan-ip>:8787`); hosts on the mesh
use its mesh endpoint (`server_url: http://<otti-server-mesh-ip>:8787`). Each
host config sets `state_dir: /var/lib/otti-agent` and config `format: 1`. No
rendered config contains a `join_token`; add one on the host for first
enrollment only.

Agentless devices are declared in `config/hosts.yaml` with `kind: device` and
an `otti.inventory` block: `metadata`, optional `ttl_seconds`, optional
`mac_address`, and a required `transport`. `transport` is exactly one of:

- `ssh` with `destination` (an SSH destination argument such as `user@host`);
- `adb` with `target` (for example ADB over mDNS);
- `ping` with a literal IPv4 or IPv6 `address`;
- `tcp` with a literal IPv4 or IPv6 `address` and `port`.

`address` must be an IP literal, not a hostname or CIDR. `mac_address` is an
optional identity hint passed through to Otti, which validates and normalizes
it. Keep `ttl_seconds` short for `ping`/`tcp` devices so stale presence expires
between refreshes. Devices are rendered into `otti-agent/inventory.yaml`
(format 1); devices without a documented or stable `ssh` destination, `adb`
target or literal IP address are deliberately omitted.

## Install an agent

Get the verified release archive and checksum from the Otti release matching
the server. Targets are `x86_64-unknown-linux-musl` and
`aarch64-unknown-linux-musl` for Linux, and `x86_64-apple-darwin` /
`aarch64-apple-darwin` for macOS. On each host:

```sh
sha256sum -c otti-agent-<target>.tar.xz.sha256
mkdir -p otti-agent-release
tar --strip-components=1 -xJf otti-agent-<target>.tar.xz -C otti-agent-release
```

Use `shasum -a 256 -c` on macOS. Then run the installer from this directory
with the extracted binary and the rendered configs:

```sh
sudo ./install-agent.sh <host-id> --binary ./otti-agent-release/otti-agent \
  --config-dir <rendered-hosts-directory>
```

`--config-dir` points at rendered host configs (default: `hosts/` beside the
script).

The installer refuses to overwrite an existing config unless `--force` is
passed. It installs the binary to `/usr/local/bin/otti-agent`, the config to
`/etc/otti/agent.yaml` (Linux) or `/usr/local/etc/otti/agent.yaml` (macOS) with
mode `0600`, and the unit to `/etc/systemd/system/otti-agent.service` or
`/Library/LaunchDaemons/io.openbackbone.otti-agent.plist`. If the service is
already active, it restarts it with the new binary and config. Without a join
token on a new install, it leaves the service disabled so you can review the
config first.

Enrollment requires a single-use join token from the Otti server, created on
the server host with the bootstrap admin token. `/data/otti-server/admin.token`
must stay on the server host (never move or lose it); see
[`platform/blueprints/otti-server/README.md`](../../platform/blueprints/otti-server/README.md).
The curl call works without installing the `otti` CLI there; if the CLI is
installed, `sudo otti join-token --server http://<otti-server-lan-ip>:8787 --token-file /data/otti-server/admin.token` is
equivalent:

```sh
ADMIN_TOKEN="$(sudo cat /data/otti-server/admin.token)"
curl -fsS -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  -H 'Content-Type: application/json' -d '{}' \
  http://<otti-server-lan-ip>:8787/v1/join-tokens
```

The response's `token` value is the single-use join token. Write it to a
private temporary file (mode `0600`) on the target host and pass it on the first
install:

```sh
token_file=$(mktemp)
chmod 600 "$token_file"
# Write the one-time join token to "$token_file" without committing or echoing it.
sudo ./install-agent.sh <host-id> \
  --binary ./otti-agent-release/otti-agent \
  --config-dir <rendered-hosts-directory> \
  --join-token-file "$token_file"
rm -f "$token_file"
```

The installer appends `join_token` to the config, starts the service once, and
warns you to remove the token. The agent exchanges it for a collect token in
`/var/lib/otti-agent/collect.token` (mode `0600`); the join token is single-use.
After enrollment, remove the `join_token` line from the config and restart the
service:

```sh
# Linux
sudo systemctl restart otti-agent
# macOS
sudo launchctl kickstart -k system/io.openbackbone.otti-agent
```

If you installed without a token, add `join_token` to the host config and
enable/start the service manually:

```sh
# Linux
sudo systemctl daemon-reload
sudo systemctl enable --now otti-agent
# macOS
sudo launchctl bootstrap system /Library/LaunchDaemons/io.openbackbone.otti-agent.plist
```

Host-local configs and token files must stay off Git.

## Agentless devices

Enroll an agentless device once on a host that can reach the device, holds any
required ADB/SSH key and has the `otti` CLI. The bootstrap admin token stays on
the Otti server host; on the server host, issue a short-lived admin-scoped token
with
`POST /v1/tokens` (`{"scope":"admin","ttl_seconds":3600}`), keep its
`summary.id` from the response, and revoke it with `DELETE /v1/tokens/{id}`
after enrollment. Store the value in a secret manager or a host-only file
(mode `0600`, never Git), and pass that file to `otti enroll`:

```sh
export OTTI_SERVER=http://<otti-server-mesh-ip>:8787
otti --token-file /path/to/host-only-token \
  enroll <device-id> --inventory <rendered-inventory.yaml>
```

The server issues a per-device proxy collect token stored by `otti` under the
CLI state directory as `proxy/<device-id>.token` (mode `0600`; default
`$XDG_STATE_HOME/otti` or `~/.local/state/otti`). Refresh uses only that stored
per-device token and never the admin token:

```sh
OTTI_SERVER=http://<otti-server-mesh-ip>:8787 \
  OTTI_INVENTORY=<rendered-inventory.yaml> ./refresh-agentless.sh
```

`refresh-agentless.sh` requires `OTTI_SERVER`; there is no default server URL.
The script adds Homebrew's `/opt/homebrew/bin` and `/usr/local/bin` to `PATH` so
cron and launchd jobs find `adb`, and passes `--state-dir` only when
`OTTI_STATE_DIR` is set (otherwise it uses the CLI default). Schedule it from
cron or launchd on a host that can reach the device so the proxy report stays
inside its TTL. Set `OTTI_BIN`, `OTTI_STATE_DIR` or `OTTI_INVENTORY` to override
the defaults.

## Verify

Run offline checks from a workstation with the repo checked out:

```sh
python3 platform/render/render.py --config config --validate
shellcheck -S warning platform/otti/*.sh
```

For every Compose file, validate the labels resolve against the workspace model
and, when Docker Compose is available, parse it with
`docker compose -f <file> config`. On each host check the agent unit:

```sh
# Linux
systemctl status otti-agent
journalctl -u otti-agent -n 50
# macOS
sudo launchctl print system/io.openbackbone.otti-agent
```

Then confirm the host and its declared service/native-service children, routes
and metadata appear through `otti graph`, `otti where <node>` and
`otti impact <host>`. Check an agentless device with `otti where <device-id>`
after enrollment and after a refresh.

## Rollback

No backups are created by this setup. To roll back a host, stop and disable the
agent, then remove the unit, `/etc/otti/agent.yaml` or
`/usr/local/etc/otti/agent.yaml`, and `/var/lib/otti-agent` only when you want
enrollment state discarded. For an agentless device, stop the refresh schedule
and remove only that device entry and its proxy state. Compose label changes
roll back with the normal instance Git PR.
