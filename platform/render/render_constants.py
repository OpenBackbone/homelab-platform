"""Shared constants for the config renderer."""

UTF8_ENCODING, LINE_ENDING, JSON_INDENT = "utf-8", "\n", 2
COMMA_SEPARATOR, TSV_SEPARATOR, VIA_SEPARATOR = ", ", "\t", ","
FORMAT_KEY, FORMAT_VERSION = "format", 1
ROLE_OTTI_SERVER, ROLE_INGRESS_EDGE = "otti_server", "ingress_edge"
ROLE_INGRESS_ROUTING = "ingress_routing"
ROLE_OBSERVABILITY = "observability"
PUBLIC_KEY, LAN_KEY, MESH_KEY = "public", "lan", "mesh"
DEFAULT_OTTI_DESIGNATION, DEFAULT_OTTI_ACCESS_SCOPE = "host", "private"
DEFAULT_TARGET_SCHEME, DEFAULT_PROBE_PATH = "http", "/"
OTTI_SERVER_PORT, OTTI_STATE_DIR = 8787, "/var/lib/otti-agent"
OTTI_SERVER_PROJECT = "otti-server"
OBSERVABILITY_PROJECT = "observability"
OTTI_SERVER_MESH_URL_LABEL = "io.otti.metadata.mesh_url"
ZONE_KEY, OWNER_KEY, FORGE_KEY = "zone", "owner", "forge"
EMPTY_YAML_LIST = "[]"
ACCESS_BROWSER_MFA, ACCESS_NATIVE = "browser-mfa", "native"
VIA_TRAEFIK, VIA_TRAEFIK_MANAGEMENT = "traefik", "traefik_management"
TRAEFIK_LISTENER_PORT, TRAEFIK_MANAGEMENT_PORT = 18080, 18081
MODULE_HTTP_2XX, MODULE_HTTP_MFA = "http_2xx", "http_mfa"
MODULE_TCP_CONNECT = "tcp_connect"
MODULE_HTTP_AUTH = "http_auth"
MODULE_HTTP_GRAFANA_LOGIN = "http_grafana_login"
KIND_KEY, NAME_KEY, LABELS_KEY = "kind", "name", "labels"
METADATA_KEY = "metadata"
ROUTE_KEY, SERVICE_KEY, HOSTNAME_KEY, PROJECT_KEY = (
    "route", "service", "hostname", "project"
)
PORT_KEY, ACCESS_KEY, MFA_BYPASS_PATHS_KEY, UPSTREAM_KEY = (
    "port", "access", "mfa_bypass_paths", "upstream"
)
PROBE_ROUTE_KEY = "route"
PROBE_INTERNAL_TARGET_KEY = "internal_target"
ROUTE_PROBE_MODULE_KEY = "probe_module"
ROUTE_WORKLOAD_KEY = "workload"
ROUTE_LABEL_KEY = "label"
ROUTE_NOTE_KEY = "note"
PUBLIC_DOMAIN_KEY = "public_domain"
LAN_ENDPOINT_KEY, MESH_ENDPOINT_KEY = "lan_endpoint", "mesh_endpoint"
ENDPOINT_SCHEME_KEY, ENDPOINT_PORT_KEY, ENDPOINT_PATH_KEY = "scheme", "port", "path"
MONITORING_KEY, MONITORING_ALLOY_KEY, NODE_EXPORTER_JOB_HOST_KEY = (
    "monitoring", "alloy", "node_exporter_job_host"
)
ALLOY_DOCKER, ALLOY_NATIVE = "docker", "native"
WORKLOAD_ENV_KEY = "env"
TARGET_KEY, PORTAL_KEY, METRICS_KEY, ROUTES_KEY = (
    "target", "portal", "metrics", "routes"
)
HOSTS_FIELD_KEY, CHECKOUT_FIELD_KEY, MODE_FIELD_KEY = "hosts", "checkout", "mode"
BUILD_ON_FIELD_KEY, REASON_FIELD_KEY, WORKFLOW_FIELD_KEY = (
    "build_on", "reason", "workflow"
)
PROBE_MODULE_KEY, KIND_LOCAL, KIND_EXTERNAL = "module", "local", "external"
PROBE_LABEL_KEYS = (KIND_KEY, PROBE_MODULE_KEY, ROUTE_KEY, SERVICE_KEY)
DESIGNATION_KEY, ACCESS_SCOPE_KEY, GRAFANA_KEY, SERVER_KEY = (
    "designation", "access_scope", "grafana", "server"
)
COLLECTORS_KEY, NATIVE_SERVICES_KEY = "collectors", "native_services"
TTL_SECONDS_KEY, TRANSPORT_KEY, DEVICES_KEY = "ttl_seconds", "transport", "devices"
MAC_ADDRESS_KEY, TYPE_KEY, ADDRESS_KEY = "mac_address", "type", "address"
DESTINATION_KEY = "destination"
TRANSPORT_ADB, TRANSPORT_SSH, TRANSPORT_PING, TRANSPORT_TCP = (
    "adb", "ssh", "ping", "tcp"
)
INVENTORY_TRANSPORT_FIELD_KEYS = (
    TYPE_KEY, TARGET_KEY, DESTINATION_KEY, ADDRESS_KEY, PORT_KEY
)

OUTPUT_SSH_CONFIG, OUTPUT_HOSTS_JSON = "ssh/config", "deploy/hosts.json"
OUTPUT_SYNC_HOSTS_TSV, OUTPUT_ROUTES_JSON = (
    "deploy/sync-hosts.tsv", "ingress/routes.json"
)
OUTPUT_INGRESS_HOSTS_TSV, OUTPUT_TARGETS_YML = (
    "ingress/hosts.tsv", "prometheus/targets.yml"
)
OUTPUT_OTTI_HOST_DIRECTORY, OUTPUT_OTTI_INVENTORY = (
    "otti-agent/hosts", "otti-agent/inventory.yaml"
)
OUTPUT_INGRESS_CADDYFILE = "ingress/caddy/Caddyfile"
OUTPUT_TRAEFIK_EDGE = "ingress/traefik/edge.yaml"
OUTPUT_TRAEFIK_DASHBOARD = "ingress/traefik/dashboard.yaml"
OUTPUT_TRAEFIK_ENV = "ingress/traefik/.env"
OUTPUT_TRAEFIK_COMPOSE_OVERRIDE = "ingress/traefik/compose.override.yaml"
OUTPUT_AUTHELIA_CONFIG = "ingress/authelia/configuration.yml"
OUTPUT_TRAEFIK_ROUTE_PREFIX = "ingress/traefik/"
OUTPUT_COMPOSE_OVERRIDE_PREFIX = "ingress/compose/"
OUTPUT_WORKLOAD_PREFIX = "workloads/"
OUTPUT_AGENT_PREFIX = "agents/"
OUTPUT_WORKLOAD_ENV_FILENAME = ".env"
OUTPUT_WORKLOAD_OVERRIDE_FILENAME = "compose.override.yaml"
OUTPUT_OBSERVABILITY_PROMETHEUS = "workloads/observability/prometheus/prometheus.yml"
OUTPUT_AGENT_PUBLIC_ALLOY = "agents/observability-agent/hosts/public.alloy"
OUTPUT_TRAEFIK_SITE_FILES = (
    OUTPUT_TRAEFIK_EDGE,
    OUTPUT_TRAEFIK_DASHBOARD,
    OUTPUT_TRAEFIK_COMPOSE_OVERRIDE,
)
SESSION_COOKIE_KEY = "session_cookie"
TRAEFIK_LABEL_KEY = "traefik_label"
WILDCARD_CERT_KEY = "wildcard_cert"
RESERVED_HOSTNAMES_KEY = "reserved_hostnames"
OIDC_CLIENTS_KEY = "oidc_clients"
PROTECTED_ROUTES_KEY = "protected_routes"
RENDERED_COMMENT = "# Rendered from config/; do not edit."
ERROR_PREFIX = "ERROR:"
SSH_INCLUDE_COMMENT = (
    "# Use from ~/.ssh/config, above every Host block:",
    "#   Include <path-to-rendered-config>/ssh/config",
)
HOST_DIRECTIVE_PREFIX, HOSTNAME_DIRECTIVE_PREFIX = "Host ", "  HostName "
USER_DIRECTIVE_PREFIX, IDENTITY_FILE_DIRECTIVE_PREFIX = (
    "  User ", "  IdentityFile "
)
IDENTITIES_ONLY_DIRECTIVE = "  IdentitiesOnly yes"
ROUTE_LABEL_ALIAS_FORMAT = "io.otti.route.{alias}.{part}"
ROUTE_LABEL_HOST, ROUTE_LABEL_VIA, ROUTE_LABEL_NOTE = "host", "via", "note"
ROUTE_NOTE_PREFIX = "native access; "
CADDY_NODE, AUTHELIA_NODE = "caddy/caddy", "homelab-ingress-auth/authelia"
TRAEFIK_NODE = "homelab-ingress-routing/traefik"
SERVICE_NODE_FORMAT = "svc:{host}/{node}"
TARGETS_ENTRY_LINE, TARGET_ITEM_PREFIX = "- targets:", "  - "
LABELS_LINE, LABEL_LINE_FORMAT = "  labels:", "    {key}: {value}"
