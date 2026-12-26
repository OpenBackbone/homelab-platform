# Instance config

An instance config directory (start by copying `config.example/` to `config/`)
holds the hand-edited instance data for one homelab. It is the source for every
generated artifact listed in `platform/render/README.md`; do not edit the
generated files by hand. `config.example/` is a synthetic `example.com`
instance that shows the same schema without real addresses, names or values.

## Files

- `instance.yaml`: required `format: 1`, `networks.lan` IPv4 CIDR, and
  `roles.otti_server` host `id`. Optional fields enable use-case stacks:
  `networks.mesh` (EasyTier mesh CIDR), DNS `zone` and `owner` (required when
  `routes.yaml` is present), `public_domain` (defaults to `zone`; used for the
  edge Alloy regex), `forge` (`git_base` and optional `registry` prefix, no
  leading or trailing slash, e.g. `registry.example.test/lab`),
  `blueprint_directories` (paths relative to `config/` searched in order before
  `platform/blueprints/`; the first directory containing `<project>/` supplies
  that whole blueprint), and optional role hosts (`ingress_edge` and
  `ingress_routing`, required when `routes.yaml` is present; `observability` as
  a fallback for resolving the observability host; `builder`). Roles refer to
  host `id`s. Option values and constraints are defined by the JSON Schemas in
  `platform/render/schema/`.
- `hosts.yaml`: the complete host and device list. Every entry has `id` and
  `kind` (`machine`, `vm` or `device`), and may set `alias`, `parent`,
  `public`, `lan` and `mesh` addresses. `lan` and `mesh` must fall inside the
  instance CIDRs. Optional `ssh` (`user`, address selector `lan`/`mesh`/
  `public`, `identity_file`, and an `alias` override when the SSH alias differs
  from the deploy alias) and `deploy` (`user`, address selector, absolute
  `checkout`; requires a host `alias`) blocks define access. Optional
  `monitoring` (`alloy`: `docker` or `native`; `node_exporter_job_host` for a
  host scraped on port 9100) drives the observability alloy dependency labels
  and Prometheus unix targets. An `otti` block configures an agent host
  (`server` network selector, optional `grafana`, `labels`, `designation`,
  `access_scope`, `collectors` and `native_services` with optional `route`), or
  an agentless `device` with an `inventory` block (`metadata`, optional
  `ttl_seconds`, optional `mac_address`, and `transport`). Agent host `labels`
  are `io.otti.*` keys excluding `io.otti.route.*` and render as top-level
  `labels` on the agent config. Inventory `transport` is exactly one of `ssh`
  with `destination`, `adb` with `target`, `ping` with a literal IPv4 or IPv6
  `address`, or `tcp` with a literal IPv4 or IPv6 `address` and `port`;
  `address` cannot be a hostname or CIDR. `mac_address` is an optional identity
  hint passed through to Otti, and a short `ttl_seconds` lets stale ping/tcp
  presence expire between refreshes. Native services may set
  `lan_endpoint`/`mesh_endpoint` (`scheme`, optional `port`, `path`) to derive
  `metadata.lan_url`/`mesh_url` from the host's declared `lan`/`mesh` address;
  setting both forms is rejected. Label values on host and native service
  labels containing service references of the form `svc:<host>/...` must
  reference a declared host id.
- `routes.yaml` *(optional; omit if you do not use the public ingress stack — note that the bundled `gitea` and `observability` reference blueprints require `routes.yaml`, `zone`, `owner`, `networks.mesh`, and ingress roles)*: top-level `portal` and `metrics` flags, `session_cookie`
  (the Authelia session cookie name), `traefik_label` (the Compose label
  Traefik discovers), optional `wildcard_cert` (default `false`),
  `reserved_hostnames` (short labels under the zone that routes may not use;
  `login` is always reserved), `oidc_clients` (each with `id`, `name`,
  `secret_hash`, `route` naming a declared route, `redirect_path` and
  `require_pkce`) and optional `protected_routes` (each referencing a route
  `name` or compose `project` and pinning optional `hostname` label, `via`,
  `access`, `allow_mfa_bypass` and fixed `target` host/port), plus the route
  list. Each route sets
  `hostname` under the instance zone, `access` (`browser-mfa` or `native`;
  `native` requires `native_reason`) and `via` (`traefik`, `direct`, or
  `traefik_management`; `traefik_management` requires `browser-mfa` and forbids
  `mfa_bypass_paths`).
  A route is either named (`name` plus a fixed `target` of `host`/`port` and
  optional `scheme`/`path` for `traefik` or `direct`) or compose-managed
  (`compose.project`, `service`, `port`, only with `via: traefik`; the target
  host comes from the workload). Optional `mfa_bypass_paths` require
  `browser-mfa`. Optional `probe_path`, `probe_service` and `probe_module`
  (`http_2xx`, `http_mfa`, `http_auth`, `http_grafana_login`) override the
  derived external probe and route-probe defaults. Named Docker routes may set
  `workload: {project, service}` (the project must declare a workload) to
  attach route labels to that Compose service, and routes may set `label` and
  `note` for the Otti route label alias and note.
- `probes.yaml` *(optional; omit if you do not use blackbox probes)*: blackbox probe definitions with `service` and exactly one of
  a direct `host` plus `module`, a `route` whose target host/port and
  `probe_module` are inherited (path/scheme/module may override), or an
  `internal_target` URL with no host. Direct probes accept optional `address`
  network selector (`lan`/`mesh`), HTTP `scheme` and `path`, and `port`
  (required for `tcp_connect`; omitted for a default HTTP(S) URL). External
  probes are derived from `routes.yaml`.
- `workloads/<project>.yaml`: one file per Compose project with `host`,
  optional `build_on`, optional `image` (a tagged image reference such as
  `name:sha-<revision>`; untagged, `:local` and `:latest` tags are rejected),
  `mode` (`pipeline`, `manual` or `scaffold`; manual and scaffold require
  `reason`), optional `workflow`, optional `env` mapping of string values
  (templates documented in `platform/render/README.md`; overrides blueprint
  `service.yaml` `env:` and generic built-ins), and optional `scrape`
  (`job`, `port`, optional `labels`) for a static Prometheus job targeting the
  workload host's LAN address. The deploy sync host list is derived as
  `[build_on, host]` with duplicate aliases removed; rendered `.env` files
  combine generic built-ins, blueprint `service.yaml` `env:`, the configured
  `env` map and the resolved `IMAGE` (`forge.registry` prefix for unqualified
  images).

## Validate and render

See `platform/render/README.md` for the renderer, validation, overlay,
template-reference and Prometheus scrape details.
