"""Build deterministic deployment bundles from blueprints and rendered outputs."""

from __future__ import annotations

from dataclasses import dataclass, field
import io
import os
from pathlib import Path
import re
import sys
import tarfile

import yaml

APPLY_DIRECTORY = Path(__file__).resolve().parent
PLATFORM_DIRECTORY = APPLY_DIRECTORY.parent
REPOSITORY_ROOT = PLATFORM_DIRECTORY.parent
RENDER_DIRECTORY = PLATFORM_DIRECTORY / "render"

for module_directory in (str(APPLY_DIRECTORY), str(RENDER_DIRECTORY)):
    if module_directory not in sys.path:
        sys.path.insert(0, module_directory)

import render_constants as render_constants
import render_emitters
import render_workloads
import render_schema

BLUEPRINT_DIRECTORY = PLATFORM_DIRECTORY / "blueprints"
INGRESS_DIRECTORY = PLATFORM_DIRECTORY / "ingress"

WORKLOAD_KIND = "workload"
INGRESS_KIND = "ingress"
WORKLOAD_REMOTE_KIND = "workloads"
INGRESS_REMOTE_KIND = "ingress"
INGRESS_COMPONENTS = ("traefik", "caddy", "authelia")
INGRESS_GROUP_COMPONENTS = {
    "routing": ("traefik",),
    "edge": ("caddy", "authelia"),
}
OBSERVABILITY_PROJECT = "observability"

ENV_FILENAME = ".env"
ENV_RENDERED_FILENAME = ".env.rendered"
COMPOSE_OVERRIDE_FILENAME = "compose.override.yaml"
MANAGED_MANIFEST_FILENAME = ".managed-files"
MANAGED_MANIFEST_STAGE_NAME = ".managed-files.new"
DEFAULT_DATA_MODE = "0755"
DEFAULT_WAIT_SECONDS = 120
DEFAULT_PULL_POLICY = "missing"
DEFAULT_COMPOSE_FILENAMES = ("compose.yaml", "docker-compose.yml")

SOURCE_EXECUTABLE_MODE = 0o755
SOURCE_FILE_MODE = 0o644
RENDERED_FILE_MODE = 0o644
ENV_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class BundleError(ValueError):
    """Invalid or missing deployment bundle input."""


class EnvError(ValueError):
    """Invalid environment file content or missing required key."""


@dataclass(frozen=True)
class Target:
    """One deployable workload or ingress component."""

    kind: str
    name: str
    host_id: str
    host_alias: str = None
    group: str = None
    mode: str = "pipeline"

    @property
    def label(self):
        """Return a short human-readable target label."""
        return f"{self.kind}:{self.name}"

    @property
    def remote_directory(self):
        """Return the path under --remote-dir for this target."""
        if self.kind == WORKLOAD_KIND:
            return f"{WORKLOAD_REMOTE_KIND}/{self.name}"
        return f"{INGRESS_REMOTE_KIND}/{self.name}"

    def to_dict(self):
        """Return a JSON-serializable description for --list-targets."""
        return {
            "kind": self.kind,
            "name": self.name,
            "group": self.group,
            "host": self.host_id,
            "host_alias": self.host_alias,
            "mode": self.mode,
            "remote_directory": self.remote_directory,
        }


@dataclass
class Bundle:
    """Files and manifest for one target's deployment directory."""

    target: Target
    service: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)
    modes: dict = field(default_factory=dict)

    def add_file(self, relative_path, data, mode=RENDERED_FILE_MODE):
        """Add one regular file, rejecting unsafe or duplicate paths."""
        path = validate_relative_path(relative_path)
        if path in self.files:
            raise BundleError(
                f"target `{self.target.name}` has duplicate bundle path `{path}`"
            )
        if isinstance(data, str):
            data = data.encode(render_constants.UTF8_ENCODING)
        if not isinstance(data, bytes):
            raise BundleError(
                f"bundle path `{path}` must be bytes or text, "
                f"not {type(data).__name__}"
            )
        self.files[path] = data
        self.modes[path] = int(mode) & 0o777

    def managed_paths(self):
        """Return the sorted list of files managed by the deployer."""
        return sorted(self.files)

    def manifest_text(self):
        """Return the sorted newline-separated managed file manifest."""
        paths = self.managed_paths()
        if not paths:
            return ""
        return "".join(path + "\n" for path in paths)

    def env_rendered_text(self):
        """Return rendered .env text, or None when no rendered env exists."""
        if ENV_RENDERED_FILENAME not in self.files:
            return None
        return self.files[ENV_RENDERED_FILENAME].decode(
            render_constants.UTF8_ENCODING
        )

    def host_env_path(self):
        """Return the optional host-only env file path for this target."""
        if self.target.kind == WORKLOAD_KIND:
            return f"/data/{self.target.name}/{ENV_FILENAME}"
        if self.target.kind == INGRESS_KIND and self.target.name == "caddy":
            return f"/data/caddy/{ENV_FILENAME}"
        return None

    def env_keys(self):
        """Return the required env key names declared by service.yaml."""
        keys = self.service.get("env_keys") or []
        if not isinstance(keys, list) or not all(
            isinstance(key, str) and key for key in keys
        ):
            raise BundleError(
                f"target `{self.target.name}` service.yaml env_keys "
                "must be a list of strings"
            )
        return list(keys)

    def to_tar_bytes(self):
        """Return a deterministic tar archive including the new manifest."""
        entries = [
            (path, data, self.modes.get(path, RENDERED_FILE_MODE))
            for path, data in self.files.items()
        ]
        entries.append((
            MANAGED_MANIFEST_STAGE_NAME,
            self.manifest_text().encode(render_constants.UTF8_ENCODING),
            RENDERED_FILE_MODE,
        ))
        entries.sort(key=lambda entry: entry[0])
        buffer = io.BytesIO()
        with tarfile.open(
            fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT
        ) as archive:
            for path, data, mode in entries:
                info = tarfile.TarInfo(name=path)
                info.size = len(data)
                info.mtime = 0
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                info.mode = mode
                info.type = tarfile.REGTYPE
                archive.addfile(info, io.BytesIO(data))
        return buffer.getvalue()


def validate_relative_path(relative_path):
    """Return a safe relative POSIX path or raise BundleError."""
    if not isinstance(relative_path, str) or not relative_path:
        raise BundleError("bundle path must be a non-empty string")
    if "\n" in relative_path or "\r" in relative_path:
        raise BundleError(f"bundle path contains a line break: {relative_path!r}")
    if relative_path.startswith("/") or "\\" in relative_path:
        raise BundleError(f"unsafe bundle path `{relative_path}`")
    parts = relative_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise BundleError(f"unsafe bundle path `{relative_path}`")
    return relative_path


def source_file_mode(path):
    """Return a normalized mode preserving only the executable bit."""
    if os.stat(path).st_mode & 0o111:
        return SOURCE_EXECUTABLE_MODE
    return SOURCE_FILE_MODE


def add_source_directory(bundle, directory):
    """Add every regular file under one blueprint or ingress directory."""
    directory = Path(directory)
    if not directory.is_dir():
        raise BundleError(
            f"target `{bundle.target.name}` has no source directory "
            f"`{directory}`"
        )
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise BundleError(
                f"target `{bundle.target.name}` source contains a symlink "
                f"`{path}`"
            )
        if path.is_dir():
            continue
        if not path.is_file():
            raise BundleError(
                f"target `{bundle.target.name}` source contains a non-file "
                f"`{path}`"
            )
        relative = path.relative_to(directory).as_posix()
        bundle.add_file(relative, path.read_bytes(), source_file_mode(path))


def load_service_document(directory):
    """Load a blueprint service.yaml document, defaulting to an empty dict."""
    path = Path(directory) / "service.yaml"
    if not path.is_file():
        return {}
    try:
        document = yaml.safe_load(
            path.read_text(encoding=render_constants.UTF8_ENCODING)
        )
    except (OSError, yaml.YAMLError) as error:
        raise BundleError(f"{path}: cannot read service manifest: {error}") from error
    if document is None:
        return {}
    if not isinstance(document, dict):
        raise BundleError(f"{path}: service manifest must be a mapping")
    return document


def add_rendered_file(bundle, outputs, source_key, destination, required=False):
    """Copy one rendered output text into the bundle when it exists."""
    if source_key not in outputs:
        if required:
            raise BundleError(
                f"renderer did not emit `{source_key}` for "
                f"target `{bundle.target.name}`"
            )
        return False
    bundle.add_file(destination, outputs[source_key], RENDERED_FILE_MODE)
    return True


def build_workload_bundle(config, target, outputs, platform_directory):
    """Assemble one workload's blueprint files and rendered artifacts."""
    project = target.name
    if project not in config.workloads:
        raise BundleError(f"unknown workload `{project}`")
    blueprint = render_schema.blueprint_directory(
        config, project, platform_directory
    )
    if blueprint is None:
        raise BundleError(
            f"target `{target.name}` has no source directory "
            f"`{Path(platform_directory) / 'blueprints' / project}`"
        )
    service = load_service_document(blueprint)
    bundle = Bundle(target=target, service=service)
    add_source_directory(bundle, blueprint)

    env_key = f"{render_constants.OUTPUT_WORKLOAD_PREFIX}{project}/" \
        f"{render_constants.OUTPUT_WORKLOAD_ENV_FILENAME}"
    if env_key in outputs:
        add_rendered_file(
            bundle, outputs, env_key, ENV_RENDERED_FILENAME, required=True
        )
    elif config.workloads[project].get("mode", "pipeline") == "pipeline":
        raise BundleError(
            f"renderer did not emit `{env_key}` for workload `{project}`"
        )
    else:
        try:
            rendered_env = render_workloads.render_workload_env(config, project)
        except render_schema.ConfigError as error:
            raise BundleError(
                f"cannot render env for workload `{project}`: {error}"
            ) from error
        bundle.add_file(ENV_RENDERED_FILENAME, rendered_env, RENDERED_FILE_MODE)

    override_key = (
        f"{render_constants.OUTPUT_WORKLOAD_PREFIX}{project}/"
        f"{render_constants.OUTPUT_WORKLOAD_OVERRIDE_FILENAME}"
    )
    add_rendered_file(bundle, outputs, override_key, COMPOSE_OVERRIDE_FILENAME)

    if project == OBSERVABILITY_PROJECT:
        add_rendered_file(
            bundle,
            outputs,
            render_constants.OUTPUT_OBSERVABILITY_PROMETHEUS,
            "prometheus/prometheus.yml",
            required=True,
        )
        add_rendered_file(
            bundle,
            outputs,
            render_constants.OUTPUT_TARGETS_YML,
            "prometheus/targets.yml",
            required=True,
        )
    return bundle


def build_ingress_bundle(target, outputs, platform_directory):
    """Assemble one ingress component's source files and rendered files."""
    component = target.name
    if component not in INGRESS_COMPONENTS:
        raise BundleError(f"unknown ingress component `{component}`")
    source = Path(platform_directory) / "ingress" / component
    bundle = Bundle(target=target, service={})
    add_source_directory(bundle, source)

    if component == "traefik":
        add_rendered_file(
            bundle,
            outputs,
            render_constants.OUTPUT_TRAEFIK_ENV,
            ENV_RENDERED_FILENAME,
            required=True,
        )
        add_rendered_file(
            bundle,
            outputs,
            render_constants.OUTPUT_TRAEFIK_COMPOSE_OVERRIDE,
            COMPOSE_OVERRIDE_FILENAME,
        )
        prefix = render_constants.OUTPUT_TRAEFIK_ROUTE_PREFIX
        for source_key in sorted(outputs):
            if not source_key.startswith(prefix):
                continue
            relative = source_key[len(prefix):]
            if not relative.endswith(".yaml"):
                continue
            if relative == COMPOSE_OVERRIDE_FILENAME:
                continue
            bundle.add_file(
                f"dynamic/{relative}",
                outputs[source_key],
                RENDERED_FILE_MODE,
            )
    elif component == "caddy":
        add_rendered_file(
            bundle,
            outputs,
            render_constants.OUTPUT_INGRESS_CADDYFILE,
            "Caddyfile",
            required=True,
        )
        add_rendered_file(
            bundle,
            outputs,
            "ingress/caddy/compose.override.yaml",
            COMPOSE_OVERRIDE_FILENAME,
        )
    elif component == "authelia":
        add_rendered_file(
            bundle,
            outputs,
            render_constants.OUTPUT_AUTHELIA_CONFIG,
            "configuration.yml",
            required=True,
        )
        add_rendered_file(
            bundle,
            outputs,
            "ingress/authelia/compose.override.yaml",
            COMPOSE_OVERRIDE_FILENAME,
        )
    return bundle


def build_bundle(config, target, outputs=None, platform_directory=None):
    """Build one target's bundle from platform files and rendered outputs."""
    if outputs is None:
        outputs = render_emitters.render_all(config)
    platform_path = (
        Path(platform_directory)
        if platform_directory is not None else PLATFORM_DIRECTORY
    )
    if target.kind == WORKLOAD_KIND:
        return build_workload_bundle(config, target, outputs, platform_path)
    if target.kind == INGRESS_KIND:
        return build_ingress_bundle(target, outputs, platform_path)
    raise BundleError(f"unknown target kind `{target.kind}`")


def select_compose_file(bundle):
    """Choose the Compose file named by service.yaml or the conventional one."""
    configured = bundle.service.get("compose")
    if configured is not None:
        if not isinstance(configured, str) or not configured:
            raise BundleError(
                f"target `{bundle.target.name}` service.yaml compose must be "
                "a non-empty string"
            )
        candidate = configured
        while candidate.startswith("./"):
            candidate = candidate[2:]
        if candidate not in bundle.files:
            raise BundleError(
                f"target `{bundle.target.name}` compose file `{configured}` "
                "is not in the bundle"
            )
        return candidate
    for name in DEFAULT_COMPOSE_FILENAMES:
        if name in bundle.files:
            return name
    raise BundleError(
        f"target `{bundle.target.name}` has no compose.yaml or docker-compose.yml"
    )


def hook_path(bundle, phase):
    """Return the configured or conventional pre/post hook path, if any."""
    hooks = bundle.service.get("hooks")
    configured = None
    if isinstance(hooks, dict) and hooks.get(phase) is not None:
        if not isinstance(hooks[phase], str) or not hooks[phase]:
            raise BundleError(
                f"target `{bundle.target.name}` hooks.{phase} must be a path"
            )
        configured = hooks[phase]
    if configured is None:
        candidate = f"hooks/{phase}-deploy.sh"
        return candidate if candidate in bundle.files else None
    if configured not in bundle.files:
        raise BundleError(
            f"target `{bundle.target.name}` hook `{configured}` is not in "
            "the bundle"
        )
    return configured


def _quoted_value_terminated(value):
    """Return whether a quoted value beginning with its quote is closed."""
    if not value or value[0] not in ("'", '"'):
        return True
    quote = value[0]
    escaped = False
    for character in value[1:]:
        if quote == '"' and escaped:
            escaped = False
            continue
        if quote == '"' and character == "\\":
            escaped = True
            continue
        if character == quote:
            return True
    return False


def _unquote_env_value(value):
    """Return an env value with quotes and inline comments stripped."""
    text = str(value).strip()
    if text and text[0] in ("'", '"'):
        quote = text[0]
        escaped = False
        for index, character in enumerate(text[1:], start=1):
            if quote == '"' and escaped:
                escaped = False
                continue
            if quote == '"' and character == "\\":
                escaped = True
                continue
            if character == quote:
                trailing = text[index + 1:].lstrip()
                if not trailing or trailing.startswith("#"):
                    return text[1:index]
                break
        return text
    comment_index = None
    for index, character in enumerate(text):
        if character == "#" and (index == 0 or text[index - 1].isspace()):
            comment_index = index
            break
    if comment_index is not None:
        return text[:comment_index].rstrip()
    return text


def parse_env(text):
    """Parse KEY=VALUE lines, ignoring blank and comment lines.

    Quoted values may span multiple lines; the raw quoted value is preserved
    so merging and re-parsing keep the same representation.
    """
    values = {}
    if not text:
        return values
    lines = [line.rstrip("\r") for line in text.splitlines()]
    index = 0
    while index < len(lines):
        line_number = index + 1
        stripped = lines[index].strip()
        index += 1
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            raise EnvError(
                f"invalid .env line {line_number}: expected KEY=VALUE"
            )
        key, value = stripped.split("=", 1)
        key = key.strip()
        if not ENV_KEY_PATTERN.fullmatch(key):
            raise EnvError(f"invalid .env key on line {line_number}")
        value = value.strip()
        if value and value[0] in ("'", '"') and not _quoted_value_terminated(
            value
        ):
            parts = [value]
            while not _quoted_value_terminated("\n".join(parts)):
                if index >= len(lines):
                    raise EnvError(
                        f"unterminated quoted .env value on line "
                        f"{line_number}"
                    )
                parts.append(lines[index])
                index += 1
            value = "\n".join(parts).strip()
        values[key] = value
    return values


def merge_env(rendered_text, host_text):
    """Merge rendered and host-only env text, with host keys winning."""
    merged = parse_env(rendered_text or "")
    merged.update(parse_env(host_text or ""))
    return "".join(
        f"{key}={merged[key]}\n" for key in sorted(merged)
    )


def validate_env_keys(env_values, required_keys):
    """Fail when any required key is missing or empty in merged env values."""
    if isinstance(env_values, str):
        parsed = parse_env(env_values)
    else:
        parsed = env_values
    for key in required_keys or []:
        value = parsed.get(key)
        if value is None or not _unquote_env_value(value).strip():
            raise EnvError(
                f"required env key `{key}` is missing or empty in .env"
            )
