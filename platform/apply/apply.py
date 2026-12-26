#!/usr/bin/env python3
"""Deploy homelab workloads and ingress using rendered config bundles."""

from __future__ import annotations

import argparse
import difflib
import json
import os
from pathlib import Path
import posixpath
import re
import shlex
import subprocess
import sys

APPLY_DIRECTORY = Path(__file__).resolve().parent
PLATFORM_DIRECTORY = APPLY_DIRECTORY.parent
RENDER_DIRECTORY = PLATFORM_DIRECTORY / "render"
REPOSITORY_ROOT = PLATFORM_DIRECTORY.parent

for module_directory in (str(APPLY_DIRECTORY), str(RENDER_DIRECTORY)):
    if module_directory not in sys.path:
        sys.path.insert(0, module_directory)

import bundle as bundle_module
import otti_client
import render_constants
import render_emitters
import render_schema
import ssh_transport

DEFAULT_REMOTE_DIR = "/opt/homelab"
DEFAULT_WORKLOAD_WAIT_SECONDS = bundle_module.DEFAULT_WAIT_SECONDS
DEFAULT_PULL_FLAG = "--policy"
DEFAULT_PULL_POLICY = bundle_module.DEFAULT_PULL_POLICY
ENV_FILE_MODE = "0600"
DATA_MODE_PATTERN = re.compile(r"^[0-7]{3,4}$")
STAGE_PREFIX = ssh_transport.STAGE_PREFIX
ROLE_FOR_INGRESS_GROUP = {
    "routing": render_constants.ROLE_INGRESS_ROUTING,
    "edge": render_constants.ROLE_INGRESS_EDGE,
}
AUTHELIA_STATE_DIRECTORY = "/data/homelab-ingress/authelia"
AUTHELIA_CONFIG_PATH = f"{AUTHELIA_STATE_DIRECTORY}/configuration.yml"
AUTHELIA_OWNER = "65532:65532"
AUTHELIA_CHANGED_MARKER = "authelia-config: changed"
AUTHELIA_UNCHANGED_MARKER = "authelia-config: unchanged"
CADDY_ETC_DIRECTORY = "/data/caddy/etc"
CADDY_CONFIG_PATH = f"{CADDY_ETC_DIRECTORY}/Caddyfile"
CADDY_LOCK_PATH = f"{CADDY_ETC_DIRECTORY}/.ingress.lock"
TRAEFIK_DYNAMIC_DIRECTORY = "/data/homelab-ingress/traefik"


class ApplyError(RuntimeError):
    """Deployment target selection or remote apply failure."""


def parse_arguments(argv=None):
    """Parse command-line arguments for the deployment runner."""
    parser = argparse.ArgumentParser(
        description="Render config and deploy homelab workloads and ingress."
    )
    parser.add_argument(
        "--config",
        required=True,
        type=Path,
        help="Instance config directory (instance.yaml, hosts.yaml, ...).",
    )
    parser.add_argument(
        "--project",
        action="extend",
        nargs="+",
        default=[],
        metavar="NAME",
        help="Workload project name to deploy (repeatable).",
    )
    parser.add_argument(
        "--host",
        action="extend",
        nargs="+",
        default=[],
        metavar="HOST",
        help="Limit targets to a host id or alias (repeatable).",
    )
    parser.add_argument(
        "--ingress",
        choices=("routing", "edge", "all"),
        help="Deploy ingress routing, edge or all ingress components.",
    )
    parser.add_argument(
        "--all-workloads",
        action="store_true",
        help="Select every pipeline workload.",
    )
    parser.add_argument(
        "--exclude-project",
        action="extend",
        nargs="+",
        default=[],
        dest="exclude_projects",
        metavar="NAME",
        help="Exclude workload project names from selected targets (repeatable).",
    )
    parser.add_argument(
        "--scope",
        choices=("workloads", "ingress"),
        help="Limit resolved targets to workloads or ingress.",
    )
    parser.add_argument(
        "--remote-dir",
        default=DEFAULT_REMOTE_DIR,
        help=f"Remote bundle root directory (default: {DEFAULT_REMOTE_DIR}).",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--diff",
        action="store_true",
        help="Print unified diffs against the remote bundle without applying.",
    )
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Alias for --diff: show remote changes without applying.",
    )
    pull_group = parser.add_mutually_exclusive_group()
    pull_group.add_argument(
        "--pull",
        action="store_true",
        help="Run docker compose pull before up instead of --policy missing.",
    )
    pull_group.add_argument(
        "--no-pull",
        action="store_true",
        help="Skip docker compose pull.",
    )
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="Force recreate containers on docker compose up.",
    )
    parser.add_argument(
        "--otti-server",
        help="Otti server base URL (default: OTTI_SERVER or roles.otti_server).",
    )
    parser.add_argument(
        "--otti-token-file",
        type=Path,
        help="File containing the Otti write token (default: OTTI_WRITE_TOKEN).",
    )
    parser.add_argument(
        "--otti-actor",
        help="Otti change actor name (default: OTTI_ACTOR or homelab-apply).",
    )
    parser.add_argument(
        "--no-otti",
        action="store_true",
        help="Skip opening and closing an Otti change (no write token needed).",
    )
    parser.add_argument(
        "--close-on-error",
        action="store_true",
        help="Close an open Otti change when apply fails.",
    )
    parser.add_argument(
        "--ssh-key",
        help="SSH private key path overriding the host config.",
    )
    parser.add_argument(
        "--ssh-option",
        action="extend",
        nargs="+",
        default=[],
        metavar="OPT",
        help="Extra ssh -o option (repeatable).",
    )
    parser.add_argument(
        "--sudo",
        action="store_true",
        help="Force sudo docker for non-root remote deploys.",
    )
    parser.add_argument(
        "--include-manual",
        action="store_true",
        help="Allow an explicitly named mode: manual workload to deploy.",
    )
    parser.add_argument(
        "--changed-files-from-stdin",
        action="store_true",
        help="Read changed repository paths, one per line, from stdin.",
    )
    parser.add_argument(
        "--changed-file",
        action="extend",
        nargs="+",
        default=[],
        metavar="PATH",
        help="Map changed repository paths to deploy targets (repeatable).",
    )
    parser.add_argument(
        "--list-targets",
        action="store_true",
        help="Print resolved targets as JSON without touching hosts.",
    )
    return parser.parse_args(argv)


def normalize_changed_path(value):
    """Normalize one changed repository path to a relative POSIX path."""
    path = str(value).strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    repository_prefix = REPOSITORY_ROOT.as_posix().rstrip("/") + "/"
    if path.startswith(repository_prefix):
        path = path[len(repository_prefix):]
    return path


def collect_changed_paths(arguments, stdin_text=None):
    """Return all changed paths from flags and optional stdin."""
    changed = [
        normalize_changed_path(path)
        for path in (arguments.changed_file or [])
    ]
    changed = [path for path in changed if path]
    if arguments.changed_files_from_stdin:
        if stdin_text is None:
            stdin_text = sys.stdin.read()
        for line in stdin_text.splitlines():
            path = normalize_changed_path(line)
            if path:
                changed.append(path)
    return changed


def resolve_host_reference(config, value):
    """Resolve a host id or alias to its config host dictionary."""
    if value in config.hosts_by_id:
        return config.hosts_by_id[value]
    for host in config.hosts:
        if host.get("alias") == value:
            return host
    raise ApplyError(f"unknown host `{value}`")


def pipeline_workload_names(config):
    """Return sorted workload names with mode pipeline."""
    return sorted(
        project
        for project, workload in config.workloads.items()
        if workload.get("mode", "pipeline") == "pipeline"
    )


def ingress_target_map(config):
    """Build target objects for every configured ingress component."""
    if config.routes is None:
        return {}
    targets = {}
    roles = config.instance["roles"]
    for group, components in bundle_module.INGRESS_GROUP_COMPONENTS.items():
        role_key = ROLE_FOR_INGRESS_GROUP[group]
        if role_key not in roles:
            continue
        host_id = roles[role_key]
        host = config.hosts_by_id[host_id]
        for component in components:
            targets[component] = bundle_module.Target(
                kind=bundle_module.INGRESS_KIND,
                name=component,
                host_id=host_id,
                host_alias=host.get("alias"),
                group=group,
                mode="pipeline",
            )
    return targets


def workload_target(config, project):
    """Build one workload target after mode validation."""
    workload = config.workloads[project]
    mode = workload.get("mode", "pipeline")
    host = config.hosts_by_id[workload["host"]]
    return bundle_module.Target(
        kind=bundle_module.WORKLOAD_KIND,
        name=project,
        host_id=host["id"],
        host_alias=host.get("alias"),
        group=None,
        mode=mode,
    )


def overlay_path_prefixes(config, repository_root=None):
    """Return repo-relative prefixes for configured blueprint overlay dirs."""
    root = (
        Path(repository_root).resolve()
        if repository_root is not None else REPOSITORY_ROOT.resolve()
    )
    prefixes = []
    for directory in getattr(config, "blueprint_directories", ()):
        try:
            relative = directory.resolve().relative_to(root).as_posix()
        except ValueError:
            continue
        if relative and relative != ".":
            prefixes.append(relative + "/")
    return tuple(prefixes)


def changed_file_targets(config, changed_paths, repository_root=None):
    """Map changed repository paths to selected target keys."""
    selected = set()
    ingress_map = ingress_target_map(config)
    pipeline = set(pipeline_workload_names(config))
    observability_selected = bundle_module.OBSERVABILITY_PROJECT in pipeline
    overlay_prefixes = overlay_path_prefixes(config, repository_root)

    def add_workload(project):
        if project in pipeline:
            selected.add((bundle_module.WORKLOAD_KIND, project))

    for path in changed_paths:
        if path.startswith("config/workloads/") and path.endswith(".yaml"):
            relative = path[len("config/workloads/"):]
            if "/" not in relative:
                add_workload(relative[:-len(".yaml")])
        elif path.startswith("platform/blueprints/"):
            relative = path[len("platform/blueprints/"):]
            project = relative.split("/", 1)[0]
            if project:
                add_workload(project)
        elif any(path.startswith(prefix) for prefix in overlay_prefixes):
            for prefix in overlay_prefixes:
                if path.startswith(prefix):
                    relative = path[len(prefix):]
                    project = relative.split("/", 1)[0]
                    if project:
                        add_workload(project)
                    break
        elif path == "config/probes.yaml":
            if observability_selected:
                add_workload(bundle_module.OBSERVABILITY_PROJECT)
        elif path == "config/routes.yaml":
            for component in ingress_map:
                selected.add((bundle_module.INGRESS_KIND, component))
            routes_document = config.routes or {}
            for route in routes_document.get(
                render_constants.ROUTES_KEY, []
            ):
                compose = route.get("compose")
                if compose is not None:
                    add_workload(compose.get(render_constants.PROJECT_KEY))
                route_workload = route.get(render_constants.ROUTE_WORKLOAD_KEY)
                if route_workload is not None:
                    add_workload(
                        route_workload.get(render_constants.PROJECT_KEY)
                    )
            if observability_selected:
                add_workload(bundle_module.OBSERVABILITY_PROJECT)
            routing_host = config.instance["roles"].get(
                render_constants.ROLE_INGRESS_ROUTING
            )
            if routing_host is not None:
                for project in pipeline:
                    if config.workloads[project].get("host") == routing_host:
                        add_workload(project)
        elif path in ("config/hosts.yaml", "config/instance.yaml") or (
            path == "platform/render"
            or path.startswith("platform/render/")
        ):
            for project in pipeline:
                selected.add((bundle_module.WORKLOAD_KIND, project))
            for component in ingress_map:
                selected.add((bundle_module.INGRESS_KIND, component))
        elif path.startswith("platform/ingress/traefik/"):
            if "traefik" in ingress_map:
                selected.add((bundle_module.INGRESS_KIND, "traefik"))
        elif path.startswith("platform/ingress/caddy/") or path.startswith(
            "platform/ingress/authelia/"
        ):
            for component in bundle_module.INGRESS_GROUP_COMPONENTS["edge"]:
                if component in ingress_map:
                    selected.add((bundle_module.INGRESS_KIND, component))
    return selected


def target_sort_key(target):
    """Define deterministic target ordering."""
    kind_order = 0 if target.kind == bundle_module.WORKLOAD_KIND else 1
    group_order = {"routing": 0, "edge": 1}.get(target.group, 0)
    component_order = {"traefik": 0, "caddy": 1, "authelia": 2}
    return (
        kind_order,
        group_order,
        component_order.get(target.name, 0),
        target.name,
    )


def resolve_targets(config, arguments, changed_paths):
    """Resolve CLI selections and changed paths into ordered targets."""
    ingress_map = ingress_target_map(config)
    selected = set()
    explicit_selection = False

    if arguments.all_workloads:
        explicit_selection = True
        for project in pipeline_workload_names(config):
            selected.add((bundle_module.WORKLOAD_KIND, project))

    for project in arguments.project or []:
        explicit_selection = True
        if project not in config.workloads:
            raise ApplyError(f"unknown workload `{project}`")
        mode = config.workloads[project].get("mode", "pipeline")
        if mode == "scaffold":
            raise ApplyError(
                f"workload `{project}` has mode scaffold and cannot be applied"
            )
        if mode == "manual" and not arguments.include_manual:
            raise ApplyError(
                f"workload `{project}` has mode manual; pass --include-manual "
                "to deploy it"
            )
        selected.add((bundle_module.WORKLOAD_KIND, project))

    if arguments.ingress:
        explicit_selection = True
        groups = (
            ("routing", "edge")
            if arguments.ingress == "all" else (arguments.ingress,)
        )
        for group in groups:
            for component in bundle_module.INGRESS_GROUP_COMPONENTS[group]:
                if component not in ingress_map:
                    raise ApplyError(
                        "ingress is not configured (add config/routes.yaml "
                        "and ingress roles to deploy ingress)"
                    )
                selected.add((bundle_module.INGRESS_KIND, component))

    if changed_paths:
        explicit_selection = True
        selected |= changed_file_targets(config, changed_paths)

    selected_hosts = None
    if arguments.host:
        selected_hosts = {
            resolve_host_reference(config, value)["id"]
            for value in arguments.host
        }

    if arguments.host and not explicit_selection:
        for project in pipeline_workload_names(config):
            selected.add((bundle_module.WORKLOAD_KIND, project))
        for component in ingress_map:
            selected.add((bundle_module.INGRESS_KIND, component))

    if not explicit_selection and not arguments.host:
        raise ApplyError(
            "no targets selected; pass --project, --all-workloads, --ingress, "
            "--host or --changed-file"
        )

    targets = []
    for kind, name in selected:
        if kind == bundle_module.WORKLOAD_KIND:
            if name not in config.workloads:
                continue
            mode = config.workloads[name].get("mode", "pipeline")
            if mode == "scaffold":
                raise ApplyError(
                    f"workload `{name}` has mode scaffold and cannot be applied"
                )
            if mode == "manual" and not arguments.include_manual:
                raise ApplyError(
                    f"workload `{name}` has mode manual; pass --include-manual "
                    "to deploy it"
                )
            targets.append(workload_target(config, name))
        elif name in ingress_map:
            targets.append(ingress_map[name])

    if arguments.scope == "workloads":
        targets = [
            target for target in targets
            if target.kind == bundle_module.WORKLOAD_KIND
        ]
    elif arguments.scope == "ingress":
        targets = [
            target for target in targets
            if target.kind == bundle_module.INGRESS_KIND
        ]
    if selected_hosts is not None:
        targets = [
            target for target in targets if target.host_id in selected_hosts
        ]
    excluded_projects = set(arguments.exclude_projects or [])
    if excluded_projects:
        targets = [
            target for target in targets
            if not (
                target.kind == bundle_module.WORKLOAD_KIND
                and target.name in excluded_projects
            )
        ]
    targets.sort(key=target_sort_key)
    return targets


def create_transport(host, arguments):
    """Create the SSH transport for one host."""
    return ssh_transport.SshTransport(
        host,
        ssh_key=str(arguments.ssh_key) if arguments.ssh_key else None,
        ssh_options=tuple(arguments.ssh_option or ()),
        force_sudo=bool(arguments.sudo),
    )


def read_otti_token(arguments):
    """Return the Otti write token from file or env, or None."""
    if arguments.otti_token_file is not None:
        path = Path(arguments.otti_token_file).expanduser()
        try:
            token = path.read_text(
                encoding=render_constants.UTF8_ENCODING
            ).strip()
        except OSError as error:
            raise ApplyError(
                f"cannot read Otti token file `{path}`: {error.strerror}"
            ) from None
        if not token:
            raise ApplyError(f"Otti token file `{path}` is empty")
        return token
    token = os.environ.get("OTTI_WRITE_TOKEN", "").strip()
    return token or None


def resolve_otti_server_url(arguments, config):
    """Resolve the Otti URL from flags, env or the ottiserver role host."""
    configured = arguments.otti_server or os.environ.get("OTTI_SERVER", "")
    configured = configured.strip()
    if configured:
        return configured.rstrip("/")
    role_key = render_constants.ROLE_OTTI_SERVER
    host_id = config.instance["roles"][role_key]
    host = config.hosts_by_id[host_id]
    lan_address = host["addresses"].get(render_constants.LAN_KEY)
    if not lan_address:
        raise ApplyError(
            f"cannot derive Otti server URL: role `{role_key}` host "
            f"`{host_id}` has no lan address; pass --otti-server or OTTI_SERVER"
        )
    return (
        f"http://{lan_address}:{render_constants.OTTI_SERVER_PORT}"
    )


def resolve_actor(arguments):
    """Return the Otti change actor name."""
    return (
        arguments.otti_actor
        or os.environ.get("OTTI_ACTOR", "").strip()
        or otti_client.DEFAULT_ACTOR
    )


def git_short_sha():
    """Return the short current git revision, or None when unavailable."""
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPOSITORY_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    value = completed.stdout.strip()
    return value or None


def build_change_intent(targets):
    """Build one concise Otti change intent summarizing the targets."""
    workloads = sorted(
        target.name for target in targets
        if target.kind == bundle_module.WORKLOAD_KIND
    )
    ingress = sorted(
        target.name for target in targets
        if target.kind == bundle_module.INGRESS_KIND
    )
    parts = []
    if workloads:
        parts.append("workloads=" + ",".join(workloads))
    if ingress:
        parts.append("ingress=" + ",".join(ingress))
    intent = "homelab apply " + " ".join(parts)
    revision = git_short_sha()
    if revision:
        intent += f" ({revision})"
    return intent


def remote_directory(arguments, target):
    """Return the remote target directory for one target."""
    return ssh_transport.target_directory(arguments.remote_dir, target)


def compose_script(transport, directory, compose_args, command_parts):
    """Build a remote script running one docker compose command in directory."""
    quoted_args = " ".join(shlex.quote(part) for part in compose_args)
    quoted_command = " ".join(shlex.quote(part) for part in command_parts)
    return (
        f"{ssh_transport.remote_preamble(getattr(transport, 'force_sudo', False))}"
        f"cd {shlex.quote(directory)}\n"
        f"$DOCKER compose {quoted_args} {quoted_command}\n"
    )


def build_data_directory_script(transport, data_entries):
    """Build the remote script creating data directories from service.yaml."""
    lines = [
        ssh_transport.remote_preamble(getattr(transport, "force_sudo", False))
    ]
    for entry in data_entries or []:
        if not isinstance(entry, dict):
            raise ApplyError("service.yaml data entries must be mappings")
        path = entry.get("path")
        if (
            not isinstance(path, str) or not path.startswith("/")
            or path == "/" or ".." in path.split("/")
        ):
            raise ApplyError(
                f"service.yaml data path `{path}` must be an absolute path"
            )
        mode = str(entry.get("mode", bundle_module.DEFAULT_DATA_MODE))
        if not DATA_MODE_PATTERN.fullmatch(mode):
            raise ApplyError(
                f"service.yaml data mode `{mode}` for `{path}` is invalid"
            )
        quoted_path = shlex.quote(path)
        lines.append(f"$PRIV mkdir -p -- {quoted_path}")
        lines.append(f"$PRIV chmod {shlex.quote(mode)} -- {quoted_path}")
        owner = entry.get("owner")
        if owner is not None:
            lines.append(
                f"$PRIV chown {shlex.quote(str(owner))} -- {quoted_path}"
            )
    return "\n".join(lines) + "\n"


def build_hook_script(transport, directory, hook):
    """Build a remote script executing one bundle hook as the deploy user."""
    preamble = ssh_transport.remote_preamble(
        getattr(transport, "force_sudo", False)
    )
    lines = [preamble.rstrip("\n")]
    lines.append(f"cd {shlex.quote(directory)}")
    lines.append(f"sh {shlex.quote(hook)}")
    return "\n".join(lines) + "\n"


def build_traefik_dynamic_script(transport, directory):
    """Sync staged Traefik dynamic files into the live bind-mounted dir."""
    preamble = ssh_transport.remote_preamble(
        getattr(transport, "force_sudo", False)
    )
    quoted_directory = shlex.quote(directory)
    lines = [
        preamble.rstrip("\n"),
        f"dir={quoted_directory}",
        f"target={shlex.quote(TRAEFIK_DYNAMIC_DIRECTORY)}",
        "if $PRIV test -L \"$target\"; then",
        "  echo 'refusing symlink Traefik dynamic directory' >&2",
        "  exit 2",
        "fi",
        "$PRIV mkdir -p -- \"$target\"",
        "if $PRIV test -L \"$target\"; then",
        "  echo 'refusing symlink Traefik dynamic directory' >&2",
        "  exit 2",
        "fi",
        "if $PRIV test -L \"$dir/dynamic\"; then",
        "  echo 'refusing symlink staged dynamic directory' >&2",
        "  exit 2",
        "fi",
        "manifest=/data/homelab-ingress/traefik/.managed-files",
        "if $PRIV test -L \"$manifest\"; then",
        "  echo 'refusing symlink Traefik managed-files manifest' >&2",
        "  exit 2",
        "fi",
        "old_content=",
        "if $PRIV test -f \"$manifest\"; then",
        "  old_content=$($PRIV cat -- \"$manifest\" || true)",
        "fi",
        "new_content=",
        "tmp=",
        "cleanup() {",
        "  if [ -n \"$tmp\" ]; then $PRIV rm -f -- \"$tmp\"; fi",
        "}",
        "trap cleanup EXIT",
        "for source in \"$dir\"/dynamic/*.yaml; do",
        "  if [ ! -e \"$source\" ] && [ ! -L \"$source\" ]; then continue; fi",
        "  if $PRIV test -L \"$source\"; then",
        "    echo 'refusing symlink in staged Traefik dynamic files' >&2",
        "    exit 2",
        "  fi",
        "  name=${source##*/}",
        "  case \"$name\" in",
        "    ''|.*|*[!A-Za-z0-9._-]*)",
        "      echo \"unsafe Traefik dynamic file name: $name\" >&2",
        "      exit 2 ;;",
        "  esac",
        "  if $PRIV test -L \"$target/$name\"; then",
        "    echo \"refusing symlink in Traefik dynamic dir: $name\" >&2",
        "    exit 2",
        "  fi",
        "  tmp=$($PRIV mktemp -- \"$target/.$name.XXXXXX\")",
        "  $PRIV cp -- \"$source\" \"$tmp\"",
        "  $PRIV chmod 0644 -- \"$tmp\"",
        "  $PRIV mv -f -- \"$tmp\" \"$target/$name\"",
        "  tmp=",
        "  new_content=\"${new_content}${name}\n\"",
        "done",
        "if [ -n \"$old_content\" ]; then",
        "  while IFS= read -r rel; do",
        "    [ -n \"$rel\" ] || continue",
        "    case \"$rel\" in",
        "      ''|*/*|.*|*[!A-Za-z0-9._-]*)",
        "        echo \"unsafe managed Traefik file: $rel\" >&2",
        "        exit 2 ;;",
        "    esac",
        "    case \"$rel\" in",
        "      *.yaml) ;;",
        "      *) continue ;;",
        "    esac",
        "    if ! printf '%s' \"$new_content\" | grep -Fqx -- \"$rel\"; then",
        "      if $PRIV test -L \"$target/$rel\"; then",
        "        echo \"refusing symlink in Traefik dynamic dir: $rel\" >&2",
        "        exit 2",
        "      fi",
        "      $PRIV rm -f -- \"$target/$rel\"",
        "    fi",
        "  done <<EOF",
        "$old_content",
        "EOF",
        "fi",
        "tmp=$($PRIV mktemp -- \"$target/.managed-files.XXXXXX\")",
        "printf '%s' \"$new_content\" | "
        "$PRIV sh -c 'cat > \"$1\"' _ \"$tmp\"",
        "$PRIV chmod 0644 -- \"$tmp\"",
        "$PRIV mv -f -- \"$tmp\" \"$manifest\"",
        "tmp=",
    ]
    return "\n".join(lines) + "\n"


def build_authelia_config_script(transport, directory):
    """Render Authelia's configuration with the host OIDC signing key."""
    preamble = ssh_transport.remote_preamble(
        getattr(transport, "force_sudo", False)
    )
    return (
        f"{preamble}"
        f"cd {shlex.quote(directory)}\n"
        f"state={shlex.quote(AUTHELIA_CONFIG_PATH)}\n"
        "old_hash=\n"
        "had_config=0\n"
        "if $PRIV test -L \"$state\"; then\n"
        "  echo 'refusing symlink Authelia configuration' >&2\n"
        "  exit 2\n"
        "fi\n"
        "if $PRIV test -e \"$state\"; then\n"
        "  had_config=1\n"
        "  old_hash=$($PRIV sha256sum -- \"$state\" | awk '{print $1}')\n"
        "fi\n"
        f"$PRIV mkdir -p -- {shlex.quote(AUTHELIA_STATE_DIRECTORY)}\n"
        "$PRIV env AUTHELIA_RENDER_ONLY=1 ./deploy.sh\n"
        f"$PRIV chown {AUTHELIA_OWNER} -- \"$state\"\n"
        "$PRIV chmod 0600 -- \"$state\"\n"
        "new_hash=$($PRIV sha256sum -- \"$state\" | awk '{print $1}')\n"
        "if [ \"$had_config\" -eq 0 ] || [ \"$old_hash\" != \"$new_hash\" ]; then\n"
        f"  printf '%s\\n' {shlex.quote(AUTHELIA_CHANGED_MARKER)}\n"
        "else\n"
        f"  printf '%s\\n' {shlex.quote(AUTHELIA_UNCHANGED_MARKER)}\n"
        "fi\n"
    )


def authelia_render_changed(stdout):
    """Return whether the Authelia render script reported a change."""
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if line == AUTHELIA_CHANGED_MARKER or line == "changed":
            return True
    return False


def build_caddyfile_install_script(transport, directory):
    """Validate the staged Caddyfile and install it on first deploy."""
    preamble = ssh_transport.remote_preamble(
        getattr(transport, "force_sudo", False)
    )
    inner = r'''set -eu
etc=$1
dir=$2
cd "$dir"
umask 022
candidate=$(mktemp -- "$etc/.ingress.XXXXXX")
cleanup() {
  if [ -n "${candidate:-}" ]; then $PRIV rm -f -- "$candidate"; fi
}
trap cleanup EXIT
$PRIV cp -- Caddyfile "$candidate"
$PRIV chmod 0644 -- "$candidate"
image=$($DOCKER inspect caddy --format '{{.Image}}' 2>/dev/null || true)
if [ -z "$image" ] && [ -f .env ]; then
  image=$(sed -n 's/^CADDY_IMAGE=//p' .env 2>/dev/null | head -n 1 | tr -d '\r')
  image=$(printf '%s' "$image" | tr -d '"\047')
fi
if [ -z "$image" ]; then
  image=caddy:latest
fi
$DOCKER run --rm --network host --entrypoint caddy -v "$etc:/etc/caddy:ro" "$image" validate --config "/etc/caddy/${candidate##*/}" --adapter caddyfile >&2
if [ ! -e "$etc/Caddyfile" ]; then
  $PRIV mv -f -- "$candidate" "$etc/Caddyfile"
  $PRIV chmod 0644 -- "$etc/Caddyfile"
  candidate=""
fi'''
    lines = [
        preamble.rstrip("\n"),
        f"dir={shlex.quote(directory)}",
        f"etc={shlex.quote(CADDY_ETC_DIRECTORY)}",
        f"lock={shlex.quote(CADDY_LOCK_PATH)}",
        "if $PRIV test -L \"$etc\"; then",
        "  echo 'refusing symlink Caddy config directory' >&2",
        "  exit 2",
        "fi",
        "if $PRIV test -L \"$dir/Caddyfile\"; then",
        "  echo 'refusing symlink staged Caddyfile' >&2",
        "  exit 2",
        "fi",
        "if $PRIV test -L \"$etc/Caddyfile\"; then",
        "  echo 'refusing symlink live Caddyfile' >&2",
        "  exit 2",
        "fi",
        "if [ ! -f \"$dir/Caddyfile\" ]; then",
        "  echo 'bundle is missing Caddyfile' >&2",
        "  exit 2",
        "fi",
        "$PRIV mkdir -p -- \"$etc\"",
        "if $PRIV test -L \"$etc\"; then",
        "  echo 'refusing symlink Caddy config directory' >&2",
        "  exit 2",
        "fi",
        "$PRIV env DOCKER=\"$DOCKER\" PRIV=\"$PRIV\" flock \"$lock\" sh -s -- \"$etc\" \"$dir\" <<'CADDY_LOCK'",
        inner,
        "CADDY_LOCK",
    ]
    return "\n".join(lines) + "\n"


def build_caddyfile_reload_script(transport, directory):
    """Validate, reload Caddy and atomically replace Caddyfile when changed."""
    preamble = ssh_transport.remote_preamble(
        getattr(transport, "force_sudo", False)
    )
    inner = r'''set -eu
etc=$1
dir=$2
cd "$dir"
if [ -f "$etc/Caddyfile" ] && cmp -s -- "$etc/Caddyfile" "$dir/Caddyfile"; then
  exit 0
fi
umask 022
candidate=$(mktemp -- "$etc/.ingress.XXXXXX")
cleanup() {
  if [ -n "${candidate:-}" ]; then $PRIV rm -f -- "$candidate"; fi
}
trap cleanup EXIT
$PRIV cp -- "$dir/Caddyfile" "$candidate"
$PRIV chmod 0644 -- "$candidate"
image=$($DOCKER inspect caddy --format '{{.Image}}' 2>/dev/null || true)
if [ -z "$image" ] && [ -f .env ]; then
  image=$(sed -n 's/^CADDY_IMAGE=//p' .env 2>/dev/null | head -n 1 | tr -d '\r')
  image=$(printf '%s' "$image" | tr -d '"\047')
fi
if [ -z "$image" ]; then
  image=caddy:latest
fi
$DOCKER run --rm --network host --entrypoint caddy -v "$etc:/etc/caddy:ro" "$image" validate --config "/etc/caddy/${candidate##*/}" --adapter caddyfile >&2
$DOCKER exec caddy caddy reload --config "/etc/caddy/${candidate##*/}" --adapter caddyfile
$PRIV mv -f -- "$candidate" "$etc/Caddyfile"
$PRIV chmod 0644 -- "$etc/Caddyfile"
candidate=""'''
    lines = [
        preamble.rstrip("\n"),
        f"dir={shlex.quote(directory)}",
        f"etc={shlex.quote(CADDY_ETC_DIRECTORY)}",
        f"lock={shlex.quote(CADDY_LOCK_PATH)}",
        "if $PRIV test -L \"$etc\" || $PRIV test -L \"$dir/Caddyfile\" || $PRIV test -L \"$etc/Caddyfile\"; then",
        "  echo 'refusing symlink Caddy config path' >&2",
        "  exit 2",
        "fi",
        "if [ ! -f \"$dir/Caddyfile\" ]; then",
        "  echo 'bundle is missing Caddyfile' >&2",
        "  exit 2",
        "fi",
        "$PRIV env DOCKER=\"$DOCKER\" PRIV=\"$PRIV\" flock \"$lock\" sh -s -- \"$etc\" \"$dir\" <<'CADDY_RELOAD'",
        inner,
        "CADDY_RELOAD",
    ]
    return "\n".join(lines) + "\n"


def compose_wait_seconds(bundle):
    """Return the service.yaml wait timeout in seconds."""
    value = bundle.service.get("wait", DEFAULT_WORKLOAD_WAIT_SECONDS)
    if isinstance(value, bool):
        raise ApplyError(
            f"target `{bundle.target.name}` service.yaml wait must be an integer"
        )
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        raise ApplyError(
            f"target `{bundle.target.name}` service.yaml wait must be an integer"
        ) from None
    if seconds <= 0:
        raise ApplyError(
            f"target `{bundle.target.name}` service.yaml wait must be positive"
        )
    return seconds


def should_pull(arguments, bundle):
    """Return whether pull should run and whether a full pull was requested."""
    if arguments.no_pull:
        return False, False
    if arguments.pull:
        return True, True
    pull_setting = bundle.service.get("pull")
    if isinstance(pull_setting, str) and pull_setting.strip().lower() == "never":
        return False, False
    return True, False


def parse_compose_ps_entries(output):
    """Parse docker compose ps JSON array or NDJSON output into entries."""
    text = (output or "").strip()
    if not text:
        raise ApplyError("docker compose ps returned no output")
    entries = []
    try:
        document = json.loads(text)
    except ValueError:
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError as error:
                raise ApplyError(
                    f"cannot parse docker compose ps JSON: {error}"
                ) from None
            entries.append(entry)
    else:
        if isinstance(document, list):
            entries = document
        elif isinstance(document, dict):
            entries = [document]
        else:
            raise ApplyError("docker compose ps JSON must be an object or array")
    if not entries:
        raise ApplyError("docker compose ps reported no containers")
    return entries


def verify_compose_health(output):
    """Verify every Compose container is running and healthy when checked."""
    for entry in parse_compose_ps_entries(output):
        if not isinstance(entry, dict):
            raise ApplyError("docker compose ps entry must be a JSON object")
        name = entry.get("Name") or entry.get("Service") or "container"
        state = str(entry.get("State") or "").strip().lower()
        status = str(entry.get("Status") or "")
        status_lower = status.lower()
        if state:
            if state != "running":
                raise ApplyError(
                    f"container `{name}` is not running (state `{state}`)"
                )
        elif (
            not status_lower.startswith("up")
            or "unhealthy" in status_lower
            or "exited" in status_lower
        ):
            raise ApplyError(
                f"container `{name}` is not running (status `{status}`)"
            )
        health = entry.get("Health")
        health_value = (
            str(health).strip().lower() if health is not None else ""
        )
        if health_value and health_value not in ("healthy", "none"):
            raise ApplyError(
                f"container `{name}` is not healthy (health `{health_value}`)"
            )
        if "(unhealthy)" in status_lower or "(health: starting)" in status_lower:
            raise ApplyError(
                f"container `{name}` is not healthy (status `{status}`)"
            )


def build_required_paths_script(transport, bundle):
    """Build a remote script checking service.yaml required host paths."""
    require = bundle.service.get("require")
    if require is None:
        return None
    if not isinstance(require, dict):
        raise ApplyError(
            f"target `{bundle.target.name}` service.yaml require must be a mapping"
        )
    paths = require.get("paths") or []
    if not isinstance(paths, list):
        raise ApplyError(
            f"target `{bundle.target.name}` service.yaml require.paths "
            "must be a list"
        )
    if not paths:
        return None
    lines = [
        ssh_transport.remote_preamble(getattr(transport, "force_sudo", False))
    ]
    for path in paths:
        if (
            not isinstance(path, str) or not path.startswith("/")
            or path == "/" or ".." in path.split("/")
        ):
            raise ApplyError(
                f"service.yaml required path `{path}` must be absolute"
            )
        quoted = shlex.quote(path)
        lines.append(
            f"if ! $PRIV test -e {quoted}; then\n"
            f"  echo {shlex.quote('required host path is missing: ' + path)}"
            " >&2\n"
            "  exit 2\n"
            "fi"
        )
    return "\n".join(lines) + "\n"


def build_require_script(transport, bundle):
    """Backward-compatible alias for the required-path check script."""
    return build_required_paths_script(transport, bundle)


def apply_target(transport, arguments, bundle, config=None):
    """Stage, configure, start and verify one target on its host."""
    target = bundle.target
    directory = remote_directory(arguments, target)
    transport.force_sudo = bool(
        arguments.sudo or bundle.service.get("sudo")
    )

    # 1. Check required host paths, then stage managed bundle files and clean
    #    up stale managed files.
    require_script = build_required_paths_script(transport, bundle)
    if require_script is not None:
        transport.run_script(require_script)
    transport.stage_bundle(arguments.remote_dir, target, bundle)

    # 2. Create data directories declared in service.yaml.
    data_entries = bundle.service.get("data") or []
    if data_entries:
        transport.run_script(build_data_directory_script(transport, data_entries))

    # 3. Merge rendered env with the host-only env file and validate keys.
    required_keys = bundle.env_keys()
    host_env_path = bundle.host_env_path()
    host_env_text = None
    if host_env_path is not None:
        host_env_text = transport.read_remote_file(host_env_path)
    rendered_env_text = bundle.env_rendered_text()
    if (
        rendered_env_text is not None
        or host_env_text is not None
        or required_keys
    ):
        merged_env = bundle_module.merge_env(
            rendered_env_text or "", host_env_text or ""
        )
        host_redactions = [
            value
            for value in ssh_transport._env_redact_values(
                host_env_text or "", all_values=True
            )
            if len(value) >= 4
        ]
        if hasattr(transport, "add_redactions"):
            transport.add_redactions(host_redactions)
            transport.add_redactions(
                ssh_transport._env_redact_values(merged_env, all_values=False)
            )
        if required_keys:
            bundle_module.validate_env_keys(merged_env, required_keys)
        transport.write_remote_file(
            posixpath.join(directory, bundle_module.ENV_FILENAME),
            merged_env,
            mode=ENV_FILE_MODE,
        )

    # 4. Component config rendering and pre-deploy hooks.
    force_recreate = bool(arguments.recreate)
    if target.kind == bundle_module.INGRESS_KIND and target.name == "traefik":
        transport.run_script(build_traefik_dynamic_script(transport, directory))
    if target.kind == bundle_module.INGRESS_KIND and target.name == "caddy":
        transport.run_script(build_caddyfile_install_script(transport, directory))
    if target.kind == bundle_module.INGRESS_KIND and target.name == "authelia":
        transport.run_script(
            build_authelia_config_script(transport, directory)
        )
        # Authelia does not hot-reload bind-mounted configuration.yml; always
        # recreate on deploy so retries after a post-render failure never leave
        # stale config running (matches platform/ingress/authelia/deploy.sh).
        force_recreate = True
    pre_hook = bundle_module.hook_path(bundle, "pre")
    if pre_hook is not None:
        transport.run_script(
            build_hook_script(transport, directory, pre_hook)
        )

    # 5. Determine Compose arguments.
    compose_file = bundle_module.select_compose_file(bundle)
    compose_args = ["-f", compose_file]
    if bundle_module.COMPOSE_OVERRIDE_FILENAME in bundle.files:
        compose_args.extend(["-f", bundle_module.COMPOSE_OVERRIDE_FILENAME])

    # 6. Validate the rendered Compose definition before touching containers.
    transport.run_script(
        compose_script(transport, directory, compose_args, ["config", "--quiet"])
    )

    # 7. Pull according to service.yaml and CLI flags.
    pull, full_pull = should_pull(arguments, bundle)
    if pull:
        if full_pull:
            pull_parts = ["pull"]
        else:
            pull_parts = ["pull", DEFAULT_PULL_FLAG, DEFAULT_PULL_POLICY]
        transport.run_script(
            compose_script(transport, directory, compose_args, pull_parts)
        )

    # 8. Start containers and wait for Compose health.
    wait_seconds = compose_wait_seconds(bundle)
    up_parts = [
        "up", "-d", "--wait",
        "--wait-timeout", str(wait_seconds),
        "--remove-orphans",
    ]
    if force_recreate:
        up_parts.append("--force-recreate")
    transport.run_script(
        compose_script(transport, directory, compose_args, up_parts)
    )
    if target.kind == bundle_module.INGRESS_KIND and target.name == "caddy":
        transport.run_script(build_caddyfile_reload_script(transport, directory))

    # 9. Run the post-deploy hook when present.
    post_hook = bundle_module.hook_path(bundle, "post")
    if post_hook is not None:
        transport.run_script(
            build_hook_script(transport, directory, post_hook)
        )

    # 10. Verify every reported container is running and healthy.
    result = transport.run_script(
        compose_script(
            transport, directory, compose_args, ["ps", "--format", "json"]
        )
    )
    verify_compose_health(result.stdout)


def decode_text_lines(data):
    """Decode file bytes for diffing."""
    return data.decode("utf-8", errors="replace").splitlines(True)


def unified_file_diff(path, old_data, new_data):
    """Return a unified diff for one added, removed or modified file."""
    if old_data is None and new_data is None:
        return ""
    if old_data is not None and new_data is not None and old_data == new_data:
        return ""
    fromfile = "/dev/null" if old_data is None else f"a/{path}"
    tofile = "/dev/null" if new_data is None else f"b/{path}"
    if (
        (old_data is not None and b"\0" in old_data)
        or (new_data is not None and b"\0" in new_data)
    ):
        return f"Binary files {fromfile} and {tofile} differ\n"
    old_lines = [] if old_data is None else decode_text_lines(old_data)
    new_lines = [] if new_data is None else decode_text_lines(new_data)
    return "".join(difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=fromfile,
        tofile=tofile,
        lineterm="\n",
    ))


def old_files_for_diff(current_files, new_paths=None):
    """Select the previously managed files to compare, excluding host secrets."""
    current = dict(current_files or {})
    manifest_data = current.pop(bundle_module.MANAGED_MANIFEST_FILENAME, None)
    current.pop(bundle_module.ENV_FILENAME, None)
    for path in list(current):
        if path.startswith(STAGE_PREFIX):
            current.pop(path, None)
    if manifest_data is None:
        if new_paths is None:
            return current
        return {
            path: data for path, data in current.items()
            if path in new_paths
        }
    manifest_text = manifest_data.decode("utf-8", errors="replace")
    old_files = {}
    for raw_line in manifest_text.splitlines():
        path = raw_line.strip()
        if not path:
            continue
        if path in current:
            old_files[path] = current[path]
    return old_files


def diff_target(transport, arguments, bundle):
    """Return (header, diff text, changed) for one target."""
    target = bundle.target
    directory = remote_directory(arguments, target)
    current = transport.read_current_files(arguments.remote_dir, target)
    old_files = old_files_for_diff(current, new_paths=set(bundle.files))
    new_files = bundle.files
    pieces = []
    for path in sorted(set(old_files) | set(new_files)):
        piece = unified_file_diff(path, old_files.get(path), new_files.get(path))
        if piece:
            pieces.append(piece)
    location = f"{target.label} on {target.host_id}:{directory}"
    changed = bool(pieces)
    if changed:
        return f"=== {location}\n", "".join(pieces), True
    return f"ok: {location} (no changes)\n", "", False


def run_diff(arguments, config, targets, transport_factory, outputs=None):
    """Print unified diffs against remote bundles without modifying hosts."""
    if outputs is None:
        outputs = render_emitters.render_all(config)
    bundles = [
        bundle_module.build_bundle(config, target, outputs=outputs)
        for target in targets
    ]
    transports = {}

    def transport_for(host_id):
        if host_id not in transports:
            transports[host_id] = transport_factory(
                config.hosts_by_id[host_id]
            )
        return transports[host_id]

    for bundle in bundles:
        target = bundle.target
        try:
            header, diffs, _ = diff_target(
                transport_for(target.host_id), arguments, bundle
            )
        except Exception as error:
            if isinstance(error, ApplyError):
                raise
            raise ApplyError(
                f"diff failed for {target.label}: {error}"
            ) from error
        sys.stdout.write(header)
        sys.stdout.write(diffs)
        sys.stdout.flush()


def run_apply(
    arguments, config, targets, transport_factory, otti_client_factory=None,
    outputs=None,
):
    """Open one Otti change, apply all targets and close on success."""
    if outputs is None:
        outputs = render_emitters.render_all(config)
    bundles = [
        bundle_module.build_bundle(config, target, outputs=outputs)
        for target in targets
    ]

    token = None
    if not arguments.no_otti:
        token = read_otti_token(arguments)
        if not token:
            raise ApplyError(
                "Otti write token is required: pass --otti-token-file, set "
                "OTTI_WRITE_TOKEN, or pass --no-otti"
            )

    client = None
    change_id = None
    if not arguments.no_otti:
        server_url = resolve_otti_server_url(arguments, config)
        client_factory = otti_client_factory or otti_client.OttiClient
        client = client_factory(server_url, token)
        change_id = client.open_change(
            intent=build_change_intent(targets),
            actor=resolve_actor(arguments),
            touches=sorted({target.host_id for target in targets}),
        )
        print(f"otti: opened change {change_id}")

    transports = {}

    def transport_for(host_id):
        if host_id not in transports:
            transports[host_id] = transport_factory(
                config.hosts_by_id[host_id]
            )
        return transports[host_id]

    closed = False
    try:
        for bundle in bundles:
            target = bundle.target
            try:
                apply_target(
                    transport_for(target.host_id), arguments, bundle, config
                )
            except Exception as error:
                if isinstance(error, ApplyError):
                    raise
                raise ApplyError(
                    f"apply failed for {target.label}: {error}"
                ) from error
        if change_id is not None:
            client.close_change(change_id)
            closed = True
            print(f"otti: closed change {change_id}")
        return 0
    except Exception:
        if change_id is not None and not closed:
            if arguments.close_on_error:
                try:
                    client.close_change(change_id)
                    print(
                        f"otti: closed change {change_id} after failure",
                        file=sys.stderr,
                    )
                except Exception as close_error:
                    print(
                        f"OTTI change {change_id} left open after failure; "
                        f"inspect host and close with otti change close "
                        f"{change_id} (close failed: {close_error})",
                        file=sys.stderr,
                    )
            else:
                print(
                    f"OTTI change {change_id} left open after failure; "
                    f"inspect host and close with otti change close "
                    f"{change_id}",
                    file=sys.stderr,
                )
        raise


def main(
    argv=None, *, transport_factory=None, otti_client_factory=None,
    outputs=None, stdin_text=None,
):
    """Run the deployment CLI and return a process exit code."""
    arguments = parse_arguments(argv)
    try:
        config = render_schema.load_config(arguments.config)
        changed_paths = collect_changed_paths(
            arguments, stdin_text=stdin_text
        )
        targets = resolve_targets(config, arguments, changed_paths)
        if arguments.list_targets:
            print(json.dumps(
                [target.to_dict() for target in targets],
                indent=render_constants.JSON_INDENT,
                ensure_ascii=False,
            ))
            return 0
        if not targets:
            print("ok: no targets")
            return 0
        factory = transport_factory or (
            lambda host: create_transport(host, arguments)
        )
        if arguments.diff or arguments.dry_run:
            run_diff(
                arguments, config, targets, factory, outputs=outputs
            )
        else:
            run_apply(
                arguments,
                config,
                targets,
                factory,
                otti_client_factory=otti_client_factory,
                outputs=outputs,
            )
        return 0
    except (
        render_schema.ConfigError,
        bundle_module.BundleError,
        bundle_module.EnvError,
        otti_client.OttiError,
        ssh_transport.TransportError,
        ApplyError,
    ) as error:
        print(f"{render_constants.ERROR_PREFIX} {error}", file=sys.stderr)
        return 1
    except Exception as error:
        print(f"{render_constants.ERROR_PREFIX} {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
