"""SSH transport, deterministic bundle staging and remote command helpers."""

from __future__ import annotations

import io
import os
import posixpath
import re
import shlex
import subprocess
import sys
import tarfile

APPLY_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if APPLY_DIRECTORY not in sys.path:
    sys.path.insert(0, APPLY_DIRECTORY)

import bundle as bundle_module

CONNECT_TIMEOUT_SECONDS = "15"
STRICT_HOST_KEY_CHECKING = "accept-new"
MODE_PATTERN = re.compile(r"^[0-7]{3,4}$")
SAFE_MANAGED_PATH_PATTERN = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$)).+$")
STAGE_PREFIX = ".stage."
AUTHORIZATION_BEARER_PATTERN = re.compile(
    r"(?i)(Authorization\s*:\s*Bearer\s+)\S+"
)
SECRET_ASSIGNMENT_PATTERN = re.compile(
    r"(?i)(\b[A-Z0-9_]*(?:token|password|secret|key)\b\s*=\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|\S+)"
)


class TransportError(RuntimeError):
    """SSH or remote command failure."""


class RemoteResult:
    """Decoded output of one remote command."""

    def __init__(self, returncode, stdout, stderr):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def resolve_ssh_endpoint(host):
    """Return the SSH user and address for a host, preferring deploy config."""
    source = host.get("deploy")
    if source is None:
        source = host.get("ssh")
    if source is None:
        raise TransportError(
            f"host `{host.get('id', '?')}` has neither deploy nor ssh config"
        )
    address_key = source.get("address")
    addresses = host.get("addresses") or {}
    if address_key not in addresses:
        raise TransportError(
            f"host `{host.get('id', '?')}` has no `{address_key}` address"
        )
    return source["user"], addresses[address_key]


def host_identity_file(host):
    """Return the host SSH identity_file from config, if any."""
    ssh = host.get("ssh")
    if isinstance(ssh, dict):
        return ssh.get("identity_file")
    return None


def build_ssh_command(host, remote_script, ssh_key=None, ssh_options=()):
    """Build the ssh argv for one host and remote command string."""
    user, address = resolve_ssh_endpoint(host)
    command = [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", f"ConnectTimeout={CONNECT_TIMEOUT_SECONDS}",
        "-o", f"StrictHostKeyChecking={STRICT_HOST_KEY_CHECKING}",
    ]
    identity_file = ssh_key or host_identity_file(host)
    if identity_file:
        command.extend(["-i", os.path.expanduser(str(identity_file))])
    for option in ssh_options or ():
        command.extend(["-o", str(option)])
    command.extend([f"{user}@{address}", remote_script])
    return command


def target_directory(remote_dir, target):
    """Return the absolute remote directory for one target."""
    base = str(remote_dir).rstrip("/")
    if not base:
        base = ""
    return f"{base}/{target.remote_directory}"


def remote_preamble(force_sudo=False):
    """Return a POSIX shell preamble defining PRIV, DOCKER and invoker ids."""
    force = "1" if force_sudo else "0"
    return (
        "set -eu\n"
        "INVOKER_UID=$(id -u)\n"
        "INVOKER_GID=$(id -g)\n"
        "if [ \"$(id -u)\" -eq 0 ]; then\n"
        "  PRIV=\n"
        "else\n"
        "  PRIV=sudo\n"
        "fi\n"
        "if [ \"$(id -u)\" -eq 0 ] || docker info >/dev/null 2>&1; then\n"
        "  DOCKER=docker\n"
        "else\n"
        "  DOCKER=\"sudo docker\"\n"
        "fi\n"
        f"if [ \"{force}\" = 1 ] && [ \"$(id -u)\" -ne 0 ]; then\n"
        "  DOCKER=\"sudo docker\"\n"
        "fi\n"
    )


def _decode_output(value):
    """Decode a subprocess output value to text."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _sanitize_error_detail(text, redact_values=()):
    """Remove explicit secrets and common credential patterns from text."""
    detail = _decode_output(text)
    for value in sorted(
        {str(item) for item in (redact_values or ()) if item},
        key=len,
        reverse=True,
    ):
        detail = detail.replace(value, "[REDACTED]")
    detail = AUTHORIZATION_BEARER_PATTERN.sub(
        r"\1[REDACTED]", detail
    )
    detail = SECRET_ASSIGNMENT_PATTERN.sub(
        lambda match: f"{match.group(1)}[REDACTED]", detail
    )
    return detail


SECRET_KEY_NAME_PATTERN = re.compile(
    r"(?i)(token|password|secret|key|auth|webhook|pass|cred)"
)


def _env_redact_values(content, *, all_values=False):
    """Return env values from content that must not appear in errors."""
    if isinstance(content, bytes):
        text = content.decode("utf-8", errors="replace")
    elif isinstance(content, str):
        text = content
    else:
        return ()
    values = []
    try:
        parsed = bundle_module.parse_env(text)
    except Exception:
        parsed = {}
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            parsed[key.strip()] = value.strip()
    for key, raw_value in parsed.items():
        if not all_values and not SECRET_KEY_NAME_PATTERN.search(key):
            continue
        stripped = raw_value.strip()
        if stripped:
            values.append(stripped)
        unquoted = bundle_module._unquote_env_value(raw_value).strip()
        if unquoted and unquoted != stripped:
            values.append(unquoted)
    return tuple(values)


def _validate_mode(mode):
    """Return a validated octal mode string."""
    value = str(mode)
    if not MODE_PATTERN.fullmatch(value):
        raise TransportError(f"invalid remote file mode `{value}`")
    return value


def _validate_managed_path(relative_path):
    """Return a safe manifest path or raise TransportError."""
    if not isinstance(relative_path, str) or not relative_path:
        raise TransportError("managed manifest path must be non-empty")
    if "\n" in relative_path or "\r" in relative_path:
        raise TransportError("managed manifest path contains a line break")
    if relative_path.startswith("/") or "\\" in relative_path:
        raise TransportError(f"unsafe managed manifest path `{relative_path}`")
    if not SAFE_MANAGED_PATH_PATTERN.fullmatch(relative_path):
        raise TransportError(f"unsafe managed manifest path `{relative_path}`")
    return relative_path


def parse_manifest(content):
    """Parse a managed-files manifest into a list of relative paths."""
    paths = []
    for raw_line in content.decode("utf-8", errors="strict").splitlines():
        if raw_line:
            paths.append(_validate_managed_path(raw_line))
    return paths


class SshTransport:
    """Run remote scripts, stage bundles and read/write remote files."""

    def __init__(
        self, host, ssh_key=None, ssh_options=(), force_sudo=False,
        process_runner=None,
    ):
        self.host = host
        self.host_id = host.get("id", "?")
        self.ssh_key = ssh_key
        self.ssh_options = tuple(ssh_options or ())
        self.force_sudo = bool(force_sudo)
        self.process_runner = process_runner
        self._redact_values = set()
        resolve_ssh_endpoint(host)
        self.preamble = remote_preamble(self.force_sudo)

    def add_redactions(self, values):
        """Register secret strings that must be scrubbed from future errors."""
        for value in values or ():
            if value:
                self._redact_values.add(str(value))

    def build_command(self, remote_script):
        """Return the ssh argv for one remote script."""
        return build_ssh_command(
            self.host,
            remote_script,
            ssh_key=self.ssh_key,
            ssh_options=self.ssh_options,
        )

    def _run(self, remote_script, stdin_bytes=None):
        """Run one ssh command and return (returncode, stdout, stderr) bytes."""
        command = self.build_command(remote_script)
        if self.process_runner is not None:
            completed = self.process_runner(command, stdin_bytes)
        else:
            completed = subprocess.run(
                command,
                input=stdin_bytes,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        return completed.returncode, completed.stdout, completed.stderr

    def _error_message(
        self, action, returncode, stderr, redact_values=()
    ):
        """Build a bounded transport error message without remote output secrets."""
        combined = set(self._redact_values)
        for value in redact_values or ():
            if value:
                combined.add(str(value))
        detail = _sanitize_error_detail(stderr, combined).strip()
        if len(detail) > 2000:
            detail = detail[:2000] + "..."
        suffix = f": {detail}" if detail else ""
        return (
            f"{action} failed on host `{self.host_id}` "
            f"(exit {returncode}){suffix}"
        )

    def run_script(self, script, stdin=None, check=True, redact_values=()):
        """Run a remote POSIX shell script and return decoded output."""
        stdin_bytes = None
        if stdin is not None:
            stdin_bytes = (
                stdin.encode("utf-8") if isinstance(stdin, str) else stdin
            )
        returncode, stdout, stderr = self._run(script, stdin_bytes)
        result = RemoteResult(
            returncode,
            _decode_output(stdout),
            _decode_output(stderr),
        )
        if check and returncode != 0:
            raise TransportError(self._error_message(
                "remote command", returncode, stderr,
                redact_values=redact_values,
            ))
        return result

    def stage_bundle(self, remote_dir, target, bundle):
        """Atomically stage a bundle and remove stale managed files."""
        directory = target_directory(remote_dir, target)
        quoted_directory = shlex.quote(directory)
        script = (
            f"{self.preamble}"
            "umask 022\n"
            f"dir={quoted_directory}\n"
            "if $PRIV test -L \"$dir\"; then\n"
            "  echo 'refusing symlink target directory' >&2\n"
            "  exit 2\n"
            "fi\n"
            "$PRIV mkdir -p -- \"$dir\"\n"
            "if $PRIV test -L \"$dir\"; then\n"
            "  echo 'refusing symlink target directory' >&2\n"
            "  exit 2\n"
            "fi\n"
            "check_rel_path() {\n"
            "  rel=$1\n"
            "  [ -n \"$rel\" ] || {\n"
            "    echo 'unsafe managed path: empty' >&2; exit 2\n"
            "  }\n"
            "  case \"$rel\" in\n"
            "    /*|*/|*//*|*\\\\*)\n"
            "      echo \"unsafe managed path: $rel\" >&2; exit 2 ;;\n"
            "  esac\n"
            "  remaining=$rel\n"
            "  prefix=$dir\n"
            "  while [ -n \"$remaining\" ]; do\n"
            "    case \"$remaining\" in\n"
            "      */*) segment=${remaining%%/*}; remaining=${remaining#*/} ;;\n"
            "      *) segment=$remaining; remaining= ;;\n"
            "    esac\n"
            "    case \"$segment\" in\n"
            "      ''|.|..)\n"
            "        echo \"unsafe managed path: $rel\" >&2; exit 2 ;;\n"
            "    esac\n"
            "    prefix=\"$prefix/$segment\"\n"
            "    if $PRIV test -L \"$prefix\"; then\n"
            "      echo \"refusing symlink in managed path: $rel\" >&2\n"
            "      exit 2\n"
            "    fi\n"
            "  done\n"
            "}\n"
            "stage=$($PRIV mktemp -d -- \"$dir/.stage.XXXXXX\")\n"
            "cleanup() { $PRIV rm -rf -- \"$stage\"; }\n"
            "trap cleanup EXIT\n"
            "$PRIV tar -C \"$stage\" -xf -\n"
            "new_list=\"$stage/.managed-files.new\"\n"
            "old_list=\"$dir/.managed-files\"\n"
            "$PRIV test -f \"$new_list\" || {\n"
            "  echo 'bundle is missing .managed-files.new' >&2\n"
            "  exit 2\n"
            "}\n"
            "new_content=$($PRIV cat -- \"$new_list\")\n"
            "if $PRIV test -f \"$old_list\"; then\n"
            "  old_content=$($PRIV cat -- \"$old_list\" || true)\n"
            "  while IFS= read -r rel; do\n"
            "    [ -n \"$rel\" ] || continue\n"
            "    check_rel_path \"$rel\"\n"
            "    if ! printf '%s\\n' \"$new_content\" | "
            "grep -Fqx -- \"$rel\"; then\n"
            "      $PRIV rm -f -- \"$dir/$rel\"\n"
            "    fi\n"
            "  done <<EOF\n"
            "$old_content\n"
            "EOF\n"
            "fi\n"
            "while IFS= read -r rel; do\n"
            "  [ -n \"$rel\" ] || continue\n"
            "  check_rel_path \"$rel\"\n"
            "  parent=$(dirname -- \"$rel\")\n"
            "  $PRIV mkdir -p -- \"$dir/$parent\"\n"
            "  $PRIV mv -f -- \"$stage/$rel\" \"$dir/$rel\"\n"
            "done <<EOF\n"
            "$new_content\n"
            "EOF\n"
            "$PRIV mv -f -- \"$new_list\" \"$old_list\"\n"
            "$PRIV chmod 0644 -- \"$old_list\"\n"
        )
        returncode, _, stderr = self._run(script, bundle.to_tar_bytes())
        if returncode != 0:
            raise TransportError(self._error_message(
                "bundle staging", returncode, stderr
            ))

    def read_current_files(self, remote_dir, target):
        """Fetch current managed files over SSH, never reading host .env."""
        directory = target_directory(remote_dir, target)
        quoted_directory = shlex.quote(directory)
        script = (
            f"{self.preamble}"
            f"dir={quoted_directory}\n"
            "if ! $PRIV test -d \"$dir\"; then\n"
            "  exit 0\n"
            "fi\n"
            "umask 022\n"
            "$PRIV tar -C \"$dir\" --exclude='./.env' "
            "--exclude='./.stage.*' -cf - .\n"
        )
        returncode, stdout, stderr = self._run(script)
        if returncode != 0:
            raise TransportError(self._error_message(
                "remote file collection", returncode, stderr
            ))
        data = stdout if isinstance(stdout, bytes) else str(stdout).encode()
        if not data:
            return {}
        files = {}
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
                for member in archive.getmembers():
                    if not member.isfile():
                        continue
                    name = member.name
                    if name.startswith("./"):
                        name = name[2:]
                    if not name or name == ".":
                        continue
                    if name == bundle_module.ENV_FILENAME:
                        continue
                    if name.startswith(STAGE_PREFIX):
                        continue
                    if not SAFE_MANAGED_PATH_PATTERN.fullmatch(name):
                        continue
                    extracted = archive.extractfile(member)
                    files[name] = extracted.read() if extracted else b""
        except tarfile.TarError as error:
            raise TransportError(
                f"cannot read remote file archive from host "
                f"`{self.host_id}`: {error}"
            ) from error
        return files

    def read_remote_file(self, path):
        """Return one remote file's text, or None when it does not exist."""
        quoted_path = shlex.quote(str(path))
        script = (
            f"{self.preamble}"
            f"path={quoted_path}\n"
            "if $PRIV test -f \"$path\"; then\n"
            "  $PRIV cat -- \"$path\"\n"
            "else\n"
            "  exit 3\n"
            "fi\n"
        )
        returncode, stdout, stderr = self._run(script)
        if returncode == 3:
            return None
        if returncode != 0:
            raise TransportError(self._error_message(
                "remote file read", returncode, stderr
            ))
        stdout_bytes = (
            stdout if isinstance(stdout, bytes) else str(stdout).encode("utf-8")
        )
        try:
            return stdout_bytes.decode("utf-8")
        except UnicodeDecodeError as error:
            raise TransportError(
                f"remote file `{path}` on host `{self.host_id}` is not UTF-8"
            ) from error

    def write_remote_file(
        self, path, content, mode="0600", redact_values=()
    ):
        """Atomically write a remote file from ssh stdin with a private mode."""
        mode_value = _validate_mode(mode)
        file_redactions = tuple(redact_values or ()) + _env_redact_values(
            content, all_values=False
        )
        self.add_redactions(file_redactions)
        redact_values = file_redactions
        if isinstance(content, str):
            content = content.encode("utf-8")
        quoted_path = shlex.quote(str(path))
        parent = shlex.quote(posixpath.dirname(str(path)) or "/")
        script = (
            f"{self.preamble}"
            "umask 077\n"
            f"path={quoted_path}\n"
            f"parent={parent}\n"
            "if $PRIV test -L \"$parent\"; then\n"
            "  echo 'refusing symlink parent directory' >&2\n"
            "  exit 2\n"
            "fi\n"
            "if $PRIV test -L \"$path\"; then\n"
            "  echo 'refusing symlink destination path' >&2\n"
            "  exit 2\n"
            "fi\n"
            "$PRIV mkdir -p -- \"$parent\"\n"
            "if $PRIV test -L \"$parent\"; then\n"
            "  echo 'refusing symlink parent directory' >&2\n"
            "  exit 2\n"
            "fi\n"
            "tmp=$($PRIV mktemp -- \"$parent/.tmp.XXXXXX\")\n"
            "cleanup() { $PRIV rm -f -- \"$tmp\"; }\n"
            "trap cleanup EXIT\n"
            f"$PRIV chmod {mode_value} -- \"$tmp\"\n"
            "$PRIV sh -c 'cat > \"$1\"' _ \"$tmp\"\n"
            "if [ \"$INVOKER_UID\" -ne 0 ]; then\n"
            "  $PRIV chown \"$INVOKER_UID:$INVOKER_GID\" -- \"$tmp\"\n"
            "fi\n"
            "$PRIV mv -f -- \"$tmp\" \"$path\"\n"
            "trap - EXIT\n"
        )
        returncode, _, stderr = self._run(script, content)
        if returncode != 0:
            raise TransportError(self._error_message(
                "remote file write", returncode, stderr,
                redact_values=redact_values,
            ))
