"""Constants shared by the platform tests."""

from pathlib import Path

FIXTURE_DIRECTORY = Path(__file__).resolve().parents[1] / "data"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
RENDER_MODULE_DIRECTORY = REPOSITORY_ROOT / "platform" / "render"
RENDER_EXAMPLE_CONFIG_DIRECTORY = REPOSITORY_ROOT / "config.example"
EXPECTED_EXAMPLE_WORKLOADS = ("demo", "worker-agent")
EXPECTED_EXAMPLE_LOCAL_PROBES = 2
EXPECTED_EXAMPLE_EXTERNAL_PROBES = 3
EXPECTED_EXAMPLE_ROUTES = 3
EXPECTED_EXAMPLE_DEVICES = 1
