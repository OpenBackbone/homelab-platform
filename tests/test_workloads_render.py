"""Behaviour tests for workload, probe and platform rendering."""

import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from tests.common import constant as test_constants
from tests.common.cli_helper import capture_cli_run
from tests.common.render_helper import index_inventory_devices

sys.path.insert(0, str(test_constants.RENDER_MODULE_DIRECTORY))

import render
import render_constants
import render_emitters
import render_schema
import render_workloads


FORBIDDEN_INSTANCE_VALUES = re.compile(
    r"/Users/|BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY|github_pat_|ghp_"
)
EXPECTED_BLUEPRINT_PROJECTS = (
    "gitea",
    "observability",
    "otti-dashboard",
    "otti-server",
)


def copy_example_config(destination):
    """Copy the synthetic example config into a temporary directory."""
    target = Path(destination) / "config"
    shutil.copytree(test_constants.RENDER_EXAMPLE_CONFIG_DIRECTORY, target)
    return target


def load_yaml_document(path):
    """Load a YAML document used by a test mutation."""
    return yaml.safe_load(path.read_text(encoding=render_constants.UTF8_ENCODING))


def write_yaml_document(path, document):
    """Write a mutated YAML document back to a temporary config copy."""
    path.write_text(
        yaml.safe_dump(document, sort_keys=False),
        encoding=render_constants.UTF8_ENCODING,
    )


def update_yaml_document(path, updater):
    """Apply updater to the parsed document at path."""
    document = load_yaml_document(path)
    updater(document)
    write_yaml_document(path, document)


def load_example_config(routes_updater=None, hosts_updater=None,
                        probes_updater=None, instance_updater=None,
                        workloads_updater=None):
    """Load the example config, optionally mutating one config file."""
    with tempfile.TemporaryDirectory() as temporary_directory:
        config_directory = copy_example_config(temporary_directory)
        for name, updater in (
            ("routes.yaml", routes_updater),
            ("hosts.yaml", hosts_updater),
            ("probes.yaml", probes_updater),
            ("instance.yaml", instance_updater),
        ):
            if updater is not None:
                update_yaml_document(config_directory / name, updater)
        if workloads_updater is not None:
            for path in sorted(
                (config_directory / "workloads").glob("*.yaml")
            ):
                update_yaml_document(path, workloads_updater)
        return render_schema.load_config(config_directory)


class EndpointDerivationTest(unittest.TestCase):
    """Native service endpoints derive URLs and reject ambiguous input."""

    def test_lan_and_mesh_endpoints_derive_urls(self):
        def mutate(document):
            service = document["hosts"][2]["otti"]["native_services"][0]
            service["lan_endpoint"] = {
                "scheme": "http",
                "port": 4321,
                "path": "/api",
            }
            service["mesh_endpoint"] = {"scheme": "http", "port": 4321}

        config = load_example_config(hosts_updater=mutate)
        service = config.hosts_by_id["worker-01"]["otti"][
            render_constants.NATIVE_SERVICES_KEY
        ][0]
        self.assertEqual(service["metadata"]["lan_url"], "http://192.0.2.20:4321/api")
        self.assertEqual(service["metadata"]["mesh_url"], "http://198.51.100.20:4321")
        document = render_emitters.build_otti_agent_document(
            config, config.hosts_by_id["worker-01"]
        )
        rendered = document[render_constants.NATIVE_SERVICES_KEY][0]
        self.assertEqual(
            rendered["metadata"]["lan_url"], "http://192.0.2.20:4321/api"
        )

    def test_rejects_endpoint_and_metadata_url_together(self):
        def mutate(document):
            service = document["hosts"][2]["otti"]["native_services"][0]
            service["lan_endpoint"] = {"scheme": "http"}
            service["metadata"]["lan_url"] = "http://192.0.2.20/"

        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(hosts_updater=mutate)
        self.assertIn("sets both `lan_endpoint` and metadata.lan_url",
                      str(context.exception))

    def test_rejects_endpoint_without_host_address(self):
        def mutate(document):
            document["hosts"][0]["otti"] = {
                "server": "mesh",
                "native_services": [{
                    "name": "edge-tool",
                    "metadata": {
                        "designation": "tool",
                        "access_scope": "private",
                    },
                    "lan_endpoint": {"scheme": "http"},
                }],
            }

        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(hosts_updater=mutate)
        message = str(context.exception)
        self.assertIn("lan_endpoint", message)
        self.assertIn("has no lan address", message)

    def test_rejects_endpoint_with_invalid_scheme(self):
        def mutate(document):
            service = document["hosts"][2]["otti"]["native_services"][0]
            service["lan_endpoint"] = {"scheme": "HTTP bad"}

        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(hosts_updater=mutate)
        self.assertIn("lan_endpoint", str(context.exception))


class NativeServiceLabelTest(unittest.TestCase):
    """svc: labels must reference declared hosts."""

    def test_accepts_declared_host(self):
        def mutate(document):
            document["hosts"][2]["otti"]["native_services"][0]["labels"] = {
                test_constants.TEST_SERVICE_LABEL_KEY:
                    test_constants.TEST_DECLARED_SERVICE_TARGET,
            }

        config = load_example_config(hosts_updater=mutate)
        self.assertIn(
            "gitea",
            config.hosts_by_id["worker-01"]["otti"][
                render_constants.NATIVE_SERVICES_KEY
            ][0]["labels"][test_constants.TEST_SERVICE_LABEL_KEY],
        )

    def test_rejects_unknown_host(self):
        def mutate(document):
            document["hosts"][2]["otti"]["native_services"][0]["labels"] = {
                test_constants.TEST_SERVICE_LABEL_KEY:
                    test_constants.TEST_UNKNOWN_SERVICE_TARGET,
            }

        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(hosts_updater=mutate)
        self.assertIn("references unknown host `missing-host`",
                      str(context.exception))

    def test_rejects_malformed_service_target(self):
        def mutate(document):
            document["hosts"][2]["otti"]["native_services"][0]["labels"] = {
                test_constants.TEST_SERVICE_LABEL_KEY:
                    test_constants.TEST_MALFORMED_SERVICE_TARGET,
            }

        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(hosts_updater=mutate)
        self.assertIn(
            "malformed service target "
            f"`{test_constants.TEST_MALFORMED_SERVICE_TARGET}`",
            str(context.exception),
        )


class HostLabelTest(unittest.TestCase):
    """Host otti.labels render as top-level agent config labels."""

    def test_renders_configured_labels(self):
        expected_labels = {
            test_constants.TEST_HOST_LABEL_KEY:
                test_constants.TEST_HOST_LABEL_VALUE,
        }

        def mutate(document):
            document["hosts"][1]["otti"][render_constants.LABELS_KEY] = (
                expected_labels
            )

        config = load_example_config(hosts_updater=mutate)
        host = config.hosts_by_id["control-01"]
        self.assertEqual(
            host["otti"][render_constants.LABELS_KEY], expected_labels
        )
        document = render_emitters.build_otti_agent_document(config, host)
        self.assertEqual(
            document[render_constants.LABELS_KEY], expected_labels
        )

    def test_omits_labels_when_empty_or_absent(self):
        for labels in (None, {}):
            with self.subTest(labels=labels):
                def mutate(document, labels=labels):
                    if labels is None:
                        document["hosts"][1]["otti"].pop(
                            render_constants.LABELS_KEY
                        )
                    else:
                        document["hosts"][1]["otti"][
                            render_constants.LABELS_KEY
                        ] = labels

                config = load_example_config(hosts_updater=mutate)
                host = config.hosts_by_id["control-01"]
                self.assertEqual(host["otti"][render_constants.LABELS_KEY], {})
                document = render_emitters.build_otti_agent_document(
                    config, host
                )
                self.assertNotIn(render_constants.LABELS_KEY, document)

    def test_rejects_unknown_or_malformed_service_reference(self):
        for value, expected_message in (
            (
                test_constants.TEST_UNKNOWN_SERVICE_TARGET,
                "host `control-01` label "
                f"`{test_constants.TEST_HOST_LABEL_KEY}` "
                "references unknown host `missing-host`",
            ),
            (
                test_constants.TEST_MALFORMED_SERVICE_TARGET,
                "host `control-01` label "
                f"`{test_constants.TEST_HOST_LABEL_KEY}` "
                "has malformed service target "
                f"`{test_constants.TEST_MALFORMED_SERVICE_TARGET}`",
            ),
        ):
            with self.subTest(value=value):
                def mutate(document, value=value):
                    document["hosts"][1]["otti"][render_constants.LABELS_KEY] = {
                        test_constants.TEST_HOST_LABEL_KEY: value,
                    }

                with self.assertRaises(render_schema.ConfigError) as context:
                    load_example_config(hosts_updater=mutate)
                self.assertIn(expected_message, str(context.exception))


class InventoryRenderTest(unittest.TestCase):
    """Inventory transports and optional mac hints render deterministically."""

    def test_adb_and_ssh_transports_render_with_optional_mac_address(self):
        cases = (
            (
                render_constants.TRANSPORT_ADB,
                render_constants.TARGET_KEY,
                test_constants.TEST_ADB_TARGET,
            ),
            (
                render_constants.TRANSPORT_SSH,
                render_constants.DESTINATION_KEY,
                test_constants.TEST_SSH_DESTINATION,
            ),
        )
        for transport_type, field_key, field_value in cases:
            with self.subTest(transport_type=transport_type):
                def mutate(
                    document, transport_type=transport_type,
                    field_key=field_key, field_value=field_value,
                ):
                    inventory = document["hosts"][3]["otti"]["inventory"]
                    inventory[render_constants.MAC_ADDRESS_KEY] = (
                        test_constants.TEST_MAC_ADDRESS
                    )
                    inventory[render_constants.TRANSPORT_KEY] = {
                        render_constants.TYPE_KEY: transport_type,
                        field_key: field_value,
                    }

                config = load_example_config(hosts_updater=mutate)
                inventory = render_emitters.build_inventory_document(config)
                device = inventory[render_constants.DEVICES_KEY][0]
                self.assertEqual(
                    device[render_constants.MAC_ADDRESS_KEY],
                    test_constants.TEST_MAC_ADDRESS,
                )
                self.assertEqual(
                    device[render_constants.TRANSPORT_KEY],
                    {
                        render_constants.TYPE_KEY: transport_type,
                        field_key: field_value,
                    },
                )

    def test_ipv6_inventory_addresses_are_accepted_and_normalized(self):
        def mutate(document):
            for host_index in (4, 5):
                document["hosts"][host_index]["otti"]["inventory"][
                    render_constants.TRANSPORT_KEY
                ][render_constants.ADDRESS_KEY] = (
                    test_constants.TEST_NONCANONICAL_IPV6_ADDRESS
                )

        config = load_example_config(hosts_updater=mutate)
        inventory = render_emitters.build_inventory_document(config)
        devices = index_inventory_devices(inventory)
        for device_id in (
            test_constants.EXPECTED_EXAMPLE_PING_DEVICE_ID,
            test_constants.EXPECTED_EXAMPLE_TCP_DEVICE_ID,
        ):
            with self.subTest(device_id=device_id):
                self.assertEqual(
                    devices[device_id][render_constants.TRANSPORT_KEY][
                        render_constants.ADDRESS_KEY
                    ],
                    test_constants.TEST_IPV6_ADDRESS,
                )

    def test_accepts_tcp_port_bounds(self):
        for port in (
            test_constants.TEST_TCP_PORT_LOW,
            test_constants.TEST_TCP_PORT_HIGH,
        ):
            with self.subTest(port=port):
                def mutate(document, port=port):
                    document["hosts"][5]["otti"]["inventory"][
                        render_constants.TRANSPORT_KEY
                    ][render_constants.PORT_KEY] = port

                config = load_example_config(hosts_updater=mutate)
                inventory = render_emitters.build_inventory_document(config)
                devices = index_inventory_devices(inventory)
                tcp_device = devices[
                    test_constants.EXPECTED_EXAMPLE_TCP_DEVICE_ID
                ]
                self.assertEqual(
                    tcp_device[render_constants.TRANSPORT_KEY][
                        render_constants.PORT_KEY
                    ],
                    port,
                )


class ProbeConfigTest(unittest.TestCase):
    """Route-derived and internal probes render with effective modules."""

    def test_route_probe_inherits_host_port_and_route_module(self):
        def update_routes(document):
            document["routes"][0]["probe_module"] = "http_grafana_login"

        def update_probes(document):
            document["probes"].append({
                "service": "app-inherited",
                "route": "app",
                "path": "/status",
            })
            document["probes"].append({
                "service": "app-explicit",
                "route": "app",
                "path": "/custom",
                "module": "http_2xx",
            })
            document["probes"].append({
                "service": "demo-local",
                "route": "demo",
            })

        config = load_example_config(
            routes_updater=update_routes,
            probes_updater=update_probes,
        )
        probes = {probe["service"]: probe for probe in config.probes}
        self.assertEqual(probes["app-inherited"]["host"], "control-01")
        self.assertEqual(probes["app-inherited"]["port"], 8080)
        self.assertEqual(probes["app-inherited"]["module"], "http_grafana_login")
        self.assertEqual(
            render_schema.local_probe_target(
                config.hosts_by_id["control-01"], probes["app-inherited"]
            ),
            "http://192.0.2.10:8080/status",
        )
        self.assertEqual(probes["app-explicit"]["module"], "http_2xx")
        self.assertEqual(probes["demo-local"]["port"], 8081)

        entries = render_emitters.build_probe_entries(config)
        external_app = next(
            entry for entry in entries
            if entry[render_constants.KIND_KEY] == render_constants.KIND_EXTERNAL
            and entry[render_constants.TARGET_KEY] == "https://app.example.com/health/"
        )
        self.assertEqual(
            external_app[render_constants.PROBE_MODULE_KEY],
            "http_grafana_login",
        )

    def test_tcp_connect_route_probe_inherits_route_port(self):
        def update_probes(document):
            document["probes"].append({
                "service": "app-tcp",
                "route": "app",
                "module": "tcp_connect",
            })

        config = load_example_config(probes_updater=update_probes)
        probe = next(
            item for item in config.probes if item["service"] == "app-tcp"
        )
        self.assertEqual(probe["host"], "control-01")
        self.assertEqual(probe["port"], 8080)
        self.assertEqual(probe["module"], "tcp_connect")
        self.assertIsNone(probe["scheme"])
        self.assertIsNone(probe["path"])
        self.assertEqual(
            render_schema.local_probe_target(
                config.hosts_by_id["control-01"], probe
            ),
            "192.0.2.10:8080",
        )

    def test_internal_target_probe_keeps_url_and_no_host(self):
        def update_probes(document):
            document["probes"].append({
                "service": "internal-ready",
                "internal_target": "http://loki:3100/ready",
                "module": "http_2xx",
            })

        config = load_example_config(probes_updater=update_probes)
        probe = next(
            item for item in config.probes
            if item["service"] == "internal-ready"
        )
        self.assertIsNone(probe["host"])
        self.assertEqual(probe["internal_target"], "http://loki:3100/ready")
        entries = render_emitters.build_probe_entries(config)
        internal = next(
            entry for entry in entries
            if entry[render_constants.SERVICE_KEY] == "internal-ready"
        )
        self.assertEqual(
            internal[render_constants.TARGET_KEY], "http://loki:3100/ready"
        )
        rendered_targets = yaml.safe_load(
            render_emitters.render_targets_yaml(config)
        )
        self.assertTrue(any(
            entry["targets"] == ["http://loki:3100/ready"]
            for entry in rendered_targets
        ))

    def test_unknown_probe_route_is_rejected(self):
        def update_probes(document):
            document["probes"].append({
                "service": "missing-route",
                "route": "missing",
            })

        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(probes_updater=update_probes)
        self.assertIn("unknown route `missing`", str(context.exception))

class WorkloadImagePinTest(unittest.TestCase):
    """Pinned workload images render as IMAGE and validate at load time."""

    def test_unqualified_image_uses_example_forge_registry(self):
        config = load_example_config()
        env_text = render_workloads.render_workload_env(config, "demo")
        self.assertEqual(
            env_text,
            "DEMO_MESSAGE=hello\n"
            "IMAGE=registry.example.test/lab/demo:sha-000000000001\n",
        )

    def test_qualified_image_is_rendered_unchanged(self):
        image = "ghcr.io/example/demo:sha-000000000002"
        config = load_example_config(
            workloads_updater=lambda document: document.update(image=image)
        )
        env_text = render_workloads.render_workload_env(config, "demo")
        self.assertIn(f"IMAGE={image}\n", env_text)

    def test_rejects_local_tag(self):
        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(
                workloads_updater=lambda document: document.update(
                    image="demo:local"
                )
            )
        self.assertIn(":local", str(context.exception))

    def test_rejects_latest_tag(self):
        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(
                workloads_updater=lambda document: document.update(
                    image="demo:latest"
                )
            )
        self.assertIn(":latest", str(context.exception))

    def test_rejects_untagged_image(self):
        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(
                workloads_updater=lambda document: document.update(
                    image="demo"
                )
            )
        self.assertIn("explicit tag", str(context.exception))

    def test_rejects_unqualified_image_without_forge_registry(self):
        with self.assertRaises(render_schema.ConfigError) as context:
            load_example_config(
                instance_updater=lambda document: document["forge"].pop(
                    "registry", None
                )
            )
        self.assertIn("forge.registry", str(context.exception))

    def test_rejects_image_in_workload_env(self):
        for remove_image in (False, True):
            def mutate(document, remove_image=remove_image):
                if remove_image:
                    document.pop("image", None)
                document.setdefault("env", {})["IMAGE"] = "app:latest"

            with self.subTest(remove_image=remove_image):
                with self.assertRaises(render_schema.ConfigError) as context:
                    load_example_config(workloads_updater=mutate)
                message = str(context.exception)
                self.assertIn("$.env.IMAGE", message)
                self.assertIn("top-level `image:`", message)

    def test_env_cannot_clobber_derived_image(self):
        config = load_example_config()
        config.workloads["demo"]["env"]["IMAGE"] = "app:latest"
        env_text = render_workloads.render_workload_env(config, "demo")
        self.assertIn(
            "IMAGE=registry.example.test/lab/demo:sha-000000000001\n",
            env_text,
        )
        self.assertNotIn("app:latest", env_text)

    def test_rejects_malformed_image_references(self):
        for image in (
            "App:sha-1234",
            ":sha-1234",
            "app::tag",
            "app@sha256:bad",
            "a//b:sha-1",
        ):
            with self.subTest(image=image):
                with self.assertRaises(render_schema.ConfigError):
                    load_example_config(
                        workloads_updater=lambda document, image=image:
                            document.update(image=image)
                    )

    def test_accepts_digest_and_qualified_tag_pinned_images(self):
        digest = "sha256:" + "a" * 64
        for image, expected in (
            (
                f"app@{digest}",
                f"IMAGE=registry.example.test/lab/app@{digest}\n",
            ),
            (
                f"registry.example.test/lab/demo@{digest}",
                f"IMAGE=registry.example.test/lab/demo@{digest}\n",
            ),
            (
                "192.0.2.10:3000/lab/app:sha-1234",
                "IMAGE=192.0.2.10:3000/lab/app:sha-1234\n",
            ),
        ):
            with self.subTest(image=image):
                config = load_example_config(
                    workloads_updater=lambda document, image=image:
                        document.update(image=image)
                )
                env_text = render_workloads.render_workload_env(
                    config, "demo"
                )
                self.assertIn(expected, env_text)


class EnvTemplateTest(unittest.TestCase):
    """Workload env templates resolve generic refs with defined precedence."""

    def render_demo_env(self, env):
        config = load_example_config(
            workloads_updater=lambda document: document.setdefault(
                "env", {}
            ).update(env)
        )
        return render_workloads.render_workload_env(config, "demo")

    def load_overlay_config(self, service_env, workload_env):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        config_directory = copy_example_config(root)
        overlay = root / "overlays" / "demo"
        overlay.mkdir(parents=True)
        write_yaml_document(
            overlay / "service.yaml",
            {"compose": "compose.yaml", "env": service_env},
        )
        (overlay / "compose.yaml").write_text(
            "name: demo\nservices:\n  demo:\n"
            "    image: demo:sha-000000000001\n"
            "    environment:\n"
            "      HOST_MESH_IP: \"${HOST_MESH_IP:?}\"\n",
            encoding=render_constants.UTF8_ENCODING,
        )
        update_yaml_document(
            config_directory / "instance.yaml",
            lambda document: document.update(
                blueprint_directories=["../overlays"]
            ),
        )
        update_yaml_document(
            config_directory / "workloads" / "demo.yaml",
            lambda document: document.setdefault("env", {}).update(
                workload_env
            ),
        )
        return render_schema.load_config(config_directory)

    def test_resolves_all_reference_kinds(self):
        env_text = self.render_demo_env({
            "HOST_ID": "{host.control-01.id}",
            "HOST_LAN": "{host.control-01.lan}",
            "HOST_MESH": "{host.edge-01.mesh}",
            "HOST_PUBLIC": "{host.edge-01.public}",
            "WORKLOAD_HOST": "{workload.demo.host}",
            "WORKLOAD_LAN": "{workload.demo.lan}",
            "WORKLOAD_MESH": "{workload.demo.mesh}",
            "ROLE_ID": "{role.ingress_edge.id}",
            "ROLE_MESH": "{role.ingress_edge.mesh}",
            "ROLE_PUBLIC": "{role.ingress_edge.public}",
            "ROUTING_ID": "{role.ingress_routing.id}",
            "ROUTE_HOSTNAME": "{route.app.hostname}",
            "ROUTE_COMPOSE_HOSTNAME": "{route.demo.hostname}",
            "ZONE": "{zone}",
            "GIT_BASE": "{forge.git_base}",
            "COMBINED": "{host.edge-01.id}@{role.ingress_edge.mesh}:{zone}",
        })
        for expected in (
            "HOST_ID=control-01\n",
            "HOST_LAN=192.0.2.10\n",
            "HOST_MESH=198.51.100.1\n",
            "HOST_PUBLIC=203.0.113.10\n",
            "WORKLOAD_HOST=control-01\n",
            "WORKLOAD_LAN=192.0.2.10\n",
            "WORKLOAD_MESH=198.51.100.10\n",
            "ROLE_ID=edge-01\n",
            "ROLE_MESH=198.51.100.1\n",
            "ROLE_PUBLIC=203.0.113.10\n",
            "ROUTING_ID=control-01\n",
            "ROUTE_HOSTNAME=app.example.com\n",
            "ROUTE_COMPOSE_HOSTNAME=demo.example.com\n",
            "ZONE=example.com\n",
            "GIT_BASE=ssh://git@git.example.com:222/\n",
            "COMBINED=edge-01@198.51.100.1:example.com\n",
        ):
            self.assertIn(expected, env_text)

    def test_rejects_unknown_and_malformed_references(self):
        cases = (
            ("{host.missing.id}", "unknown host `missing`"),
            ("{host.control-01.bogus}", "unknown reference"),
            ("{host.control-01}", "unknown reference"),
            ("{host.control-01.public}", "has no public address"),
            ("{workload.missing.host}", "unknown workload `missing`"),
            ("{role.missing.id}", "unknown role `missing`"),
            ("{role.ingress_edge.lan}", "has no lan address"),
            ("{route.missing.hostname}", "missing route `missing`"),
            ("{route.app.bogus}", "unknown reference"),
            ("{bogus.value}", "unknown reference"),
            ("{unknown}", "unknown reference"),
            ("{host.control-01.lan", "malformed template"),
            ("prefix}", "malformed template"),
        )
        for template, expected in cases:
            with self.subTest(template=template):
                with self.assertRaises(render_schema.ConfigError) as context:
                    self.render_demo_env({"BAD_REF": template})
                message = str(context.exception)
                self.assertIn("env `BAD_REF`", message)
                self.assertIn(expected, message)

    def test_blueprint_env_overrides_builtin_and_workload_env_wins(self):
        config = self.load_overlay_config(
            {
                "HOST_LAN_IP": "{role.ingress_edge.mesh}",
                "BLUEPRINT_ONLY": "{route.demo.hostname}",
                "WORKLOAD_OVERRIDE": "from-blueprint",
            },
            {"WORKLOAD_OVERRIDE": "from-workload"},
        )
        env_text = render_workloads.render_workload_env(config, "demo")
        self.assertIn("HOST_LAN_IP=198.51.100.1\n", env_text)
        self.assertIn("HOST_MESH_IP=198.51.100.10\n", env_text)
        self.assertIn("BLUEPRINT_ONLY=demo.example.com\n", env_text)
        self.assertIn("WORKLOAD_OVERRIDE=from-workload\n", env_text)
        self.assertNotIn("from-blueprint", env_text)

    def test_rejects_invalid_blueprint_service_env(self):
        cases = (
            ("scalar", "compose: compose.yaml\nenv: scalar\n", "env must be a mapping"),
            ("key", "compose: compose.yaml\nenv:\n  1BAD: value\n", "invalid env key"),
            ("value", "compose: compose.yaml\nenv:\n  GOOD: 1\n", "must be a string"),
        )
        for name, manifest, expected in cases:
            with self.subTest(case=name):
                temporary = tempfile.TemporaryDirectory()
                self.addCleanup(temporary.cleanup)
                root = Path(temporary.name)
                config_directory = copy_example_config(root)
                overlay = root / "overlays" / "demo"
                overlay.mkdir(parents=True)
                (overlay / "service.yaml").write_text(
                    manifest, encoding=render_constants.UTF8_ENCODING
                )
                update_yaml_document(
                    config_directory / "instance.yaml",
                    lambda document: document.update(
                        blueprint_directories=["../overlays"]
                    ),
                )
                config = render_schema.load_config(config_directory)
                with self.assertRaises(render_schema.ConfigError) as context:
                    render_workloads.render_workload_env(config, "demo")
                self.assertIn(expected, str(context.exception))


class ScrapeRenderTest(unittest.TestCase):
    """Pipeline workloads render static Prometheus scrape jobs."""

    def load_scrape_config(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        config_directory = copy_example_config(root)
        update_yaml_document(
            config_directory / "workloads" / "demo.yaml",
            lambda document: document.update(
                scrape={
                    "job": "demo-metrics",
                    "port": 9000,
                    "labels": {"service": "demo"},
                }
            ),
        )
        update_yaml_document(
            config_directory / "workloads" / "worker-agent.yaml",
            lambda document: document.update(
                scrape={"job": "manual-metrics", "port": 9300}
            ),
        )
        write_yaml_document(
            config_directory / "workloads" / "zeta.yaml",
            {
                "format": 1,
                "host": "worker-01",
                "scrape": {"job": "zeta-metrics", "port": 9100},
            },
        )
        write_yaml_document(
            config_directory / "workloads" / "alpha.yaml",
            {
                "format": 1,
                "host": "control-01",
                "scrape": {
                    "job": "alpha-metrics",
                    "port": 9200,
                    "labels": {"tier": "alpha"},
                },
            },
        )
        update_yaml_document(
            config_directory / "hosts.yaml",
            lambda document: document["hosts"][1].update(
                monitoring={"node_exporter_job_host": "control-job"}
            ),
        )
        return render_schema.load_config(config_directory)

    def test_renders_static_jobs_after_unix_and_in_project_order(self):
        config = self.load_scrape_config()
        document = yaml.safe_load(
            render_workloads.render_observability_prometheus(config)
        )
        jobs = document["scrape_configs"]
        self.assertEqual(
            [job["job_name"] for job in jobs],
            [
                "blackbox",
                "prometheus",
                "loki",
                "grafana",
                "integrations/unix",
                "alpha-metrics",
                "demo-metrics",
                "zeta-metrics",
            ],
        )
        by_name = {job["job_name"]: job for job in jobs}
        self.assertEqual(
            by_name["integrations/unix"]["static_configs"],
            [{
                "targets": ["192.0.2.10:9100"],
                "labels": {"host": "control-job"},
            }],
        )
        self.assertEqual(
            by_name["alpha-metrics"]["static_configs"],
            [{
                "targets": ["192.0.2.10:9200"],
                "labels": {"tier": "alpha"},
            }],
        )
        self.assertEqual(
            by_name["demo-metrics"]["static_configs"],
            [{
                "targets": ["192.0.2.10:9000"],
                "labels": {"service": "demo"},
            }],
        )
        self.assertEqual(
            by_name["zeta-metrics"]["static_configs"],
            [{"targets": ["192.0.2.20:9100"]}],
        )
        self.assertNotIn("manual-metrics", by_name)

    def test_rejects_invalid_scrape_definitions(self):
        invalid = (
            {"job": "bad job", "port": 9000},
            {"job": "demo", "port": 0},
            {"job": "demo", "port": 65536},
            {"job": "demo", "port": 9000, "labels": {"bad key": "value"}},
            {"job": "demo", "port": 9000, "extra": "field"},
            {"job": "demo"},
        )
        for scrape in invalid:
            with self.subTest(scrape=scrape):
                with self.assertRaises(render_schema.ConfigError):
                    load_example_config(
                        workloads_updater=lambda document, scrape=scrape:
                            document.update(scrape=scrape)
                    )


class ExampleWorkloadRenderTest(unittest.TestCase):
    """The synthetic example renders workload outputs without real values."""

    def test_example_workload_outputs_use_example_values(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory) / "out"
            exit_code, _, stderr = capture_cli_run(
                render.main,
                [
                    "--config",
                    str(test_constants.RENDER_EXAMPLE_CONFIG_DIRECTORY),
                    "--out",
                    str(output_directory),
                ],
            )
            self.assertEqual(exit_code, 0)
            self.assertEqual(stderr, "")
            demo_env = (
                output_directory / "workloads/demo/.env"
            ).read_text(encoding=render_constants.UTF8_ENCODING)
            self.assertEqual(
                demo_env,
                "DEMO_MESSAGE=hello\n"
                "IMAGE=registry.example.test/lab/demo:sha-000000000001\n",
            )
            demo_override = yaml.safe_load(
                (
                    output_directory / "workloads/demo/compose.override.yaml"
                ).read_text(encoding=render_constants.UTF8_ENCODING)
            )
            labels = demo_override["services"]["demo"]["labels"]
            self.assertEqual(
                labels["io.otti.route.demo.host"], "demo.example.com"
            )
            self.assertNotIn(" ", labels["io.otti.route.demo.via"])
            self.assertEqual(labels["traefik.enable"], "true")
            self.assertTrue(
                (output_directory / "workloads/demo/.env").is_file()
            )
            self.assertFalse(
                (output_directory / "workloads/worker-agent").exists()
            )
            self.assertEqual(
                render_constants.OUTPUT_AGENT_PUBLIC_ALLOY,
                "agents/observability-agent/hosts/public.alloy",
            )
            self.assertTrue(
                (
                    output_directory
                    / "agents/observability-agent/hosts/public.alloy"
                ).is_file()
            )
            self.assertFalse(
                (
                    output_directory
                    / "agents/observability-agent/public.alloy"
                ).exists()
            )
            public_alloy = (
                output_directory
                / render_constants.OUTPUT_AGENT_PUBLIC_ALLOY
            ).read_text(encoding=render_constants.UTF8_ENCODING)
            self.assertNotIn("__ZONE_REGEX__", public_alloy)
            self.assertIn("example\\\\.com", public_alloy)
            self.assertFalse(
                (
                    output_directory
                    / render_constants.OUTPUT_OBSERVABILITY_PROMETHEUS
                ).exists()
            )

    def test_public_domain_overrides_zone_in_public_alloy(self):
        config = load_example_config(
            instance_updater=lambda document: document.update(
                {"public_domain": "public.example.com"}
            )
        )
        text = render_workloads.render_public_alloy(config)
        self.assertIn("public\\.example\\.com", text.replace("\\\\", "\\"))
        self.assertNotIn("example\\.com)\"", text)


class StaticPlatformTest(unittest.TestCase):
    """Folded platform files stay generic and valid."""

    def test_platform_files_hold_no_instance_values(self):
        platform_directory = test_constants.RENDER_MODULE_DIRECTORY.parent
        for path in sorted(platform_directory.rglob("*")):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            text = path.read_text(encoding=render_constants.UTF8_ENCODING)
            self.assertIsNone(
                FORBIDDEN_INSTANCE_VALUES.search(text), path
            )
            if path.suffix in {".yaml", ".yml"}:
                self.assertIsInstance(yaml.safe_load(text), dict, path)

    def test_blueprints_are_generic_and_reference_workload_config(self):
        blueprint_directory = (
            test_constants.RENDER_MODULE_DIRECTORY.parent / "blueprints"
        )
        projects = sorted(
            path.name for path in blueprint_directory.iterdir()
            if path.is_dir()
        )
        self.assertEqual(tuple(projects), EXPECTED_BLUEPRINT_PROJECTS)
        for project in EXPECTED_BLUEPRINT_PROJECTS:
            directory = blueprint_directory / project
            self.assertTrue((directory / "README.md").is_file(), project)
            service_path = directory / "service.yaml"
            self.assertTrue(service_path.is_file(), project)
            header = "\n".join(
                service_path.read_text(
                    encoding=render_constants.UTF8_ENCODING
                ).splitlines()[:2]
            )
            self.assertIn(f"config/workloads/{project}.yaml", header)
            compose_path = directory / "compose.yaml"
            if not compose_path.is_file():
                compose_path = directory / "docker-compose.yml"
            self.assertTrue(compose_path.is_file(), project)
            compose_text = compose_path.read_text(
                encoding=render_constants.UTF8_ENCODING
            )
            self.assertNotIn("io.otti.route.", compose_text)
            self.assertNotIn("io.otti.depends_on.alloy-", compose_text)

    def test_blueprints_have_no_local_image_references(self):
        blueprint_directory = (
            test_constants.RENDER_MODULE_DIRECTORY.parent / "blueprints"
        )
        for project in EXPECTED_BLUEPRINT_PROJECTS:
            directory = blueprint_directory / project
            compose_path = directory / "compose.yaml"
            if not compose_path.is_file():
                compose_path = directory / "docker-compose.yml"
            compose_document = yaml.safe_load(
                compose_path.read_text(encoding=render_constants.UTF8_ENCODING)
            )
            self.assertIsInstance(compose_document, dict, compose_path)
            for service_name, service in (
                compose_document.get("services") or {}
            ).items():
                if not isinstance(service, dict):
                    continue
                image = service.get("image")
                if isinstance(image, str):
                    self.assertNotIn(
                        ":local", image, f"{compose_path}: {service_name}"
                    )
            service_document = yaml.safe_load(
                (directory / "service.yaml").read_text(
                    encoding=render_constants.UTF8_ENCODING
                )
            )
            build = service_document.get("build")
            if isinstance(build, dict):
                image = build.get("image")
                if isinstance(image, str):
                    self.assertNotIn(
                        ":local", image,
                        f"{directory / 'service.yaml'}: build.image",
                    )

    def test_agent_and_otti_tools_have_expected_interfaces(self):
        platform_directory = test_constants.RENDER_MODULE_DIRECTORY.parent
        observability = platform_directory / "agents" / "observability-agent"
        template = (
            observability / "hosts" / "public.alloy.tmpl"
        ).read_text(encoding=render_constants.UTF8_ENCODING)
        self.assertIn("__ZONE_REGEX__", template)
        install_linux = (observability / "install-linux.sh").read_text(
            encoding=render_constants.UTF8_ENCODING
        )
        self.assertIn("LOKI_ADDR", install_linux)
        self.assertIn("PROM_ADDR", install_linux)
        self.assertIn("required", install_linux)
        otti = platform_directory / "otti"
        install_agent = (otti / "install-agent.sh").read_text(
            encoding=render_constants.UTF8_ENCODING
        )
        self.assertIn("--config-dir", install_agent)
        refresh = (otti / "refresh-agentless.sh").read_text(
            encoding=render_constants.UTF8_ENCODING
        )
        self.assertIn("OTTI_SERVER:?", refresh)
        self.assertFalse((otti / ".gitignore").exists())
        self.assertFalse((otti / "hosts").exists())
        self.assertFalse((otti / "inventory.yaml").exists())
        notifications = (
            platform_directory / "blueprints" / "observability" / "grafana"
            / "provisioning" / "alerting" / "notifications.yaml"
        ).read_text(encoding=render_constants.UTF8_ENCODING)
        self.assertNotIn("GRAFANA_ROOT_URL", notifications)
        self.assertIn("${GF_SERVER_ROOT_URL}", notifications)

    def test_otti_dashboard_blueprint_renders_expected_env(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_example_config(temporary_directory)
            write_yaml_document(
                config_directory / "workloads" / "observability.yaml",
                {"format": 1, "host": "worker-01"},
            )
            write_yaml_document(
                config_directory / "workloads" / "otti-dashboard.yaml",
                {
                    "format": 1,
                    "image": "ghcr.io/openbackbone/otti-dashboard:0.1.0",
                    "host": "control-01",
                    "env": {
                        "DASHBOARD_OTTI_URL": "http://{role.otti_server.lan}:8787",
                    },
                },
            )

            def add_grafana_route(document):
                document["routes"].append({
                    "name": "grafana",
                    "hostname": "grafana.example.com",
                    "access": "browser-mfa",
                    "via": "traefik",
                    "target": {"host": "worker-01", "port": 3000},
                })

            update_yaml_document(
                config_directory / "routes.yaml", add_grafana_route
            )
            config = render_schema.load_config(config_directory)
            env_text = render_workloads.render_workload_env(
                config, "otti-dashboard"
            )
            self.assertIn(
                "IMAGE=ghcr.io/openbackbone/otti-dashboard:0.1.0\n", env_text
            )
            self.assertIn("HOST_LAN_IP=192.0.2.10\n", env_text)
            self.assertIn("OTTI_SERVER_HOST=control-01\n", env_text)
            self.assertIn("OBSERVABILITY_HOST=worker-01\n", env_text)
            self.assertIn("PROMETHEUS_URL=http://192.0.2.20:9090\n", env_text)
            self.assertIn("GRAFANA_URL=https://grafana.example.com\n", env_text)
            self.assertIn(
                "DASHBOARD_OTTI_URL=http://192.0.2.10:8787\n", env_text
            )


if __name__ == "__main__":
    unittest.main()
