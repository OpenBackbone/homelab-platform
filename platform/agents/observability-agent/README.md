# Observability agent

One Grafana Alloy per host. Linux Docker hosts run it as a container from this
directory; a Linux host without Docker can ship its systemd journal with the
native service; macOS hosts run it under Homebrew's launchd service (metrics
only).

## Native journal host

Run from a workspace checkout on a machine that can SSH to the target host:

```sh
LOKI_ADDR=<loki-host>:3100 AGENT_HOST=<host-label> \
  bash platform/agents/observability-agent/deploy-journal-agent.sh \
  --host <target-ssh-host> --source-host <alloy-container-host>
```

The script copies the pinned Alloy binary from an existing `alloy` container on
the source host, renders `config.journal.alloy.tmpl` to
`/etc/alloy/config.alloy`, installs `alloy.service`, validates the config and
restarts the unit. The unit runs as `alloy` with the `systemd-journal` group,
reads `/var/log/journal`, and ships every journal line to Loki with
`host="<host-label>"`, `job="journal"`. Host metrics remain on the existing
node_exporter scrape. `AGENT_HOST` defaults to `journal-host`; set it to the
host label used in Prometheus and dashboards.

## Linux

Run from `platform/agents/observability-agent/` in the platform checkout on the
host:

```sh
sudo bash install-linux.sh
```

The script renders `config.alloy.tmpl` into
`/data/observability-agent/config.alloy`, appends each `hosts/<extra>.alloy`
selected by `ALLOY_EXTRAS` (for example `traefik` on the ingress routing host
or `gpu` on a GPU host), validates it with the pinned Alloy image, then starts
the `observability-agent` compose project. Re-run it after changing the
template.

The host name, Loki/Prometheus addresses and `ALLOY_EXTRAS` are saved in
`agent.env` in the state directory, so a plain re-run keeps them. Pass the name
as the first argument, extra alloy names as following arguments (or set
`ALLOY_EXTRAS`), and `LOKI_ADDR` / `PROM_ADDR` only to change them. Hosts whose
LAN or mesh routing is restricted should use an address they can reach:

```sh
LOKI_ADDR=<observability-lan-ip>:3100 PROM_ADDR=<observability-lan-ip>:9090 \
  bash install-linux.sh <host-label>
```

What it collects:

- **Logs** — every systemd unit from journald, and every container through the
  Docker API (not the JSON log files). Container names are labels because
  compose names are stable; `stream` distinguishes stdout from stderr.
- **Metrics** — host metrics from the embedded node_exporter, per-container
  metrics from the embedded cAdvisor, and systemd unit state. Metrics are
  remote-written to Prometheus, so nothing listens for inbound connections.
- **Container health** — cAdvisor does not export Docker healthcheck status, so
  the `docker-health` sidecar (`docker-health-textfile.sh`) writes
  `homelab_container_health_status{name, status}` to `<state>/textfile` every
  30s for Alloy's textfile collector. It feeds `container:unhealthy` and the
  "Container unhealthy" alert. Only containers with a healthcheck appear.

Common commands:

```sh
docker logs -f alloy
curl -s http://127.0.0.1:12345/api/v0/web/components | jq   # component health
```

The Alloy UI binds to `127.0.0.1:12345` only.

## macOS

Alloy under Homebrew's launchd service, host metrics only. The unified log is
deliberately not shipped.

```sh
PROM_ADDR=<prometheus-host>:9090 bash platform/agents/observability-agent/install-macos.sh <host-label>
bash platform/agents/observability-agent/install-macos-vmrun.sh   # optional: VMware Fusion VM states
```

`install-macos.sh` defaults the host label to the local hostname. Update the
checkout with `git pull --ff-only` when the agent config changes.

## Thresholds to watch

- `journald` collection silently returns nothing if the agent cannot read
  `/var/log/journal`. Check
  `rate(loki_source_journal_target_parsed_lines_total[5m]) > 0` per host.
- A container that is recreated keeps its name, so its stream continues; a
  renamed container starts a new stream by design.
