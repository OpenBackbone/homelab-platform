"""Constants shared by the platform tests."""

from pathlib import Path

FIXTURE_DIRECTORY = Path(__file__).resolve().parents[1] / "data"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
RENDER_MODULE_DIRECTORY = REPOSITORY_ROOT / "platform" / "render"
RENDER_EXAMPLE_CONFIG_DIRECTORY = REPOSITORY_ROOT / "config.example"
MINIMAL_CONFIG_DIRECTORY = FIXTURE_DIRECTORY / "minimal_config"
EXPECTED_EXAMPLE_WORKLOADS = ("demo", "worker-agent")
EXPECTED_EXAMPLE_LOCAL_PROBES = 2
EXPECTED_EXAMPLE_EXTERNAL_PROBES = 3
EXPECTED_EXAMPLE_ROUTES = 3
EXPECTED_EXAMPLE_DEVICES = 3
EXPECTED_EXAMPLE_ADB_DEVICE_ID = "sensor-01"
EXPECTED_EXAMPLE_PING_DEVICE_ID = "sensor-02"
EXPECTED_EXAMPLE_TCP_DEVICE_ID = "sensor-03"
EXPECTED_EXAMPLE_ADB_TARGET = "mdns:adb-example-device"
EXPECTED_EXAMPLE_ADB_TTL_SECONDS = 3600
EXPECTED_EXAMPLE_PING_ADDRESS = "192.0.2.31"
EXPECTED_EXAMPLE_PING_MAC_ADDRESS = "02:00:00:00:00:31"
EXPECTED_EXAMPLE_PING_TTL_SECONDS = 300
EXPECTED_EXAMPLE_TCP_ADDRESS = "192.0.2.41"
EXPECTED_EXAMPLE_TCP_PORT = 8080
EXPECTED_EXAMPLE_HOST_LABELS = {
    "io.otti.depends_on.worker.target": "host:worker-01",
    "io.otti.depends_on.worker.note": "builds workloads on worker-01",
    "io.otti.depends_on.sensor.target": "host:sensor-01",
    "io.otti.depends_on.sensor.note": "tracks sensor presence",
}
TEST_IPV6_ADDRESS = "2001:db8::40"
TEST_NONCANONICAL_IPV6_ADDRESS = "2001:0DB8:0000:0000:0000:0000:0000:0040"
TEST_MAC_ADDRESS = "02:00:00:00:00:aa"
TEST_ADB_TARGET = "mdns:test-device"
TEST_SSH_DESTINATION = "deploy@device.example.test"
TEST_TCP_PORT_LOW = 1
TEST_TCP_PORT_HIGH = 65535
TEST_TCP_PORT_OVER = 65536
TEST_INVALID_HOSTNAME = "device.example.test"
TEST_INVALID_IPV4_CIDR = "192.0.2.0/24"
TEST_INVALID_IPV6_CIDR = "2001:db8::/64"
TEST_INVALID_LABEL_KEY = "example.label"
TEST_ROUTE_LABEL_KEY = "io.otti.route.demo.host"
TEST_HOST_LABEL_KEY = "io.otti.metadata.role"
TEST_HOST_LABEL_VALUE = "worker"
TEST_SERVICE_LABEL_KEY = "io.otti.depends_on.gitea.target"
TEST_DECLARED_SERVICE_TARGET = "svc:control-01/gitea/server"
TEST_MALFORMED_SERVICE_TARGET = "svc:control-01"
TEST_UNKNOWN_SERVICE_TARGET = "svc:missing-host/gitea/server"
