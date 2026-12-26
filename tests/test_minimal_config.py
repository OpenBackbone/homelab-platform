"""Tests for minimal configs without optional ingress, observability or forge stacks."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import yaml

from tests.common import constant as test_constants
from tests.common.apply_helper import run_cli, target_pairs

APPLY_DIRECTORY = test_constants.RENDER_MODULE_DIRECTORY.parent / "apply"
if str(APPLY_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(APPLY_DIRECTORY))
if str(test_constants.RENDER_MODULE_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(test_constants.RENDER_MODULE_DIRECTORY))

import apply as apply_module
import bundle as bundle_module
import render as render_cli
import render_constants
import render_emitters
import render_schema
import render_workloads


def copy_config_tree(source: Path, temporary_directory: str) -> Path:
    """Copy one config directory into a temporary scratch directory."""
    destination = Path(temporary_directory) / "config"
    shutil.copytree(source, destination)
    return destination


def update_yaml_file(path: Path, updater) -> None:
    """Load, mutate and write one YAML file."""
    document = yaml.safe_load(
        path.read_text(encoding=render_constants.UTF8_ENCODING)
    )
    updater(document)
    path.write_text(
        yaml.safe_dump(document, sort_keys=False),
        encoding=render_constants.UTF8_ENCODING,
    )


def add_mesh_to_minimal_instance(document: dict) -> None:
    """Add an optional mesh CIDR to minimal instance.yaml."""
    document["networks"][render_constants.MESH_KEY] = "198.51.100.0/24"


def add_mesh_to_minimal_host(document: dict) -> None:
    """Add a mesh IP to lab-01 in minimal hosts.yaml."""
    document["hosts"][0][render_constants.MESH_KEY] = "198.51.100.10"


def add_native_service_with_route(document: dict) -> None:
    """Attach a native service referencing an unconfigured route."""
    document["hosts"][0]["otti"][render_constants.NATIVE_SERVICES_KEY] = [
        {
            "name": "web",
            "route": "web",
            "metadata": {"designation": "tool", "access_scope": "public"},
        }
    ]


def add_public_domain_only(document: dict) -> None:
    """Set public_domain without zone in minimal instance.yaml."""
    document[render_constants.PUBLIC_DOMAIN_KEY] = "example.org"


def workload_output_path(project: str, filename: str) -> str:
    """Build one rendered workload artifact relative path."""
    return f"{render_constants.OUTPUT_WORKLOAD_PREFIX}{project}/{filename}"


def pop_field(field_name: str):
    """Build a top-level YAML field remover."""
    return lambda document: document.pop(field_name, None)


def pop_role(role_name: str):
    """Build an instance.roles field remover."""
    return lambda document: document["roles"].pop(role_name, None)


class MinimalConfigRenderTest(unittest.TestCase):
    """Verify minimal LAN-only configs validate and render without optional stacks."""

    def test_minimal_config_loads_and_renders_core_outputs_only(self):
        config = render_schema.load_config(
            test_constants.MINIMAL_CONFIG_DIRECTORY
        )
        self.assertIsNone(config.routes)
        self.assertEqual(config.probes, [])

        otti_env_path = workload_output_path(
            render_constants.OTTI_SERVER_PROJECT,
            render_constants.OUTPUT_WORKLOAD_ENV_FILENAME,
        )
        hello_env_path = workload_output_path(
            "hello", render_constants.OUTPUT_WORKLOAD_ENV_FILENAME
        )
        outputs = render_emitters.render_all(config)
        expected_core = {
            render_constants.OUTPUT_SSH_CONFIG,
            render_constants.OUTPUT_HOSTS_JSON,
            render_constants.OUTPUT_SYNC_HOSTS_TSV,
            render_constants.OUTPUT_OTTI_HOST_DIRECTORY + "/lab-01.yaml",
            render_constants.OUTPUT_OTTI_INVENTORY,
            hello_env_path,
            otti_env_path,
        }
        self.assertEqual(set(outputs), expected_core)
        self.assertEqual(
            outputs[otti_env_path],
            "HOST_LAN_IP=192.0.2.10\n",
        )
        self.assertEqual(
            outputs[hello_env_path],
            "IMAGE=ghcr.io/example/hello:1.0.0\nOTTI_URL=http://192.0.2.10:8787\n",
        )

    def test_minimal_config_cli_writes_outputs(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            out_directory = Path(temporary_directory) / "out"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                exit_code = render_cli.main(
                    [
                        "--config",
                        str(test_constants.MINIMAL_CONFIG_DIRECTORY),
                        "--out",
                        str(out_directory),
                    ]
                )
            self.assertEqual(exit_code, 0)
            otti_env_path = workload_output_path(
                render_constants.OTTI_SERVER_PROJECT,
                render_constants.OUTPUT_WORKLOAD_ENV_FILENAME,
            )
            self.assertTrue((out_directory / otti_env_path).is_file())
            self.assertFalse((out_directory / "ingress").exists())
            self.assertFalse((out_directory / "prometheus").exists())
            self.assertFalse((out_directory / "agents").exists())

    def test_public_domain_without_zone_renders_public_alloy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_config_tree(
                test_constants.MINIMAL_CONFIG_DIRECTORY, temporary_directory
            )
            update_yaml_file(
                config_directory / "instance.yaml",
                add_public_domain_only,
            )
            config = render_schema.load_config(config_directory)
            outputs = render_emitters.render_all(config)
            self.assertIn(render_constants.OUTPUT_AGENT_PUBLIC_ALLOY, outputs)
            self.assertIn(
                r"example\\.org",
                outputs[render_constants.OUTPUT_AGENT_PUBLIC_ALLOY],
            )

    def test_render_targets_yaml_returns_empty_list_when_unconfigured(self):
        config = render_schema.load_config(
            test_constants.MINIMAL_CONFIG_DIRECTORY
        )
        self.assertEqual(
            yaml.safe_load(render_emitters.render_targets_yaml(config)),
            [],
        )

    def test_local_probes_work_without_routes_yaml(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_config_tree(
                test_constants.MINIMAL_CONFIG_DIRECTORY, temporary_directory
            )
            shutil.copy(
                test_constants.FIXTURE_DIRECTORY / "minimal_probes.yaml",
                config_directory / "probes.yaml",
            )
            config = render_schema.load_config(config_directory)
            outputs = render_emitters.render_all(config)
            self.assertIn(render_constants.OUTPUT_TARGETS_YML, outputs)
            targets = yaml.safe_load(
                outputs[render_constants.OUTPUT_TARGETS_YML]
            )
            self.assertEqual(len(targets), 1)
            self.assertEqual(targets[0]["targets"], ["http://192.0.2.10:8787/v1/meta"])
            self.assertEqual(
                targets[0]["labels"][render_constants.KIND_KEY],
                render_constants.KIND_LOCAL,
            )

    def test_otti_server_adds_mesh_override_only_when_host_has_mesh(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_config_tree(
                test_constants.MINIMAL_CONFIG_DIRECTORY, temporary_directory
            )
            update_yaml_file(
                config_directory / "instance.yaml",
                add_mesh_to_minimal_instance,
            )
            update_yaml_file(
                config_directory / "hosts.yaml",
                add_mesh_to_minimal_host,
            )
            config = render_schema.load_config(config_directory)
            outputs = render_emitters.render_all(config)
            override_key = workload_output_path(
                render_constants.OTTI_SERVER_PROJECT,
                render_constants.OUTPUT_WORKLOAD_OVERRIDE_FILENAME,
            )
            self.assertIn(override_key, outputs)
            override = yaml.safe_load(outputs[override_key])
            service = override["services"][render_constants.OTTI_SERVER_PROJECT]
            self.assertEqual(service["ports"], ["198.51.100.10:8787:8787"])
            self.assertEqual(
                service["labels"][render_constants.OTTI_SERVER_MESH_URL_LABEL],
                "http://198.51.100.10:8787/",
            )

    def test_rejects_host_mesh_address_without_instance_mesh_network(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_config_tree(
                test_constants.MINIMAL_CONFIG_DIRECTORY, temporary_directory
            )
            update_yaml_file(
                config_directory / "hosts.yaml",
                add_mesh_to_minimal_host,
            )
            with self.assertRaises(render_schema.ConfigError) as context:
                render_schema.load_config(config_directory)
        self.assertIn("networks.mesh", str(context.exception))

    def test_rejects_native_service_route_when_routes_yaml_absent(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_config_tree(
                test_constants.MINIMAL_CONFIG_DIRECTORY, temporary_directory
            )
            update_yaml_file(
                config_directory / "hosts.yaml",
                add_native_service_with_route,
            )
            with self.assertRaises(render_schema.ConfigError) as context:
                render_schema.load_config(config_directory)
        self.assertIn("unknown route `web`", str(context.exception))

    def test_routes_yaml_still_requires_zone_owner_and_ingress_roles(self):
        cases = (
            (pop_field("zone"), "requires instance.yaml `zone`"),
            (pop_field("owner"), "requires instance.yaml `owner`"),
            (
                pop_role(render_constants.ROLE_INGRESS_EDGE),
                "requires instance.roles.ingress_edge",
            ),
            (
                pop_role(render_constants.ROLE_INGRESS_ROUTING),
                "requires instance.roles.ingress_routing",
            ),
        )
        for mutator, expected_message in cases:
            with self.subTest(expected=expected_message):
                with tempfile.TemporaryDirectory() as temporary_directory:
                    config_directory = copy_config_tree(
                        test_constants.RENDER_EXAMPLE_CONFIG_DIRECTORY,
                        temporary_directory,
                    )
                    update_yaml_file(
                        config_directory / "instance.yaml", mutator
                    )
                    with self.assertRaises(
                        render_schema.ConfigError
                    ) as context:
                        render_schema.load_config(config_directory)
                self.assertIn(expected_message, str(context.exception))

    def test_rejects_optional_template_references_when_unconfigured(self):
        config = render_schema.load_config(
            test_constants.MINIMAL_CONFIG_DIRECTORY
        )
        cases = (
            ("{zone}", "has no zone"),
            ("{forge.git_base}", "has no forge.git_base"),
            ("{route.demo.hostname}", "routes.yaml is not configured"),
        )
        for template, expected_message in cases:
            with self.subTest(template=template):
                config.workloads["hello"]["env"] = {"TEST_VAL": template}
                with self.assertRaises(render_schema.ConfigError) as context:
                    render_workloads.render_workload_env(config, "hello")
                self.assertIn(expected_message, str(context.exception))


class MinimalConfigApplyTest(unittest.TestCase):
    """Verify apply.py target selection and bundle building on minimal configs."""

    def test_apply_lists_workloads_and_builds_otti_server_bundle(self):
        config = render_schema.load_config(
            test_constants.MINIMAL_CONFIG_DIRECTORY
        )
        self.assertEqual(apply_module.ingress_target_map(config), {})
        self.assertEqual(
            target_pairs(
                [
                    "--config",
                    str(test_constants.MINIMAL_CONFIG_DIRECTORY),
                    "--all-workloads",
                ]
            ),
            {("workload", "hello"), ("workload", "otti-server")},
        )
        outputs = render_emitters.render_all(config)
        built = bundle_module.build_bundle(
            config,
            apply_module.workload_target(
                config, render_constants.OTTI_SERVER_PROJECT
            ),
            outputs,
        )
        self.assertIn("compose.yaml", built.files)
        self.assertNotIn(bundle_module.COMPOSE_OVERRIDE_FILENAME, built.files)

    def test_apply_rejects_ingress_flag_when_ingress_not_configured(self):
        exit_code, _, stderr = run_cli(
            [
                "--config",
                str(test_constants.MINIMAL_CONFIG_DIRECTORY),
                "--ingress",
                "all",
                "--list-targets",
            ]
        )
        self.assertNotEqual(exit_code, 0)
        self.assertIn("ingress is not configured", stderr)

    def test_changed_file_targets_ignores_unconfigured_ingress(self):
        config = render_schema.load_config(
            test_constants.MINIMAL_CONFIG_DIRECTORY
        )
        selected = apply_module.changed_file_targets(
            config,
            [
                "config/instance.yaml",
                "platform/ingress/traefik/compose.yaml",
                "platform/ingress/caddy/compose.yaml",
            ],
        )
        self.assertEqual(
            selected,
            {("workload", "hello"), ("workload", "otti-server")},
        )
