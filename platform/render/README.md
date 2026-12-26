# Config renderer

`platform/render/render.py` validates an instance config directory and renders
all generated artifacts from it.

## Outputs

Paths are relative to `--out`:

| Rendered path | Contents |
| --- | --- |
| `ssh/config` | SSH config for host aliases |
| `deploy/hosts.json` | Deploy host map |
| `deploy/sync-hosts.tsv` | Host sync list (`[build_on, host]`, duplicates removed) |
| `ingress/routes.json` | Normalized route manifest (when `routes.yaml` is present) |
| `ingress/hosts.tsv` | Ingress host table (when `routes.yaml` is present) |
| `ingress/caddy/Caddyfile` | Public edge Caddyfile (when `routes.yaml` is present) |
| `ingress/traefik/edge.yaml` | Edge Traefik static config (when `routes.yaml` is present) |
| `ingress/traefik/dashboard.yaml` | Traefik dashboard config (when `routes.yaml` is present) |
| `ingress/traefik/<route>.yaml` | Fixed Traefik route files (when `routes.yaml` is present) |
| `ingress/traefik/compose.override.yaml` | Traefik Compose override (when `routes.yaml` is present) |
| `ingress/traefik/.env` | Traefik environment (when `routes.yaml` is present) |
| `ingress/authelia/configuration.yml` | Authelia configuration (when `routes.yaml` is present) |
| `ingress/compose/<project>.json` | Compose labels for ingress-managed projects (when `routes.yaml` is present) |
| `prometheus/targets.yml` | Blackbox probe targets (when `probes.yaml` defines probes, `routes.yaml` is present, or `observability` workload is present) |
| `workloads/<project>/.env` | Sorted `KEY=VALUE` file for every pipeline workload (see below) |
| `workloads/<project>/compose.override.yaml` | Dynamic `io.otti.route.*`, `io.otti.depends_on.alloy-*`, and optional `otti-server` mesh bindings |
| `workloads/observability/prometheus/prometheus.yml` | Clean Prometheus config (when `observability` workload is present) |
| `agents/observability-agent/hosts/public.alloy` | Edge Alloy scrape config (when `zone` or `public_domain` is set) |
| `otti-agent/hosts/<id>.yaml` | Otti agent host configs, including top-level `labels` from `otti.labels` |
| `otti-agent/inventory.yaml` | Otti agentless inventory with `ssh`/`adb`/`ping`/`tcp` transports and optional `mac_address` |

## Otti outputs

Agent host `otti.labels` render as top-level `labels` on
`otti-agent/hosts/<id>.yaml` and are omitted when absent. Agentless devices
render from `otti.inventory`: `ssh` uses `destination`, `adb` uses `target`,
`ping` uses a literal IPv4 or IPv6 `address`, and `tcp` uses a literal
`address` plus `port`.
`mac_address` is passed through as an optional top-level device key, and
`ttl_seconds` is emitted only when configured.

## Blueprint overlays

`config/instance.yaml` accepts an optional `blueprint_directories` list of
paths relative to the config directory. They are resolved against the config
directory and searched in order before `platform/blueprints/`. The first
directory containing `<project>/` provides that workload's entire blueprint
directory; directories are not merged. The same resolver is used for workload
`.env` and Compose override rendering, bundle building in
`platform/apply/bundle.py`, and changed-file target mapping in
`platform/apply/apply.py` (`<overlay-prefix>/<project>/**` selects workload
`<project>`). Every configured overlay directory must exist.

`platform/blueprints/` holds only generic blueprints. Instance-specific
blueprints live in a repository overlay such as `blueprints/`, configured with
`blueprint_directories: [../blueprints]` in `config/instance.yaml`.

## Workload environment

Rendered `workloads/<project>/.env` merges, in increasing precedence:

1. Generic built-ins derived from the config: `HOST_LAN_IP`, `HOST_MESH_IP`,
   `ZONE`, `PORTAL_HOST`, `INGRESS_EDGE_HOST`, `INGRESS_EDGE_IP`,
   `OTTI_SERVER_HOST`, `OBSERVABILITY_HOST`, `GITEA_HOST`,
   `GITEA_ROOT_URL`, `GITEA_DOMAIN`, `VAULT_DOMAIN`, `GRAFANA_URL`,
   `GRAFANA_ROOT_URL`, `GRAFANA_DOMAIN`, `PROMETHEUS_URL`, `LOKI_URL`.
2. Optional `env:` mapping in the blueprint's `service.yaml`.
3. Optional `env:` mapping in `config/workloads/<project>.yaml`.

Keys referenced as `${VAR:?}` in the workload's blueprint Compose file are
required and must resolve from one of these sources; keys declared explicitly
are always emitted. `IMAGE` is resolved from the workload's `image:` field,
prefixing `forge.registry` when the reference is not registry-qualified. Image
references must be tagged or digest-pinned (no untagged, `:local` or
`:latest`).

Any env value may contain template references:

| Reference | Resolves to |
| --- | --- |
| `{host.<id>.id\|lan\|mesh\|public}` | Host id or address from `hosts.yaml` |
| `{workload.<name>.host\|lan\|mesh\|public}` | Workload host id or its address |
| `{role.<role>.id\|lan\|mesh\|public}` | Host id or address for a role in `instance.yaml` |
| `{route.<name-or-project>.hostname}` | Route hostname by route name or compose project |
| `{zone}` | `instance.yaml` `zone` |
| `{forge.git_base}` | `instance.yaml` `forge.git_base` |

Unknown references, missing addresses or malformed braces fail with a
`ConfigError`. A blueprint's `service.yaml` may use these references; instance
values live in `config/workloads/*.yaml`.

## Prometheus scrape jobs

A pipeline workload may declare an optional `scrape` block in
`config/workloads/<project>.yaml`:

```yaml
scrape:
  job: app-metrics
  port: 9109
  labels: {tier: app}
```

The renderer adds a static job targeting the workload host's LAN address with
port `scrape.port` and optional `labels`. Jobs are appended in sorted workload
order after the `integrations/unix` job.

## Validation and commands

Each config file is validated against a draft 2020-12 JSON Schema in
`platform/render/schema/`; semantic checks cover cross-file references,
duplicates, CIDR membership, probe uniqueness and overlay directory existence.
Duplicate YAML mapping keys, unhashable keys, control characters in strings and
integral floats in integer fields are rejected. Every schema error is reported
with its file and JSON path, and the first invalid config exits 1 with `ERROR:`
on stderr.

```sh
uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
  python platform/render/render.py --config config --validate
uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
  python platform/render/render.py --config config --out /path/to/out
```

Validation runs before every render. `--out` must be absent or an empty
directory; it is created when missing. A non-empty or symlinked output path is
refused, so the renderer never deletes or overwrites files. Use a fresh
directory for each render.
