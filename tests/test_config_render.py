"""Behaviour tests for platform/render/render.py and the instance config."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from tests.common import constant as test_constants
from tests.common.cli_helper import capture_cli_run

sys.path.insert(0, str(test_constants.RENDER_MODULE_DIRECTORY))

import render
import render_constants
import render_emitters
import render_schema
import render_workloads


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


def copy_example_config(destination):
    """Copy the synthetic example config into a temporary directory."""
    target = Path(destination) / "config"
    shutil.copytree(test_constants.RENDER_EXAMPLE_CONFIG_DIRECTORY, target)
    return target


class ValidationTest(unittest.TestCase):
    """Invalid config directories are rejected with targeted errors."""

    def test_example_config_validates(self):
        config = render_schema.load_config(
            test_constants.RENDER_EXAMPLE_CONFIG_DIRECTORY
        )
        self.assertEqual(tuple(sorted(config.workloads)), ("demo", "worker-agent"))
        self.assertEqual(config.blueprint_directories, ())

    def assert_invalid(self, callback, expected_message):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_example_config(temporary_directory)
            callback(config_directory)
            with self.assertRaises(render_schema.ConfigError) as context:
                render_schema.load_config(config_directory)
            message = str(context.exception)
            self.assertIn(expected_message, message)
            return message

    def test_rejects_unknown_instance_key(self):
        def mutate(directory):
            def update(document):
                document["extra"] = True

            update_yaml_document(directory / "instance.yaml", update)

        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_example_config(temporary_directory)
            mutate(config_directory)
            with self.assertRaises(render_schema.ConfigError) as context:
                render_schema.load_config(config_directory)
        message = str(context.exception)
        self.assertIn("instance.yaml", message)
        self.assertIn("$:", message)
        self.assertIn("Additional properties are not allowed", message)

    def test_reports_every_schema_error_with_file_and_path(self):
        def mutate(directory):
            def update(document):
                document["zone"] = "bad zone"
                document.pop("owner")

            update_yaml_document(directory / "instance.yaml", update)

        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_example_config(temporary_directory)
            mutate(config_directory)
            with self.assertRaises(render_schema.ConfigError) as context:
                render_schema.load_config(config_directory)
        message = str(context.exception)
        self.assertIn("instance.yaml", message)
        self.assertIn("$.zone", message)
        self.assertIn("$: 'owner' is a required property", message)

    def test_rejects_missing_route_key(self):
        def mutate(directory):
            def update(document):
                document["routes"][0].pop("hostname")

            update_yaml_document(directory / "routes.yaml", update)

        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_example_config(temporary_directory)
            mutate(config_directory)
            with self.assertRaises(render_schema.ConfigError) as context:
                render_schema.load_config(config_directory)
        message = str(context.exception)
        self.assertIn("routes.yaml", message)
        self.assertIn("$.routes[0]", message)
        self.assertIn("'hostname' is a required property", message)

    def test_rejects_duplicate_yaml_key(self):
        def mutate(directory):
            path = directory / "instance.yaml"
            text = path.read_text(encoding=render_constants.UTF8_ENCODING)
            path.write_text(
                text.replace("format: 1\n", "format: 1\nformat: 1\n", 1),
                encoding=render_constants.UTF8_ENCODING,
            )

        self.assert_invalid(mutate, "duplicate key")

    def test_rejects_duplicate_nested_yaml_key(self):
        def mutate(directory):
            path = directory / "hosts.yaml"
            text = path.read_text(encoding=render_constants.UTF8_ENCODING)
            path.write_text(
                text.replace(
                    "  - id: edge-01\n",
                    "  - id: edge-01\n    kind: vm\n",
                    1,
                ),
                encoding=render_constants.UTF8_ENCODING,
            )

        self.assert_invalid(mutate, "duplicate key 'kind'")

    def test_rejects_unhashable_yaml_key(self):
        def mutate(directory):
            path = directory / "instance.yaml"
            text = path.read_text(encoding=render_constants.UTF8_ENCODING)
            path.write_text(
                text.replace("format: 1\n", "format: 1\n[a, b]: c\n", 1),
                encoding=render_constants.UTF8_ENCODING,
            )

        message = self.assert_invalid(mutate, "unhashable mapping key")
        self.assertIn("instance.yaml", message)

    def test_rejects_control_character_in_string(self):
        def mutate(directory):
            path = directory / "instance.yaml"
            text = path.read_text(encoding=render_constants.UTF8_ENCODING)
            path.write_text(
                text.replace("owner: owner\n", 'owner: "owner\\n"\n', 1),
                encoding=render_constants.UTF8_ENCODING,
            )

        message = self.assert_invalid(mutate, "control character in string")
        self.assertIn("$.owner", message)

    def test_rejects_integral_float_in_integer_field(self):
        def mutate(directory):
            def update(document):
                document["routes"][0]["target"]["port"] = 80.0

            update_yaml_document(directory / "routes.yaml", update)

        message = self.assert_invalid(mutate, "$.routes[0].target.port")
        self.assertIn("80.0 is not of type 'integer'", message)

    def test_rejects_blank_vmrun_path(self):
        for value in ("", "   "):
            with self.subTest(value=value):
                def mutate(directory, value=value):
                    def update(document):
                        document["hosts"][1]["otti"]["collectors"] = [
                            {"type": "vmware_fusion", "vmrun_path": value}
                        ]

                    update_yaml_document(directory / "hosts.yaml", update)

                message = self.assert_invalid(
                    mutate, "$.hosts[1].otti.collectors[0].vmrun_path"
                )
                self.assertIn("does not match", message)

    def test_rejects_blank_native_reason(self):
        for value in ("", "   "):
            with self.subTest(value=value):
                def mutate(directory, value=value):
                    def update(document):
                        document["routes"][2]["native_reason"] = value

                    update_yaml_document(directory / "routes.yaml", update)

                message = self.assert_invalid(
                    mutate, "$.routes[2].native_reason"
                )
                self.assertIn("does not match", message)

    def test_rejects_mfa_bypass_paths_with_native_access(self):
        for paths in ("[/static/*]", "[]"):
            with self.subTest(paths=paths):
                def mutate(directory, paths=paths):
                    path = directory / "routes.yaml"
                    text = path.read_text(
                        encoding=render_constants.UTF8_ENCODING
                    )
                    path.write_text(
                        text.replace(
                            "    access: native\n",
                            "    access: native\n"
                            f"    mfa_bypass_paths: {paths}\n",
                            1,
                        ),
                        encoding=render_constants.UTF8_ENCODING,
                    )

                message = self.assert_invalid(mutate, "$.routes[2].access")
                self.assertIn("'browser-mfa' was expected", message)

    def test_rejects_dangling_target_host(self):
        def mutate(directory):
            def update(document):
                document["routes"][0]["target"]["host"] = "missing-host"

            update_yaml_document(directory / "routes.yaml", update)

        self.assert_invalid(
            mutate,
            "route `app.example.com` target references unknown host `missing-host`",
        )

    def test_rejects_dangling_role_host(self):
        def mutate(directory):
            def update(document):
                document["roles"]["ingress_edge"] = "missing-host"

            update_yaml_document(directory / "instance.yaml", update)

        self.assert_invalid(
            mutate,
            "instance.roles.ingress_edge references unknown host `missing-host`",
        )

    def test_rejects_dangling_parent_host(self):
        def mutate(directory):
            def update(document):
                document["hosts"][2]["parent"] = "missing-host"

            update_yaml_document(directory / "hosts.yaml", update)

        self.assert_invalid(
            mutate,
            "host `worker-01` parent references unknown host `missing-host`",
        )

    def test_rejects_duplicate_host_id(self):
        def mutate(directory):
            def update(document):
                document["hosts"][1]["id"] = "edge-01"

            update_yaml_document(directory / "hosts.yaml", update)

        self.assert_invalid(mutate, "duplicate host id `edge-01`")

    def test_rejects_duplicate_host_alias(self):
        def mutate(directory):
            def update(document):
                document["hosts"][2]["alias"] = "ctrl"

            update_yaml_document(directory / "hosts.yaml", update)

        self.assert_invalid(mutate, "duplicate host alias `ctrl`")

    def test_rejects_duplicate_route_hostname(self):
        def mutate(directory):
            def update(document):
                document["routes"][1]["hostname"] = "app.example.com"

            update_yaml_document(directory / "routes.yaml", update)

        self.assert_invalid(mutate, "duplicate route hostname `app.example.com`")

    def test_rejects_address_outside_network(self):
        def mutate(directory):
            def update(document):
                document["hosts"][2]["lan"] = "10.0.0.20"

            update_yaml_document(directory / "hosts.yaml", update)

        self.assert_invalid(
            mutate,
            "is outside networks.lan `192.0.2.0/24`",
        )

    def test_rejects_route_target_without_mesh_address(self):
        def mutate(directory):
            def update(document):
                document["hosts"][1].pop("mesh")

            update_yaml_document(directory / "hosts.yaml", update)

        self.assert_invalid(
            mutate,
            "route `app.example.com`: target host `control-01` has no mesh address",
        )

    def test_rejects_invalid_host_labels(self):
        for label_key, label_value in (
            (test_constants.TEST_INVALID_LABEL_KEY,
             test_constants.TEST_HOST_LABEL_VALUE),
            (test_constants.TEST_ROUTE_LABEL_KEY,
             test_constants.TEST_HOST_LABEL_VALUE),
            (test_constants.TEST_HOST_LABEL_KEY, ""),
            (test_constants.TEST_HOST_LABEL_KEY, 1),
        ):
            with self.subTest(label_key=label_key, label_value=label_value):
                def mutate(directory, key=label_key, value=label_value):
                    def update(document):
                        document["hosts"][1]["otti"]["labels"] = {
                            key: value,
                        }

                    update_yaml_document(directory / "hosts.yaml", update)

                self.assert_invalid(mutate, "$.hosts[1].otti.labels")

    def test_rejects_invalid_inventory_address(self):
        for host_index in (4, 5):
            for value in (
                test_constants.TEST_INVALID_HOSTNAME,
                test_constants.TEST_INVALID_IPV4_CIDR,
                test_constants.TEST_INVALID_IPV6_CIDR,
                "",
                "   ",
            ):
                with self.subTest(host_index=host_index, address=value):
                    def mutate(directory, index=host_index, value=value):
                        def update(document):
                            document["hosts"][index]["otti"]["inventory"][
                                render_constants.TRANSPORT_KEY
                            ][render_constants.ADDRESS_KEY] = value

                        update_yaml_document(directory / "hosts.yaml", update)

                    self.assert_invalid(
                        mutate,
                        f"$.hosts[{host_index}].otti.inventory.transport.address",
                    )

    def test_rejects_blank_inventory_mac_address(self):
        for value in ("", "   "):
            with self.subTest(mac_address=value):
                def mutate(directory, value=value):
                    def update(document):
                        document["hosts"][4]["otti"]["inventory"][
                            render_constants.MAC_ADDRESS_KEY
                        ] = value

                    update_yaml_document(directory / "hosts.yaml", update)

                message = self.assert_invalid(
                    mutate,
                    "$.hosts[4].otti.inventory.mac_address",
                )
                self.assertIn("does not match", message)

    def test_rejects_invalid_inventory_transport_fields(self):
        address = test_constants.EXPECTED_EXAMPLE_PING_ADDRESS
        target = test_constants.TEST_ADB_TARGET
        destination = test_constants.TEST_SSH_DESTINATION
        port = test_constants.TEST_TCP_PORT_LOW
        transport_type = render_constants.TYPE_KEY
        target_key = render_constants.TARGET_KEY
        destination_key = render_constants.DESTINATION_KEY
        address_key = render_constants.ADDRESS_KEY
        port_key = render_constants.PORT_KEY
        cases = {
            "ssh without destination": {
                transport_type: render_constants.TRANSPORT_SSH,
            },
            "ssh with target": {
                transport_type: render_constants.TRANSPORT_SSH,
                target_key: target,
            },
            "ssh with address": {
                transport_type: render_constants.TRANSPORT_SSH,
                destination_key: destination, address_key: address,
            },
            "ssh with port": {
                transport_type: render_constants.TRANSPORT_SSH,
                destination_key: destination, port_key: port,
            },
            "adb without target": {
                transport_type: render_constants.TRANSPORT_ADB,
            },
            "adb with destination": {
                transport_type: render_constants.TRANSPORT_ADB,
                target_key: target, destination_key: destination,
            },
            "adb with address": {
                transport_type: render_constants.TRANSPORT_ADB,
                target_key: target, address_key: address,
            },
            "adb with port": {
                transport_type: render_constants.TRANSPORT_ADB,
                target_key: target, port_key: port,
            },
            "ping without address": {
                transport_type: render_constants.TRANSPORT_PING,
            },
            "ping with target": {
                transport_type: render_constants.TRANSPORT_PING,
                address_key: address, target_key: target,
            },
            "ping with destination": {
                transport_type: render_constants.TRANSPORT_PING,
                address_key: address, destination_key: destination,
            },
            "ping with port": {
                transport_type: render_constants.TRANSPORT_PING,
                address_key: address, port_key: port,
            },
            "tcp without address": {
                transport_type: render_constants.TRANSPORT_TCP,
                port_key: port,
            },
            "tcp without port": {
                transport_type: render_constants.TRANSPORT_TCP,
                address_key: address,
            },
            "tcp with target": {
                transport_type: render_constants.TRANSPORT_TCP,
                address_key: address, port_key: port, target_key: target,
            },
            "tcp with destination": {
                transport_type: render_constants.TRANSPORT_TCP,
                address_key: address, port_key: port,
                destination_key: destination,
            },
        }
        for name, transport in cases.items():
            with self.subTest(case=name):
                def mutate(directory, transport=transport):
                    def update(document):
                        document["hosts"][4]["otti"]["inventory"][
                            render_constants.TRANSPORT_KEY
                        ] = transport

                    update_yaml_document(directory / "hosts.yaml", update)

                self.assert_invalid(
                    mutate,
                    "$.hosts[4].otti.inventory.transport",
                )

    def test_rejects_tcp_port_out_of_range(self):
        for port in (0, test_constants.TEST_TCP_PORT_OVER):
            with self.subTest(port=port):
                def mutate(directory, port=port):
                    def update(document):
                        document["hosts"][5]["otti"]["inventory"][
                            render_constants.TRANSPORT_KEY
                        ][render_constants.PORT_KEY] = port

                    update_yaml_document(directory / "hosts.yaml", update)

                self.assert_invalid(
                    mutate,
                    "$.hosts[5].otti.inventory.transport.port",
                )

    def test_cli_rejects_invalid_config(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_example_config(temporary_directory)
            update_yaml_document(
                config_directory / "instance.yaml",
                lambda document: document.update({"extra": True}),
            )
            exit_code, _, stderr = capture_cli_run(
                render.main,
                [
                    "--config",
                    str(config_directory),
                    "--validate",
                ],
            )
        self.assertEqual(exit_code, 1)
        self.assertIn(render_constants.ERROR_PREFIX, stderr)
        self.assertIn("Additional properties are not allowed", stderr)


class ExampleRenderTest(unittest.TestCase):
    """The synthetic example config renders every output cleanly."""

    def test_validate_flag_accepts_example_config(self):
        exit_code, stdout, stderr = capture_cli_run(
            render.main,
            [
                "--config",
                str(test_constants.RENDER_EXAMPLE_CONFIG_DIRECTORY),
                "--validate",
            ],
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("ok: validated", stdout)

    def test_example_config_renders_all_outputs(self):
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

            expected_files = (
                render_constants.OUTPUT_SSH_CONFIG,
                render_constants.OUTPUT_HOSTS_JSON,
                render_constants.OUTPUT_SYNC_HOSTS_TSV,
                render_constants.OUTPUT_ROUTES_JSON,
                render_constants.OUTPUT_INGRESS_HOSTS_TSV,
                render_constants.OUTPUT_TARGETS_YML,
                render_constants.OUTPUT_OTTI_HOST_DIRECTORY + "/control-01.yaml",
                render_constants.OUTPUT_OTTI_HOST_DIRECTORY + "/worker-01.yaml",
                render_constants.OUTPUT_OTTI_INVENTORY,
            )
            for relative_path in expected_files:
                self.assertTrue(
                    (output_directory / relative_path).is_file(),
                    relative_path,
                )

            hosts_json = json.loads(
                (output_directory / render_constants.OUTPUT_HOSTS_JSON).read_text(
                    encoding=render_constants.UTF8_ENCODING
                )
            )
            self.assertEqual(
                tuple(sorted(hosts_json)), test_constants.EXPECTED_EXAMPLE_WORKLOADS
            )
            self.assertEqual(
                hosts_json["demo"][render_constants.HOSTS_FIELD_KEY],
                "worker ctrl",
            )

            routes_json = json.loads(
                (output_directory / render_constants.OUTPUT_ROUTES_JSON).read_text(
                    encoding=render_constants.UTF8_ENCODING
                )
            )
            self.assertTrue(routes_json[render_constants.PORTAL_KEY])
            self.assertTrue(routes_json[render_constants.METRICS_KEY])
            self.assertEqual(
                len(routes_json[render_constants.ROUTES_KEY]),
                test_constants.EXPECTED_EXAMPLE_ROUTES,
            )

            targets = yaml.safe_load(
                (output_directory / render_constants.OUTPUT_TARGETS_YML).read_text(
                    encoding=render_constants.UTF8_ENCODING
                )
            )
            local_targets = [
                target
                for target in targets
                if target[render_constants.LABELS_KEY][render_constants.KIND_KEY]
                == render_constants.KIND_LOCAL
            ]
            external_targets = [
                target
                for target in targets
                if target[render_constants.LABELS_KEY][render_constants.KIND_KEY]
                == render_constants.KIND_EXTERNAL
            ]
            self.assertEqual(
                len(local_targets), test_constants.EXPECTED_EXAMPLE_LOCAL_PROBES
            )
            self.assertEqual(
                len(external_targets),
                test_constants.EXPECTED_EXAMPLE_EXTERNAL_PROBES,
            )
            local_http = next(
                target
                for target in local_targets
                if target[render_constants.LABELS_KEY][
                    render_constants.SERVICE_KEY
                ]
                == "local-http"
            )
            self.assertEqual(local_http["targets"], ["http://198.51.100.10:8080/"])
            app_probe = next(
                target
                for target in external_targets
                if target[render_constants.LABELS_KEY][
                    render_constants.ROUTE_KEY
                ]
                == "app.example.com"
            )
            self.assertEqual(
                app_probe[render_constants.LABELS_KEY][
                    render_constants.SERVICE_KEY
                ],
                "app-probe",
            )

            ssh_config = (
                output_directory / render_constants.OUTPUT_SSH_CONFIG
            ).read_text(encoding=render_constants.UTF8_ENCODING)
            self.assertIn("Host control-01 ctrl", ssh_config)
            self.assertIn("  HostName 192.0.2.10", ssh_config)
            self.assertIn("  IdentityFile ~/.ssh/example_key", ssh_config)

            inventory = yaml.safe_load(
                (output_directory / render_constants.OUTPUT_OTTI_INVENTORY).read_text(
                    encoding=render_constants.UTF8_ENCODING
                )
            )
            self.assertEqual(inventory[render_constants.FORMAT_KEY], 1)
            devices = {
                device[render_constants.NAME_KEY]: device
                for device in inventory[render_constants.DEVICES_KEY]
            }
            self.assertEqual(
                len(devices), test_constants.EXPECTED_EXAMPLE_DEVICES
            )
            adb_device = devices[
                test_constants.EXPECTED_EXAMPLE_ADB_DEVICE_ID
            ]
            self.assertEqual(
                adb_device[render_constants.TRANSPORT_KEY],
                {
                    render_constants.TYPE_KEY: render_constants.TRANSPORT_ADB,
                    render_constants.TARGET_KEY:
                        test_constants.EXPECTED_EXAMPLE_ADB_TARGET,
                },
            )
            self.assertEqual(
                adb_device[render_constants.TTL_SECONDS_KEY],
                test_constants.EXPECTED_EXAMPLE_ADB_TTL_SECONDS,
            )
            self.assertNotIn(render_constants.MAC_ADDRESS_KEY, adb_device)

            ping_device = devices[
                test_constants.EXPECTED_EXAMPLE_PING_DEVICE_ID
            ]
            self.assertEqual(
                ping_device[render_constants.TRANSPORT_KEY],
                {
                    render_constants.TYPE_KEY: render_constants.TRANSPORT_PING,
                    render_constants.ADDRESS_KEY:
                        test_constants.EXPECTED_EXAMPLE_PING_ADDRESS,
                },
            )
            self.assertEqual(
                ping_device[render_constants.MAC_ADDRESS_KEY],
                test_constants.EXPECTED_EXAMPLE_PING_MAC_ADDRESS,
            )
            self.assertEqual(
                ping_device[render_constants.TTL_SECONDS_KEY],
                test_constants.EXPECTED_EXAMPLE_PING_TTL_SECONDS,
            )
            self.assertEqual(
                list(ping_device),
                [
                    render_constants.NAME_KEY,
                    render_constants.KIND_KEY,
                    render_constants.METADATA_KEY,
                    render_constants.TTL_SECONDS_KEY,
                    render_constants.MAC_ADDRESS_KEY,
                    render_constants.TRANSPORT_KEY,
                ],
            )

            tcp_device = devices[
                test_constants.EXPECTED_EXAMPLE_TCP_DEVICE_ID
            ]
            self.assertEqual(
                tcp_device[render_constants.TRANSPORT_KEY],
                {
                    render_constants.TYPE_KEY: render_constants.TRANSPORT_TCP,
                    render_constants.ADDRESS_KEY:
                        test_constants.EXPECTED_EXAMPLE_TCP_ADDRESS,
                    render_constants.PORT_KEY:
                        test_constants.EXPECTED_EXAMPLE_TCP_PORT,
                },
            )
            self.assertNotIn(render_constants.MAC_ADDRESS_KEY, tcp_device)
            self.assertNotIn(render_constants.TTL_SECONDS_KEY, tcp_device)
            self.assertEqual(
                list(tcp_device[render_constants.TRANSPORT_KEY]),
                [
                    render_constants.TYPE_KEY,
                    render_constants.ADDRESS_KEY,
                    render_constants.PORT_KEY,
                ],
            )

            control_document = yaml.safe_load(
                (
                    output_directory
                    / render_constants.OUTPUT_OTTI_HOST_DIRECTORY
                    / "control-01.yaml"
                ).read_text(encoding=render_constants.UTF8_ENCODING)
            )
            self.assertEqual(
                control_document[render_constants.LABELS_KEY],
                test_constants.EXPECTED_EXAMPLE_HOST_LABELS,
            )
            worker_document = yaml.safe_load(
                (
                    output_directory
                    / render_constants.OUTPUT_OTTI_HOST_DIRECTORY
                    / "worker-01.yaml"
                ).read_text(encoding=render_constants.UTF8_ENCODING)
            )
            self.assertNotIn(render_constants.LABELS_KEY, worker_document)


class OutputDirectoryTest(unittest.TestCase):
    """The renderer writes only into a fresh or empty non-symlink directory."""

    def test_refuses_non_empty_output_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory) / "out"
            output_directory.mkdir()
            stray = output_directory / "stray.txt"
            stray.write_text("keep me", encoding=render_constants.UTF8_ENCODING)
            exit_code, _, stderr = capture_cli_run(
                render.main,
                [
                    "--config",
                    str(test_constants.RENDER_EXAMPLE_CONFIG_DIRECTORY),
                    "--out",
                    str(output_directory),
                ],
            )
            self.assertEqual(exit_code, 1)
            self.assertIn(render_constants.ERROR_PREFIX, stderr)
            self.assertIn("not empty", stderr)
            self.assertTrue(stray.is_file())
            self.assertEqual(list(output_directory.iterdir()), [stray])

    def test_accepts_missing_and_empty_output_directories(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            missing = root / "nested" / "out"
            written = render_emitters.write_outputs(
                {"dir/missing.txt": "one"}, missing
            )
            self.assertEqual(written, ["dir/missing.txt"])
            self.assertEqual(
                (missing / "dir/missing.txt").read_text(
                    encoding=render_constants.UTF8_ENCODING
                ),
                "one",
            )
            existing = root / "existing"
            existing.mkdir()
            written = render_emitters.write_outputs(
                {"empty.txt": "two"}, existing
            )
            self.assertEqual(written, ["empty.txt"])
            self.assertEqual(
                (existing / "empty.txt").read_text(
                    encoding=render_constants.UTF8_ENCODING
                ),
                "two",
            )

    def test_refuses_symlink_output_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            target = root / "target"
            target.mkdir()
            output_directory = root / "out"
            output_directory.symlink_to(target, target_is_directory=True)
            with self.assertRaises(render_emitters.OutputError) as context:
                render_emitters.write_outputs(
                    {"file.txt": "data"}, output_directory
                )
            self.assertIn("symlink", str(context.exception))
            self.assertEqual(list(target.iterdir()), [])

    def test_refuses_symlink_output_path(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            target = root / "target"
            target.mkdir()
            output_directory = root / "out"
            output_directory.mkdir()
            (output_directory / "dir").symlink_to(
                target, target_is_directory=True
            )
            with self.assertRaises(render_emitters.OutputError) as context:
                render_emitters.write_outputs(
                    {"dir/file.txt": "data"}, output_directory
                )
            self.assertIn("symlink", str(context.exception))
            self.assertEqual(list(target.iterdir()), [])

    def test_refuses_rerender_into_non_empty_output_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory) / "out"
            render_emitters.write_outputs(
                {
                    "dir/kept.txt": "old",
                    "dir/stale.txt": "stale",
                },
                output_directory,
            )
            with self.assertRaises(render_emitters.OutputError) as context:
                render_emitters.write_outputs(
                    {"dir/kept.txt": "new"},
                    output_directory,
                )
            self.assertIn("not empty", str(context.exception))
            self.assertEqual(
                (output_directory / "dir/kept.txt").read_text(
                    encoding=render_constants.UTF8_ENCODING
                ),
                "old",
            )
            self.assertTrue((output_directory / "dir/stale.txt").is_file())

class BlueprintDirectoryTest(unittest.TestCase):
    """Configured blueprint overlay directories resolve before platform ones."""

    def test_rejects_missing_blueprint_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_example_config(temporary_directory)
            update_yaml_document(
                config_directory / "instance.yaml",
                lambda document: document.update(
                    blueprint_directories=["../missing"]
                ),
            )
            with self.assertRaises(render_schema.ConfigError) as context:
                render_schema.load_config(config_directory)
        message = str(context.exception)
        self.assertIn("blueprint_directories", message)
        self.assertIn("../missing", message)
        self.assertIn("not a directory", message)

    def test_resolves_relative_blueprint_directories(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            config_directory = copy_example_config(temporary_directory)
            first = root / "overlays"
            second = root / "more"
            first.mkdir()
            second.mkdir()
            update_yaml_document(
                config_directory / "instance.yaml",
                lambda document: document.update(
                    blueprint_directories=["../overlays", "../more"]
                ),
            )
            config = render_schema.load_config(config_directory)
        self.assertEqual(
            config.blueprint_directories,
            (first.resolve(), second.resolve()),
        )

    def test_first_overlay_with_project_wins_without_merging(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            config_directory = copy_example_config(temporary_directory)
            first = root / "first" / "demo"
            second = root / "second" / "demo"
            first.mkdir(parents=True)
            second.mkdir(parents=True)
            (first / "service.yaml").write_text(
                "env:\n  OVERLAY_VALUE: first\n",
                encoding=render_constants.UTF8_ENCODING,
            )
            (second / "service.yaml").write_text(
                "env:\n  OVERLAY_VALUE: second\n",
                encoding=render_constants.UTF8_ENCODING,
            )
            (second / "compose.yaml").write_text(
                "services:\n  demo:\n    image: demo:sha-1\n"
                "    environment:\n      SECOND_ONLY: ${SECOND_ONLY:?}\n",
                encoding=render_constants.UTF8_ENCODING,
            )
            update_yaml_document(
                config_directory / "instance.yaml",
                lambda document: document.update(
                    blueprint_directories=["../first", "../second"]
                ),
            )
            config = render_schema.load_config(config_directory)
            self.assertEqual(
                render_schema.blueprint_directory(config, "demo"),
                first.resolve(),
            )
            env_text = render_workloads.render_workload_env(config, "demo")
        self.assertIn("OVERLAY_VALUE=first\n", env_text)
        self.assertNotIn("second", env_text)
        self.assertNotIn("SECOND_ONLY", env_text)

    def test_later_overlay_and_platform_fallback_are_resolved(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            config_directory = copy_example_config(temporary_directory)
            first = root / "first"
            second = root / "second"
            (first / "unrelated").mkdir(parents=True)
            (second / "demo").mkdir(parents=True)
            (second / "demo" / "service.yaml").write_text(
                "env:\n  OVERLAY_VALUE: second\n",
                encoding=render_constants.UTF8_ENCODING,
            )
            update_yaml_document(
                config_directory / "instance.yaml",
                lambda document: document.update(
                    blueprint_directories=["../first", "../second"]
                ),
            )
            config = render_schema.load_config(config_directory)
            self.assertEqual(
                render_schema.blueprint_directory(config, "demo"),
                (second / "demo").resolve(),
            )
            self.assertEqual(
                render_schema.blueprint_directory(config, "gitea"),
                (
                    test_constants.REPOSITORY_ROOT
                    / "platform" / "blueprints" / "gitea"
                ),
            )


if __name__ == "__main__":
    unittest.main()
