# otti-platform

Reusable, declarative infrastructure for an agent-operated homelab built on
[OpenBackbone/otti](https://github.com/OpenBackbone/otti).

Describe your hosts, routes, probes and workloads once in a `config/` directory
and let agents (or CI) validate, render and deploy them over SSH — while Otti
tracks the live topology, blast radius and open changes, and
[Otti Dashboard](https://github.com/OpenBackbone/otti-dashboard) visualizes it.

## How the pieces fit

```mermaid
flowchart LR
  Owner[Owner demand] --> Agent[Coding agent or operator]
  Agent -->|"1. edit config/ and render"| Repo[(Git forge, e.g. Gitea)]
  Agent -->|"2. check impact and open change"| Otti[otti-server]
  Agent -->|"3. apply.py over SSH"| Hosts[Hosts: Compose workloads]
  Hosts -->|"otti-agent reports"| Otti
  Otti -->|"optional UI"| Dash[Otti Dashboard]
  Dash -->|"status, graph, blast radius"| Owner
```

| Repo | Role |
| --- | --- |
| [`OpenBackbone/otti`](https://github.com/OpenBackbone/otti) | Live infrastructure graph, blast radius (`otti impact`), change coordination (`otti change`), and the setup skill (`npx skills add OpenBackbone/otti`). |
| [`OpenBackbone/otti-platform`](https://github.com/OpenBackbone/otti-platform) | This repo: schema validation, artifact renderer (`platform/render/`), SSH deploy runner (`platform/apply/`), `otti-server` blueprint, and optional reference stacks. |
| [`OpenBackbone/otti-dashboard`](https://github.com/OpenBackbone/otti-dashboard) | Recommended read-only web UI for the Otti graph, open changes, blast radius, and live container/probe status. |
| [`OpenBackbone/pudu`](https://github.com/OpenBackbone/pudu) | Optional linter that finds duplicate rules across `AGENTS.md` and skills. |

Instance data lives outside this repository: copy `config.example/` to your own
`config/` directory and keep real addresses, domains, credentials and host-only
secrets out of Git.

## Quickstart

Requirements: Python 3.9+ and either [uv](https://docs.astral.sh/uv/) or
`pip` with `pyyaml` and `jsonschema>=4.10,<5`.

1. Create your instance config from the synthetic example:
   ```sh
   cp -R config.example config
   ```
   Edit `config/instance.yaml`, `config/hosts.yaml`, and
   `config/workloads/*.yaml` for your machines. For a minimal LAN-only setup
   you can omit `config/routes.yaml`, `config/probes.yaml`, `networks.mesh`,
   `forge`, `zone`, `owner`, and ingress roles — keep them only for the
   optional stacks you use. See [`config.example/README.md`](config.example/README.md)
   for every field.
2. Render and validate it:
   ```sh
   uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
     python platform/render/render.py --config config --out /tmp/rendered
   ```
   Use a fresh output directory for each render; validation runs first and
   refuses to overwrite a non-empty output directory.
3. Run the platform tests:
   ```sh
   uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
     python -m unittest discover -s tests
   ```
4. Inspect deployment targets without touching a host:
   ```sh
   uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
     python platform/apply/apply.py --config config --all-workloads --list-targets
   ```
5. Diff and apply workloads or ingress over SSH:
   ```sh
   uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
     python platform/apply/apply.py --config config --all-workloads --diff
   uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
     python platform/apply/apply.py --config config --project demo
   ```
   Host-only secrets stay on each host in `/data/<project>/.env` (Caddy:
   `/data/caddy/.env`, mode `0600`) and are never committed or included in a
   deploy bundle. See [`platform/apply/README.md`](platform/apply/README.md)
   for target selection, bundles and Otti tracking.

If you use a coding agent, install the Otti skill so it knows how to enroll
hosts and reserve blast radii automatically:

```sh
npx skills add OpenBackbone/otti
```

## First tasks after setup

Core prerequisites — deploy `otti-server` (by adding
`config/workloads/otti-server.yaml` and running `apply.py --project otti-server`)
and install `otti-agent` on your hosts:

- [`platform/blueprints/otti-server/README.md`](platform/blueprints/otti-server/README.md) — Otti server and token minting.
- [`platform/otti/README.md`](platform/otti/README.md) — `otti-agent` host enrollment.

Optional use-case stacks (none are required to run the core platform; pick
what fits your lab or supply your own LAN-only blueprints via
`blueprint_directories`):

- **Web UI**: install [`OpenBackbone/otti-dashboard`](https://github.com/OpenBackbone/otti-dashboard) as your own workload (Docker Compose or an overlay blueprint) to view the graph and open changes in a browser.
- **Public ingress**: Traefik, Caddy and Authelia MFA ([`platform/ingress/`](platform/ingress/)) if you expose services to the internet (requires `config/routes.yaml`, `zone`, `owner`, `networks.mesh`, and `ingress_edge`/`ingress_routing` roles).
- **Git forge**: self-host Gitea ([`platform/blueprints/gitea/`](platform/blueprints/gitea/)) or use any external Git host. The bundled `gitea` blueprint expects the public ingress stack (`routes.yaml` route `gitea`, `zone`, `owner`, `networks.mesh`, and ingress roles).
- **Observability**: Prometheus, Loki, Grafana and blackbox probes ([`platform/blueprints/observability/README.md`](platform/blueprints/observability/README.md)) if you want metrics, logs and live container status in Otti Dashboard. The bundled `observability` blueprint expects the public ingress stack (`routes.yaml` route `grafana`, `zone`, `owner`, `networks.mesh`, and ingress roles).

Once `otti-server` and at least one `otti-agent` are running, walk through
these three tasks to exercise the loop.

### 1. Deploy a service

Ask your agent (or edit by hand) to add a new workload `hello` — a Compose
blueprint under your overlay `blueprints/hello/` (enabled via
`blueprint_directories` in `config/instance.yaml`), a matching
`config/workloads/hello.yaml` (using `config.example/workloads/demo.yaml` as a
template), and an optional route in `config/routes.yaml`. Then validate, diff
and deploy it with an Otti write token (`OTTI_WRITE_TOKEN` or
`--otti-token-file`; `apply.py` resolves the server from `OTTI_SERVER` or
`roles.otti_server`, and accepts `--no-otti` for an untracked deploy — see
[`platform/apply/README.md`](platform/apply/README.md)):

```sh
uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
  python platform/render/render.py --config config --out /tmp/rendered-hello
uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
  python platform/apply/apply.py --config config --project hello --diff
OTTI_WRITE_TOKEN="<write-token>" \
  uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
  python platform/apply/apply.py --config config --project hello
```

`apply.py` opens an Otti change, syncs the rendered Compose bundle over SSH,
brings the service up, waits for its healthcheck, and closes the change.

### 2. Watch it appear in Otti and Otti Dashboard

Within one heartbeat interval, `otti-agent` reports the running container and
its `io.otti.*` labels to `otti-server` (service nodes are addressed as
`svc:<host>/<project>/<service>`, or by unique service name):

```sh
otti where svc:<host>/hello/hello
otti impact <host>
```

If you also installed Otti Dashboard (`http://<dashboard-host-lan-ip>:8099/`):

- Switch to **Services** (or **Ingress**, if configured) and click the node to
  inspect its dependencies, routes and blast radius.
- If you also run the optional observability stack, check **Status** to watch
  the new service tile turn `up`.

### 3. Coordinate a change safely

Before changing a shared dependency or workload, check its blast radius and
reserve it so another agent won't collide with your work:

```sh
otti impact svc:<host>/hello/hello
otti change open --intent "update hello config" --actor your-name --touch svc:<host>/hello/hello
otti change list
```

While the change is open, click the node in Otti Dashboard to see the active
change highlighted in the details panel (a second `otti change open` on an
overlapping node exits `3` with `409 change_conflict`). When your update is
verified, close the reservation:

```sh
otti change close <change-id>
```

## Layout

| Path | What |
| --- | --- |
| `platform/render/` | Schema validation and config rendering. |
| `platform/apply/` | Generic SSH deploy runner, bundles, Otti client and transport. |
| `platform/blueprints/` | Core `otti-server` blueprint plus optional use-case blueprints (`gitea`, `observability`). |
| `platform/ingress/` | Optional public ingress use case: Traefik routing, Caddy edge and Authelia MFA. |
| `platform/agents/` | Optional host agents: EasyTier mesh and observability Alloy. |
| `platform/otti/` | Otti agent installation and refresh helpers. |
| `config.example/` | Synthetic `example.com` instance config and config reference. |
| `tests/` | Offline platform tests against `config.example/` and synthetic fixtures. |

## Configuration and blueprints

[`config.example/README.md`](config.example/README.md) describes every config
file. [`platform/render/README.md`](platform/render/README.md) documents the
renderer, environment templates and Prometheus scrape jobs.

Instance-specific blueprints live outside the platform. Add one or more overlay
directories to `config/instance.yaml`:

```yaml
blueprint_directories: [../blueprints]
```

Overlay directories are resolved relative to the config directory and searched
in order before `platform/blueprints/`; the first directory containing
`<project>/` supplies that whole blueprint directory.

## License

Apache-2.0. See [LICENSE](LICENSE).
