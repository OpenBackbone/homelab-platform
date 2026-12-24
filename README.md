# otti-platform

Reusable infrastructure code for an [OpenBackbone/Otti](https://github.com/OpenBackbone/otti)
homelab. It validates an instance config and renders every generated artifact:
SSH and deploy host maps, ingress (Traefik, Caddy, Authelia), Prometheus probe
targets, observability agents, Otti agent configs and per-workload Compose
overrides and `.env` files. It also provides the generic deploy runner and a
set of generic workload blueprints.

Instance data lives outside this repository: copy `config.example/` to your
own `config/` directory and keep real addresses, domains, credentials and
host-only secrets out of Git.

## Quickstart

Requirements: Python 3.9+ and either [uv](https://docs.astral.sh/uv/) or
`pip` with `pyyaml` and `jsonschema>=4.10,<5`.

1. Create your instance config from the synthetic example:
   ```sh
   cp -R config.example config
   ```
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
   deploy bundle. See `platform/apply/README.md` for target selection, bundles
   and Otti tracking.

## Layout

| Path | What |
| --- | --- |
| `platform/render/` | Schema validation and config rendering. |
| `platform/apply/` | Generic SSH deploy runner, bundles, Otti client and transport. |
| `platform/blueprints/` | Generic workload blueprints (`dpanel`, `gitea`, `llama-cpp`, `minecraft`, `observability`, `otti-server`, `siyuan`, `vaultwarden`). |
| `platform/ingress/` | Traefik routing, Caddy edge and Authelia authentication. |
| `platform/agents/` | Host agents: EasyTier, observability Alloy and GPU exporter. |
| `platform/otti/` | Otti agent installation and refresh helpers. |
| `config.example/` | Synthetic `example.com` instance config and config reference. |
| `tests/` | Offline platform tests against `config.example/` and synthetic fixtures. |

## Configuration and blueprints

`config.example/README.md` describes every config file. `platform/render/README.md`
documents the renderer, environment templates and Prometheus scrape jobs.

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
