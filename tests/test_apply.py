"""Offline tests for platform/apply deployment bundles, transport and CLI."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

import yaml

from tests.common import constant as test_constants
from tests.common.apply_helper import (
    FakeCompleted,
    FakeTransport,
    all_transport_calls,
    list_targets,
    make_host,
    make_tar_bytes,
    run_cli,
    target_pairs,
    transport_factory,
)

APPLY_DIRECTORY = test_constants.RENDER_MODULE_DIRECTORY.parent / "apply"
if str(APPLY_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(APPLY_DIRECTORY))
if str(test_constants.RENDER_MODULE_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(test_constants.RENDER_MODULE_DIRECTORY))

import apply as apply_module
import bundle as bundle_module
import render_constants
import render_emitters
import render_schema
import ssh_transport

EXAMPLE_CONFIG_DIRECTORY = test_constants.RENDER_EXAMPLE_CONFIG_DIRECTORY
APPLY_SOURCE_DIRECTORY = test_constants.REPOSITORY_ROOT / "platform" / "apply"


class EnvMergeTest(unittest.TestCase):
    """Rendered and host-only env files merge safely and validate keys."""

    def test_parse_env_ignores_comments_and_blank_lines(self):
        text = (
            "# comment\n"
            "\n"
            "ALPHA=one\n"
            "BETA = two words \n"
            'GAMMA="quoted=value"\n'
            "DELTA=https://example.invalid/?a=b\n"
        )
        self.assertEqual(bundle_module.parse_env(text), {
            "ALPHA": "one",
            "BETA": "two words",
            "GAMMA": '"quoted=value"',
            "DELTA": "https://example.invalid/?a=b",
        })

    def test_parse_env_errors_never_include_line_values(self):
        secret = "super-secret-token-value"
        for text in (f"{secret}\n", f"1BAD={secret}\n"):
            with self.subTest(text=text.splitlines()[0]):
                with self.assertRaises(bundle_module.EnvError) as context:
                    bundle_module.parse_env(text)
                message = str(context.exception)
                self.assertNotIn(secret, message)
                self.assertIn("line 1", message)

    def test_parse_env_keeps_values_with_equals_hash_and_spaces(self):
        parsed = bundle_module.parse_env(
            "PLAIN=a=b=c\n"
            "HASH=value with spaces # not a comment\n"
            'QUOTED="quoted # value = ok"\n'
        )
        self.assertEqual(parsed["PLAIN"], "a=b=c")
        self.assertEqual(
            parsed["HASH"], "value with spaces # not a comment"
        )
        self.assertEqual(parsed["QUOTED"], '"quoted # value = ok"')

    def test_parse_env_preserves_multiline_quoted_values(self):
        text = (
            'DOUBLE="line one\n'
            'line two=\\"quoted\\"\n'
            'line three"\n'
            "SINGLE='alpha\n"
            "beta'\n"
            "NEXT=ok\n"
        )
        parsed = bundle_module.parse_env(text)
        self.assertEqual(
            parsed["DOUBLE"],
            '"line one\nline two=\\"quoted\\"\nline three"',
        )
        self.assertEqual(parsed["SINGLE"], "'alpha\nbeta'")
        self.assertEqual(parsed["NEXT"], "ok")
        merged = bundle_module.merge_env(text, "HOST=1\n")
        reparsed = bundle_module.parse_env(merged)
        self.assertEqual(reparsed["DOUBLE"], parsed["DOUBLE"])
        self.assertEqual(reparsed["SINGLE"], parsed["SINGLE"])
        with self.assertRaises(bundle_module.EnvError):
            bundle_module.parse_env('BROKEN="line one\nline two\n')

    def test_validate_env_keys_rejects_empty_quoted_values(self):
        for raw_value in ('""', "''", '"   "', "' \t '"):
            with self.subTest(raw_value=raw_value):
                text = f"EMPTY={raw_value}\n"
                parsed = bundle_module.parse_env(text)
                with self.assertRaises(bundle_module.EnvError) as context:
                    bundle_module.validate_env_keys(parsed, ["EMPTY"])
                self.assertIn("`EMPTY`", str(context.exception))
                with self.assertRaises(bundle_module.EnvError):
                    bundle_module.validate_env_keys(text, ["EMPTY"])
        for raw_value in ('"nonempty"', "' value '"):
            with self.subTest(raw_value=raw_value):
                bundle_module.validate_env_keys(
                    bundle_module.parse_env(f"OK={raw_value}\n"), ["OK"]
                )

    def test_merge_env_keeps_rendered_and_overlays_host_secrets(self):
        rendered = (
            "# rendered\n"
            "IMAGE=registry.example.test/app:sha-1\n"
            "HOST_LAN_IP=192.0.2.10\n"
            "APP_OTTI_URL=http://rendered:8787\n"
        )
        host = (
            "# host only secrets\n"
            "APP_OTTI_READ_TOKEN=secret-token\n"
            "APP_OTTI_URL=http://override:8787\n"
        )
        merged = bundle_module.merge_env(rendered, host)
        values = bundle_module.parse_env(merged)
        self.assertEqual(values["IMAGE"], "registry.example.test/app:sha-1")
        self.assertEqual(values["HOST_LAN_IP"], "192.0.2.10")
        self.assertEqual(values["APP_OTTI_READ_TOKEN"], "secret-token")
        self.assertEqual(values["APP_OTTI_URL"], "http://override:8787")
        self.assertEqual(
            [line.split("=", 1)[0] for line in merged.splitlines()],
            sorted(values),
        )
        self.assertNotIn("#", merged)

    def test_validate_env_keys_checks_presence_and_non_empty(self):
        values = {"PRESENT": "value", "EMPTY": "   "}
        bundle_module.validate_env_keys(values, ["PRESENT"])
        for key in ("EMPTY", "MISSING"):
            with self.subTest(key=key):
                with self.assertRaises(bundle_module.EnvError) as context:
                    bundle_module.validate_env_keys(values, [key])
                message = str(context.exception)
                self.assertIn(key, message)
                self.assertIn("missing or empty", message)
        with self.assertRaises(bundle_module.EnvError) as context:
            bundle_module.validate_env_keys("A=1\nB=\n", ["B"])
        self.assertIn("`B`", str(context.exception))

    def test_merge_env_invalid_host_line_does_not_leak_secret(self):
        secret = "secret-value-123"
        with self.assertRaises(bundle_module.EnvError) as context:
            bundle_module.merge_env(
                "A=1\n", f"SECRET_TOKEN={secret}\nnot a valid line\n"
            )
        self.assertNotIn(secret, str(context.exception))


class TransportCommandTest(unittest.TestCase):
    """SSH argv, preamble and transport file/tar helpers."""

    def test_build_ssh_command_prefers_deploy_then_ssh_fallback(self):
        host = make_host()
        command = ssh_transport.build_ssh_command(
            host, "echo hello", ssh_options=("ServerAliveInterval=5",)
        )
        self.assertEqual(command[0], "ssh")
        self.assertIn("BatchMode=yes", command)
        self.assertIn("ConnectTimeout=15", command)
        self.assertIn("StrictHostKeyChecking=accept-new", command)
        self.assertIn("ServerAliveInterval=5", command)
        self.assertIn("-i", command)
        self.assertIn(
            os.path.expanduser("~/.ssh/example_key"), command
        )
        self.assertEqual(command[-2], "deployuser@192.0.2.10")
        self.assertEqual(command[-1], "echo hello")

        override = ssh_transport.build_ssh_command(
            host, "true", ssh_key="/tmp/other-key"
        )
        self.assertIn("/tmp/other-key", override)
        self.assertNotIn(
            os.path.expanduser("~/.ssh/example_key"), override
        )

        fallback_host = {
            "id": "edge",
            "addresses": {"public": "203.0.113.5"},
            "ssh": {"user": "root", "address": "public"},
        }
        fallback = ssh_transport.build_ssh_command(fallback_host, "true")
        self.assertEqual(fallback[-2], "root@203.0.113.5")
        self.assertNotIn("-i", fallback)

        with self.assertRaises(ssh_transport.TransportError):
            ssh_transport.resolve_ssh_endpoint({
                "id": "nodeploy", "addresses": {"lan": "192.0.2.1"},
            })

    def test_remote_preamble_checks_root_docker_and_force(self):
        text = ssh_transport.remote_preamble()
        self.assertIn('id -u', text)
        self.assertIn("PRIV=sudo", text)
        self.assertIn("docker info >/dev/null 2>&1", text)
        self.assertIn('DOCKER="sudo docker"', text)
        self.assertIn("DOCKER=docker", text)
        forced = ssh_transport.remote_preamble(force_sudo=True)
        self.assertIn('= 1', forced)
        self.assertIn('DOCKER="sudo docker"', forced)

    def test_target_directory_layout(self):
        workload = bundle_module.Target("workload", "observability", "h")
        self.assertEqual(
            ssh_transport.target_directory("/opt/homelab", workload),
            "/opt/homelab/workloads/observability",
        )
        ingress = bundle_module.Target(
            "ingress", "caddy", "h", group="edge"
        )
        self.assertEqual(
            ssh_transport.target_directory("/srv/root/", ingress),
            "/srv/root/ingress/caddy",
        )

    def test_transport_script_file_helpers_hide_secret_in_command(self):
        host = make_host()
        commands = []
        results = []

        def runner(command, stdin_bytes):
            commands.append((command, stdin_bytes))
            return results.pop(0)

        transport = ssh_transport.SshTransport(
            host, process_runner=runner, force_sudo=True
        )
        results.append(FakeCompleted(stdout=b"ok\n"))
        result = transport.run_script("echo ok")
        self.assertEqual(result.stdout, "ok\n")
        self.assertIn("deployuser@192.0.2.10", commands[-1][0])

        results.append(FakeCompleted(returncode=2, stderr=b"boom\n"))
        with self.assertRaises(ssh_transport.TransportError) as context:
            transport.run_script("echo fail")
        message = str(context.exception)
        self.assertIn("exit 2", message)
        self.assertIn("boom", message)
        self.assertIn(host["id"], message)

        secret = "host-only-secret-value"
        results.append(FakeCompleted())
        transport.write_remote_file(
            "/opt/homelab/workloads/app/.env",
            f"TOKEN={secret}\n",
            mode="0600",
        )
        command, stdin_bytes = commands[-1]
        self.assertEqual(stdin_bytes, f"TOKEN={secret}\n".encode())
        script = command[-1]
        self.assertNotIn(secret, script)
        self.assertIn("/opt/homelab/workloads/app/.env", script)
        self.assertIn("chmod 0600", script)
        self.assertIn("chown", script)

        results.append(FakeCompleted(returncode=3, stderr=b"missing"))
        self.assertIsNone(transport.read_remote_file("/data/app/.env"))
        results.append(FakeCompleted(stdout=b"HELLO=world\n"))
        self.assertEqual(
            transport.read_remote_file("/data/app/.env"),
            "HELLO=world\n",
        )

    def test_write_remote_file_uses_private_temp_and_redacts_errors(self):
        host = make_host()
        secret = "write-secret-token-value"
        leaked_bearer = "bearer-token-that-must-not-leak"
        commands = []

        def runner(command, stdin_bytes):
            commands.append((command, stdin_bytes))
            return FakeCompleted(
                returncode=1,
                stderr=(
                    f"failed writing {secret}\n"
                    f"Authorization: Bearer {leaked_bearer}\n"
                    f"PASSWORD={secret}\n"
                ).encode(),
            )

        transport = ssh_transport.SshTransport(host, process_runner=runner)
        with self.assertRaises(ssh_transport.TransportError) as context:
            transport.write_remote_file(
                "/data/app/.env", f"TOKEN={secret}\n", mode="0600"
            )
        message = str(context.exception)
        self.assertNotIn(secret, message)
        self.assertNotIn(leaked_bearer, message)
        self.assertIn("[REDACTED]", message)
        command, stdin_bytes = commands[-1]
        self.assertEqual(stdin_bytes, f"TOKEN={secret}\n".encode())
        script = command[-1]
        self.assertIn("umask 077", script)
        self.assertIn('mktemp -- "$parent/.tmp.XXXXXX"', script)
        self.assertIn('chmod 0600 -- "$tmp"', script)
        self.assertIn("cat > \"$1\"", script)
        self.assertIn('if $PRIV test -L "$parent"; then', script)
        self.assertIn('if $PRIV test -L "$path"; then', script)
        self.assertIn('$PRIV mv -f -- "$tmp" "$path"', script)
        umask_index = script.index("umask 077")
        mktemp_index = script.index("mktemp --")
        chmod_index = script.index('chmod 0600 -- "$tmp"')
        write_index = script.index('cat > "$1"')
        self.assertLess(umask_index, mktemp_index)
        self.assertLess(mktemp_index, chmod_index)
        self.assertLess(chmod_index, write_index)
        self.assertNotIn("tee", script)

    def test_sanitize_error_detail_scrubs_common_patterns(self):
        detail = ssh_transport._sanitize_error_detail(
            "Authorization: Bearer abc123\n"
            "TOKEN=xyz\n"
            "password = hunter2\n"
            "explicit-secret\n",
            redact_values=("explicit-secret",),
        )
        for forbidden in ("abc123", "xyz", "hunter2", "explicit-secret"):
            self.assertNotIn(forbidden, detail)
        self.assertIn("[REDACTED]", detail)

    def test_transport_read_current_files_excludes_env_secret(self):
        host = make_host()
        secret = "read-secret-value"
        archive = make_tar_bytes({
            "./.env": f"SECRET={secret}\n".encode(),
            "./.env.rendered": b"RENDERED=1\n",
            "./compose.yaml": b"services: {}\n",
            "./.managed-files": b"compose.yaml\n",
            "./.stage.abc/leftover": b"junk\n",
        })
        commands = []

        def runner(command, stdin_bytes):
            commands.append(command)
            return FakeCompleted(stdout=archive)

        transport = ssh_transport.SshTransport(host, process_runner=runner)
        target = bundle_module.Target("workload", "app", "host-a")
        files = transport.read_current_files("/opt/homelab", target)
        script = commands[-1][-1]
        self.assertIn("--exclude='./.env'", script)
        self.assertIn("./.stage.*", script)
        self.assertNotIn(".env", files)
        self.assertNotIn(secret, repr(files))
        self.assertEqual(files[".env.rendered"], b"RENDERED=1\n")
        self.assertEqual(files["compose.yaml"], b"services: {}\n")
        self.assertEqual(files[".managed-files"], b"compose.yaml\n")
        self.assertNotIn(".stage.abc/leftover", files)

    def test_transport_stage_bundle_streams_deterministic_tar(self):
        host = make_host()
        commands = []

        def runner(command, stdin_bytes):
            commands.append((command, stdin_bytes))
            return FakeCompleted()

        transport = ssh_transport.SshTransport(host, process_runner=runner)
        target = bundle_module.Target("workload", "app", "host-a")
        built = bundle_module.Bundle(target=target)
        built.add_file("compose.yaml", "services: {}\n")
        built.add_file("hooks/pre-deploy.sh", "#!/bin/sh\n", 0o755)
        transport.stage_bundle("/opt/homelab", target, built)
        command, tar_bytes = commands[-1]
        script = command[-1]
        self.assertEqual(tar_bytes, built.to_tar_bytes())
        self.assertIn("/opt/homelab/workloads/app", script)
        self.assertIn(".managed-files", script)
        self.assertIn(".stage.XXXXXX", script)
        self.assertIn("$PRIV tar -C \"$stage\" -xf -", script)
        self.assertIn("mktemp -d", script)
        self.assertIn('if $PRIV test -L "$dir"; then', script)
        self.assertIn("check_rel_path() {", script)
        self.assertIn('prefix="$prefix/$segment"', script)
        self.assertIn('if $PRIV test -L "$prefix"; then', script)
        self.assertLess(
            script.index('if $PRIV test -L "$dir"; then'),
            script.index('$PRIV tar -C "$stage" -xf -'),
        )
        self.assertLess(
            script.index("check_rel_path() {"),
            script.index('$PRIV rm -f -- "$dir/$rel"'),
        )
        self.assertLess(
            script.index('check_rel_path "$rel"\n  parent='),
            script.index('$PRIV mkdir -p -- "$dir/$parent"'),
        )
        self.assertLess(
            script.index('check_rel_path "$rel"\n  parent='),
            script.index('$PRIV mv -f -- "$stage/$rel" "$dir/$rel"'),
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "stage.sh"
            path.write_text(script)
            completed = subprocess.run(
                ["sh", "-n", str(path)],
                capture_output=True,
                text=True,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as archive:
            names = archive.getnames()
        self.assertIn("compose.yaml", names)
        self.assertIn("hooks/pre-deploy.sh", names)
        self.assertIn(".managed-files.new", names)

    def test_create_transport_uses_cli_overrides(self):
        arguments = apply_module.parse_arguments([
            "--config", str(EXAMPLE_CONFIG_DIRECTORY),
            "--all-workloads",
            "--ssh-key", "/tmp/key",
            "--ssh-option", "StrictHostKeyChecking=yes",
            "--sudo",
        ])
        transport = apply_module.create_transport(make_host(), arguments)
        self.assertTrue(transport.force_sudo)
        self.assertEqual(transport.ssh_key, "/tmp/key")
        self.assertIn("StrictHostKeyChecking=yes", transport.ssh_options)


class OverlayBlueprintTest(unittest.TestCase):
    """Configured overlay directories drive target mapping and bundles."""

    OVERLAY_COMPOSE = (
        "name: demo\n"
        "services:\n"
        "  demo:\n"
        "    image: demo:sha-000000000001\n"
    )

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repository_root = Path(temporary.name)
        self.config_directory = self.repository_root / "config"
        shutil.copytree(
            EXAMPLE_CONFIG_DIRECTORY, self.config_directory
        )
        overlay_directory = self.repository_root / "overlays" / "demo"
        overlay_directory.mkdir(parents=True)
        (overlay_directory / "compose.yaml").write_text(
            self.OVERLAY_COMPOSE,
            encoding=render_constants.UTF8_ENCODING,
        )
        (overlay_directory / "service.yaml").write_text(
            "compose: compose.yaml\n"
            "env:\n"
            "  BLUEPRINT_ENV: \"{zone}\"\n",
            encoding=render_constants.UTF8_ENCODING,
        )
        instance_path = self.config_directory / "instance.yaml"
        instance_document = yaml.safe_load(
            instance_path.read_text(encoding=render_constants.UTF8_ENCODING)
        )
        instance_document["blueprint_directories"] = ["../overlays"]
        instance_path.write_text(
            yaml.safe_dump(instance_document, sort_keys=False),
            encoding=render_constants.UTF8_ENCODING,
        )
        self.config = render_schema.load_config(self.config_directory)

    def test_overlay_changed_files_select_workload_target(self):
        selected = apply_module.changed_file_targets(
            self.config,
            [
                "overlays/demo/compose.yaml",
                "overlays/demo/README.md",
                "overlays/other/file.yaml",
            ],
            repository_root=self.repository_root,
        )
        self.assertEqual(
            selected, {(bundle_module.WORKLOAD_KIND, "demo")}
        )
        self.assertEqual(
            apply_module.changed_file_targets(
                self.config,
                ["overlays/demo/compose.yaml"],
                repository_root=self.repository_root,
            ),
            {(bundle_module.WORKLOAD_KIND, "demo")},
        )

    def test_bundle_uses_overlay_blueprint_files(self):
        outputs = render_emitters.render_all(self.config)
        built = bundle_module.build_bundle(
            self.config,
            bundle_module.Target(
                bundle_module.WORKLOAD_KIND, "demo", "control-01"
            ),
            outputs=outputs,
        )
        self.assertEqual(
            built.files["compose.yaml"].decode(),
            self.OVERLAY_COMPOSE,
        )
        self.assertEqual(
            built.files["service.yaml"].decode(),
            "compose: compose.yaml\n"
            "env:\n"
            "  BLUEPRINT_ENV: \"{zone}\"\n",
        )
        self.assertEqual(
            built.files[".env.rendered"].decode(),
            outputs["workloads/demo/.env"],
        )
        self.assertIn(
            "BLUEPRINT_ENV=example.com\n",
            built.files[".env.rendered"].decode(),
        )
        self.assertEqual(
            bundle_module.select_compose_file(built), "compose.yaml"
        )


class StaticLeakCheckTest(unittest.TestCase):
    """platform/apply contains no local paths or credential material."""

    FORBIDDEN_LITERALS = (
        "/Users/",
        "BEGIN RSA PRIVATE KEY",
        "BEGIN OPENSSH PRIVATE KEY",
        "github_pat_",
        "ghp_",
    )

    def test_no_instance_values_under_platform_apply(self):
        files = [
            path for path in APPLY_SOURCE_DIRECTORY.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        ]
        self.assertTrue(files)
        texts = {}
        for path in files:
            relative = path.relative_to(APPLY_SOURCE_DIRECTORY)
            text = path.read_text(encoding="utf-8", errors="replace")
            texts[str(relative)] = text
            lowered = text.lower()
            for literal in self.FORBIDDEN_LITERALS:
                self.assertNotIn(
                    literal.lower(), lowered,
                    f"{relative} contains forbidden value {literal!r}",
                )


    def test_default_transport_factory_passes_arguments(self):
        output = io.StringIO()
        with (
            mock.patch.object(
                apply_module,
                "create_transport",
                side_effect=lambda host, arguments: FakeTransport(host),
            ) as patched,
            redirect_stdout(output),
        ):
            code = apply_module.main(
                [
                    "--config",
                    str(EXAMPLE_CONFIG_DIRECTORY),
                    "--ingress",
                    "routing",
                    "--diff",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(patched.call_count, 1)
        host_arg, args_arg = patched.call_args.args
        self.assertEqual(host_arg["id"], "control-01")
        self.assertTrue(args_arg.diff)



if __name__ == "__main__":
    unittest.main()
