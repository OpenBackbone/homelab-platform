# Ingress components

Generic Compose definitions for the public ingress stack. Instance values
(zone, hosts, addresses, routes, session cookie, Traefik label, OIDC clients)
live in `config/`; `platform/render/` validates them and writes the rendered
files into `ingress/`.

## Caddy

[caddy/compose.yaml](caddy/compose.yaml) terminates public HTTPS on the edge
host and binds the admin endpoint, health check and logs. The rendered
`ingress/caddy/Caddyfile` defines the bare zone `404`, one site per route
(`browser-mfa` routes call Authelia via `forward_auth` on `127.0.0.1:19091`;
optional `mfa_bypass_paths` skip only the static shell), the login portal and
the global metrics block when `metrics: true`.

## Traefik

[traefik/compose.yaml](traefik/compose.yaml) runs Traefik on the private
routing host. `ingress/traefik/.env` supplies the required environment:
`INGRESS_BIND_IP` and `INGRESS_EDGE_IP` (mesh addresses of the routing and edge
hosts), `INGRESS_EDGE_HOST` (edge host id for Otti route declarations),
`TRAEFIK_HOST` (the `traefik_management` route hostname, when declared) and
`INGRESS_MANAGED_LABEL` (the Docker provider label constraint). The renderer
writes `ingress/traefik/edge.yaml` (edge IP allow list),
`ingress/traefik/dashboard.yaml` and
`ingress/traefik/compose.override.yaml` (the Otti route labels for the
management listener, only when a `traefik_management` route exists) and one
`ingress/traefik/<route>.yaml` file for each fixed `via: traefik` route with a
target. Compose-routed services get labels from `ingress/compose/<project>.json`.

## Authelia

[authelia/compose.yaml](authelia/compose.yaml) runs the MFA portal and its
Redis session store on the edge host. The rendered
`ingress/authelia/configuration.yml` holds the zone rules, owner-only rule for
the Traefik management hostname, session cookie name and optional OIDC clients,
with `key: OIDC_JWK_PLACEHOLDER` replaced by the host signing key at deploy
time. [authelia/deploy.sh](authelia/deploy.sh) accepts the rendered
configuration path as its first argument or `AUTHELIA_CONFIG_SOURCE`.
