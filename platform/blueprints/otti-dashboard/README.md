# otti-dashboard

Deployment blueprint for
[`OpenBackbone/otti-dashboard`](https://github.com/OpenBackbone/otti-dashboard),
the read-only web UI for Otti and Prometheus.

## Workload config

Add `config/workloads/otti-dashboard.yaml` pointing at your workload host and
the published container image:

```yaml
format: 1
image: ghcr.io/openbackbone/otti-dashboard:0.1.0
host: control-01
env:
  DASHBOARD_OTTI_URL: "http://{role.otti_server.lan}:8787"
```

Pin a release or `sha-<commit>` tag (`:latest` is rejected by schema validation)
so upgrades stay explicit. `PROMETHEUS_URL`, `GRAFANA_URL`, `OTTI_SERVER_HOST`,
`OBSERVABILITY_HOST`, and `HOST_LAN_IP` are rendered automatically from your
instance config (requires the `observability` workload and a `grafana` route).

## Host-only secret

On the target host, create `/data/otti-dashboard/.env` (`chmod 0600`) with a
read-scoped Otti bearer token:

```sh
DASHBOARD_OTTI_READ_TOKEN=<read-scoped-otti-token>
```

Mint a read-scoped token from `otti-server` using `POST /v1/tokens` with
`{"scope":"read"}` and the bootstrap admin token at
`/data/otti-server/admin.token` (see
[`../otti-server/README.md`](../otti-server/README.md#data-and-tokens)).
Never commit `/data/otti-dashboard/.env`.

## Optional public route

By default the container publishes `http://<host-lan-ip>:8099/` on the LAN with
no ingress dependency. To expose it through Traefik and Authelia MFA, add a
`target: {host: <workload-host>, port: 8099}` route in `config/routes.yaml`.

## Deploy

```sh
uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
  python platform/apply/apply.py --config config --project otti-dashboard
```

Verify liveness and readiness at `http://<host-lan-ip>:8099/healthz` and
`/readyz`, then open `http://<host-lan-ip>:8099/`.
