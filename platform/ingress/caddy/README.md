# Public Caddy ingress

Caddy terminates public HTTPS on the edge host and reaches backend services
over the mesh. This directory defines the Caddy container; it is not a route
deployment entry point.

The [Caddyfile](../../render/README.md) is rendered from `config/` into
`ingress/caddy/Caddyfile` and loaded from `/data/caddy/etc/Caddyfile`. Never
copy a base file over it: that would replace the managed routes and their
Authelia integration.

## Container and persistent state

- [compose.yaml](compose.yaml) defines the Caddy container; the ignored `.env`
  selects `CADDY_IMAGE`.
- `/data/caddy/etc` holds the rendered Caddyfile and optional wildcard
  certificates under `homelab-wildcard/`.
- `/data/caddy/data` holds certificates and Caddy-managed TLS state; retain it.
- `/data/caddy/config`, `/data/caddy/site`, and `/data/caddy/logs` hold runtime
  state, retained static content, and access logs, respectively.

Automatic HTTPS is managed by Caddy. A configured `wildcard_cert` uses
`/data/caddy/etc/homelab-wildcard/{fullchain.pem,privkey.pem}` provisioned and
renewed out of band with DNS-01; without it Caddy issues exact-name
certificates. The bare zone returns `404`. Metrics are served only on the
loopback admin endpoint (`127.0.0.1:2019`).
