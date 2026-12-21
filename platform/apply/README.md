# Deployment apply runner

`platform/apply/apply.py` is the generic deploy entrypoint. It renders
`config/` through `platform/render/`, builds per-target bundles from the
resolved blueprint directory for `<project>` (configured overlay directories
from `blueprint_directories` first, then `platform/blueprints/`) and
`platform/ingress/<component>/`, stages
them over SSH to `/opt/homelab/<kind>/<name>/`, merges host-only `.env`
secrets, runs hooks, starts containers with `docker compose up -d --wait`, and
verifies their health. The same command runs in the Gitea deploy workflows and
from a workstation as a fallback.

The directory holds no instance values: host addresses, SSH users, workload
hosts and ingress roles all come from `platform/render`'s loaded config.

## Usage

```sh
python3 platform/apply/apply.py --config config \
  --all-workloads [--list-targets | --diff]

python3 platform/apply/apply.py --config config \
  --project <project> --project <other-project> [--recreate]

python3 platform/apply/apply.py --config config \
  --ingress routing|edge|all

python3 platform/apply/apply.py --config config \
  --host <host-id-or-alias> [--scope workloads|ingress]

python3 platform/apply/apply.py --config config \
  --changed-files-from-stdin --scope workloads --list-targets
```

The renderer and apply runner need `pyyaml` and `jsonschema`; in a bare
checkout:

```sh
uv run -q --no-project --with pyyaml --with 'jsonschema>=4.10,<5' \
  python platform/apply/apply.py --config config --all-workloads --list-targets
```

### Target selection

- Workloads are `mode: pipeline` by default. `mode: scaffold` is always
  rejected for apply. `mode: manual` is skipped unless it is explicitly named
  with `--project <name>` and `--include-manual`.
- `--changed-file PATH ...` (repeatable) and
  `--changed-files-from-stdin` map repository paths to deploy targets for
  path-scoped workflows:
  - `config/workloads/<project>.yaml`, `platform/blueprints/<project>/**` and
    `<overlay-directory>/<project>/**` for each configured
    `blueprint_directories` entry relative to the repository root select the
    pipeline workload `<project>`.
  - `config/probes.yaml` selects the `observability` workload.
  - `config/routes.yaml` selects ingress `routing` and `edge`, every pipeline
    workload owning a route, and the `observability` workload (Prometheus
    targets derive from routes).
  - `config/hosts.yaml`, `config/instance.yaml` and `platform/render/**`
    select all pipeline workloads and all ingress components; `--scope
    workloads|ingress` limits that to one side.
  - `platform/ingress/traefik/**` selects ingress `routing`;
    `platform/ingress/caddy/**` and `platform/ingress/authelia/**` select
    ingress `edge`.
- `--list-targets` prints the resolved targets as JSON without loading a token,
  contacting Otti or touching any host. A changed-file selection that maps to no
  targets exits 0 with `ok: no targets`.

## Bundles and staging

A workload bundle contains every file in the resolved `<project>` blueprint
directory (first configured overlay directory containing the project, otherwise
`platform/blueprints/<project>/`) plus
the rendered `workloads/<project>/.env` as `.env.rendered`, the rendered
`workloads/<project>/compose.override.yaml` when emitted, and for
`observability` the rendered `prometheus/prometheus.yml` and
`prometheus/targets.yml`.

Ingress bundles deploy to the role hosts in `config/instance.yaml`:

- `routing` (`roles.ingress_routing`): component `traefik`, with all files from
  `platform/ingress/traefik/`, `.env.rendered`, `compose.override.yaml` when
  emitted and rendered `dynamic/*.yaml` files.
- `edge` (`roles.ingress_edge`): component `caddy` with all files from
  `platform/ingress/caddy/`, `Caddyfile` and any `compose.override.yaml`; and
  component `authelia` with all files from `platform/ingress/authelia/`,
  `configuration.yml` and any `compose.override.yaml`.

Bundles are deterministic tar archives streamed over SSH stdin. Staging writes
a `.managed-files` manifest in the target directory, atomically replaces managed
files and deletes stale managed files while preserving unmanaged host files
such as the merged `.env`.

## Host-only secrets and rendered `.env`

Host-only secrets never enter Git or the bundle:

- workloads: `/data/<project>/.env`
- caddy: `/data/caddy/.env`

At deploy time `.env.rendered` is merged with the host-only file: rendered keys
stay fresh, host-only keys are added, and host-only keys override rendered
keys. The merged `<target>/.env` is written mode `0600` (owned by the SSH user
when non-root). `service.yaml` `env_keys` are verified as present and non-empty
before `docker compose config` and `up` run.

`--diff` and `--dry-run` fetch current files while excluding the host `.env` and
compare `.env.rendered` instead, so secret values are never fetched or printed.

## Remote apply steps

For each target, in order:

1. Stage the bundle to `<remote-dir>/<kind>/<name>/` (default
   `--remote-dir /opt/homelab`).
2. Create `data:` directories from `service.yaml` with their mode and owner.
3. Merge and write `.env`, then validate `env_keys`.
4. Run component config steps and the pre-deploy hook when present:
   - `authelia/deploy.sh` runs its config render step with
     `AUTHELIA_RENDER_ONLY=1`, installing the rendered configuration beside the
     host OIDC signing key with the container owner.
   - `caddy` installs the rendered `Caddyfile` at `/data/caddy/etc/Caddyfile`,
     matching the container bind mount.
   - `hooks/pre-deploy.sh` (or `service.yaml` `hooks.pre`) runs in the target
     directory.
5. Build `docker compose -f <compose> [-f compose.override.yaml]` arguments.
6. Run `docker compose ... config --quiet` before touching containers.
7. Pull with `pull --policy missing`, `pull` when `--pull` is passed, or skip
   for `--no-pull` and `pull: never` in `service.yaml`.
8. Run `docker compose ... up -d --wait --wait-timeout <wait>
   --remove-orphans`, adding `--force-recreate` for `--recreate`.
9. Run the post-deploy hook when present.
10. Run `docker compose ... ps --format json` and fail unless every reported
    container is `running` and, when it has a healthcheck, `healthy`.

Non-root SSH users automatically use `sudo` for remote file/data operations;
Docker runs directly when `docker info` succeeds (Docker group) and otherwise
uses `sudo docker`. `--sudo` forces sudo docker. SSH prefers `deploy` host
config and falls back to `ssh` config; `--ssh-key` and `--ssh-option` override
the defaults.

## Otti integration

Apply opens one Otti change before touching a host and closes it after all
targets succeed. Touches are the unique target host ids.

- Server URL: `--otti-server`, `OTTI_SERVER`, or derived from the
  `roles.otti_server` host's LAN address on the Otti server port.
- Write token: `--otti-token-file` or `OTTI_WRITE_TOKEN`. The token is never
  printed or logged.
- Actor: `--otti-actor`, `OTTI_ACTOR`, or `homelab-apply`.
- Without a write token, apply fails closed before any remote change. Pass
  `--no-otti` only for an intentional untracked deploy. `--diff`, `--dry-run`
  and `--list-targets` never open a change or need a token.
- If apply fails, the change is left open and its id is printed to stderr:
  `OTTI change <id> left open after failure; inspect host and close with otti
  change close <id>`. Pass `--close-on-error` to close it automatically.
- A `409 change_conflict` from Otti aborts before any host is touched.
