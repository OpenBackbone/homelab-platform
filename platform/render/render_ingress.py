"""Render Caddy, Traefik, Authelia and Compose ingress artifacts."""

from __future__ import annotations

import json
import re

if __package__:
    from . import render_constants as constants
else:
    import render_constants as constants

HSTS_HEADER = 'header Strict-Transport-Security "max-age=31536000"'
WILDCARD_TLS_LINE = (
    "tls /etc/caddy/homelab-wildcard/fullchain.pem "
    "/etc/caddy/homelab-wildcard/privkey.pem"
)
TRAEFIK_MANAGEMENT_ROUTER = "admin-dashboard"
OIDC_JWK_PLACEHOLDER = "OIDC_JWK_PLACEHOLDER"
OIDC_CLAIM_NAMES = ["email", "name", "groups", "preferred_username"]
TRAEFIK_ROUTE_NOTE = (
    "browser-mfa route to the fixed Traefik management listener"
)


def emitter_module():
    """Import render_emitters lazily to reuse its config helpers."""
    if __package__:
        from . import render_emitters
    else:
        import render_emitters
    return render_emitters


def cookie_filter(session_cookie: str, indent: str) -> str:
    """Return the Caddy directive that strips the gateway session cookie."""
    return (
        f'{indent}request_header Cookie '
        f'"(^|;[ \\t]*){re.escape(session_cookie)}=[^;]*" ""'
    )


def proxy_block(upstream: str, indent: str) -> list[str]:
    """Return a Caddy reverse_proxy block with the stream close delay."""
    return [
        f"{indent}reverse_proxy {upstream} {{",
        f"{indent}    stream_close_delay 5m",
        f"{indent}}}",
    ]


def caddy_site(
    config, route: dict, upstream: str
) -> list[str]:
    """Return the Caddy site block lines for one configured route."""
    session_cookie = config.routes[constants.SESSION_COOKIE_KEY]
    wildcard = config.routes[constants.WILDCARD_CERT_KEY]
    policy = route[constants.ACCESS_KEY]
    paths = route[constants.MFA_BYPASS_PATHS_KEY]
    lines = [f"{route[constants.HOSTNAME_KEY]} {{", "    " + HSTS_HEADER]
    if wildcard:
        lines.append("    " + WILDCARD_TLS_LINE)
    if policy == constants.ACCESS_BROWSER_MFA and paths:
        lines.extend([
            f"    @mfa_bypass path {' '.join(paths)}",
            "    handle @mfa_bypass {",
            cookie_filter(session_cookie, "        "),
            *proxy_block(upstream, "        "),
            "    }",
            "    handle {",
            "        forward_auth 127.0.0.1:19091 {",
            "            uri /api/authz/forward-auth",
            "        }",
            cookie_filter(session_cookie, "        "),
            *proxy_block(upstream, "        "),
            "    }",
        ])
    else:
        if policy == constants.ACCESS_BROWSER_MFA:
            lines.extend([
                "    forward_auth 127.0.0.1:19091 {",
                "        uri /api/authz/forward-auth",
                "    }",
            ])
        lines.append(cookie_filter(session_cookie, "    "))
        lines.extend(proxy_block(upstream, "    "))
    lines.append("}")
    return lines


def caddy_zone_block(zone: str, wildcard: bool) -> list[str]:
    """Return the bare zone 404 site block lines."""
    lines = [f"{zone} {{", "    " + HSTS_HEADER]
    if wildcard:
        lines.append("    " + WILDCARD_TLS_LINE)
    lines.extend([
        '    respond "Not found" 404',
        "    log {",
        f"        output file /var/log/caddy/{zone}.log",
        "    }",
        "}",
    ])
    return lines


def caddy_portal_block(zone: str, wildcard: bool) -> list[str]:
    """Return the login portal site block lines."""
    lines = [f"login.{zone} {{"]
    if wildcard:
        lines.append("    " + WILDCARD_TLS_LINE)
    lines.extend([
        "    reverse_proxy 127.0.0.1:19091",
        "}",
    ])
    return lines


def render_caddyfile(config) -> str:
    """Render ingress/caddy/Caddyfile from the configured routes."""
    zone = config.instance["zone"]
    wildcard = config.routes[constants.WILDCARD_CERT_KEY]
    parts = []
    if config.routes[constants.METRICS_KEY]:
        parts.append("\n".join([
            "{",
            "    metrics {",
            "        per_host",
            "    }",
            "}",
        ]))
    parts.append("\n".join(caddy_zone_block(zone, wildcard)))
    for route in config.routes[constants.ROUTES_KEY]:
        upstream = emitter_module().route_upstream(config, route)
        parts.append("\n".join(caddy_site(config, route, upstream)))
    if config.routes[constants.PORTAL_KEY]:
        parts.append("\n".join(caddy_portal_block(zone, wildcard)))
    body = "\n\n".join(parts)
    return (
        constants.RENDERED_COMMENT
        + constants.LINE_ENDING
        + body
        + constants.LINE_ENDING
    )


def edge_mesh_ip(config) -> str:
    """Return the mesh address of the ingress edge role host."""
    edge_host = config.hosts_by_id[
        config.instance["roles"][constants.ROLE_INGRESS_EDGE]
    ]
    return emitter_module().address_value(edge_host, constants.MESH_KEY)


def routing_mesh_ip(config) -> str:
    """Return the mesh address of the ingress routing role host."""
    routing_host = config.hosts_by_id[
        config.instance["roles"][constants.ROLE_INGRESS_ROUTING]
    ]
    return emitter_module().address_value(routing_host, constants.MESH_KEY)


def traefik_management_route(config) -> dict | None:
    """Return the single traefik_management route, when declared."""
    for route in config.routes[constants.ROUTES_KEY]:
        if route["via"] == constants.VIA_TRAEFIK_MANAGEMENT:
            return route
    return None


def render_traefik_edge(config) -> str:
    """Render ingress/traefik/edge.yaml with the edge IP allow list."""
    document = {
        "http": {
            "middlewares": {
                "public-edge": {
                    "ipAllowList": {
                        "sourceRange": [f"{edge_mesh_ip(config)}/32"],
                    },
                },
            },
        },
    }
    return emitter_module().yaml_document_text(document)


def render_traefik_dashboard(config) -> str | None:
    """Render ingress/traefik/dashboard.yaml when a management route exists."""
    route = traefik_management_route(config)
    if route is None:
        return None
    host = route[constants.HOSTNAME_KEY]
    rule = (
        f"Host(`{host}`) && "
        "(Path(`/dashboard`) || PathPrefix(`/dashboard/`) || "
        "PathPrefix(`/api/`)) && "
        "(Method(`GET`) || Method(`HEAD`))"
    )
    document = {
        "http": {
            "routers": {
                TRAEFIK_MANAGEMENT_ROUTER: {
                    "entryPoints": ["management"],
                    "rule": rule,
                    "service": "api@internal",
                },
            },
        },
    }
    return emitter_module().yaml_document_text(document)


def render_traefik_compose_override(config) -> str | None:
    """Render the Otti route labels for a declared management route."""
    route = traefik_management_route(config)
    if route is None:
        return None
    edge_host = config.hosts_by_id[
        config.instance["roles"][constants.ROLE_INGRESS_EDGE]
    ]["id"]
    document = {
        "services": {
            "traefik": {
                "labels": {
                    "io.otti.route.traefik.host": route[constants.HOSTNAME_KEY],
                    "io.otti.route.traefik.via": (
                        f"svc:{edge_host}/{constants.CADDY_NODE},"
                        f"svc:{edge_host}/{constants.AUTHELIA_NODE}"
                    ),
                    "io.otti.route.traefik.note": TRAEFIK_ROUTE_NOTE,
                },
            },
        },
    }
    return emitter_module().yaml_document_text(document)


def fixed_traefik_routes(config) -> list[dict]:
    """Return configured via: traefik routes that carry a fixed target."""
    return [
        route
        for route in config.routes[constants.ROUTES_KEY]
        if route["via"] == constants.VIA_TRAEFIK
        and route["target"] is not None
    ]


def render_traefik_route(config, route: dict) -> str:
    """Render one fixed Traefik file-provider router and service."""
    host = route[constants.HOSTNAME_KEY]
    document = {
        "http": {
            "routers": {
                host: {
                    "rule": f"Host(`{host}`)",
                    "entryPoints": ["ingress"],
                    "service": host,
                },
            },
            "services": {
                host: {
                    "loadBalancer": {
                        "servers": [{
                            "url": emitter_module().route_target_url(
                                config, route
                            ),
                        }],
                    },
                },
            },
        },
    }
    return emitter_module().yaml_document_text(document)


def render_traefik_env(config) -> str:
    """Render ingress/traefik/.env for the parameterized Compose file."""
    edge_host = config.hosts_by_id[
        config.instance["roles"][constants.ROLE_INGRESS_EDGE]
    ]
    lines = [
        constants.RENDERED_COMMENT,
        f"INGRESS_BIND_IP={routing_mesh_ip(config)}",
        f"INGRESS_EDGE_IP={edge_mesh_ip(config)}",
        f"INGRESS_EDGE_HOST={edge_host['id']}",
    ]
    management = traefik_management_route(config)
    if management is not None:
        lines.append(f"TRAEFIK_HOST={management[constants.HOSTNAME_KEY]}")
    lines.append(
        f"INGRESS_MANAGED_LABEL="
        f"{config.routes[constants.TRAEFIK_LABEL_KEY]}"
    )
    return constants.LINE_ENDING.join(lines) + constants.LINE_ENDING


def build_oidc_client(client: dict, route_by_name: dict) -> dict:
    """Build one Authelia OIDC client entry from its config record."""
    route = route_by_name[client["route"]]
    host = route[constants.HOSTNAME_KEY]
    entry = {
        "client_id": client["id"],
        "client_name": client["name"],
        "client_secret": client["secret_hash"],
        "public": False,
        "authorization_policy": "two_factor",
        "require_pkce": client["require_pkce"],
    }
    if client["require_pkce"]:
        entry["pkce_challenge_method"] = "S256"
    entry.update({
        "redirect_uris": [f"https://{host}{client['redirect_path']}"],
        "scopes": ["openid", "profile", "email", "groups"],
        "response_types": ["code"],
        "grant_types": ["authorization_code"],
        "access_token_signed_response_alg": "none",
        "userinfo_signed_response_alg": "none",
        "token_endpoint_auth_method": "client_secret_basic",
        "claims_policy": client["id"],
    })
    return entry


def build_authelia_document(config) -> dict:
    """Build the Authelia configuration document."""
    zone = config.instance["zone"]
    owner = config.instance["owner"]
    rules = []
    management = traefik_management_route(config)
    if management is not None:
        host = management[constants.HOSTNAME_KEY]
        rules.append({
            "domain": host,
            "subject": f"user:{owner}",
            "policy": "two_factor",
        })
        rules.append({"domain": host, "policy": "deny"})
    rules.append({
        "domain": f"*.{zone}",
        "subject": "group:admin",
        "policy": "two_factor",
    })
    document = {
        "server": {
            "address": "tcp://0.0.0.0:9091/",
            "endpoints": {
                "authz": {
                    "forward-auth": {
                        "implementation": "ForwardAuth",
                        "authn_strategies": [{"name": "CookieSession"}],
                    },
                },
            },
        },
        "log": {"level": "info"},
        "authentication_backend": {
            "password_reset": {"disable": True},
            "file": {"path": "/config/users.yml", "watch": True},
        },
        "access_control": {"default_policy": "deny", "rules": rules},
        "session": {
            "name": config.routes[constants.SESSION_COOKIE_KEY],
            "redis": {"host": "/run/redis/session.sock"},
            "cookies": [{
                "domain": zone,
                "authelia_url": f"https://login.{zone}",
                "same_site": "lax",
                "expiration": "24h",
                "inactivity": "4h",
                "remember_me": "30d",
            }],
        },
        "storage": {"local": {"path": "/config/state/db.sqlite3"}},
        "notifier": {
            "filesystem": {"filename": "/config/state/notifications.log"},
        },
        "regulation": {
            "max_retries": 5,
            "find_time": "2m",
            "ban_time": "10m",
        },
    }
    clients = config.routes[constants.OIDC_CLIENTS_KEY]
    if clients:
        route_by_name = {
            route[constants.NAME_KEY]: route
            for route in config.routes[constants.ROUTES_KEY]
            if route[constants.NAME_KEY] is not None
        }
        oidc_clients = [
            build_oidc_client(client, route_by_name) for client in clients
        ]
        claims_policies = {
            client["id"]: {
                "id_token": list(OIDC_CLAIM_NAMES),
                "access_token": list(OIDC_CLAIM_NAMES),
            }
            for client in clients
        }
        document["identity_providers"] = {
            "oidc": {
                "lifespans": {
                    "access_token": "1h",
                    "authorize_code": "1m",
                    "id_token": "1h",
                    "refresh_token": "90m",
                },
                "enable_client_debug_messages": False,
                "enforce_pkce": "public_clients_only",
                "jwks": [{
                    "key_id": "homelab",
                    "algorithm": "RS256",
                    "use": "sig",
                    "key": OIDC_JWK_PLACEHOLDER,
                }],
                "clients": oidc_clients,
                "claims_policies": claims_policies,
            },
        }
    return document


def render_authelia_configuration(config) -> str:
    """Render ingress/authelia/configuration.yml."""
    return emitter_module().yaml_document_text(
        build_authelia_document(config)
    )


def compose_projects(config) -> list[str]:
    """Return sorted Compose-routed project names."""
    return sorted({
        route["compose"]["project"]
        for route in config.routes[constants.ROUTES_KEY]
        if route["compose"] is not None
    })


def build_compose_override(config, project: str) -> dict:
    """Build the Traefik label override document for one Compose project."""
    label_key = config.routes[constants.TRAEFIK_LABEL_KEY]
    services = {}
    for route in config.routes[constants.ROUTES_KEY]:
        compose = route["compose"]
        if compose is None or compose["project"] != project:
            continue
        host = route[constants.HOSTNAME_KEY]
        router = host.split(".", 1)[0]
        service = compose["service"]
        services[service] = {
            "labels": {
                label_key: "true",
                "traefik.enable": "true",
                f"traefik.http.routers.{router}.rule": f"Host(`{host}`)",
                f"traefik.http.routers.{router}.entrypoints": "ingress",
                f"traefik.http.services.{router}.loadbalancer.server.port":
                    str(compose[constants.PORT_KEY]),
            },
        }
    return {"services": services}


def add_ingress_output(
    outputs: dict[str, str], relative_path: str, text: str
) -> None:
    """Store one ingress output, rejecting colliding paths."""
    if relative_path in outputs:
        raise emitter_module().OutputError(
            f"duplicate output path `{relative_path}` produced by ingress "
            "emitters"
        )
    outputs[relative_path] = text


def render_ingress_outputs(config) -> dict[str, str]:
    """Render every ingress artifact keyed by its relative path."""
    outputs = {
        constants.OUTPUT_INGRESS_CADDYFILE: render_caddyfile(config),
        constants.OUTPUT_TRAEFIK_EDGE: render_traefik_edge(config),
        constants.OUTPUT_TRAEFIK_ENV: render_traefik_env(config),
        constants.OUTPUT_AUTHELIA_CONFIG: render_authelia_configuration(config),
    }
    dashboard = render_traefik_dashboard(config)
    if dashboard is not None:
        add_ingress_output(
            outputs, constants.OUTPUT_TRAEFIK_DASHBOARD, dashboard
        )
    compose_override = render_traefik_compose_override(config)
    if compose_override is not None:
        add_ingress_output(
            outputs,
            constants.OUTPUT_TRAEFIK_COMPOSE_OVERRIDE,
            compose_override,
        )
    for route in fixed_traefik_routes(config):
        relative_path = (
            constants.OUTPUT_TRAEFIK_ROUTE_PREFIX
            + route[constants.NAME_KEY]
            + ".yaml"
        )
        add_ingress_output(
            outputs, relative_path, render_traefik_route(config, route)
        )
    for project in compose_projects(config):
        document = build_compose_override(config, project)
        text = (
            json.dumps(document, indent=constants.JSON_INDENT, ensure_ascii=False)
            + constants.LINE_ENDING
        )
        add_ingress_output(
            outputs,
            constants.OUTPUT_COMPOSE_OVERRIDE_PREFIX + project + ".json",
            text,
        )
    return outputs
