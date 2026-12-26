"""Load, schema-validate and semantically validate the instance config."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import json
from pathlib import Path
import re

import jsonschema
from jsonschema import FormatChecker, validators
import yaml

if __package__:
    from . import render_constants as constants
else:
    import render_constants as constants

SCHEMA_DIRECTORY = Path(__file__).resolve().parent / "schema"
BLUEPRINT_DIRECTORY = Path(__file__).resolve().parent.parent / "blueprints"
PROJECT_NAME_REGEX = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
HOSTNAME_LABEL_REGEX = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
RESERVED_TRAEFIK_FILE_NAMES = frozenset({"edge", "dashboard"})
CONTROL_CHARACTER_REGEX = re.compile(r"[\x00-\x1f\x7f-\x9f]")
IMAGE_REGISTRY_REGEX = re.compile(r"^[A-Za-z0-9.-]+(:[0-9]+)?$")
IMAGE_REPOSITORY_COMPONENT_REGEX = re.compile(
    r"^[a-z0-9]+([._-][a-z0-9]+)*$"
)
IMAGE_TAG_REGEX = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
IMAGE_DIGEST_REGEX = re.compile(r"^sha256:[0-9a-f]{64}$")
_SCHEMAS: dict[str, dict] = {}
BASE_VALIDATOR = getattr(
    jsonschema, "Draft202012Validator", jsonschema.Draft7Validator
)
STRICT_INTEGER_CHECKER = BASE_VALIDATOR.TYPE_CHECKER.redefine(
    "integer",
    lambda checker, value: isinstance(value, int) and not isinstance(value, bool),
)
STRICT_VALIDATOR = validators.extend(
    BASE_VALIDATOR, type_checker=STRICT_INTEGER_CHECKER
)


class ConfigError(ValueError):
    """Invalid config directory content."""


class UniqueKeyLoader(yaml.SafeLoader):
    """YAML loader that rejects duplicate mapping keys."""

    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicate = key in mapping
            except TypeError as error:
                raise yaml.constructor.ConstructorError(
                    "mapping", node.start_mark,
                    f"unhashable mapping key: {error}",
                    key_node.start_mark) from error
            if duplicate:
                raise yaml.constructor.ConstructorError(
                    "mapping", node.start_mark, f"duplicate key {key!r}",
                    key_node.start_mark)
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


@dataclass
class Config:
    """Validated instance configuration."""

    instance: dict
    hosts: list[dict]
    hosts_by_id: dict[str, dict]
    routes: dict | None
    probes: list[dict]
    workloads: dict[str, dict]
    blueprint_directories: tuple[Path, ...] = ()


def fail(message: str) -> None:
    """Raise one config validation error."""
    raise ConfigError(message)


def format_json_path(parts) -> str:
    """Render a jsonschema error path as a JSONPath-like string."""
    return "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in parts)


def load_schema(schema_name: str) -> dict:
    """Load one JSON Schema by config file name."""
    if schema_name not in _SCHEMAS:
        path = SCHEMA_DIRECTORY / f"{schema_name}.schema.json"
        _SCHEMAS[schema_name] = json.loads(
            path.read_text(encoding=constants.UTF8_ENCODING)
        )
    return _SCHEMAS[schema_name]


def check_string_scalars(value: object, path: Path, parts=()) -> None:
    """Reject control characters in every string scalar."""
    if isinstance(value, str):
        if CONTROL_CHARACTER_REGEX.search(value):
            fail(f"{path}: {format_json_path(parts)}: control character in string")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and CONTROL_CHARACTER_REGEX.search(key):
                fail(f"{path}: {format_json_path(parts)}: "
                     "control character in mapping key")
            check_string_scalars(item, path, (*parts, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            check_string_scalars(item, path, (*parts, index))


def load_checked_document(path: Path, schema_name: str) -> dict:
    """Load a YAML mapping and validate it against its JSON Schema."""
    try:
        text = path.read_text(encoding=constants.UTF8_ENCODING)
        document = yaml.load(text, Loader=UniqueKeyLoader)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        fail(f"{path}: {error}")
    if not isinstance(document, dict):
        fail(f"{path}: expected a mapping")
    check_string_scalars(document, path)
    validator = STRICT_VALIDATOR(load_schema(schema_name),
                                 format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(document),
                    key=lambda e: (format_json_path(e.absolute_path), e.message))
    if errors:
        fail("\n".join(
            f"{path}: {format_json_path(error.absolute_path)}: {error.message}"
            for error in errors))
    return document


def require_unique(seen: set, value: str, path: str, label: str) -> None:
    """Record a unique identifier or report its duplicate."""
    if value in seen:
        fail(f"{path}: duplicate {label} `{value}`")
    seen.add(value)


def parse_instance(config_directory: Path) -> dict:
    """Load and validate instance.yaml."""
    path = config_directory / "instance.yaml"
    document = load_checked_document(path, "instance")
    networks = {}
    for key in (constants.LAN_KEY, constants.MESH_KEY):
        if key not in document["networks"]:
            continue
        try:
            networks[key] = ipaddress.IPv4Network(document["networks"][key], strict=True)
        except ValueError:
            fail(f"{path}: $.networks.{key}: invalid IPv4 CIDR `{document['networks'][key]}`")
    if constants.ZONE_KEY in document:
        document[constants.PUBLIC_DOMAIN_KEY] = document.get(
            constants.PUBLIC_DOMAIN_KEY, document[constants.ZONE_KEY]
        )
    return {**document, "networks": networks}


def parse_inventory(raw: dict) -> dict:
    """Normalize a validated host's inventory block, including mac_address and transport fields."""
    transport = dict(raw[constants.TRANSPORT_KEY])
    if constants.ADDRESS_KEY in transport:
        transport[constants.ADDRESS_KEY] = str(
            ipaddress.ip_address(transport[constants.ADDRESS_KEY])
        )
    return {
        constants.METADATA_KEY: dict(raw[constants.METADATA_KEY]),
        constants.TTL_SECONDS_KEY: raw.get(constants.TTL_SECONDS_KEY),
        constants.MAC_ADDRESS_KEY: raw.get(constants.MAC_ADDRESS_KEY),
        constants.TRANSPORT_KEY: transport,
    }


def parse_otti(raw: dict | None) -> dict | None:
    """Normalize a validated host's otti block."""
    if raw is None:
        return None
    if "inventory" in raw:
        return {
            "kind": "inventory",
            **parse_inventory(raw["inventory"]),
        }
    native_services = []
    for service in raw.get(constants.NATIVE_SERVICES_KEY, []):
        route = service.get(constants.ROUTE_KEY)
        service[constants.LABELS_KEY] = dict(service.get(constants.LABELS_KEY, {}))
        service[constants.ROUTE_KEY] = route.strip() if route is not None else None
        service[constants.METADATA_KEY] = dict(service[constants.METADATA_KEY])
        native_services.append(service)
    agent = dict(raw)
    agent["kind"] = "agent"
    agent.setdefault(constants.DESIGNATION_KEY, constants.DEFAULT_OTTI_DESIGNATION)
    agent.setdefault(constants.ACCESS_SCOPE_KEY, constants.DEFAULT_OTTI_ACCESS_SCOPE)
    agent[constants.LABELS_KEY] = dict(raw.get(constants.LABELS_KEY, {}))
    agent[constants.GRAFANA_KEY] = raw.get(constants.GRAFANA_KEY)
    agent[constants.COLLECTORS_KEY] = [
        dict(collector) for collector in raw.get(constants.COLLECTORS_KEY, [])]
    agent[constants.NATIVE_SERVICES_KEY] = native_services
    return agent


def derive_native_service_endpoints(
    host_id: str, addresses: dict[str, str], raw_otti: dict | None,
    otti: dict | None, index: int, path: Path,
) -> None:
    """Derive lan_url/mesh_url from endpoint blocks on native services."""
    if otti is None or otti["kind"] != "agent":
        return
    raw_services = (raw_otti or {}).get(constants.NATIVE_SERVICES_KEY, [])
    for service_index, service in enumerate(otti[constants.NATIVE_SERVICES_KEY]):
        metadata = service[constants.METADATA_KEY]
        raw_service = raw_services[service_index]
        for address_key, endpoint_key, url_key in (
            (constants.LAN_KEY, constants.LAN_ENDPOINT_KEY, "lan_url"),
            (constants.MESH_KEY, constants.MESH_ENDPOINT_KEY, "mesh_url"),
        ):
            endpoint = raw_service.get(endpoint_key)
            if endpoint is None:
                continue
            if url_key in metadata:
                fail(
                    f"{path}: $.hosts[{index}].otti.native_services"
                    f"[{service_index}]: native service "
                    f"`{service[constants.NAME_KEY]}` sets both `{endpoint_key}` "
                    f"and metadata.{url_key}"
                )
            if address_key not in addresses:
                fail(
                    f"{path}: $.hosts[{index}].otti.native_services"
                    f"[{service_index}].{endpoint_key}: host `{host_id}` has no "
                    f"{address_key} address"
                )
            url = f"{endpoint[constants.ENDPOINT_SCHEME_KEY]}://{addresses[address_key]}"
            port = endpoint.get(constants.ENDPOINT_PORT_KEY)
            if port is not None:
                url += f":{port}"
            url += endpoint.get(constants.ENDPOINT_PATH_KEY, "")
            metadata[url_key] = url


def parse_hosts(
    config_directory: Path, networks: dict[str, ipaddress.IPv4Network]
) -> tuple[list[dict], dict[str, dict]]:
    """Load, validate and normalize hosts.yaml."""
    path = config_directory / "hosts.yaml"
    document = load_checked_document(path, "hosts")
    hosts, seen_ids, seen_aliases = [], set(), set()
    for index, raw in enumerate(document["hosts"]):
        prefix = f"{path}: $.hosts[{index}]"
        host_id = raw["id"]
        require_unique(seen_ids, host_id, f"{prefix}.id", "host id")
        alias = raw.get("alias")
        if alias is not None:
            require_unique(seen_aliases, alias, f"{prefix}.alias", "host alias")
        addresses = {}
        for key in (constants.PUBLIC_KEY, constants.LAN_KEY, constants.MESH_KEY):
            if key not in raw:
                continue
            address = str(ipaddress.IPv4Address(raw[key]))
            if key == constants.MESH_KEY and key not in networks:
                fail(
                    f"{prefix}.{key}: host `{host_id}` sets mesh address "
                    "but instance.yaml has no networks.mesh"
                )
            network = networks.get(key)
            if network is not None and ipaddress.IPv4Address(address) not in network:
                fail(f"{prefix}.{key}: `{address}` is outside networks.{key} `{network}`")
            addresses[key] = address
        ssh = raw.get("ssh")
        if ssh is not None:
            ssh = dict(ssh, alias=ssh.get("alias", alias),
                       identity_file=ssh.get("identity_file"))
        deploy = dict(raw["deploy"]) if "deploy" in raw else None
        otti = parse_otti(raw.get("otti"))
        derive_native_service_endpoints(
            host_id, addresses, raw.get("otti"), otti, index, path
        )
        if otti is not None and otti["kind"] == "agent":
            names = set()
            for service in otti[constants.NATIVE_SERVICES_KEY]:
                name = service[constants.NAME_KEY]
                if name in names:
                    fail(f"{prefix}.otti: host `{host_id}`: duplicate native service `{name}`")
                names.add(name)
        monitoring = dict(raw["monitoring"]) if constants.MONITORING_KEY in raw else None
        if (
            monitoring is not None
            and monitoring.get(constants.NODE_EXPORTER_JOB_HOST_KEY) is not None
            and constants.LAN_KEY not in addresses
        ):
            fail(
                f"{prefix}.monitoring.node_exporter_job_host: host `{host_id}` "
                "has no lan address"
            )
        hosts.append({"id": host_id, "alias": alias, "kind": raw["kind"],
                      "parent": raw.get("parent"), "addresses": addresses,
                      "ssh": ssh, "deploy": deploy, "otti": otti,
                      "monitoring": monitoring})
    hosts_by_id = {host["id"]: host for host in hosts}
    for index, host in enumerate(hosts):
        alias = host["alias"]
        if alias is not None and alias in hosts_by_id:
            fail(f"{path}: $.hosts[{index}].alias: `{alias}` collides with a host id")
    seen_ssh_aliases = set()
    for index, host in enumerate(hosts):
        ssh = host["ssh"]
        if ssh is None or ssh["alias"] is None:
            continue
        ssh_alias = ssh["alias"]
        require_unique(seen_ssh_aliases, ssh_alias,
                       f"{path}: $.hosts[{index}].ssh.alias", "host alias")
        if ssh_alias in hosts_by_id and ssh_alias != host["id"]:
            fail(f"{path}: $.hosts[{index}].ssh.alias: `{ssh_alias}` "
                 "collides with a host id")
    return hosts, hosts_by_id


def image_is_registry_qualified(image: str) -> bool:
    """Return whether an image reference names an explicit registry host."""
    first, separator, _ = image.partition("/")
    return bool(separator) and (
        "." in first or ":" in first or first == "localhost"
    )


def validate_workload_image(
    instance: dict, image: str, path: Path, project: str
) -> None:
    """Reject malformed, unpinned or unresolved workload image references."""
    label = f"{path}: $.image: workload `{project}` image `{image}`"
    reference = image
    digest = None
    if "@" in image:
        if image.count("@") != 1:
            fail(f"{label} has a malformed digest")
        reference, digest = image.split("@", 1)
        if not IMAGE_DIGEST_REGEX.fullmatch(digest):
            fail(
                f"{label} must use a sha256 digest like "
                "`@sha256:<64 hex digits>`"
            )
    last_slash = reference.rfind("/")
    colon = reference.rfind(":")
    tag = None
    if colon > last_slash:
        name = reference[:colon]
        tag = reference[colon + 1:]
        if not tag:
            fail(
                f"{label} must include an explicit tag; untagged images "
                "are not allowed"
            )
        if tag == "local":
            fail(f"{label} must not use the `:local` tag; pin a registry image tag")
        if tag == "latest":
            fail(f"{label} must not use the `:latest` tag; pin a registry image tag")
        if not IMAGE_TAG_REGEX.fullmatch(tag):
            fail(f"{label} has invalid tag `{tag}`")
    else:
        name = reference
    if digest is None and tag is None:
        fail(
            f"{label} must include an explicit tag; untagged images "
            "are not allowed"
        )
    if not name:
        fail(f"{label} has an empty repository path")
    if "/" in name:
        first, rest = name.split("/", 1)
        if "." in first or ":" in first or first == "localhost":
            if not IMAGE_REGISTRY_REGEX.fullmatch(first):
                fail(f"{label} has invalid registry `{first}`")
            repository = rest
        else:
            repository = name
    else:
        repository = name
    if not repository:
        fail(f"{label} has an empty repository path")
    for component in repository.split("/"):
        if not IMAGE_REPOSITORY_COMPONENT_REGEX.fullmatch(component):
            fail(f"{label} has invalid repository path `{repository}`")
    if (
        not image_is_registry_qualified(image)
        and not instance.get("forge", {}).get("registry")
    ):
        fail(
            f"{label} is not registry-qualified and instance.yaml has no "
            "forge.registry"
        )


def load_workloads(
    config_directory: Path, hosts_by_id: dict[str, dict], instance: dict
) -> dict[str, dict]:
    """Load, validate and normalize config/workloads/*.yaml."""
    directory = config_directory / "workloads"
    if not directory.is_dir():
        fail(f"{directory}: missing workloads directory")
    paths = sorted(directory.glob("*.yaml"), key=lambda path: path.name)
    if not paths:
        fail(f"{directory}: no workload files found")
    workloads = {}
    for path in paths:
        project = path.stem
        if not PROJECT_NAME_REGEX.fullmatch(project):
            fail(f"{path}: workload file `{path.name}` must be a lowercase identifier")
        document = load_checked_document(path, "workload")
        env = document.get(constants.WORKLOAD_ENV_KEY, {})
        if "IMAGE" in env:
            fail(
                f"{path}: $.env.IMAGE: workload `{project}` must not set "
                "IMAGE in env; set the top-level `image:` field instead"
            )
        image = document.get("image")
        if image is not None:
            validate_workload_image(instance, image, path, project)
        build_on = document.get("build_on")
        for field, host_id in (("host", document["host"]), ("build_on", build_on)):
            if host_id is None:
                continue
            if host_id not in hosts_by_id:
                fail(f"{path}: $.{field}: workload `{project}`.{field} "
                     f"references unknown host `{host_id}`")
            if hosts_by_id[host_id]["deploy"] is None:
                kind = "host" if field == "host" else "build_on host"
                fail(f"{path}: $.{field}: workload `{project}` {kind} "
                     f"`{host_id}` has no deploy configuration")
        scrape = document.get("scrape")
        if scrape is not None:
            scrape = {
                "job": scrape["job"],
                "port": scrape["port"],
                "labels": dict(scrape.get("labels") or {}),
            }
        document.pop("format")
        document.update(build_on=build_on, image=image,
                        mode=document.get("mode", "pipeline"),
                        reason=document.get("reason"), workflow=document.get("workflow"),
                        env=dict(env), scrape=scrape)
        workloads[project] = document
    return workloads


def parse_routes(
    config_directory: Path, instance: dict,
    hosts_by_id: dict[str, dict], workloads: dict[str, dict],
) -> dict | None:
    """Load, validate and normalize optional routes.yaml."""
    path = config_directory / "routes.yaml"
    if not path.is_file():
        return None
    for required_field in (constants.ZONE_KEY, constants.OWNER_KEY):
        if required_field not in instance:
            fail(f"{path}: routes.yaml requires instance.yaml `{required_field}`")
    document = load_checked_document(path, "routes")
    routes, seen_hostnames, seen_names = [], set(), set()
    zone, portal_host = instance["zone"], f"login.{instance['zone']}"
    reserved_labels = set(document.get(constants.RESERVED_HOSTNAMES_KEY, []))
    portal = document.get(constants.PORTAL_KEY, False)
    management_routes = 0
    seen_compose_services = set()
    for index, raw in enumerate(document[constants.ROUTES_KEY]):
        prefix = f"{path}: $.routes[{index}]"
        hostname = raw[constants.HOSTNAME_KEY]
        label, separator, suffix = hostname.partition(".")
        if not separator or suffix != zone or not HOSTNAME_LABEL_REGEX.fullmatch(label):
            fail(f"{prefix}.hostname: route `{hostname}`: hostname must be "
                 f"one label under zone `{zone}`")
        if hostname == portal_host:
            fail(f"{prefix}.hostname: route hostname `{hostname}` is reserved")
        if label in reserved_labels:
            fail(f"{prefix}.hostname: route hostname `{hostname}` is reserved "
                 f"by reserved_hostnames")
        require_unique(seen_hostnames, hostname, f"{prefix}.hostname", "route hostname")
        name = raw.get(constants.NAME_KEY)
        if name is not None:
            require_unique(seen_names, name, f"{prefix}.name", "route name")
        via = raw["via"]
        access = raw[constants.ACCESS_KEY]
        bypass_paths = list(raw.get(constants.MFA_BYPASS_PATHS_KEY, []))
        if access == constants.ACCESS_BROWSER_MFA and not portal:
            fail(f"{prefix}.access: route `{hostname}` browser-mfa "
                 "requires the login portal")
        if via == constants.VIA_TRAEFIK_MANAGEMENT:
            management_routes += 1
            if management_routes > 1:
                fail(f"{prefix}.via: only one `traefik_management` route is allowed")
            if access != constants.ACCESS_BROWSER_MFA:
                fail(f"{prefix}.access: route `{hostname}` via "
                     "traefik_management must use browser-mfa")
            if bypass_paths:
                fail(f"{prefix}.mfa_bypass_paths: route `{hostname}` via "
                     "traefik_management forbids mfa_bypass_paths")
        target = None
        if "target" in raw:
            target_raw = raw["target"]
            target_host = target_raw["host"]
            if target_host not in hosts_by_id:
                fail(f"{prefix}.target.host: route `{hostname}` target "
                     f"references unknown host `{target_host}`")
            if constants.MESH_KEY not in hosts_by_id[target_host]["addresses"]:
                fail(f"{prefix}.target.host: route `{hostname}`: target host "
                     f"`{target_host}` has no mesh address")
            target_path = target_raw.get("path")
            if (via == constants.VIA_TRAEFIK
                    and target_path not in (None, "/")):
                fail(f"{prefix}.target.path: route `{hostname}` Traefik target "
                     "must be an HTTP(S) origin without a path")
            target = {"host": target_host, "port": target_raw["port"],
                      "scheme": target_raw.get("scheme", constants.DEFAULT_TARGET_SCHEME),
                      "path": target_path}
            if (via == constants.VIA_TRAEFIK
                    and name in RESERVED_TRAEFIK_FILE_NAMES):
                fail(f"{prefix}.name: route `{hostname}` fixed Traefik file "
                     f"name `{name}` is reserved")
        compose = dict(raw["compose"]) if "compose" in raw else None
        if compose is not None:
            project = compose["project"]
            if project not in workloads:
                fail(f"{prefix}.compose.project: route `{hostname}` compose "
                     f"references unknown workload `{project}`")
            workload_host = hosts_by_id[workloads[project]["host"]]
            if constants.MESH_KEY not in workload_host["addresses"]:
                fail(f"{prefix}.compose.project: route `{hostname}`: target "
                     f"host `{workload_host['id']}` has no mesh address")
            compose_key = (project, compose["service"])
            if compose_key in seen_compose_services:
                fail(f"{prefix}.compose.service: duplicate compose service "
                     f"`{project}/{compose['service']}`")
            seen_compose_services.add(compose_key)
        workload = dict(raw[constants.ROUTE_WORKLOAD_KEY]) if constants.ROUTE_WORKLOAD_KEY in raw else None
        if workload is not None:
            if compose is not None or target is None:
                fail(f"{prefix}.workload: route `{hostname}` workload requires "
                     "a fixed target and no compose block")
            if workload["project"] not in workloads:
                fail(f"{prefix}.workload.project: route `{hostname}` workload "
                     f"references unknown workload `{workload['project']}`")
        probe_module = raw.get(constants.ROUTE_PROBE_MODULE_KEY)
        if probe_module == constants.MODULE_TCP_CONNECT:
            fail(f"{prefix}.probe_module: route `{hostname}` probe module "
                 "must be an HTTP module")
        raw.update(name=name, compose=compose, target=target,
                   probe_service=raw.get("probe_service"),
                   native_reason=raw.get("native_reason"),
                   mfa_bypass_paths=bypass_paths,
                   probe_path=raw.get("probe_path", constants.DEFAULT_PROBE_PATH),
                   probe_module=probe_module,
                   workload=workload,
                   label=raw.get(constants.ROUTE_LABEL_KEY),
                   note=raw.get(constants.ROUTE_NOTE_KEY))
        routes.append(raw)
    protected_routes = []
    for index, raw in enumerate(document.get(constants.PROTECTED_ROUTES_KEY, [])):
        prefix = f"{path}: $.protected_routes[{index}]"
        target = raw.get("target")
        if target is not None and target["host"] not in hosts_by_id:
            fail(f"{prefix}.target.host: protected route "
                 f"`{raw['route']}` target references unknown host "
                 f"`{target['host']}`")
        entry = {
            "route": raw["route"],
            "hostname": raw.get("hostname"),
            "via": raw.get("via"),
            "access": raw.get("access"),
            "allow_mfa_bypass": raw.get("allow_mfa_bypass", False),
            "target": target,
        }
        references = [
            route
            for route in routes
            if route.get(constants.NAME_KEY) == entry["route"]
            or (route["compose"] is not None
                and route["compose"]["project"] == entry["route"])
        ]
        if not references:
            fail(f"{prefix}.route: protected route `{entry['route']}` "
                 "references unknown route")
        matches = [
            route
            for route in references
            if entry["hostname"] is None
            or route[constants.HOSTNAME_KEY].partition(".")[0]
            == entry["hostname"]
        ]
        if not matches:
            hostname = references[0][constants.HOSTNAME_KEY]
            fail(f"{prefix}.hostname: protected route `{hostname}` "
                 f"requires hostname label `{entry['hostname']}`")
        for route in matches:
            hostname = route[constants.HOSTNAME_KEY]
            if entry["via"] is not None and route["via"] != entry["via"]:
                fail(f"{prefix}.via: protected route `{hostname}` "
                     f"requires via `{entry['via']}`")
            if entry["access"] is not None and route["access"] != entry["access"]:
                fail(f"{prefix}.access: protected route `{hostname}` "
                     f"requires access `{entry['access']}`")
            if (not entry["allow_mfa_bypass"]
                    and route["mfa_bypass_paths"]):
                fail(f"{prefix}.allow_mfa_bypass: protected route "
                     f"`{hostname}` forbids mfa_bypass_paths")
            if entry["target"] is not None:
                route_target = route["target"]
                if (route_target is None
                        or route_target["host"] != entry["target"]["host"]
                        or route_target["port"] != entry["target"]["port"]):
                    fail(f"{prefix}.target: protected route `{hostname}` "
                         f"requires target "
                         f"`{entry['target']['host']}:"
                         f"{entry['target']['port']}`")
        protected_routes.append(entry)
    route_by_name = {
        route[constants.NAME_KEY]: route
        for route in routes
        if route[constants.NAME_KEY] is not None
    }
    oidc_clients, seen_client_ids = [], set()
    for index, raw in enumerate(document.get(constants.OIDC_CLIENTS_KEY, [])):
        prefix = f"{path}: $.oidc_clients[{index}]"
        client = dict(raw)
        require_unique(seen_client_ids, client["id"], f"{prefix}.id",
                       "OIDC client id")
        route_name = client["route"]
        if route_name not in route_by_name:
            fail(f"{prefix}.route: OIDC client `{client['id']}` references "
                 f"unknown route `{route_name}`")
        oidc_clients.append(client)
    return {constants.PORTAL_KEY: portal,
            constants.METRICS_KEY: document.get(constants.METRICS_KEY, False),
            constants.SESSION_COOKIE_KEY: document[constants.SESSION_COOKIE_KEY],
            constants.TRAEFIK_LABEL_KEY: document[constants.TRAEFIK_LABEL_KEY],
            constants.WILDCARD_CERT_KEY: document.get(constants.WILDCARD_CERT_KEY, False),
            constants.RESERVED_HOSTNAMES_KEY: sorted(reserved_labels),
            constants.OIDC_CLIENTS_KEY: oidc_clients,
            constants.PROTECTED_ROUTES_KEY: protected_routes,
            constants.ROUTES_KEY: routes}


def resolve_probe_address(host: dict, explicit_address: str | None) -> str:
    """Select the IP for a local probe from a host."""
    if explicit_address is not None:
        return host["addresses"][explicit_address]
    if constants.LAN_KEY in host["addresses"]:
        return host["addresses"][constants.LAN_KEY]
    return host["addresses"][constants.MESH_KEY]


def local_probe_target(host: dict | None, probe: dict) -> str:
    """Build one local probe's target string from its host and definition."""
    if probe.get(constants.PROBE_INTERNAL_TARGET_KEY) is not None:
        return probe[constants.PROBE_INTERNAL_TARGET_KEY]
    ip = resolve_probe_address(host, probe["address"])
    if probe["module"] == constants.MODULE_TCP_CONNECT:
        return f"{ip}:{probe['port']}"
    port_suffix = f":{probe['port']}" if probe["port"] is not None else ""
    return f"{probe['scheme']}://{ip}{port_suffix}{probe['path']}"


def route_probe_lookup(routes: dict | None) -> dict[str, dict]:
    """Map route names and compose projects to their route definitions."""
    if routes is None:
        return {}
    lookup = {}
    for route in routes[constants.ROUTES_KEY]:
        if route[constants.NAME_KEY] is not None:
            lookup[route[constants.NAME_KEY]] = route
        if route["compose"] is not None:
            lookup.setdefault(route["compose"]["project"], route)
    return lookup


def route_probe_host_port(
    route: dict, workloads: dict[str, dict]
) -> tuple[str, int]:
    """Return the workload host id and TCP port a route targets."""
    if route["compose"] is not None:
        project = route["compose"]["project"]
        return workloads[project]["host"], route["compose"][constants.PORT_KEY]
    if route[constants.TARGET_KEY] is None:
        raise ConfigError(
            f"route `{route[constants.NAME_KEY]}` has no host or port for a probe"
        )
    target = route[constants.TARGET_KEY]
    return target["host"], target[constants.PORT_KEY]


def parse_probes(
    config_directory: Path, hosts_by_id: dict[str, dict],
    routes: dict | None, workloads: dict[str, dict],
) -> list[dict]:
    """Load, validate and normalize optional probes.yaml."""
    path = config_directory / "probes.yaml"
    if not path.is_file():
        return []
    document = load_checked_document(path, "probes")
    lookup = route_probe_lookup(routes)
    probes = []
    for index, raw in enumerate(document["probes"]):
        prefix = f"{path}: $.probes[{index}]"
        service = raw[constants.SERVICE_KEY]
        internal_target = raw.get(constants.PROBE_INTERNAL_TARGET_KEY)
        route_key = raw.get(constants.PROBE_ROUTE_KEY)
        if internal_target is not None:
            module = raw.get(constants.PROBE_MODULE_KEY, constants.MODULE_HTTP_2XX)
            raw.update(
                host=None, port=None, scheme=None, path=None, address=None,
                module=module, internal_target=internal_target,
                route=None,
            )
            probes.append(raw)
            continue
        if route_key is not None:
            route = lookup.get(route_key)
            if route is None:
                fail(f"{prefix}.route: probe `{service}` references unknown route `{route_key}`")
            host_id, route_port = route_probe_host_port(route, workloads)
            port = raw.get(constants.PORT_KEY, route_port)
            module = raw.get(constants.PROBE_MODULE_KEY)
            if module is None:
                module = route.get(constants.ROUTE_PROBE_MODULE_KEY) or constants.MODULE_HTTP_2XX
        else:
            host_id = raw["host"]
            port = raw.get(constants.PORT_KEY)
            module = raw[constants.PROBE_MODULE_KEY]
        if host_id not in hosts_by_id:
            fail(f"{prefix}.host: probe `{service}` references unknown host `{host_id}`")
        host = hosts_by_id[host_id]
        explicit_address = raw.get("address")
        if explicit_address is not None:
            if explicit_address not in host["addresses"]:
                fail(f"{prefix}.address: probe `{service}`: host `{host_id}` "
                     f"has no {explicit_address} address")
        elif (constants.LAN_KEY not in host["addresses"]
              and constants.MESH_KEY not in host["addresses"]):
            fail(f"{prefix}.host: probe `{service}`: host `{host_id}` has no "
                 "lan or mesh address")
        if module == constants.MODULE_TCP_CONNECT:
            if port is None:
                fail(f"{prefix}.port: probe `{service}` tcp_connect requires a port")
            scheme = path_value = None
        else:
            scheme = raw.get("scheme", constants.DEFAULT_TARGET_SCHEME)
            path_value = raw.get("path", constants.DEFAULT_PROBE_PATH)
        raw.update(host=host_id, port=port, scheme=scheme, path=path_value,
                   address=explicit_address, module=module,
                   internal_target=None, route=route_key)
        probes.append(raw)
    seen_probes = set()
    for probe in probes:
        host = hosts_by_id.get(probe["host"]) if probe["host"] is not None else None
        target = local_probe_target(host, probe)
        key = (target, probe["module"], probe["service"])
        if key in seen_probes:
            fail(f"{path}: duplicate probe `{probe['service']}` for `{target}`")
        seen_probes.add(key)
    return probes

def validate_label_service_references(
    labels: dict, owner: str, hosts_by_id: dict[str, dict]
) -> None:
    """Validate svc:<host>/... references in one label mapping."""
    for label_key, label_value in labels.items():
        if not isinstance(label_value, str):
            continue
        for segment in label_value.split(","):
            segment = segment.strip()
            if not segment.startswith("svc:"):
                continue
            target = segment[len("svc:"):]
            referenced_host = target.split("/", 1)[0]
            if "/" not in target or not referenced_host:
                fail(
                    f"{owner} label `{label_key}` "
                    f"has malformed service target `{segment}`"
                )
            if referenced_host not in hosts_by_id:
                fail(
                    f"{owner} label `{label_key}` "
                    f"references unknown host `{referenced_host}`"
                )


def validate_host_references(
    instance: dict, hosts: list[dict], hosts_by_id: dict[str, dict]
) -> None:
    """Validate role, parent and otti server references across hosts."""
    for role, host_id in instance["roles"].items():
        if host_id not in hosts_by_id:
            fail(f"instance.roles.{role} references unknown host `{host_id}`")
    for host in hosts:
        host_id, parent = host["id"], host["parent"]
        if parent is not None:
            if parent not in hosts_by_id:
                fail(f"host `{host_id}` parent references unknown host `{parent}`")
            seen, current = {host_id}, parent
            while current is not None:
                if current in seen:
                    fail(f"host `{host_id}` parent cycle")
                seen.add(current)
                current = hosts_by_id[current]["parent"]
        otti = host["otti"]
        if otti is None or otti["kind"] != "agent":
            continue
        server_host = hosts_by_id[instance["roles"][constants.ROLE_OTTI_SERVER]]
        server_key = otti[constants.SERVER_KEY]
        if server_key not in server_host["addresses"]:
            fail(f"role `otti_server` host `{server_host['id']}` has no {server_key} address")
    for host in hosts:
        otti = host["otti"]
        if otti is None or otti["kind"] != "agent":
            continue
        validate_label_service_references(
            otti[constants.LABELS_KEY],
            f"host `{host['id']}`",
            hosts_by_id,
        )
        for service in otti[constants.NATIVE_SERVICES_KEY]:
            validate_label_service_references(
                service[constants.LABELS_KEY],
                f"host `{host['id']}` native service `{service[constants.NAME_KEY]}`",
                hosts_by_id,
            )


def validate_route_references(
    instance: dict, hosts_by_id: dict[str, dict], routes: dict | None
) -> None:
    """Validate role-based listener addresses and native route labels."""
    route_by_name: dict[str, dict] = {}
    if routes is not None:
        roles = instance["roles"]
        for role_key in (constants.ROLE_INGRESS_ROUTING, constants.ROLE_INGRESS_EDGE):
            if role_key not in roles:
                fail(f"routes.yaml requires instance.roles.{role_key}")
        routing_host = hosts_by_id[roles[constants.ROLE_INGRESS_ROUTING]]
        edge_host = hosts_by_id[roles[constants.ROLE_INGRESS_EDGE]]
        route_by_name = {route[constants.NAME_KEY]: route
                         for route in routes[constants.ROUTES_KEY]
                         if route[constants.NAME_KEY] is not None}
        if constants.MESH_KEY not in routing_host["addresses"]:
            fail(f"role `ingress_routing` host `{routing_host['id']}` has no "
                 "mesh address")
        if constants.MESH_KEY not in edge_host["addresses"]:
            fail(f"role `ingress_edge` host `{edge_host['id']}` has no "
                 "mesh address")
    for host in hosts_by_id.values():
        otti = host["otti"]
        if otti is None or otti["kind"] != "agent":
            continue
        for service in otti[constants.NATIVE_SERVICES_KEY]:
            route_name = service[constants.ROUTE_KEY]
            if route_name is None:
                continue
            if route_name not in route_by_name:
                fail(f"host `{host['id']}` native service `{service[constants.NAME_KEY]}` "
                     f"route references unknown route `{route_name}`")
            if route_by_name[route_name][constants.ACCESS_KEY] != constants.ACCESS_NATIVE:
                fail(f"host `{host['id']}` native service `{service[constants.NAME_KEY]}` "
                     f"route `{route_name}` must have native access")


def resolve_blueprint_directories(
    config_directory: Path, instance: dict
) -> tuple[Path, ...]:
    """Resolve configured blueprint overlay directories relative to config."""
    directories = []
    for entry in instance.get("blueprint_directories", []):
        directory = (config_directory / entry).resolve()
        if not directory.is_dir():
            fail(
                f"{config_directory / 'instance.yaml'}: "
                f"$.blueprint_directories: `{entry}` is not a directory"
            )
        directories.append(directory)
    return tuple(directories)


def blueprint_directory(
    config: Config, project: str, platform_directory: Path | None = None
) -> Path | None:
    """Return the first blueprint directory containing one project."""
    base = (
        Path(platform_directory)
        if platform_directory is not None else BLUEPRINT_DIRECTORY.parent
    )
    for root in (*config.blueprint_directories, base / "blueprints"):
        candidate = root / project
        if candidate.is_dir():
            return candidate
    return None


def load_config(config_directory: Path) -> Config:
    """Load and fully validate one config directory."""
    config_directory = Path(config_directory)
    if not config_directory.is_dir():
        fail(f"{config_directory}: config directory not found")
    instance = parse_instance(config_directory)
    blueprint_directories = resolve_blueprint_directories(
        config_directory, instance
    )
    hosts, hosts_by_id = parse_hosts(config_directory, instance["networks"])
    workloads = load_workloads(config_directory, hosts_by_id, instance)
    routes = parse_routes(config_directory, instance, hosts_by_id, workloads)
    probes = parse_probes(config_directory, hosts_by_id, routes, workloads)
    validate_host_references(instance, hosts, hosts_by_id)
    validate_route_references(instance, hosts_by_id, routes)
    return Config(instance=instance, hosts=hosts, hosts_by_id=hosts_by_id,
                  routes=routes, probes=probes, workloads=workloads,
                  blueprint_directories=blueprint_directories)
