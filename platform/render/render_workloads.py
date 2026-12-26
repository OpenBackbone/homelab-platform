"""Render per-workload environment, Compose overrides and observability files."""

from __future__ import annotations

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

PLATFORM_DIRECTORY = Path(__file__).resolve().parent.parent
OBSERVABILITY_TEMPLATE = (
    PLATFORM_DIRECTORY / "agents" / "observability-agent" / "hosts"
    / "public.alloy.tmpl"
)
REQUIRED_ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*):\?")
TEMPLATE_REFERENCE = re.compile(r"\{([^{}]+)\}")
ENV_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
OBSERVABILITY_PROJECT = constants.OBSERVABILITY_PROJECT
HOST_ADDRESS_FIELDS = {
    "lan": constants.LAN_KEY,
    "mesh": constants.MESH_KEY,
    "public": constants.PUBLIC_KEY,
}
ALLOY_TARGET_FORMAT = "svc:{host}/observability-agent/alloy"
ALLOY_DEPENDENCY_KEY_FORMAT = "io.otti.depends_on.alloy-{host}.{part}"
BLACKBOX_RELABEL_CONFIGS = [
    {"source_labels": ["__address__"], "target_label": "__param_target"},
    {"source_labels": ["module"], "target_label": "__param_module"},
    {"source_labels": ["__param_target"], "target_label": "instance"},
    {"target_label": "__address__", "replacement": "blackbox:9115"},
]


def emitter_module():
    """Import render_emitters lazily for shared YAML document output."""
    if __package__:
        from . import render_emitters
    else:
        import render_emitters
    return render_emitters


def yaml_document_text(document: dict) -> str:
    """Serialize a YAML document with the rendered-from-config comment."""
    return emitter_module().yaml_document_text(document)


def require_address(host: dict, address_key: str, purpose: str) -> str:
    """Return a host address, failing clearly when the instance lacks it."""
    if address_key not in host["addresses"]:
        raise render_schema.ConfigError(
            f"{purpose}: host `{host['id']}` has no {address_key} address"
        )
    return host["addresses"][address_key]


def workload_host(config: render_schema.Config, project: str) -> dict:
    """Return the configured host for one workload."""
    if project not in config.workloads:
        raise render_schema.ConfigError(f"missing workload `{project}`")
    return config.hosts_by_id[config.workloads[project]["host"]]


def find_route(config: render_schema.Config, key: str) -> dict:
    """Return a route by explicit name or, for compose routes, project name."""
    if config.routes is None:
        raise render_schema.ConfigError(
            f"missing route `{key}` (routes.yaml is not configured)"
        )
    for route in config.routes[constants.ROUTES_KEY]:
        if route[constants.NAME_KEY] == key:
            return route
        if (
            route["compose"] is not None
            and route["compose"][constants.PROJECT_KEY] == key
        ):
            return route
        workload = route.get(constants.ROUTE_WORKLOAD_KEY)
        if (
            workload is not None
            and workload[constants.PROJECT_KEY] == key
        ):
            return route
    raise render_schema.ConfigError(f"missing route `{key}`")


def route_hostname(config: render_schema.Config, key: str) -> str:
    """Return one route's configured hostname."""
    return find_route(config, key)[constants.HOSTNAME_KEY]


def observability_host(config: render_schema.Config) -> dict:
    """Return the host running observability workloads or the role host."""
    if OBSERVABILITY_PROJECT in config.workloads:
        return workload_host(config, OBSERVABILITY_PROJECT)
    host_id = config.instance["roles"].get(constants.ROLE_OBSERVABILITY)
    if host_id is None or host_id not in config.hosts_by_id:
        raise render_schema.ConfigError(
            "cannot resolve observability host: no observability workload or role"
        )
    return config.hosts_by_id[host_id]


def require_zone(config: render_schema.Config, purpose: str) -> str:
    """Return instance.yaml zone or raise a clear ConfigError."""
    zone = config.instance.get(constants.ZONE_KEY)
    if zone is None:
        raise render_schema.ConfigError(
            f"{purpose}: instance.yaml has no {constants.ZONE_KEY}"
        )
    return zone


def require_role(
    config: render_schema.Config, role_key: str, purpose: str
) -> str:
    """Return one configured role host id or raise a clear ConfigError."""
    host_id = config.instance["roles"].get(role_key)
    if host_id is None:
        raise render_schema.ConfigError(
            f"{purpose}: instance.yaml has no role `{role_key}`"
        )
    return host_id


def resolve_template_reference(
    config: render_schema.Config, project: str, key: str, reference: str
) -> str:
    """Resolve one {reference} template expression inside workload env."""
    context = f"workload `{project}` env `{key}` reference `{{{reference}}}`"
    if reference == constants.ZONE_KEY:
        return require_zone(config, context)
    if reference == "forge.git_base":
        git_base = config.instance.get(constants.FORGE_KEY, {}).get("git_base")
        if not git_base:
            raise render_schema.ConfigError(
                f"{context}: instance.yaml has no forge.git_base"
            )
        return git_base
    if "." not in reference:
        raise render_schema.ConfigError(f"{context}: unknown reference")
    namespace, rest = reference.split(".", 1)
    if namespace in ("host", "workload", "role", "route"):
        if "." not in rest:
            raise render_schema.ConfigError(f"{context}: unknown reference")
        name, field = rest.rsplit(".", 1)
        if namespace == "host":
            host = config.hosts_by_id.get(name)
            if host is None:
                raise render_schema.ConfigError(
                    f"{context}: unknown host `{name}`"
                )
            if field == "id":
                return host["id"]
            return resolve_host_address(host, field, context)
        if namespace == "workload":
            workload = config.workloads.get(name)
            if workload is None:
                raise render_schema.ConfigError(
                    f"{context}: unknown workload `{name}`"
                )
            if field == "host":
                return workload["host"]
            host = config.hosts_by_id[workload["host"]]
            return resolve_host_address(host, field, context)
        if namespace == "role":
            host_id = config.instance["roles"].get(name)
            if host_id is None:
                raise render_schema.ConfigError(
                    f"{context}: unknown role `{name}`"
                )
            host = config.hosts_by_id[host_id]
            if field == "id":
                return host["id"]
            return resolve_host_address(host, field, context)
        if field != "hostname":
            raise render_schema.ConfigError(f"{context}: unknown reference")
        try:
            return find_route(config, name)[constants.HOSTNAME_KEY]
        except render_schema.ConfigError as error:
            raise render_schema.ConfigError(f"{context}: {error}") from error
    raise render_schema.ConfigError(f"{context}: unknown reference")


def resolve_host_address(
    host: dict, field: str, context: str
) -> str:
    """Resolve one template host address field."""
    if field not in HOST_ADDRESS_FIELDS:
        raise render_schema.ConfigError(f"{context}: unknown reference")
    address_key = HOST_ADDRESS_FIELDS[field]
    if address_key not in host["addresses"]:
        raise render_schema.ConfigError(
            f"{context}: host `{host['id']}` has no {address_key} address"
        )
    return host["addresses"][address_key]


def expand_env_template(
    config: render_schema.Config, project: str, key: str, template: str
) -> str:
    """Expand template references in one configured env value."""
    if "{" not in template and "}" not in template:
        return template
    expanded = TEMPLATE_REFERENCE.sub(
        lambda match: resolve_template_reference(
            config, project, key, match.group(1)
        ),
        template,
    )
    if "{" in expanded or "}" in expanded:
        raise render_schema.ConfigError(
            f"workload `{project}` env `{key}` has malformed template "
            f"`{template}`"
        )
    return expanded


def builtin_env_value(
    config: render_schema.Config, project: str, key: str
) -> str | None:
    """Derive one generic built-in workload environment value."""
    host = workload_host(config, project)

    if key == "HOST_LAN_IP":
        return require_address(host, constants.LAN_KEY, key)
    if key == "HOST_MESH_IP":
        return require_address(host, constants.MESH_KEY, key)
    if key == "ZONE":
        return require_zone(config, key)
    if key == "PORTAL_HOST":
        return f"login.{require_zone(config, key)}"
    if key == "INGRESS_EDGE_HOST":
        return require_role(config, constants.ROLE_INGRESS_EDGE, key)
    if key == "INGRESS_EDGE_IP":
        edge_host_id = require_role(config, constants.ROLE_INGRESS_EDGE, key)
        edge_host = config.hosts_by_id[edge_host_id]
        return require_address(edge_host, constants.MESH_KEY, key)
    if key == "OTTI_SERVER_HOST":
        return require_role(config, constants.ROLE_OTTI_SERVER, key)
    if key == "OBSERVABILITY_HOST":
        return observability_host(config)["id"]
    if key == "GITEA_HOST":
        if "gitea" not in config.workloads:
            raise render_schema.ConfigError(
                f"{key}: missing workload `gitea`"
            )
        return config.workloads["gitea"]["host"]
    if key == "PROMETHEUS_URL":
        observability = observability_host(config)
        return (
            f"http://{require_address(observability, constants.LAN_KEY, key)}"
            ":9090"
        )
    if key == "LOKI_URL":
        observability = observability_host(config)
        return (
            f"http://{require_address(observability, constants.LAN_KEY, key)}"
            ":3100"
        )
    if key == "GITEA_ROOT_URL":
        return f"https://{route_hostname(config, 'gitea')}/"
    if key == "GITEA_DOMAIN":
        return route_hostname(config, "gitea")
    if key == "VAULT_DOMAIN":
        return route_hostname(config, "vaultwarden")
    if key in ("GRAFANA_URL", "GRAFANA_ROOT_URL"):
        return f"https://{route_hostname(config, 'grafana')}"
    if key == "GRAFANA_DOMAIN":
        return route_hostname(config, "grafana")
    return None


def blueprint_service(
    config: render_schema.Config, project: str
) -> tuple[Path | None, dict]:
    """Load a workload's blueprint directory and optional service.yaml."""
    directory = render_schema.blueprint_directory(config, project)
    if directory is None:
        return None, {}
    path = directory / "service.yaml"
    if not path.is_file():
        return directory, {}
    try:
        document = yaml.safe_load(
            path.read_text(encoding=constants.UTF8_ENCODING)
        )
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise render_schema.ConfigError(
            f"{path}: cannot read service manifest: {error}"
        ) from error
    if document is None:
        return directory, {}
    if not isinstance(document, dict):
        raise render_schema.ConfigError(
            f"{path}: service manifest must be a mapping"
        )
    return directory, document


def blueprint_env_values(
    config: render_schema.Config, project: str
) -> dict[str, str]:
    """Return and validate optional service.yaml env templates."""
    directory, document = blueprint_service(config, project)
    env = document.get(constants.WORKLOAD_ENV_KEY)
    if env is None:
        return {}
    path = directory / "service.yaml"
    if not isinstance(env, dict):
        raise render_schema.ConfigError(
            f"{path}: env must be a mapping of KEY to template string"
        )
    values = {}
    for key, value in env.items():
        if not isinstance(key, str) or not ENV_KEY_PATTERN.fullmatch(key):
            raise render_schema.ConfigError(
                f"{path}: invalid env key `{key}`"
            )
        if not isinstance(value, str):
            raise render_schema.ConfigError(
                f"{path}: env `{key}` must be a string"
            )
        values[key] = value
    return values


def blueprint_compose_path(
    config: render_schema.Config, project: str
) -> Path | None:
    """Locate a workload blueprint's Compose file, when one exists."""
    directory, document = blueprint_service(config, project)
    if directory is None:
        return None
    compose = document.get("compose")
    if isinstance(compose, str):
        candidate = directory / compose
        if candidate.is_file():
            return candidate
    for name in ("compose.yaml", "docker-compose.yml"):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def resolve_workload_image(
    config: render_schema.Config, workload: dict
) -> str:
    """Return the full registry image reference for one workload."""
    image = workload.get("image")
    if image is None:
        raise render_schema.ConfigError(
            "cannot resolve image: workload has no image configured"
        )
    if render_schema.image_is_registry_qualified(image):
        return image
    registry = config.instance.get("forge", {}).get("registry")
    if not registry:
        raise render_schema.ConfigError(
            f"workload image `{image}` is not registry-qualified and "
            "instance.yaml has no forge.registry"
        )
    return f"{registry}/{image}"


def render_workload_env(
    config: render_schema.Config, project: str
) -> str:
    """Build the plain sorted KEY=VALUE file for one pipeline workload."""
    values = {}
    required_keys = set()
    compose_path = blueprint_compose_path(config, project)
    if compose_path is not None:
        text = compose_path.read_text(encoding=constants.UTF8_ENCODING)
        required_keys = set(REQUIRED_ENV_REFERENCE.findall(text))
    workload = config.workloads[project]
    blueprint_env = blueprint_env_values(config, project)
    workload_env = workload.get(constants.WORKLOAD_ENV_KEY, {})

    def resolve_key(key, include_builtin=True):
        if key in workload_env:
            return expand_env_template(
                config, project, key, workload_env[key]
            )
        if key in blueprint_env:
            return expand_env_template(
                config, project, key, blueprint_env[key]
            )
        if include_builtin:
            return builtin_env_value(config, project, key)
        return None

    for key in sorted(required_keys):
        value = resolve_key(key)
        if value is not None:
            values[key] = value
    for key in blueprint_env:
        if key not in values:
            values[key] = resolve_key(key)
    for key in workload_env:
        values[key] = resolve_key(key)
    if workload.get("image") is not None or "IMAGE" in required_keys:
        if workload.get("image") is None:
            raise render_schema.ConfigError(
                f"workload `{project}` references IMAGE but declares no image"
            )
        values["IMAGE"] = resolve_workload_image(config, workload)
    return "".join(
        f"{key}={values[key]}{constants.LINE_ENDING}"
        for key in sorted(values)
    )


def route_label_alias(route: dict) -> str:
    """Choose the Otti route label alias for one route."""
    if route.get(constants.ROUTE_LABEL_KEY) is not None:
        return route[constants.ROUTE_LABEL_KEY]
    if route[constants.NAME_KEY] is not None:
        return route[constants.NAME_KEY]
    if route["compose"] is not None:
        return route[constants.HOSTNAME_KEY].split(".", 1)[0]
    raise render_schema.ConfigError(
        f"route `{route[constants.HOSTNAME_KEY]}` has no label alias"
    )


def route_note(route: dict) -> str:
    """Return the Otti route note for one route."""
    if route.get(constants.ROUTE_NOTE_KEY) is not None:
        return route[constants.ROUTE_NOTE_KEY]
    if route[constants.ACCESS_KEY] == constants.ACCESS_NATIVE:
        return constants.ROUTE_NOTE_PREFIX + route["native_reason"]
    return "browser-mfa route"


def route_workload_target(route: dict) -> tuple[str, str] | None:
    """Return the Compose project and service a route targets, when any."""
    if route["compose"] is not None:
        compose = route["compose"]
        return compose[constants.PROJECT_KEY], compose[constants.SERVICE_KEY]
    workload = route.get(constants.ROUTE_WORKLOAD_KEY)
    if workload is not None:
        return workload[constants.PROJECT_KEY], workload[constants.SERVICE_KEY]
    return None


def add_label_group(services: dict, service_name: str, labels: dict) -> None:
    """Merge labels for one service in a workload Compose override."""
    target = services.setdefault(service_name, {})
    for key, value in labels.items():
        target[key] = value


def build_workload_override_dict(
    config: render_schema.Config, project: str
) -> dict | None:
    """Build one workload's dynamic Otti route, alloy and optional mesh override."""
    services: dict[str, dict[str, str]] = {}
    service_ports: dict[str, list[str]] = {}
    compose_route_project = False
    configured_routes = (
        config.routes[constants.ROUTES_KEY]
        if config.routes is not None else ()
    )
    for route in configured_routes:
        target = route_workload_target(route)
        if target is None or target[0] != project:
            continue
        service_name = target[1]
        alias = route_label_alias(route)
        add_label_group(
            services,
            service_name,
            {
                constants.ROUTE_LABEL_ALIAS_FORMAT.format(
                    alias=alias, part=constants.ROUTE_LABEL_HOST
                ): route[constants.HOSTNAME_KEY],
                constants.ROUTE_LABEL_ALIAS_FORMAT.format(
                    alias=alias, part=constants.ROUTE_LABEL_VIA
                ): emitter_module().route_via_chain(config, route),
                constants.ROUTE_LABEL_ALIAS_FORMAT.format(
                    alias=alias, part=constants.ROUTE_LABEL_NOTE
                ): route_note(route),
            },
        )
        if route["compose"] is not None and route["compose"][constants.PROJECT_KEY] == project:
            compose_route_project = True
    if compose_route_project:
        traefik_document = render_ingress.build_compose_override(config, project)
        for service_name, service_spec in traefik_document["services"].items():
            add_label_group(services, service_name, service_spec["labels"])
    if project == constants.OTTI_SERVER_PROJECT:
        mesh_ip = workload_host(config, project)["addresses"].get(
            constants.MESH_KEY
        )
        if mesh_ip is not None:
            add_label_group(
                services,
                constants.OTTI_SERVER_PROJECT,
                {
                    constants.OTTI_SERVER_MESH_URL_LABEL: (
                        f"http://{mesh_ip}:{constants.OTTI_SERVER_PORT}/"
                    ),
                },
            )
            service_ports[constants.OTTI_SERVER_PROJECT] = [
                f"{mesh_ip}:{constants.OTTI_SERVER_PORT}:{constants.OTTI_SERVER_PORT}"
            ]
    if project == OBSERVABILITY_PROJECT:
        docker_hosts = [
            host for host in config.hosts
            if host["monitoring"] is not None
            and host["monitoring"].get(constants.MONITORING_ALLOY_KEY)
            == constants.ALLOY_DOCKER
        ]
        for service_name, note in (
            ("loki", "logs from the alloy agent on every host"),
            ("prometheus", "metrics from the alloy agent on every host"),
        ):
            if not docker_hosts:
                continue
            labels = services.setdefault(service_name, {})
            for host in docker_hosts:
                alias = f"alloy-{host['id']}"
                labels[
                    ALLOY_DEPENDENCY_KEY_FORMAT.format(
                        host=host["id"], part="target"
                    )
                ] = ALLOY_TARGET_FORMAT.format(host=host["id"])
                labels[
                    ALLOY_DEPENDENCY_KEY_FORMAT.format(
                        host=host["id"], part="note"
                    )
                ] = note
    service_names = sorted(set(services) | set(service_ports))
    if not service_names:
        return None
    override_services = {}
    for service_name in service_names:
        spec: dict[str, object] = {}
        if service_name in services:
            spec["labels"] = services[service_name]
        if service_name in service_ports:
            spec["ports"] = service_ports[service_name]
        override_services[service_name] = spec
    return {"services": override_services}


def render_observability_prometheus(config: render_schema.Config) -> str:
    """Render the clean Prometheus configuration for the observability project."""
    jobs = [
        {
            "job_name": "blackbox",
            "metrics_path": "/probe",
            "scrape_interval": "30s",
            "file_sd_configs": [{"files": ["/etc/prometheus/targets.yml"]}],
            "relabel_configs": [dict(rule) for rule in BLACKBOX_RELABEL_CONFIGS],
        },
        {
            "job_name": "prometheus",
            "static_configs": [{"targets": ["localhost:9090"]}],
        },
        {
            "job_name": "loki",
            "static_configs": [{"targets": ["loki:3100"]}],
        },
        {
            "job_name": "grafana",
            "static_configs": [{"targets": ["grafana:3000"]}],
        },
    ]
    unix_targets = []
    for host in config.hosts:
        monitoring = host["monitoring"]
        if monitoring is None:
            continue
        job_host = monitoring.get(constants.NODE_EXPORTER_JOB_HOST_KEY)
        if job_host is None:
            continue
        ip = require_address(
            host, constants.LAN_KEY, "node_exporter_job_host"
        )
        unix_targets.append({
            "targets": [f"{ip}:9100"],
            "labels": {"host": job_host},
        })
    if unix_targets:
        jobs.append({
            "job_name": "integrations/unix",
            "static_configs": unix_targets,
        })
    for project in sorted(config.workloads):
        workload = config.workloads[project]
        scrape = workload.get("scrape")
        if workload.get("mode", "pipeline") != "pipeline" or scrape is None:
            continue
        scrape_host = workload_host(config, project)
        ip = require_address(
            scrape_host, constants.LAN_KEY, f"{project} workload scrape"
        )
        static_config = {"targets": [f"{ip}:{scrape['port']}"]}
        if scrape["labels"]:
            static_config["labels"] = dict(scrape["labels"])
        jobs.append({
            "job_name": scrape["job"],
            "static_configs": [static_config],
        })
    document = {
        "global": {
            "scrape_interval": "30s",
            "scrape_timeout": "10s",
            "evaluation_interval": "30s",
        },
        "rule_files": ["/etc/prometheus/rules.yml"],
        "scrape_configs": jobs,
    }
    return yaml_document_text(document)


def render_public_alloy(config: render_schema.Config) -> str:
    """Render the edge public.alloy scrape config from its template."""
    template = OBSERVABILITY_TEMPLATE.read_text(encoding=constants.UTF8_ENCODING)
    domain = config.instance.get(constants.PUBLIC_DOMAIN_KEY)
    if domain is None:
        domain = require_zone(config, constants.OUTPUT_AGENT_PUBLIC_ALLOY)
    escaped_domain = domain.replace(".", chr(92) * 2 + ".")
    return template.replace("__ZONE_REGEX__", escaped_domain)


def render_workload_outputs(config: render_schema.Config) -> dict[str, str]:
    """Render every workload and observability-agent output."""
    outputs = {}
    for project in sorted(config.workloads):
        if config.workloads[project]["mode"] != "pipeline":
            continue
        outputs[
            constants.OUTPUT_WORKLOAD_PREFIX + project + "/"
            + constants.OUTPUT_WORKLOAD_ENV_FILENAME
        ] = render_workload_env(config, project)
        override = build_workload_override_dict(config, project)
        if override is not None:
            outputs[
                constants.OUTPUT_WORKLOAD_PREFIX + project + "/"
                + constants.OUTPUT_WORKLOAD_OVERRIDE_FILENAME
            ] = yaml_document_text(override)
    if (
        constants.PUBLIC_DOMAIN_KEY in config.instance
        or constants.ZONE_KEY in config.instance
    ):
        outputs[constants.OUTPUT_AGENT_PUBLIC_ALLOY] = render_public_alloy(
            config
        )
    if OBSERVABILITY_PROJECT in config.workloads:
        outputs[constants.OUTPUT_OBSERVABILITY_PROMETHEUS] = (
            render_observability_prometheus(config)
        )
    return outputs
