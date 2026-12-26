# Manual setup

The steps an agent (or you) follows to run otti-platform. Flags for each tool
are in the [renderer](../platform/render/README.md) and
[deploy runner](../platform/apply/README.md) READMEs; this guide covers the
order and the decisions.

## How the pieces fit

```mermaid
flowchart LR
  Agent -->|"1. edit config/, render"| Repo[(Git)]
  Agent -->|"2. impact, open change"| Otti[otti-server]
  Agent -->|"3. apply.py over SSH"| Hosts
  Hosts -->|"otti-agent reports"| Otti
```

Instance data lives outside this repository: your `config/` holds your real
hosts and addresses and belongs in your own private repo. Host-only secrets
stay on each host in `/data/<project>/.env` (mode `0600`) and never enter git
or a deploy bundle.

## 1. Describe your homelab

Requirements: Python 3.9+ and [uv](https://docs.astral.sh/uv/) (or `pip` with
`pyyaml` and `jsonschema>=4.10,<5`). Every command below runs through this
helper:

```sh
py() { uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' python "$@"; }
cp -R config.example config
```

Edit `config/instance.yaml`, `config/hosts.yaml` and `config/workloads/*.yaml`
([field reference](../config.example/README.md)). A LAN-only setup can drop
`routes.yaml`, `probes.yaml`, `networks.mesh`, `forge`, `zone`, `owner` and the
ingress roles; they only serve the optional stacks below.

Validate offline, then compare with what is on the hosts (`--diff` reads them
over SSH but changes nothing):

```sh
py platform/render/render.py --config config --out "$(mktemp -d)"
py -m unittest discover -s tests
py platform/apply/apply.py --config config --all-workloads --list-targets
py platform/apply/apply.py --config config --all-workloads --diff
```

## 2. Start Otti

Add `config/workloads/otti-server.yaml` and deploy it with
`py platform/apply/apply.py --config config --project otti-server --no-otti`
(there is no Otti yet to track this first deploy). Then mint
tokens ([server blueprint](../platform/blueprints/otti-server/README.md)), and
install `otti-agent` on each host ([agent install](../platform/otti/README.md)).

## 3. Deploy your first app

Put a Compose blueprint in your own overlay directory, for example
`blueprints/hello/` next to `config/`, and point `config/instance.yaml` at it
(overlay paths are relative to `config/`):

```yaml
blueprint_directories: [../blueprints]
```

Overlays are searched in order before `platform/blueprints/`; the first one
holding `<project>/` supplies that whole blueprint. Add
`config/workloads/hello.yaml` (copy `config.example/workloads/demo.yaml`), then
deploy with an Otti write token:

```sh
OTTI_WRITE_TOKEN="<write-token>" py platform/apply/apply.py --config config --project hello
```

`apply.py` opens an Otti change, syncs the bundle over SSH, starts the service,
waits for its healthcheck and closes the change. After the agent's next
inventory snapshot (every five minutes by default) the service appears in Otti as `svc:<host>/hello/hello`, and in
[otti-dashboard](https://github.com/OpenBackbone/otti-dashboard) if you run it.
Before changing it later, follow Otti's
[coordination routine](https://github.com/OpenBackbone/otti/blob/main/docs/how-it-works.md#how-agents-avoid-colliding).

## Optional stacks

None is required. Pick what fits, or bring your own blueprints:

| Stack | Gives you | Needs |
| --- | --- | --- |
| [Public ingress](../platform/ingress/) | Traefik, Caddy and Authelia two-factor login for services on the internet | `routes.yaml`, `zone`, `owner`, `networks.mesh`, `ingress_edge` and `ingress_routing` roles |
| [Gitea](../platform/blueprints/gitea/) | Your own git server (or use any git host) | Public ingress |
| [Observability](../platform/blueprints/observability/README.md) | Prometheus, Loki, Grafana and probes; live status in otti-dashboard | Public ingress |
| [otti-dashboard](https://github.com/OpenBackbone/otti-dashboard) | The graph and open changes in a browser | Otti |

## Repository layout

| Path | What |
| --- | --- |
| `platform/render/` | Schema validation and config rendering |
| `platform/apply/` | SSH deploy runner, bundles and Otti client |
| `platform/blueprints/` | `otti-server` and the optional blueprints |
| `platform/ingress/` | Optional public ingress |
| `platform/agents/` | Optional host agents: EasyTier mesh and Alloy |
| `platform/otti/` | `otti-agent` install and refresh helpers |
| `config.example/` | Synthetic `example.com` instance config |
| `tests/` | Offline tests against `config.example/` |
