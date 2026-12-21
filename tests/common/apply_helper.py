"""Shared offline test helpers for platform/apply tests."""

import io
import json
import sys
import tarfile
from contextlib import redirect_stderr, redirect_stdout

from tests.common import constant as test_constants

APPLY_DIRECTORY = test_constants.RENDER_MODULE_DIRECTORY.parent / "apply"
for module_directory in (
    str(APPLY_DIRECTORY), str(test_constants.RENDER_MODULE_DIRECTORY)
):
    if module_directory not in sys.path:
        sys.path.insert(0, module_directory)

import apply as apply_module
import ssh_transport

RUNNING_PS_OUTPUT = json.dumps([
    {"Name": "main", "Service": "main", "State": "running", "Health": ""}
])


def run_cli(arguments, **kwargs):
    """Run apply.main with captured stdout/stderr."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = apply_module.main(arguments, **kwargs)
    return code, stdout.getvalue(), stderr.getvalue()


def list_targets(arguments, **kwargs):
    """Run --list-targets and parse the JSON array output."""
    code, stdout, stderr = run_cli(
        arguments + ["--list-targets"], **kwargs
    )
    if code != 0:
        raise AssertionError(f"list-targets failed: {stderr}")
    return json.loads(stdout)


def target_pairs(arguments, **kwargs):
    """Return the resolved targets as {(kind, name)} pairs."""
    return {
        (entry["kind"], entry["name"])
        for entry in list_targets(arguments, **kwargs)
    }


def make_host(host_id="host-a"):
    """Build a synthetic host mapping for transport tests."""
    return {
        "id": host_id,
        "addresses": {"lan": "192.0.2.10", "mesh": "198.51.100.10"},
        "ssh": {
            "user": "sshuser",
            "address": "mesh",
            "identity_file": "~/.ssh/example_key",
        },
        "deploy": {"user": "deployuser", "address": "lan"},
    }


class FakeCompleted:
    """Minimal subprocess.CompletedProcess stand-in."""

    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeTransport:
    """In-memory SSH transport recording all calls."""

    def __init__(
        self, host, host_env=None, current_files=None, ps_output=None,
        fail_methods=None,
    ):
        self.host = host
        self.host_id = host.get("id", "?")
        self.force_sudo = False
        self.host_env = dict(host_env or {})
        self.current_files = dict(current_files or {})
        self.ps_output = (
            RUNNING_PS_OUTPUT if ps_output is None else ps_output
        )
        self.fail_methods = set(fail_methods or ())
        self.calls = []
        self.scripts = []
        self.staged = []
        self.written_files = {}
        self.read_paths = []

    def _maybe_fail(self, method):
        if method in self.fail_methods:
            raise RuntimeError(f"fake transport failure in {method}")

    def stage_bundle(self, remote_dir, target, bundle):
        self._maybe_fail("stage_bundle")
        self.calls.append(("stage_bundle", remote_dir, target.name))
        self.staged.append((remote_dir, target, bundle))

    def run_script(self, script, stdin=None, check=True):
        self._maybe_fail("run_script")
        self.calls.append(("run_script", script))
        self.scripts.append(script)
        if "ps --format json" in script:
            return ssh_transport.RemoteResult(0, self.ps_output, "")
        return ssh_transport.RemoteResult(0, "", "")

    def read_current_files(self, remote_dir, target):
        self._maybe_fail("read_current_files")
        self.calls.append(("read_current_files", remote_dir, target.name))
        return dict(self.current_files)

    def read_remote_file(self, path):
        self._maybe_fail("read_remote_file")
        self.calls.append(("read_remote_file", path))
        self.read_paths.append(path)
        return self.host_env.get(path)

    def write_remote_file(self, path, content, mode="0600"):
        self._maybe_fail("write_remote_file")
        self.calls.append(("write_remote_file", path))
        self.written_files[path] = (content, mode)


def transport_factory(**transport_options):
    """Return a factory recording created FakeTransport instances."""
    transports = []

    def factory(host):
        transport = FakeTransport(host, **transport_options)
        transports.append(transport)
        return transport

    return factory, transports


def all_transport_calls(transports):
    """Flatten calls recorded across transports."""
    calls = []
    for transport in transports:
        calls.extend(transport.calls)
    return calls


def all_scripts(transports):
    """Flatten scripts recorded across transports."""
    scripts = []
    for transport in transports:
        scripts.extend(transport.scripts)
    return scripts


def make_tar_bytes(files):
    """Build a tar archive of {name: bytes} for transport tests."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()
