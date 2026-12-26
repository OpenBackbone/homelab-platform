# otti-server

<!-- deployment-pipeline -->
> **Deployment:** deploy through the instance's `deploy-workloads` Gitea
> Actions workflow. Do not run `platform/apply/apply.py` or `docker compose` by
> hand.

Otti server (`ghcr.io/openbackbone/otti-server:0.3.0`) on its workload host
(`root@<workload-lan-ip>`).
It stores node reports in SQLite and serves the `/v1` graph, blast radius,
label check and change coordination API.

| Item | Value |
| --- | --- |
| LAN | <http://<workload-lan-ip>:8787> |
| EasyTier (optional) | <http://<mesh-address>:8787> (added via `compose.override.yaml` for pipeline workloads when the host has a `mesh` address) |
| Public route | None: no Caddy/Traefik route and no Authelia entry |
| Image | `ghcr.io/openbackbone/otti-server:0.3.0` |
| Data | `/data/otti-server:/var/lib/otti`, owned `65532:65532`, mode `0700` |
| Health | `GET /v1/meta` |

The container publishes port `8787` on the LAN address (and the EasyTier mesh
address when configured). Do not add ingress labels or a public route.

## Layout

| Path | Purpose |
| --- | --- |
| `compose.yaml` | Pinned otti-server container, ports, bind mounts and logging |
| `config/server.yaml` | Server config mounted read-only at `/etc/otti/server.yaml` |
| `service.yaml` | Deploy manifest: data directory and `/v1/meta` health check |

## Configuration

`config/server.yaml` binds `0.0.0.0:8787` inside the container and keeps state
in `/var/lib/otti`. It spells out the documented Otti core defaults
(`heartbeat_ttl_seconds: 45`, `boot_grace_seconds: 90`, `clock_skew_seconds: 30`,
`max_metadata_bytes: 8192`, `change_lease_seconds: 3600`,
`max_change_lease_seconds: 86400`) and the 1 MiB request body limit.

No `.env` is needed and Compose holds no secrets.

## Data and tokens

`/data/otti-server` is mounted at `/var/lib/otti` and owned by `65532:65532`
with mode `0700` (the image's non-root user). It holds `otti.sqlite` (with WAL
files) and the bootstrap admin token.

On first start the server creates `/var/lib/otti/admin.token`, visible on the
host at `/data/otti-server/admin.token` with mode `0600` and owner
`65532:65532`. Preserve that file across container recreation; the server
verifies it against the database on every start and refuses to start if the
database has a recorded admin token but the file is missing. Never regenerate
or share the admin token, and never commit it.

Create scoped tokens on the host with the admin token and store each issued
value only in a host-only file (mode `0600`) or secret store; never put tokens
in Git, Compose, or a committed `.env`:

```sh
OTTI_URL=http://<workload-lan-ip>:8787
ADMIN_TOKEN="$(sudo cat /data/otti-server/admin.token)"

# Read-scoped token: graph, nodes, impact and label checks.
curl -fsS -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  -H 'Content-Type: application/json' \
  -d '{"scope":"read"}' "${OTTI_URL}/v1/tokens"

# Write-scoped token: coordination changes.
curl -fsS -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  -H 'Content-Type: application/json' \
  -d '{"scope":"write"}' "${OTTI_URL}/v1/tokens"

# Single-use join token for an agent (default lifetime 15 minutes).
curl -fsS -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  -H 'Content-Type: application/json' \
  -d '{}' "${OTTI_URL}/v1/join-tokens"
```

`otti` CLI can also create a join token against this server with
`sudo otti join-token --server "${OTTI_URL}" --token-file /data/otti-server/admin.token`.
Join tokens are exchanged by an agent for its own reporter-bound `collect`
token; do not treat them as read or write tokens.

There are no backup scripts, timers or retention jobs for this project. The
SQLite database and `admin.token` have no backups.

## Deploy and verify

Deploy through the instance's `deploy-workloads` pipeline. The deploy creates
`/data/otti-server` as `65532:65532` mode `0700`, starts Compose with the
cached or pulled pinned image, and waits for `/v1/meta`.

Verify the API and that protected endpoints require authentication:

```sh
curl -fsS http://<workload-lan-ip>:8787/v1/meta
# A request without a token must be rejected:
curl -s -o /dev/null -w '%{http_code}\n' http://<workload-lan-ip>:8787/v1/graph
# Expect 401; then repeat with a read token in "Authorization: Bearer <token>" and expect 200.
```
