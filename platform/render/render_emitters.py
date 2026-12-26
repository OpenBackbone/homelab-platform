"""Render the configured instance into every consumer artifact."""

from __future__ import annotations

import json
from pathlib import Path
import re

import yaml

if __package__:
    from . import render_constants as constants
    from . import render_ingress
    from . import render_schema
else:
    import render_constants as constants
    import render_ingress
    import render_schema


PLAIN_YAML_SCALAR_REGEX = re.compile(r"^[A-Za-z0-9._~:/@?&=%+-]+$")


class OutputError(ValueError):
    """Unsafe or unusable output directory."""


def address_value(host: dict, address_key: str) -> str:
    """Return the selected IPv4 address of a host."""
    return host["addresses"][address_key]


def deploy_target(host: dict) -> str:
    """Return a deploy host's user@address SSH target."""
    deploy = host["deploy"]
    return f"{deploy['user']}@{address_value(host, deploy['address'])}"


def sync_aliases(config: render_schema.Config, project: str) -> list[str]:
    """Derive a workload's sync host aliases as [build_on, host], deduplicated."""
    workload = config.workloads[project]
    aliases = []
    if workload["build_on"] is not None:
        aliases.append(config.hosts_by_id[workload["build_on"]]["alias"])
    host_alias = config.hosts_by_id[workload["host"]]["alias"]
    if host_alias not in aliases:
        aliases.append(host_alias)
    return aliases


def render_ssh_config(config: render_schema.Config) -> str:
    """Render ssh/config from the configured SSH hosts."""
    lines = [constants.RENDERED_COMMENT, *constants.SSH_INCLUDE_COMMENT]
    for host in config.hosts:
        ssh = host["ssh"]
        if ssh is None:
            continue
        names = host["id"]
        ssh_alias = ssh["alias"]
        if ssh_alias is not None:
            names += " " + ssh_alias
        lines.extend([
            "",
            constants.HOST_DIRECTIVE_PREFIX + names,
            constants.HOSTNAME_DIRECTIVE_PREFIX
            + address_value(host, ssh["address"]),
            constants.USER_DIRECTIVE_PREFIX + ssh["user"],
        ])
        if ssh["identity_file"] is not None:
            lines.append(
                constants.IDENTITY_FILE_DIRECTIVE_PREFIX + ssh["identity_file"]
            )
            lines.append(constants.IDENTITIES_ONLY_DIRECTIVE)
    return constants.LINE_ENDING.join(lines) + constants.LINE_ENDING


def render_deploy_hosts_json(config: render_schema.Config) -> str:
    """Render deploy/hosts.json from the configured workloads."""
    entries = {}
    for project in sorted(config.workloads):
        workload = config.workloads[project]
        host = config.hosts_by_id[workload["host"]]
        deploy = host["deploy"]
        entry = {
            constants.HOSTS_FIELD_KEY: " ".join(sync_aliases(config, project)),
            constants.TARGET_KEY: deploy_target(host),
            constants.CHECKOUT_FIELD_KEY: deploy["checkout"],
            constants.MODE_FIELD_KEY: workload["mode"],
        }
        if workload["build_on"] is not None:
            entry[constants.BUILD_ON_FIELD_KEY] = config.hosts_by_id[
                workload["build_on"]
            ]["alias"]
        if workload["reason"] is not None:
            entry[constants.REASON_FIELD_KEY] = workload["reason"]
        if workload["workflow"] is not None:
            entry[constants.WORKFLOW_FIELD_KEY] = workload["workflow"]
        entries[project] = entry
    text = json.dumps(entries, indent=constants.JSON_INDENT, ensure_ascii=False)
    return text + constants.LINE_ENDING


def render_deploy_sync_hosts_tsv(config: render_schema.Config) -> str:
    """Render deploy/sync-hosts.tsv for every host with deploy config."""
    lines = [constants.RENDERED_COMMENT]
    for host in config.hosts:
        deploy = host["deploy"]
        if deploy is None:
            continue
        lines.append(
            constants.TSV_SEPARATOR.join((
                host["alias"],
                deploy_target(host),
                deploy["checkout"],
            ))
        )
    return constants.LINE_ENDING.join(lines) + constants.LINE_ENDING


def render_ingress_hosts_tsv(config: render_schema.Config) -> str:
    """Render ingress/hosts.tsv for every host with deploy config."""
    lines = [constants.RENDERED_COMMENT]
    for host in config.hosts:
        if host["deploy"] is None:
            continue
        lines.append(
            constants.TSV_SEPARATOR.join((host["alias"], deploy_target(host)))
        )
    return constants.LINE_ENDING.join(lines) + constants.LINE_ENDING


def traefik_upstream(config: render_schema.Config, port: int) -> str:
    """Return the mesh address of the ingress routing host and a port."""
    routing_host = config.hosts_by_id[
        config.instance["roles"][constants.ROLE_INGRESS_ROUTING]
    ]
    return f"{address_value(routing_host, constants.MESH_KEY)}:{port}"


def route_upstream(config: render_schema.Config, route: dict) -> str:
    """Derive one route's upstream from its via kind and target."""
    if route["compose"] is not None or route["via"] == constants.VIA_TRAEFIK:
        return traefik_upstream(config, constants.TRAEFIK_LISTENER_PORT)
    if route["via"] == constants.VIA_TRAEFIK_MANAGEMENT:
        return traefik_upstream(config, constants.TRAEFIK_MANAGEMENT_PORT)
    target = route["target"]
    target_host = config.hosts_by_id[target["host"]]
    return (
        f"{address_value(target_host, constants.MESH_KEY)}:{target['port']}"
    )


def route_target_url(config: render_schema.Config, route: dict) -> str:
    """Build a Traefik route's target URL from its target host and port."""
    target = route["target"]
    target_host = config.hosts_by_id[target["host"]]
    path = target["path"] or ""
    return (
        f"{target['scheme']}://"
        f"{address_value(target_host, constants.MESH_KEY)}:"
        f"{target['port']}{path}"
    )


def render_routes_json(config: render_schema.Config) -> str:
    """Render ingress/routes.json from the configured routes."""
    manifest_routes = []
    for route in config.routes["routes"]:
        upstream = route_upstream(config, route)
        if route["compose"] is not None:
            compose = route["compose"]
            manifest_route = {
                constants.PROJECT_KEY: compose["project"],
                constants.SERVICE_KEY: compose["service"],
                constants.HOSTNAME_KEY: route["hostname"],
                constants.PORT_KEY: compose["port"],
                constants.ACCESS_KEY: route["access"],
            }
            if route["mfa_bypass_paths"]:
                manifest_route[constants.MFA_BYPASS_PATHS_KEY] = list(
                    route["mfa_bypass_paths"]
                )
            manifest_route[constants.UPSTREAM_KEY] = upstream
        else:
            manifest_route = {
                constants.NAME_KEY: route["name"],
                constants.HOSTNAME_KEY: route["hostname"],
                constants.ACCESS_KEY: route["access"],
            }
            if route["mfa_bypass_paths"]:
                manifest_route[constants.MFA_BYPASS_PATHS_KEY] = list(
                    route["mfa_bypass_paths"]
                )
            manifest_route[constants.UPSTREAM_KEY] = upstream
            if route["via"] == constants.VIA_TRAEFIK:
                manifest_route[constants.TARGET_KEY] = route_target_url(
                    config, route
                )
        manifest_routes.append(manifest_route)
    document = {
        constants.PORTAL_KEY: config.routes["portal"],
        constants.METRICS_KEY: config.routes["metrics"],
        constants.ROUTES_KEY: manifest_routes,
    }
    text = json.dumps(document, indent=constants.JSON_INDENT, ensure_ascii=False)
    return text + constants.LINE_ENDING


def external_probe_service(route: dict) -> str:
    """Choose the service label for an external probe derived from a route."""
    if route["probe_service"] is not None:
        return route["probe_service"]
    if route["compose"] is not None:
        return route["compose"]["project"]
    return route["name"]


def build_probe_entries(config: render_schema.Config) -> list[dict]:
    """Build local and route-derived external probe entries."""
    entries = []
    for probe in config.probes:
        cleanup_host = (
            config.hosts_by_id.get(probe["host"])
            if probe["host"] is not None else None
        )
        entries.append({
            constants.TARGET_KEY: render_schema.local_probe_target(
                cleanup_host, probe
            ),
            constants.SERVICE_KEY: probe["service"],
            constants.KIND_KEY: constants.KIND_LOCAL,
            constants.PROBE_MODULE_KEY: probe["module"],
        })
    if config.routes is not None:
        for route in config.routes["routes"]:
            module = route.get(constants.ROUTE_PROBE_MODULE_KEY)
            if module is None:
                module = (
                    constants.MODULE_HTTP_MFA
                    if route["access"] == constants.ACCESS_BROWSER_MFA
                    else constants.MODULE_HTTP_2XX
                )
            entries.append({
                constants.TARGET_KEY: (
                    f"https://{route['hostname']}{route['probe_path']}"
                ),
                constants.SERVICE_KEY: external_probe_service(route),
                constants.KIND_KEY: constants.KIND_EXTERNAL,
                constants.PROBE_MODULE_KEY: module,
                constants.ROUTE_KEY: route["hostname"],
            })
    return entries


def probe_sort_key(entry: dict) -> tuple[str, str, str, str, str]:
    """Return the deterministic sort key used by targets.yml."""
    return (
        entry[constants.TARGET_KEY],
        entry[constants.KIND_KEY],
        entry[constants.PROBE_MODULE_KEY],
        entry[constants.SERVICE_KEY],
        entry.get(constants.ROUTE_KEY, ""),
    )


def probe_labels(entry: dict) -> dict:
    """Build probe labels in their rendered order."""
    return {
        key: entry[key]
        for key in constants.PROBE_LABEL_KEYS
        if key in entry
    }


def format_yaml_scalar(value: str) -> str:
    """Return a YAML scalar that parses back to the same string."""
    if PLAIN_YAML_SCALAR_REGEX.fullmatch(value):
        try:
            parsed = yaml.safe_load(value)
        except (yaml.YAMLError, ValueError):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(parsed, str) and parsed == value:
            return value
    return json.dumps(value, ensure_ascii=False)


def render_targets_yaml(config: render_schema.Config) -> str:
    """Render prometheus/targets.yml from local probes and routes."""
    entries = sorted(build_probe_entries(config), key=probe_sort_key)
    if not entries:
        return (
            constants.RENDERED_COMMENT
            + constants.LINE_ENDING
            + constants.EMPTY_YAML_LIST
            + constants.LINE_ENDING
        )
    lines = [constants.RENDERED_COMMENT]
    for entry in entries:
        lines.append(constants.TARGETS_ENTRY_LINE)
        lines.append(
            constants.TARGET_ITEM_PREFIX
            + format_yaml_scalar(entry[constants.TARGET_KEY])
        )
        lines.append(constants.LABELS_LINE)
        for key, value in probe_labels(entry).items():
            lines.append(
                constants.LABEL_LINE_FORMAT.format(
                    key=key, value=format_yaml_scalar(value)
                )
            )
    return constants.LINE_ENDING.join(lines) + constants.LINE_ENDING


def route_via_chain(config: render_schema.Config, route: dict) -> str:
    """Derive an Otti route's `via` node chain from roles and route policy."""
    edge_host = config.instance["roles"][constants.ROLE_INGRESS_EDGE]
    nodes = [
        constants.SERVICE_NODE_FORMAT.format(
            host=edge_host, node=constants.CADDY_NODE
        )
    ]
    if route["access"] == constants.ACCESS_BROWSER_MFA:
        nodes.append(
            constants.SERVICE_NODE_FORMAT.format(
                host=edge_host, node=constants.AUTHELIA_NODE
            )
        )
    if route["via"] == constants.VIA_TRAEFIK:
        routing_host = config.instance["roles"][constants.ROLE_INGRESS_ROUTING]
        nodes.append(
            constants.SERVICE_NODE_FORMAT.format(
                host=routing_host, node=constants.TRAEFIK_NODE
            )
        )
    return constants.VIA_SEPARATOR.join(nodes)


def build_agent_labels(otti: dict) -> dict:
    """Build one agent config's top-level self-node io.otti labels."""
    return dict(otti.get(constants.LABELS_KEY, {}))


def build_otti_agent_document(
    config: render_schema.Config, host: dict
) -> dict:
    """Build one host's Otti agent YAML document."""
    otti = host["otti"]
    server_host = config.hosts_by_id[
        config.instance["roles"][constants.ROLE_OTTI_SERVER]
    ]
    server_address = address_value(server_host, otti["server"])
    metadata = {
        constants.DESIGNATION_KEY: otti["designation"],
        constants.ACCESS_SCOPE_KEY: otti["access_scope"],
    }
    if otti["grafana"] is not None:
        metadata[constants.GRAFANA_KEY] = otti["grafana"]
    for key in (
        constants.PUBLIC_KEY,
        constants.LAN_KEY,
        constants.MESH_KEY,
    ):
        if key in host["addresses"]:
            metadata[key] = host["addresses"][key]
    document = {
        constants.FORMAT_KEY: constants.FORMAT_VERSION,
        "server_url": (
            f"http://{server_address}:{constants.OTTI_SERVER_PORT}"
        ),
        "name": host["id"],
        constants.KIND_KEY: host["kind"],
        "state_dir": constants.OTTI_STATE_DIR,
        "metadata": metadata,
    }
    labels = build_agent_labels(otti)
    if labels:
        document[constants.LABELS_KEY] = labels
    document[constants.COLLECTORS_KEY] = [
        dict(collector) for collector in otti["collectors"]
    ]
    if otti["native_services"]:
        configured_routes = (
            config.routes["routes"] if config.routes is not None else ()
        )
        route_by_name = {
            route["name"]: route
            for route in configured_routes
            if route["name"] is not None
        }
        native_services = []
        for service in otti["native_services"]:
            labels = dict(service["labels"])
            if service["route"] is not None:
                route = route_by_name[service["route"]]
                alias = route["name"]
                labels[
                    constants.ROUTE_LABEL_ALIAS_FORMAT.format(
                        alias=alias, part=constants.ROUTE_LABEL_HOST
                    )
                ] = route["hostname"]
                labels[
                    constants.ROUTE_LABEL_ALIAS_FORMAT.format(
                        alias=alias, part=constants.ROUTE_LABEL_VIA
                    )
                ] = route_via_chain(config, route)
                labels[
                    constants.ROUTE_LABEL_ALIAS_FORMAT.format(
                        alias=alias, part=constants.ROUTE_LABEL_NOTE
                    )
                ] = constants.ROUTE_NOTE_PREFIX + route["native_reason"]
            native_service = {constants.NAME_KEY: service["name"]}
            if labels:
                native_service[constants.LABELS_KEY] = labels
            native_service[constants.METADATA_KEY] = dict(
                service["metadata"]
            )
            native_services.append(native_service)
        document[constants.NATIVE_SERVICES_KEY] = native_services
    return document


def build_inventory_transport(transport: dict) -> dict:
    """Build one inventory device transport, including ping and tcp fields."""
    return {
        key: transport[key]
        for key in constants.INVENTORY_TRANSPORT_FIELD_KEYS
        if key in transport
    }


def build_inventory_device(host: dict, otti: dict) -> dict:
    """Build one inventory device entry, including optional mac_address."""
    device = {
        constants.NAME_KEY: host["id"],
        constants.KIND_KEY: host["kind"],
        constants.METADATA_KEY: dict(otti[constants.METADATA_KEY]),
    }
    ttl_seconds = otti.get(constants.TTL_SECONDS_KEY)
    if ttl_seconds is not None:
        device[constants.TTL_SECONDS_KEY] = ttl_seconds
    mac_address = otti.get(constants.MAC_ADDRESS_KEY)
    if mac_address is not None:
        device[constants.MAC_ADDRESS_KEY] = mac_address
    device[constants.TRANSPORT_KEY] = build_inventory_transport(
        otti[constants.TRANSPORT_KEY]
    )
    return device


def build_inventory_document(config: render_schema.Config) -> dict:
    """Build the agentless proxy device inventory document."""
    devices = [
        build_inventory_device(host, host["otti"])
        for host in config.hosts
        if host["otti"] is not None and host["otti"]["kind"] == "inventory"
    ]
    return {
        constants.FORMAT_KEY: constants.FORMAT_VERSION,
        constants.DEVICES_KEY: devices,
    }


def yaml_document_text(document: dict) -> str:
    """Serialize a YAML document with the rendered-from-config comment."""
    body = yaml.safe_dump(
        document,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
    )
    return constants.RENDERED_COMMENT + constants.LINE_ENDING + body


def render_otti_agent_outputs(
    config: render_schema.Config,
) -> dict[str, str]:
    """Render every Otti agent host config and the inventory."""
    outputs = {}
    for host in config.hosts:
        otti = host["otti"]
        if otti is None or otti["kind"] != "agent":
            continue
        relative_path = (
            constants.OUTPUT_OTTI_HOST_DIRECTORY + "/" + host["id"] + ".yaml"
        )
        outputs[relative_path] = yaml_document_text(
            build_otti_agent_document(config, host)
        )
    outputs[constants.OUTPUT_OTTI_INVENTORY] = yaml_document_text(
        build_inventory_document(config)
    )
    return outputs


def add_outputs(
    outputs: dict[str, str], additions: dict[str, str]
) -> None:
    """Merge emitter outputs, rejecting duplicate output paths."""
    duplicates = sorted(set(outputs) & set(additions))
    if duplicates:
        raise OutputError(
            f"duplicate output path `{duplicates[0]}` produced by emitters"
        )
    outputs.update(additions)


def render_all(config: render_schema.Config) -> dict[str, str]:
    """Render every output artifact keyed by its relative path."""
    outputs = {
        constants.OUTPUT_SSH_CONFIG: render_ssh_config(config),
        constants.OUTPUT_HOSTS_JSON: render_deploy_hosts_json(config),
        constants.OUTPUT_SYNC_HOSTS_TSV: render_deploy_sync_hosts_tsv(config),
    }
    if config.routes is not None:
        outputs[constants.OUTPUT_ROUTES_JSON] = render_routes_json(config)
        outputs[constants.OUTPUT_INGRESS_HOSTS_TSV] = render_ingress_hosts_tsv(
            config
        )
    if (
        config.probes
        or config.routes is not None
        or constants.OBSERVABILITY_PROJECT in config.workloads
    ):
        outputs[constants.OUTPUT_TARGETS_YML] = render_targets_yaml(config)
    add_outputs(outputs, render_otti_agent_outputs(config))
    if config.routes is not None:
        add_outputs(outputs, render_ingress.render_ingress_outputs(config))
    if __package__:
        from . import render_workloads
    else:
        import render_workloads
    add_outputs(outputs, render_workloads.render_workload_outputs(config))
    return outputs


def write_outputs(outputs: dict[str, str], out_directory: Path) -> list[str]:
    """Write rendered outputs into a new or empty non-symlink directory."""
    out_directory = Path(out_directory)
    if out_directory.is_symlink():
        raise OutputError(f"{out_directory}: output path is a symlink")
    if out_directory.exists():
        if not out_directory.is_dir():
            raise OutputError(f"{out_directory}: output path is not a directory")
        for relative_path in sorted(outputs):
            candidate = out_directory
            for part in Path(relative_path).parts:
                candidate /= part
                if candidate.is_symlink():
                    raise OutputError(f"{candidate}: output path is a symlink")
        if any(out_directory.iterdir()):
            raise OutputError(f"{out_directory}: output directory is not empty")
    else:
        try:
            out_directory.mkdir(parents=True)
        except OSError as error:
            raise OutputError(
                f"{out_directory}: cannot create output directory: {error}"
            ) from error
    if out_directory.is_symlink() or not out_directory.is_dir():
        raise OutputError(f"{out_directory}: output path is not a directory")
    written = []
    for relative_path in sorted(outputs):
        relative = Path(relative_path)
        if relative.is_absolute() or not relative.parts or ".." in relative.parts:
            raise OutputError(f"{out_directory}: invalid output path `{relative_path}`")
        path = out_directory / relative
        parent = out_directory
        for part in relative.parts[:-1]:
            parent /= part
            if parent.is_symlink():
                raise OutputError(f"{parent}: refusing to write through a symlink")
            if parent.exists():
                if not parent.is_dir():
                    raise OutputError(f"{parent}: output path is not a directory")
            else:
                try:
                    parent.mkdir()
                except OSError as error:
                    raise OutputError(f"{parent}: cannot create directory: {error}") from error
            if parent.is_symlink() or not parent.is_dir():
                raise OutputError(f"{parent}: output path is not a directory")
        if path.is_symlink():
            raise OutputError(f"{path}: output path is a symlink")
        try:
            with path.open("xb") as stream:
                stream.write(outputs[relative_path].encode(constants.UTF8_ENCODING))
        except FileExistsError as error:
            raise OutputError(f"{path}: output path already exists") from error
        except OSError as error:
            raise OutputError(f"{path}: cannot write output: {error}") from error
        written.append(relative_path)
    return written
