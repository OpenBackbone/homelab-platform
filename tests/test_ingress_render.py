"""Behaviour tests for rendering ingress artifacts from instance config."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from tests.common import constant as test_constants
from tests.common.cli_helper import capture_cli_run

sys.path.insert(0, str(test_constants.RENDER_MODULE_DIRECTORY))

import render
import render_constants
import render_emitters
import render_ingress
import render_schema


FORBIDDEN_INSTANCE_VALUES = re.compile(
    r"/Users/|BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY|github_pat_|ghp_"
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


def load_example_config(routes_updater=None, instance_updater=None):
    """Load the example config, optionally mutating routes or instance YAML."""
    with tempfile.TemporaryDirectory() as temporary_directory:
        config_directory = copy_example_config(temporary_directory)
        if routes_updater is not None:
            update_yaml_document(config_directory / "routes.yaml", routes_updater)
        if instance_updater is not None:
            update_yaml_document(
                config_directory / "instance.yaml", instance_updater
            )
        return render_schema.load_config(config_directory)


def management_route(hostname):
    """Return a synthetic traefik_management route entry."""
    return {
        "name": "traefik-dashboard",
        "hostname": hostname,
        "access": "browser-mfa",
        "via": "traefik_management",
    }


def site_block(caddyfile_text, hostname):
    """Return one rendered Caddy site block including its header and closing brace."""
    marker = f"\n{hostname} {{"
    start = caddyfile_text.index(marker) + 1
    body_start = caddyfile_text.index("\n", start) + 1
    end = caddyfile_text.index("\n}", body_start) + 2
    return caddyfile_text[start:end]


class CaddyfileRenderTest(unittest.TestCase):
    """The rendered Caddyfile covers route policies, TLS and global options."""

    def test_browser_mfa_site_has_forward_auth_and_cookie_filter(self):
        config = load_example_config()
        rendered = render_ingress.render_caddyfile(config)
        demo = site_block(rendered, "demo.example.com")
        self.assertIn('header Strict-Transport-Security "max-age=31536000"', demo)
        self.assertEqual(demo.count("forward_auth 127.0.0.1:19091"), 1)
        self.assertIn("uri /api/authz/forward-auth", demo)
        self.assertIn(
            'request_header Cookie "(^|;[ \\t]*)homelab_ingress_session=[^;]*" ""',
            demo,
        )
        self.assertIn("reverse_proxy 198.51.100.10:18080", demo)
        self.assertIn("stream_close_delay 5m", demo)
        self.assertNotIn("@mfa_bypass", demo)

    def test_browser_mfa_bypass_renders_only_guard_in_handle(self):
        config = load_example_config()
        rendered = render_ingress.render_caddyfile(config)
        app = site_block(rendered, "app.example.com")
        self.assertIn("@mfa_bypass path /static/*", app)
        self.assertEqual(app.count("handle @mfa_bypass"), 1)
        self.assertEqual(app.count("    handle {"), 1)
        self.assertEqual(app.count("forward_auth 127.0.0.1:19091"), 1)
        self.assertEqual(app.count("stream_close_delay 5m"), 2)
        self.assertEqual(app.count("request_header Cookie"), 2)
        bypass, guarded = app.split("    handle {")
        self.assertNotIn("forward_auth", bypass)
        self.assertIn("forward_auth", guarded)

    def test_native_site_has_no_forward_auth(self):
        config = load_example_config()
        rendered = render_ingress.render_caddyfile(config)
        direct = site_block(rendered, "direct.example.com")
        self.assertNotIn("forward_auth", direct)
        self.assertIn("homelab_ingress_session", direct)
        self.assertIn("reverse_proxy 198.51.100.20:9000", direct)

    def test_wildcard_cert_adds_tls_lines_to_every_site(self):
        without = render_ingress.render_caddyfile(load_example_config())
        self.assertNotIn("/etc/caddy/homelab-wildcard", without)
        with_wildcard = render_ingress.render_caddyfile(
            load_example_config(
                lambda document: document.update({"wildcard_cert": True})
            )
        )
        wildcard_line = (
            "tls /etc/caddy/homelab-wildcard/fullchain.pem "
            "/etc/caddy/homelab-wildcard/privkey.pem"
        )
        for hostname in (
            "example.com",
            "app.example.com",
            "demo.example.com",
            "direct.example.com",
            "login.example.com",
        ):
            self.assertIn(wildcard_line, site_block(with_wildcard, hostname))

    def test_metrics_global_block_and_zone_404_site(self):
        config = load_example_config()
        rendered = render_ingress.render_caddyfile(config)
        self.assertIn(
            "{\n    metrics {\n        per_host\n    }\n}",
            rendered,
        )
        zone = site_block(rendered, "example.com")
        self.assertIn('respond "Not found" 404', zone)
        self.assertIn("output file /var/log/caddy/example.com.log", zone)
        no_metrics = render_ingress.render_caddyfile(
            load_example_config(
                lambda document: document.update({"metrics": False})
            )
        )
        self.assertNotIn("metrics {", no_metrics)
        self.assertIn('respond "Not found" 404', no_metrics)

    def test_portal_block_present_and_absent(self):
        config = load_example_config()
        rendered = render_ingress.render_caddyfile(config)
        portal = site_block(rendered, "login.example.com")
        self.assertIn("reverse_proxy 127.0.0.1:19091", portal)
        self.assertNotIn("forward_auth", portal)

        def remove_portal(document):
            document["portal"] = False
            document["oidc_clients"] = []
            document["protected_routes"] = []
            document["routes"] = [
                {
                    "name": "direct",
                    "hostname": "direct.example.com",
                    "access": "native",
                    "native_reason": "Clients authenticate themselves.",
                    "via": "direct",
                    "target": {"host": "worker-01", "port": 9000},
                },
                {
                    "compose": {
                        "project": "demo",
                        "service": "demo",
                        "port": 8081,
                    },
                    "hostname": "demo.example.com",
                    "access": "native",
                    "native_reason": "Clients authenticate themselves.",
                    "via": "traefik",
                },
            ]

        no_portal = render_ingress.render_caddyfile(
            load_example_config(remove_portal)
        )
        self.assertNotIn("login.example.com", no_portal)

    def test_rendered_caddyfile_contains_expected_site_blocks(self):
        config = load_example_config()
        rendered = render_ingress.render_caddyfile(config)
        for hostname in (
            "example.com",
            "app.example.com",
            "demo.example.com",
            "direct.example.com",
            "login.example.com",
        ):
            with self.subTest(hostname=hostname):
                block = site_block(rendered, hostname)
                self.assertTrue(block.startswith(hostname + " {"))
                self.assertTrue(block.endswith("}"))


class TraefikRenderTest(unittest.TestCase):
    """Traefik dynamic files and environment are parameterized from config."""

    def test_edge_yaml_allows_only_edge_mesh_ip(self):
        document = yaml.safe_load(
            render_ingress.render_traefik_edge(load_example_config())
        )
        self.assertEqual(
            document["http"]["middlewares"]["public-edge"]["ipAllowList"][
                "sourceRange"
            ],
            ["198.51.100.1/32"],
        )

    def test_dashboard_emitted_only_with_management_route(self):
        self.assertIsNone(
            render_ingress.render_traefik_dashboard(load_example_config())
        )
        config = load_example_config(
            lambda document: document["routes"].append(
                management_route("traefik.example.com")
            )
        )
        document = yaml.safe_load(
            render_ingress.render_traefik_dashboard(config)
        )
        router = document["http"]["routers"]["admin-dashboard"]
        self.assertEqual(router["entryPoints"], ["management"])
        self.assertEqual(router["service"], "api@internal")
        self.assertIn("Host(`traefik.example.com`)", router["rule"])
        self.assertIn("Path(`/dashboard`)", router["rule"])
        self.assertIn("Method(`GET`)", router["rule"])

    def test_fixed_route_file_for_targeted_traefik_route(self):
        config = load_example_config()
        outputs = render_ingress.render_ingress_outputs(config)
        route_path = "ingress/traefik/app.yaml"
        self.assertIn(route_path, outputs)
        document = yaml.safe_load(outputs[route_path])
        host = "app.example.com"
        self.assertEqual(
            document["http"]["routers"][host],
            {
                "rule": f"Host(`{host}`)",
                "entryPoints": ["ingress"],
                "service": host,
            },
        )
        self.assertEqual(
            document["http"]["services"][host]["loadBalancer"]["servers"],
            [{"url": "http://198.51.100.10:8080"}],
        )
        self.assertNotIn("ingress/traefik/demo.yaml", outputs)
        self.assertNotIn("ingress/traefik/direct.yaml", outputs)

    def test_compose_override_emitted_only_with_management_route(self):
        self.assertIsNone(
            render_ingress.render_traefik_compose_override(
                load_example_config()
            )
        )
        config = load_example_config(
            lambda document: document["routes"].append(
                management_route("traefik.example.com")
            )
        )
        rendered = render_ingress.render_traefik_compose_override(config)
        document = yaml.safe_load(rendered)
        labels = document["services"]["traefik"]["labels"]
        self.assertEqual(
            labels,
            {
                "io.otti.route.traefik.host": "traefik.example.com",
                "io.otti.route.traefik.via": (
                    "svc:edge-01/caddy/caddy,"
                    "svc:edge-01/homelab-ingress-auth/authelia"
                ),
                "io.otti.route.traefik.note": (
                    "browser-mfa route to the fixed Traefik management "
                    "listener"
                ),
            },
        )
        outputs = render_ingress.render_ingress_outputs(config)
        self.assertIn(
            render_constants.OUTPUT_TRAEFIK_COMPOSE_OVERRIDE, outputs
        )

    def test_env_file_uses_required_role_and_management_values(self):
        config = load_example_config()
        rendered = render_ingress.render_traefik_env(config)
        lines = [
            line
            for line in rendered.splitlines()
            if line and not line.startswith("#")
        ]
        self.assertEqual(
            lines,
            [
                "INGRESS_BIND_IP=198.51.100.10",
                "INGRESS_EDGE_IP=198.51.100.1",
                "INGRESS_EDGE_HOST=edge-01",
                "INGRESS_MANAGED_LABEL=homelab.ingress.managed",
            ],
        )
        with_management = render_ingress.render_traefik_env(
            load_example_config(
                lambda document: document["routes"].append(
                    management_route("traefik.example.com")
                )
            )
        )
        self.assertIn("TRAEFIK_HOST=traefik.example.com", with_management)


class AutheliaRenderTest(unittest.TestCase):
    """Authelia configuration follows zone, owner, cookie and OIDC clients."""

    def test_example_configuration_contains_oidc_client(self):
        document = yaml.safe_load(
            render_ingress.render_authelia_configuration(
                load_example_config()
            )
        )
        self.assertEqual(document["session"]["name"], "homelab_ingress_session")
        self.assertEqual(
            document["session"]["cookies"][0]["domain"], "example.com"
        )
        self.assertEqual(
            document["session"]["cookies"][0]["authelia_url"],
            "https://login.example.com",
        )
        rules = document["access_control"]["rules"]
        self.assertEqual(
            rules,
            [{
                "domain": "*.example.com",
                "subject": "group:admin",
                "policy": "two_factor",
            }],
        )
        oidc = document["identity_providers"]["oidc"]
        self.assertEqual(oidc["jwks"][0]["key"], "OIDC_JWK_PLACEHOLDER")
        client = oidc["clients"][0]
        self.assertEqual(client["client_id"], "example")
        self.assertEqual(
            client["redirect_uris"], ["https://app.example.com/oauth2/callback"]
        )
        self.assertTrue(client["require_pkce"])
        self.assertEqual(client["pkce_challenge_method"], "S256")
        self.assertEqual(client["claims_policy"], "example")
        self.assertIn("example", oidc["claims_policies"])

    def test_without_oidc_clients_omits_identity_providers(self):
        config = load_example_config(
            lambda document: document.update({"oidc_clients": []})
        )
        document = yaml.safe_load(
            render_ingress.render_authelia_configuration(config)
        )
        self.assertNotIn("identity_providers", document)
        self.assertEqual(document["session"]["name"], "homelab_ingress_session")

    def test_pkce_false_omits_challenge_method(self):
        def update(document):
            document["oidc_clients"][0]["require_pkce"] = False

        document = yaml.safe_load(
            render_ingress.render_authelia_configuration(
                load_example_config(update)
            )
        )
        client = document["identity_providers"]["oidc"]["clients"][0]
        self.assertFalse(client["require_pkce"])
        self.assertNotIn("pkce_challenge_method", client)

    def test_management_route_adds_owner_only_rules(self):
        config = load_example_config(
            lambda document: document["routes"].append(
                management_route("traefik.example.com")
            )
        )
        document = yaml.safe_load(
            render_ingress.render_authelia_configuration(config)
        )
        self.assertEqual(
            document["access_control"]["rules"][:2],
            [
                {
                    "domain": "traefik.example.com",
                    "subject": "user:owner",
                    "policy": "two_factor",
                },
                {"domain": "traefik.example.com", "policy": "deny"},
            ],
        )
        self.assertEqual(
            document["access_control"]["rules"][2]["domain"], "*.example.com"
        )


class ComposeOverrideRenderTest(unittest.TestCase):
    """Compose overrides use the configured Traefik label key."""

    def test_compose_override_uses_configured_traefik_label(self):
        def update(document):
            document["traefik_label"] = "example.ingress.managed"
            document["routes"].append({
                "compose": {
                    "project": "demo",
                    "service": "worker",
                    "port": 8082,
                },
                "hostname": "worker.example.com",
                "access": "browser-mfa",
                "via": "traefik",
            })

        outputs = render_ingress.render_ingress_outputs(
            load_example_config(update)
        )
        document = json.loads(outputs["ingress/compose/demo.json"])
        services = document["services"]
        self.assertEqual(set(services), {"demo", "worker"})
        demo_labels = services["demo"]["labels"]
        self.assertEqual(demo_labels["example.ingress.managed"], "true")
        self.assertNotIn("homelab.ingress.managed", demo_labels)
        self.assertEqual(demo_labels["traefik.enable"], "true")
        self.assertEqual(
            demo_labels["traefik.http.routers.demo.rule"],
            "Host(`demo.example.com`)",
        )
        self.assertEqual(
            demo_labels["traefik.http.routers.demo.entrypoints"], "ingress"
        )
        self.assertEqual(
            demo_labels["traefik.http.services.demo.loadbalancer.server.port"],
            "8081",
        )
        self.assertEqual(
            services["worker"]["labels"][
                "traefik.http.services.worker.loadbalancer.server.port"
            ],
            "8082",
        )
        self.assertNotIn("ingress/compose/app.json", outputs)
        self.assertNotIn("ingress/compose/direct.json", outputs)


class IngressValidationTest(unittest.TestCase):
    """New ingress settings are validated against routes and security rules."""

    def assert_invalid_routes(self, updater, expected_message):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_directory = copy_example_config(temporary_directory)
            update_yaml_document(config_directory / "routes.yaml", updater)
            with self.assertRaises(render_schema.ConfigError) as context:
                render_schema.load_config(config_directory)
        self.assertIn(expected_message, str(context.exception))

    def test_rejects_reserved_hostname_label(self):
        self.assert_invalid_routes(
            lambda document: document.update(
                {"reserved_hostnames": ["app"]}
            ),
            "reserved_hostnames",
        )

    def test_rejects_login_route_label(self):
        def update(document):
            document["oidc_clients"] = []
            document["routes"][0]["hostname"] = "login.example.com"

        self.assert_invalid_routes(update, "is reserved")

    def test_rejects_unknown_oidc_route(self):
        def update(document):
            document["oidc_clients"][0]["route"] = "missing"

        self.assert_invalid_routes(
            update,
            "OIDC client `example` references unknown route `missing`",
        )

    def test_rejects_duplicate_oidc_client_id(self):
        def update(document):
            duplicate = dict(document["oidc_clients"][0])
            document["oidc_clients"].append(duplicate)

        self.assert_invalid_routes(update, "duplicate OIDC client id `example`")

    def test_rejects_traefik_management_with_native_access(self):
        def update(document):
            document["routes"].append({
                "name": "traefik-dashboard",
                "hostname": "traefik.example.com",
                "access": "native",
                "native_reason": "management",
                "via": "traefik_management",
            })

        self.assert_invalid_routes(
            update, "traefik_management must use browser-mfa"
        )

    def test_rejects_traefik_management_with_mfa_bypass_paths(self):
        def update(document):
            document["routes"].append({
                "name": "traefik-dashboard",
                "hostname": "traefik.example.com",
                "access": "browser-mfa",
                "via": "traefik_management",
                "mfa_bypass_paths": ["/static/*"],
            })

        self.assert_invalid_routes(
            update, "traefik_management forbids mfa_bypass_paths"
        )

    def test_rejects_browser_mfa_without_portal(self):
        self.assert_invalid_routes(
            lambda document: document.update({"portal": False}),
            "browser-mfa requires the login portal",
        )

    def test_rejects_traefik_target_with_path(self):
        def update(document):
            document["routes"][0]["target"]["path"] = "/api"

        self.assert_invalid_routes(
            update, "Traefik target must be an HTTP(S) origin without a path"
        )

    def test_rejects_duplicate_compose_service(self):
        def update(document):
            document["routes"].append({
                "compose": {
                    "project": "demo",
                    "service": "demo",
                    "port": 8081,
                },
                "hostname": "other.example.com",
                "access": "browser-mfa",
                "via": "traefik",
            })

        self.assert_invalid_routes(
            update, "duplicate compose service `demo/demo`"
        )

    def test_rejects_multiple_management_routes(self):
        def update(document):
            document["routes"].append(management_route("traefik.example.com"))
            second = management_route("traefik2.example.com")
            second["name"] = "traefik-dashboard-2"
            document["routes"].append(second)

        self.assert_invalid_routes(
            update, "only one `traefik_management` route is allowed"
        )

    def test_rejects_cookie_name_with_dot(self):
        self.assert_invalid_routes(
            lambda document: document.update(
                {"session_cookie": "bad.cookie"}
            ),
            "$.session_cookie",
        )

    def test_rejects_reserved_traefik_dynamic_file_name(self):
        for reserved_name in ("edge", "dashboard"):
            with self.subTest(name=reserved_name):
                def update(document, reserved_name=reserved_name):
                    names = {
                        route.get("name")
                        for route in document["routes"]
                    }
                    route_name = reserved_name
                    while route_name in names:
                        route_name += "-protected"
                    document["routes"].append({
                        "name": route_name,
                        "hostname": f"{route_name}.example.com",
                        "access": "browser-mfa",
                        "via": "traefik",
                        "target": {"host": "control-01", "port": 8080},
                    })

                self.assert_invalid_routes(
                    update, "fixed Traefik file name"
                )

    def test_rejects_unknown_protected_route(self):
        def update(document):
            document["protected_routes"][0]["route"] = "missing"

        self.assert_invalid_routes(
            update, "protected route `missing` references unknown route"
        )


class OutputAssemblyTest(unittest.TestCase):
    """Emitter output collisions are rejected instead of overwritten."""

    def test_duplicate_output_path_raises(self):
        config = load_example_config()
        with mock.patch.object(
            render_emitters.render_ingress,
            "render_ingress_outputs",
            return_value={render_constants.OUTPUT_SSH_CONFIG: "duplicate"},
        ):
            with self.assertRaises(render_emitters.OutputError) as context:
                render_emitters.render_all(config)
        self.assertIn("duplicate output path", str(context.exception))


class AutheliaDeployScriptTest(unittest.TestCase):
    """Authelia deploy.sh renders OIDC and client-free configs."""

    script = (
        test_constants.RENDER_MODULE_DIRECTORY.parent
        / "ingress" / "authelia" / "deploy.sh"
    )

    def run_deploy(self, source, state):
        environment = dict(os.environ)
        environment["AUTHELIA_STATE_DIR"] = str(state)
        environment["AUTHELIA_RENDER_ONLY"] = "1"
        return subprocess.run(
            ["bash", str(self.script), str(source)],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_oidc_free_config_copies_without_signing_key(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            config = load_example_config(
                lambda document: document.update({"oidc_clients": []})
            )
            source = root / "source.yml"
            source.write_text(
                render_ingress.render_authelia_configuration(config),
                encoding=render_constants.UTF8_ENCODING,
            )
            state = root / "state"
            state.mkdir()
            result = self.run_deploy(source, state)
            self.assertEqual(result.returncode, 0, result.stderr)
            rendered = (state / "configuration.yml").read_text(
                encoding=render_constants.UTF8_ENCODING
            )
            self.assertEqual(rendered, source.read_text(
                encoding=render_constants.UTF8_ENCODING
            ))
            self.assertNotIn("OIDC_JWK_PLACEHOLDER", rendered)

    def test_oidc_config_substitutes_signing_key(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source.yml"
            source.write_text(
                render_ingress.render_authelia_configuration(
                    load_example_config()
                ),
                encoding=render_constants.UTF8_ENCODING,
            )
            state = root / "state"
            state.mkdir()
            (state / "oidc-jwk.pem").write_text(
                "SYNTHETIC-JWK-LINE-1\nTESTKEY\n"
                "SYNTHETIC-JWK-LINE-2\n",
                encoding=render_constants.UTF8_ENCODING,
            )
            result = self.run_deploy(source, state)
            self.assertEqual(result.returncode, 0, result.stderr)
            rendered = (state / "configuration.yml").read_text(
                encoding=render_constants.UTF8_ENCODING
            )
            self.assertNotIn("OIDC_JWK_PLACEHOLDER", rendered)
            self.assertIn("TESTKEY", rendered)
            self.assertIn("|\n          SYNTHETIC-JWK-LINE-1", rendered)

    def test_oidc_config_without_signing_key_fails(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source.yml"
            source.write_text(
                render_ingress.render_authelia_configuration(
                    load_example_config()
                ),
                encoding=render_constants.UTF8_ENCODING,
            )
            state = root / "state"
            state.mkdir()
            result = self.run_deploy(source, state)
            self.assertEqual(result.returncode, 2)
            self.assertIn("missing OIDC signing key", result.stderr)


class StaticIngressSourceTest(unittest.TestCase):
    """Platform ingress files stay generic after folding homelab-ingress."""

    def test_platform_ingress_files_parse_and_hold_no_instance_values(self):
        ingress_directory = (
            test_constants.RENDER_MODULE_DIRECTORY.parent / "ingress"
        )
        for path in sorted(ingress_directory.rglob("*")):
            if not path.is_file():
                continue
            text = path.read_text(encoding=render_constants.UTF8_ENCODING)
            self.assertIsNone(
                FORBIDDEN_INSTANCE_VALUES.search(text), path
            )
            if path.suffix in {".yaml", ".yml"}:
                self.assertIsInstance(yaml.safe_load(text), dict, path)
        traefik = (
            ingress_directory / "traefik" / "compose.yaml"
        ).read_text(encoding=render_constants.UTF8_ENCODING)
        for placeholder in (
            "${INGRESS_BIND_IP:?}",
            "${INGRESS_EDGE_IP:?}",
            "${INGRESS_MANAGED_LABEL:-homelab.ingress.managed}",
        ):
            self.assertIn(placeholder, traefik)
        self.assertNotIn("${TRAEFIK_HOST", traefik)
        self.assertNotIn("io.otti.route.traefik.", traefik)
        caddy = (ingress_directory / "caddy" / "compose.yaml").read_text(
            encoding=render_constants.UTF8_ENCODING
        )
        self.assertIn("mesh upstreams", caddy)
        deploy = (ingress_directory / "authelia" / "deploy.sh").read_text(
            encoding=render_constants.UTF8_ENCODING
        )
        self.assertIn("AUTHELIA_CONFIG_SOURCE", deploy)
        self.assertIn("OIDC_JWK_PLACEHOLDER", deploy)


class ExampleIngressRenderTest(unittest.TestCase):
    """The synthetic example config renders every ingress artifact cleanly."""

    def test_example_renders_every_ingress_file_without_real_values(self):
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
            expected = (
                render_constants.OUTPUT_INGRESS_CADDYFILE,
                render_constants.OUTPUT_TRAEFIK_EDGE,
                render_constants.OUTPUT_TRAEFIK_ENV,
                render_constants.OUTPUT_AUTHELIA_CONFIG,
                "ingress/traefik/app.yaml",
                "ingress/compose/demo.json",
            )
            for relative_path in expected:
                self.assertTrue(
                    (output_directory / relative_path).is_file(),
                    relative_path,
                )
            self.assertFalse(
                (output_directory / render_constants.OUTPUT_TRAEFIK_DASHBOARD)
                .exists()
            )
            self.assertFalse(
                (
                    output_directory
                    / render_constants.OUTPUT_TRAEFIK_COMPOSE_OVERRIDE
                ).exists()
            )
            self.assertTrue(
                (output_directory / render_constants.OUTPUT_INGRESS_CADDYFILE)
                .read_text(encoding=render_constants.UTF8_ENCODING)
                .count("login.example.com {") == 1
            )
            scanned_directories = (
                output_directory,
                test_constants.RENDER_EXAMPLE_CONFIG_DIRECTORY,
                test_constants.RENDER_MODULE_DIRECTORY.parent / "ingress",
            )
            for directory in scanned_directories:
                for path in sorted(directory.rglob("*")):
                    if not path.is_file():
                        continue
                    text = path.read_text(
                        encoding=render_constants.UTF8_ENCODING
                    )
                    self.assertIsNone(
                        FORBIDDEN_INSTANCE_VALUES.search(text), path
                    )


if __name__ == "__main__":
    unittest.main()
