#!/usr/bin/env python3
"""Generate the provisioned homelab dashboards.

Edit this file, run `python3 grafana/build_dashboards.py`, and commit both the
script and the JSON it writes to grafana/dashboards/. Grafana reloads the files
within 30 seconds; UI edits are disabled (allowUiUpdates: false).

Navigation: Home -> Host -> Container -> logs. Every dashboard carries the
`homelab` tag, so the link bar at the top of each one lists all of them.

Expressions that alerts also use (host:*, container:*) are recording rules in
prometheus/rules.yml.
"""

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
T = "${__url_time_range}"
ERRORS = 'detected_level=~"error|critical|fatal|alert|emergency"'
WARNINGS = 'detected_level=~"warn|warning"'


# ------------------------------------------------------------------ helpers

class Grid:
    """Places panels left to right, wrapping at 24 columns."""

    def __init__(self):
        self.x = self.y = self.row_h = 0
        self.panels = []
        self.next_id = 1

    def add(self, panel, w, h):
        if self.x + w > 24:
            self.y += self.row_h
            self.x = self.row_h = 0
        panel["id"] = self.next_id
        self.next_id += 1
        panel["gridPos"] = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.x += w
        self.row_h = max(self.row_h, h)
        self.panels.append(panel)
        return panel

    def at(self, panel, x, dy, w, h):
        """Place relative to the current row's top, for stacking small panels."""
        panel["id"] = self.next_id
        self.next_id += 1
        panel["gridPos"] = {"x": x, "y": self.y + dy, "w": w, "h": h}
        self.row_h = max(self.row_h, dy + h)
        self.x = 24
        self.panels.append(panel)
        return panel

    def row(self, title, collapsed=False):
        if self.x:
            self.y += self.row_h
            self.x = self.row_h = 0
        panel = {"type": "row", "title": title, "collapsed": collapsed, "panels": []}
        self.add(panel, 24, 1)
        self.x, self.row_h = 24, 1
        return panel


def prom(expr, legend="", ref="A", instant=False, table=False):
    t = {"refId": ref, "datasource": PROM, "expr": expr, "legendFormat": legend, "editorMode": "code"}
    if instant:
        t.update(instant=True, range=False)
    if table:
        t["format"] = "table"
    return t


def loki(expr, legend="", ref="A", instant=False):
    t = {"refId": ref, "datasource": LOKI, "expr": expr, "legendFormat": legend, "editorMode": "code",
         "queryType": "instant" if instant else "range"}
    return t


def steps(*pairs):
    out = [{"color": pairs[0], "value": None}]
    for value, color in zip(pairs[1::2], pairs[2::2]):
        out.append({"color": color, "value": value})
    return {"mode": "absolute", "steps": out}


PCT = steps("green", 80, "orange", 90, "red")


def timeseries(title, targets, unit="short", ds=PROM, stack=False, desc="", minimum=None, maximum=None,
               legend="list", fill=10, overrides=None, links=None):
    custom = {"fillOpacity": 40 if stack else fill, "lineWidth": 1, "showPoints": "never",
              "stacking": {"mode": "normal" if stack else "none"}}
    defaults = {"unit": unit, "custom": custom}
    if minimum is not None:
        defaults["min"] = minimum
    if maximum is not None:
        defaults["max"] = maximum
    p = {"type": "timeseries", "title": title, "description": desc, "datasource": ds, "targets": targets,
         "fieldConfig": {"defaults": defaults, "overrides": overrides or []},
         "options": {"legend": {"displayMode": legend, "placement": "bottom" if legend == "list" else "right",
                                "calcs": [] if legend == "list" else ["lastNotNull", "max"]},
                     "tooltip": {"mode": "multi", "sort": "desc"}}}
    if links:
        p["links"] = links
    return p


def stat(title, targets, unit="short", thresholds=None, desc="", color="value", mappings=None,
         overrides=None, links=None, text="auto", ds=PROM, decimals=None):
    defaults = {"unit": unit, "thresholds": thresholds or steps("blue"), "mappings": mappings or []}
    if decimals is not None:
        defaults["decimals"] = decimals
    p = {"type": "stat", "title": title, "description": desc, "datasource": ds, "targets": targets,
         "fieldConfig": {"defaults": defaults, "overrides": overrides or []},
         "options": {"reduceOptions": {"calcs": ["lastNotNull"], "values": False, "fields": ""},
                     "colorMode": color, "graphMode": "none", "textMode": text, "justifyMode": "center",
                     "orientation": "auto", "wideLayout": True}}
    if links:
        p["links"] = links
    return p


def table(title, targets, transformations=None, overrides=None, desc="", unit="short", sort=None, ds=PROM):
    p = {"type": "table", "title": title, "description": desc, "datasource": ds, "targets": targets,
         "transformations": transformations or [],
         "fieldConfig": {"defaults": {"unit": unit, "custom": {"align": "auto", "cellOptions": {"type": "auto"}}},
                         "overrides": overrides or []},
         "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}}}
    if sort:
        p["options"]["sortBy"] = [{"displayName": sort[0], "desc": sort[1]}]
    return p


def bargauge(title, targets, unit="percent", thresholds=PCT, minimum=0, maximum=100, desc=""):
    return {"type": "bargauge", "title": title, "description": desc, "datasource": PROM, "targets": targets,
            "fieldConfig": {"defaults": {"unit": unit, "min": minimum, "max": maximum, "thresholds": thresholds},
                            "overrides": []},
            "options": {"orientation": "horizontal", "displayMode": "gradient", "showUnfilled": True,
                        "valueMode": "color", "namePlacement": "left", "sizing": "auto",
                        "reduceOptions": {"calcs": ["lastNotNull"], "values": False, "fields": ""}}}


def logs(title, expr, desc=""):
    return {"type": "logs", "title": title, "description": desc, "datasource": LOKI,
            "targets": [loki(expr)],
            "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending",
                        "enableLogDetails": True, "prettifyLogMessage": False, "dedupStrategy": "none",
                        "showLabels": False, "showCommonLabels": False}}


def text(title, content):
    return {"type": "text", "title": title, "options": {"mode": "markdown", "content": content}}


def by_ref(ref, **props):
    return {"matcher": {"id": "byFrameRefID", "options": ref},
            "properties": [{"id": k, "value": v} for k, v in props.items()]}


def by_name(name, **props):
    return {"matcher": {"id": "byName", "options": name},
            "properties": [{"id": k, "value": v} for k, v in props.items()]}


def link(title, url):
    return {"title": title, "url": url}


def query_var(name, query, label=None, multi=False, include_all=False, hide=0, all_value=None, ds=PROM,
              select_all=False):
    v = {"name": name, "label": label or name, "type": "query", "datasource": ds, "query": query,
         "definition": query, "refresh": 2, "sort": 1, "multi": multi, "includeAll": include_all, "hide": hide,
         "current": {"text": "All", "value": "$__all"} if select_all else {}, "options": []}
    if all_value:
        v["allValue"] = all_value
    return v


def dashboard(uid, title, grid, variables=(), refresh="1m", time_from="now-6h", desc=""):
    return {
        "uid": uid, "title": title, "description": desc, "tags": ["homelab"], "timezone": "browser",
        "editable": False, "graphTooltip": 1, "schemaVersion": 39, "version": 1, "refresh": refresh,
        "time": {"from": time_from, "to": "now"},
        "links": [{"type": "dashboards", "tags": ["homelab"], "asDropdown": False, "includeVars": False,
                   "keepTime": True, "title": "Homelab", "icon": "external link"},
                  {"type": "link", "title": "Logs Drilldown", "url": "/a/grafana-lokiexplore-app/explore",
                   "icon": "doc", "keepTime": True, "targetBlank": False}],
        "templating": {"list": list(variables)},
        "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                                  "enable": True, "hide": True, "iconColor": "rgba(0, 211, 255, 1)",
                                  "name": "Annotations & Alerts", "type": "dashboard"}]},
        "panels": grid.panels,
    }


HOST_VAR = 'label_values(up{job="integrations/unix"}, host)'
CONTAINER_TABLE_OVERRIDES = [
    by_name("state", **{"displayName": "State", "custom.width": 110,
                        "mappings": [{"type": "value", "options": {
                            "1": {"text": "running", "color": "green", "index": 0},
                            "0": {"text": "STOPPED", "color": "red", "index": 1}}}],
                        "custom.cellOptions": {"type": "color-background", "mode": "basic"}}),
    by_name("cpu", **{"displayName": "CPU (cores)", "unit": "none", "decimals": 3}),
    by_name("memory", **{"displayName": "Memory", "unit": "bytes"}),
    by_name("restarts", **{"displayName": "Restarts (24h)", "unit": "none",
                           "custom.cellOptions": {"type": "color-text"},
                           "thresholds": steps("text", 1, "orange", 3, "red")}),
    by_name("name", **{"displayName": "Container", "links": [link(
        "Open container",
        "/d/homelab-container/container?var-host=${__data.fields.host}&var-container=${__value.raw}&" + T)]}),
    by_name("host", **{"displayName": "Host", "custom.width": 120, "links": [link(
        "Open host", "/d/homelab-host/host?var-host=${__value.raw}&" + T)]}),
]


def container_table(title, selector, desc=""):
    """One row per container: state, CPU, memory, restarts. `selector` filters by host."""
    rename = {"Value #A": "state", "Value #B": "cpu", "Value #C": "memory", "Value #D": "restarts"}
    return table(title, [
        prom(f"container:running{{{selector}}} or (0 * container:missing{{{selector}}})", ref="A",
             instant=True, table=True),
        prom(f'sum by (host, name) (rate(container_cpu_usage_seconds_total{{job="integrations/cadvisor", name!="", {selector}}}[5m]))',
             ref="B", instant=True, table=True),
        prom(f'sum by (host, name) (container_memory_working_set_bytes{{job="integrations/cadvisor", name!="", {selector}}})',
             ref="C", instant=True, table=True),
        prom(f'sum by (host, name) (changes(container_start_time_seconds{{job="integrations/cadvisor", name!="", {selector}}}[24h]))',
             ref="D", instant=True, table=True),
    ], transformations=[
        {"id": "merge", "options": {}},
        {"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": rename,
                                       "indexByName": {"host": 0, "name": 1, "Value #A": 2, "Value #B": 3,
                                                       "Value #C": 4, "Value #D": 5}}},
        {"id": "sortBy", "options": {"sort": [{"field": "state"}]}},
    ], overrides=CONTAINER_TABLE_OVERRIDES, desc=desc)


VM_STATE = [{"type": "value", "options": {"1": {"text": "running", "color": "green", "index": 0},
                                          "0": {"text": "STOPPED", "color": "red", "index": 1}}}]


def vm_states(title, desc="", selector=""):
    """One tile per VMware Fusion VM; clicking opens the matching host dashboard."""
    query = "(vm:running or (0 * vm:missing))"
    if selector:
        query = f"(vm:running{{{selector}}} or (0 * vm:missing{{{selector}}}))"
    return stat(title, [prom(query, "{{vm}}", instant=True)], color="background",
                mappings=VM_STATE, thresholds=steps("red", 1, "green"), desc=desc,
                links=[link("Open ${__field.labels.host}", "/d/homelab-host/host?var-host=${__field.labels.host}&" + T)])


# --------------------------------------------------------------------- home

def home():
    g = Grid()
    g.add(text("", "**Homelab** · click a host tile to drill in, then a container. "
                   "Logs: [Drilldown](/a/grafana-lokiexplore-app/explore) · "
                   "[Logs overview](/d/homelab-logs/logs) · "
                   "[Observability health](/d/homelab-observability/observability-health)"), 24, 2)

    g.row("Hosts")
    tile = stat("$host", [
        prom('time() - max(last_over_time(host:last_seen:timestamp{host="$host"}[7d]))', "Last seen", "A", instant=True),
        prom('host:cpu_used:percent{host="$host"}', "CPU", "B", instant=True),
        prom('max(host:memory_used:percent{host="$host"})', "Memory", "C", instant=True),
        prom('max(host:filesystem_used:percent{host="$host"})', "Fullest disk", "D", instant=True),
        prom('count(container:running{host="$host"}) or vector(0)', "Containers", "E", instant=True),
        prom('sum(node_systemd_unit_state{host="$host", state="failed"})', "Failed units", "F", instant=True),
    ], color="background", text="value_and_name", overrides=[
        by_ref("A", unit="s", decimals=0, thresholds=steps("green", 120, "orange", 300, "red")),
        by_ref("B", unit="percent", decimals=0, thresholds=PCT),
        by_ref("C", unit="percent", decimals=0, thresholds=PCT),
        by_ref("D", unit="percent", decimals=0, thresholds=PCT),
        by_ref("E", unit="none", thresholds=steps("blue")),
        by_ref("F", unit="none", thresholds=steps("green", 1, "red")),
    ], links=[link("Open $host", "/d/homelab-host/host?var-host=$host&" + T)],
        desc="Last seen: seconds since the host's agent last delivered metrics. Click for the host dashboard.")
    tile.update(repeat="host", repeatDirection="h", maxPerRow=4)
    tile["options"]["orientation"] = "horizontal"
    g.add(tile, 6, 5)

    g.row("VMware Fusion VMs")
    g.add(vm_states("VMware Fusion", desc="From `vmrun list` on a macOS host, every minute. A VM that ran in the "
                                          "last 7 days and is not listed now shows STOPPED."), 24, 3)

    g.row("Needs attention")
    alerts = {"type": "alertlist", "title": "Firing and pending alerts",
              "options": {"viewMode": "list", "groupMode": "default", "maxItems": 20, "sortOrder": 1,
                          "dashboardAlerts": False, "alertName": "", "alertInstanceLabelFilter": "",
                          "showInstances": True, "groupBy": [], "folder": None,
                          "stateFilter": {"firing": True, "pending": True, "noData": True, "normal": False,
                                          "error": True}}}
    g.add(alerts, 8, 8)
    g.add(table("Stopped containers", [prom("container:missing", instant=True, table=True)],
                transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True, "Value": True}}}],
                overrides=CONTAINER_TABLE_OVERRIDES[4:],
                desc="Containers that ran in the last 6 hours and are not running now."), 5, 8)
    g.add(table("Failed systemd units", [
        prom('node_systemd_unit_state{job="integrations/unix", state="failed"} == 1', instant=True, table=True)],
        transformations=[{"id": "organize", "options": {"excludeByName": {
            "Time": True, "Value": True, "__name__": True, "instance": True, "job": True, "state": True,
            "type": True}}}], overrides=CONTAINER_TABLE_OVERRIDES[5:]), 5, 8)
    g.add(bargauge("Fullest filesystems", [prom("topk(8, host:filesystem_used:percent)", "{{host}} {{mountpoint}}",
                                                instant=True)]), 6, 8)

    g.row("Services")
    g.add(container_table("Containers", 'host=~".+"',
                          desc="Every container seen running in the last 6 hours. Click a name for details."), 14, 12)
    to_ingress = [link("Ingress", "/d/homelab-ingress/ingress?" + T)]
    to_gpu = [link("GPU", "/d/homelab-gpu/gpu?" + T)]
    to_logs = [link("Logs overview", "/d/homelab-logs/logs?" + T)]
    g.at(stat("Edge requests / s", [prom('sum(rate(caddy_http_request_duration_seconds_count{job="integrations/caddy"}[5m]))',
                                         instant=True)], unit="reqps", decimals=2, links=to_ingress), 14, 0, 5, 4)
    g.at(stat("Edge 5xx (1h)", [prom('sum(increase(caddy_http_request_duration_seconds_count{job="integrations/caddy", code=~"5.."}[1h])) or vector(0)',
                                     instant=True)], unit="none", decimals=0, color="background",
              thresholds=steps("green", 1, "orange", 20, "red"), links=to_ingress), 19, 0, 5, 4)
    g.at(stat("GPU VRAM", [prom('max(100 * nvidia_smi_memory_used_bytes / nvidia_smi_memory_total_bytes)', instant=True)],
              unit="percent", decimals=0, thresholds=PCT, color="background", links=to_gpu), 14, 4, 5, 4)
    g.at(stat("GPU temperature", [prom('max(nvidia_smi_temperature_gpu)', instant=True)], unit="celsius",
              thresholds=steps("green", 75, "orange", 85, "red"), color="background", links=to_gpu), 19, 4, 5, 4)
    g.at(stat("Error log lines (1h)", [loki(f'sum(count_over_time({{cluster="homelab"}} | {ERRORS} [1h]))',
                                            instant=True)], ds=LOKI, unit="none", decimals=0, links=to_logs), 14, 8, 5, 4)
    g.at(stat("Log lines / min", [loki('sum(count_over_time({cluster="homelab"}[5m])) / 5', instant=True)],
              ds=LOKI, unit="none", decimals=0, links=to_logs), 19, 8, 5, 4)

    g.row("Trends")
    g.add(timeseries("CPU used", [prom("host:cpu_used:percent", "{{host}}")], unit="percent", minimum=0,
                     maximum=100), 8, 8)
    g.add(timeseries("Memory used", [prom("host:memory_used:percent", "{{host}}")], unit="percent", minimum=0,
                     maximum=100), 8, 8)
    g.add(timeseries("Error log lines by host", [loki(
        f'sum by (host) (count_over_time({{cluster="homelab"}} | {ERRORS} [$__auto]))', "{{host}}")],
        ds=LOKI, stack=True), 8, 8)

    return dashboard("homelab-home", "Homelab", g, refresh="1m", time_from="now-6h",
                     variables=[query_var("host", HOST_VAR, multi=True, include_all=True, hide=2, select_all=True)],
                     desc="Landing page: host tiles, things that need attention, services.")


# --------------------------------------------------------------------- host

def host():
    g = Grid()
    h = 'host="$host"'
    g.add(stat("Last seen", [prom(f'time() - max(last_over_time(host:last_seen:timestamp{{{h}}}[7d]))', instant=True)],
               unit="s", decimals=0, color="background", thresholds=steps("green", 120, "orange", 300, "red")), 4, 4)
    g.add(stat("Uptime", [prom(f'time() - node_boot_time_seconds{{{h}}}', instant=True)], unit="s", decimals=0), 4, 4)
    g.add(stat("CPU cores", [prom(f'count(node_cpu_seconds_total{{{h}, mode="idle"}})', instant=True)]), 4, 4)
    g.add(stat("Memory", [prom(f'max(node_memory_MemTotal_bytes{{{h}}} or node_memory_total_bytes{{{h}}})',
                               instant=True)], unit="bytes"), 4, 4)
    g.add(stat("Failed units", [prom(f'sum(node_systemd_unit_state{{{h}, state="failed"}})', instant=True)],
               color="background", thresholds=steps("green", 1, "red")), 4, 4)
    g.add(stat("Containers running", [prom(f'count(container:running{{{h}}}) or vector(0)', instant=True)]), 4, 4)

    g.row("Resources")
    g.add(timeseries("CPU by mode", [prom(
        f'100 * sum by (mode) (rate(node_cpu_seconds_total{{{h}, mode!="idle"}}[$__rate_interval])) '
        f'/ scalar(count(node_cpu_seconds_total{{{h}, mode="idle"}}))', "{{mode}}")],
        unit="percent", stack=True, minimum=0), 12, 8)
    g.add(timeseries("Load average", [
        prom(f'node_load1{{{h}}}', "1m", "A"), prom(f'node_load5{{{h}}}', "5m", "B"),
        prom(f'node_load15{{{h}}}', "15m", "C"),
        prom(f'count(node_cpu_seconds_total{{{h}, mode="idle"}})', "cores", "D")],
        overrides=[by_name("cores", **{"custom.lineStyle": {"fill": "dash", "dash": [10, 10]},
                                       "color": {"mode": "fixed", "fixedColor": "red"}})]), 12, 8)
    g.add(timeseries("Memory used", [
        prom(f'host:memory_used:percent{{{h}}}', "memory", "A"),
        prom(f'100 * (1 - node_memory_SwapFree_bytes{{{h}}} / (node_memory_SwapTotal_bytes{{{h}}} > 0)) '
             f'or 100 * node_memory_swap_used_bytes{{{h}}} / (node_memory_swap_total_bytes{{{h}}} > 0)', "swap", "B")],
        unit="percent", minimum=0, maximum=100), 12, 8)
    g.add(timeseries("Filesystems used", [prom(f'host:filesystem_used:percent{{{h}}}', "{{mountpoint}}")],
                     unit="percent", minimum=0, maximum=100,
                     desc="Real disks only; pseudo, network and macOS system volumes are excluded."), 12, 8)
    g.add(timeseries("Disk I/O", [
        prom(f'sum by (device) (rate(node_disk_read_bytes_total{{{h}, device!~"loop.*|ram.*|sr.*"}}[$__rate_interval]))',
             "{{device}} read", "A"),
        prom(f'-sum by (device) (rate(node_disk_written_bytes_total{{{h}, device!~"loop.*|ram.*|sr.*"}}[$__rate_interval]))',
             "{{device}} write", "B")], unit="Bps",
        desc="Reads above zero, writes below."), 12, 8)
    g.add(timeseries("Network", [
        prom(f'sum by (device) (rate(node_network_receive_bytes_total{{{h}, device!~"lo|veth.*|docker.*|br-.*|utun.*|awdl.*|llw.*|anpi.*|ap.*|gif.*|stf.*|bridge.*"}}[$__rate_interval]))',
             "{{device}} in", "A"),
        prom(f'-sum by (device) (rate(node_network_transmit_bytes_total{{{h}, device!~"lo|veth.*|docker.*|br-.*|utun.*|awdl.*|llw.*|anpi.*|ap.*|gif.*|stf.*|bridge.*"}}[$__rate_interval]))',
             "{{device}} out", "B")], unit="Bps", desc="Received above zero, sent below."), 12, 8)

    # Hosts that run VMware Fusion report VM metrics; other hosts show no data.
    g.row("VMware Fusion VMs")
    g.add(vm_states("VMs", selector='host="$host"'), 12, 4)
    g.add(timeseries("VMs running", [prom('count(vm:running{host="$host"})', "running")], minimum=0,
                     desc="Drops mark a VM stopping or the VM host rebooting."), 12, 4)

    g.row("Services")
    g.add(container_table("Containers on $host", h), 14, 10)
    g.add(table("systemd units not active", [prom(
        f'node_systemd_unit_state{{{h}, state=~"failed|activating|deactivating"}} == 1', instant=True, table=True)],
        transformations=[{"id": "organize", "options": {"excludeByName": {
            "Time": True, "Value": True, "__name__": True, "instance": True, "job": True, "host": True,
            "type": True}}}]), 10, 10)

    g.row("Logs")
    g.add(timeseries("Log lines by service", [loki(
        f'sum by (service_name) (count_over_time({{{h}}}[$__auto]))', "{{service_name}}")],
        ds=LOKI, stack=True, legend="table"), 12, 9)
    g.add(timeseries("Errors and warnings by service", [loki(
        f'sum by (service_name, detected_level) (count_over_time({{{h}}} | detected_level=~"error|critical|fatal|alert|emergency|warn|warning" [$__auto]))',
        "{{service_name}} {{detected_level}}")], ds=LOKI, stack=True, legend="table"), 12, 9)
    g.add(logs("Errors on $host", f'{{{h}}} | {ERRORS}'), 24, 10)
    g.add(logs("All logs on $host (filter with the service variable)",
               f'{{{h}, service_name=~"$service"}}'), 24, 12)

    return dashboard("homelab-host", "Host", g, refresh="1m", variables=[
        query_var("host", HOST_VAR, label="Host"),
        query_var("service", 'label_values({host="$host"}, service_name)', label="Service", multi=True,
                  include_all=True, all_value=".+", ds=LOKI)],
        desc="One host: resources, containers, systemd and logs.")


# ---------------------------------------------------------------- container

def container():
    g = Grid()
    c = 'host="$host", name="$container"'
    lc = 'host="$host", container="$container"'
    g.add(stat("State", [prom(f'(container:running{{{c}}} or 0 * container:missing{{{c}}})', instant=True)],
               color="background", mappings=[{"type": "value", "options": {
                   "1": {"text": "running", "color": "green"}, "0": {"text": "STOPPED", "color": "red"}}}],
               thresholds=steps("red", 1, "green")), 4, 4)
    g.add(stat("Up for", [prom(f'time() - max(container_start_time_seconds{{{c}}})', instant=True)],
               unit="s", decimals=0), 4, 4)
    g.add(stat("Restarts (24h)", [prom(f'sum(changes(container_start_time_seconds{{{c}}}[24h]))', instant=True)],
               color="background", thresholds=steps("green", 1, "orange", 3, "red")), 4, 4)
    g.add(stat("CPU", [prom(f'sum(rate(container_cpu_usage_seconds_total{{{c}}}[5m]))', instant=True)],
               unit="none", decimals=3, desc="Cores in use (5m average)."), 4, 4)
    g.add(stat("Memory", [prom(f'sum(container_memory_working_set_bytes{{{c}}})', instant=True)], unit="bytes"), 4, 4)
    g.add(stat("Image", [prom(f'max by (image) (container_last_seen{{{c}}})', "{{image}}", instant=True)],
               text="name", color="none"), 4, 4)

    g.add(timeseries("CPU (cores)", [prom(f'sum(rate(container_cpu_usage_seconds_total{{{c}}}[$__rate_interval]))', "cpu")],
                     minimum=0), 8, 8)
    g.add(timeseries("Memory", [
        prom(f'sum(container_memory_working_set_bytes{{{c}}})', "working set", "A"),
        prom(f'sum(container_spec_memory_limit_bytes{{{c}}}) > 0', "limit", "B")], unit="bytes", minimum=0), 8, 8)
    g.add(timeseries("Network", [
        prom(f'sum(rate(container_network_receive_bytes_total{{{c}}}[$__rate_interval]))', "in", "A"),
        prom(f'-sum(rate(container_network_transmit_bytes_total{{{c}}}[$__rate_interval]))', "out", "B")],
        unit="Bps", desc="Host-network containers report the host's interfaces."), 8, 8)

    g.add(timeseries("Log lines by level", [loki(
        f'sum by (detected_level) (count_over_time({{{lc}}}[$__auto]))', "{{detected_level}}")],
        ds=LOKI, stack=True), 24, 7)
    g.add(logs("Errors", f'{{{lc}}} | {ERRORS}'), 24, 8)
    g.add(logs("Logs", f'{{{lc}}} |~ "$filter"'), 24, 16)

    return dashboard("homelab-container", "Container", g, refresh="30s", time_from="now-3h", variables=[
        query_var("host", 'label_values(container_last_seen{job="integrations/cadvisor", name!=""}, host)', label="Host"),
        query_var("container", 'label_values(container_last_seen{job="integrations/cadvisor", host="$host", name!=""}, name)',
                  label="Container"),
        {"name": "filter", "label": "Line filter (regex)", "type": "textbox", "query": "", "current": {"value": ""},
         "hide": 0}],
        desc="One container: state, resources and logs.")


# --------------------------------------------------------------------- logs

def logs_overview():
    g = Grid()
    sel = 'cluster="homelab", host=~"$host"'
    g.add(stat("Lines (range)", [loki(f'sum(count_over_time({{{sel}}}[$__range]))', instant=True)], ds=LOKI,
               unit="short"), 6, 4)
    g.add(stat("Volume (range)", [loki(f'sum(bytes_over_time({{{sel}}}[$__range]))', instant=True)], ds=LOKI,
               unit="bytes"), 6, 4)
    g.add(stat("Errors (range)", [loki(f'sum(count_over_time({{{sel}}} | {ERRORS} [$__range]))', instant=True)],
               ds=LOKI, color="background", thresholds=steps("green", 1, "orange", 100, "red")), 6, 4)
    g.add(stat("Warnings (range)", [loki(f'sum(count_over_time({{{sel}}} | {WARNINGS} [$__range]))', instant=True)],
               ds=LOKI, color="background", thresholds=steps("green", 1, "orange")), 6, 4)

    g.add(timeseries("Lines by host", [loki(f'sum by (host) (count_over_time({{{sel}}}[$__auto]))', "{{host}}")],
                     ds=LOKI, stack=True), 12, 8)
    g.add(timeseries("Lines by level", [loki(f'sum by (detected_level) (count_over_time({{{sel}}}[$__auto]))',
                                             "{{detected_level}}")], ds=LOKI, stack=True), 12, 8)
    g.add(timeseries("Noisiest services", [loki(
        f'topk(12, sum by (host, service_name) (count_over_time({{{sel}}}[$__auto])))', "{{host}} {{service_name}}")],
        ds=LOKI, legend="table", desc="Candidates for drop rules if they never help an investigation."), 12, 9)
    g.add(timeseries("Errors by service", [loki(
        f'sum by (host, service_name) (count_over_time({{{sel}}} | {ERRORS} [$__auto]))', "{{host}} {{service_name}}")],
        ds=LOKI, stack=True, legend="table"), 12, 9)
    g.add(logs("Recent errors", f'{{{sel}}} | {ERRORS}'), 24, 10)
    g.add(logs("Recent warnings", f'{{{sel}}} | {WARNINGS}'), 24, 10)
    g.add(logs("Authelia: failed sign-ins and bans", '{service="authelia"} |~ "(?i)unsuccessful|banned|regulat"'), 24, 7)

    return dashboard("homelab-logs", "Logs overview", g, refresh="1m", time_from="now-6h", variables=[
        query_var("host", 'label_values({cluster="homelab"}, host)', label="Host", multi=True, include_all=True,
                  all_value=".+", ds=LOKI)],
        desc="Volume, levels and errors across every host. For free exploration use Logs Drilldown.")


# ---------------------------------------------------------- observability

def health():
    g = Grid()
    g.add(text("", "Is the monitoring itself working? A host whose agent cannot deliver shows up here first. "
                   "Agents push outbound to Loki and Prometheus."), 24, 2)
    g.add(bargauge("Seconds since last metrics", [prom(
        'time() - max by (host) (last_over_time(host:last_seen:timestamp[7d]))', "{{host}}", instant=True)],
        unit="s", minimum=0, maximum=600, thresholds=steps("green", 120, "orange", 300, "red")), 8, 8)
    g.add(timeseries("Metric delivery delay by host", [prom(
        'time() - max by (host) (timestamp(container_last_seen{job="integrations/cadvisor"}))', "{{host}}")],
        unit="s", desc="Age of the newest container sample per host. Spikes mean remote-write retries."), 8, 8)
    g.add(timeseries("Log lines received by host", [loki(
        'sum by (host) (count_over_time({cluster="homelab"}[$__auto]))', "{{host}}")], ds=LOKI, stack=True), 8, 8)

    g.add(timeseries("Agent delivery failures (from agent logs)", [loki(
        'sum by (host) (count_over_time({service="alloy"} |~ "Failed to send batch|final error sending batch|error tailing" [$__auto]))',
        "{{host}}")], ds=LOKI, stack=True), 12, 8)
    g.add(logs("Agent warnings and errors", '{service="alloy"} |~ "level=(warn|error)"'), 12, 8)

    g.row("Central stack")
    g.add(timeseries("Prometheus samples / s", [prom('rate(prometheus_tsdb_head_samples_appended_total[$__rate_interval])', "appended")]), 6, 7)
    g.add(timeseries("Prometheus head series", [prom('prometheus_tsdb_head_series', "series")]), 6, 7)
    g.add(timeseries("Remote-write requests by code", [prom(
        'sum by (code) (rate(prometheus_http_requests_total{handler="/api/v1/write"}[$__rate_interval]))', "{{code}}")],
        unit="reqps"), 6, 7)
    g.add(timeseries("Out-of-order samples rejected", [prom(
        'sum(rate(prometheus_tsdb_out_of_order_samples_total[$__rate_interval]))', "rejected")],
        desc="Usually retried batches after a delivery failure."), 6, 7)
    g.add(timeseries("Loki ingest", [
        prom('sum(rate(loki_distributor_bytes_received_total[$__rate_interval]))', "bytes/s", "A"),
        prom('sum(rate(loki_distributor_lines_received_total[$__rate_interval]))', "lines/s", "B")],
        overrides=[by_name("bytes/s", unit="Bps")]), 6, 7)
    g.add(timeseries("Loki request errors", [prom(
        'sum by (route) (rate(loki_request_duration_seconds_count{status_code=~"5.."}[$__rate_interval]))', "{{route}}")],
        unit="reqps"), 6, 7)
    g.add(timeseries("Filesystem on $host", [prom('host:filesystem_used:percent{host="$host"}', "{{mountpoint}}")],
                     unit="percent", minimum=0, maximum=100), 6, 7)
    g.add(timeseries("Storage on disk", [
        prom('prometheus_tsdb_storage_blocks_bytes + prometheus_tsdb_wal_storage_size_bytes', "prometheus", "A")],
        unit="bytes"), 6, 7)
    g.add(timeseries("Grafana alert evaluation failures", [prom(
        'sum(rate(grafana_alerting_rule_evaluation_failures_total[$__rate_interval]))', "failures")]), 12, 6)
    g.add(timeseries("Prometheus rule evaluation failures", [prom(
        'sum by (rule_group) (rate(prometheus_rule_evaluation_failures_total[$__rate_interval]))', "{{rule_group}}")]), 12, 6)

    return dashboard("homelab-observability", "Observability health", g, refresh="1m", time_from="now-6h",
                     variables=[query_var("host", 'label_values(host:filesystem_used:percent, host)', label="Host")],
                     desc="Agents, delivery and the central Loki/Prometheus/Grafana stack.")


# ---------------------------------------------------------------------- GPU

def gpu():
    g = Grid()
    vram = '100 * nvidia_smi_memory_used_bytes / nvidia_smi_memory_total_bytes'
    g.add(stat("GPU", [prom('nvidia_smi_gpu_info', "{{name}}", instant=True)], text="name", color="none"), 6, 4)
    g.add(stat("Utilisation", [prom('100 * nvidia_smi_utilization_gpu_ratio', instant=True)], unit="percent",
               decimals=0, thresholds=PCT, color="background"), 3, 4)
    g.add(stat("VRAM used", [prom(vram, instant=True)], unit="percent", decimals=0, thresholds=PCT,
               color="background"), 3, 4)
    g.add(stat("VRAM free", [prom('nvidia_smi_memory_free_bytes', instant=True)], unit="bytes"), 3, 4)
    g.add(stat("Temperature", [prom('nvidia_smi_temperature_gpu', instant=True)], unit="celsius",
               thresholds=steps("green", 75, "orange", 85, "red"), color="background"), 3, 4)
    g.add(stat("Power", [prom('nvidia_smi_power_draw_watts', instant=True)], unit="watt", decimals=0), 3, 4)
    g.add(stat("Perf state", [prom('nvidia_smi_pstate', instant=True)], unit="prefix:P", decimals=0,
               desc="P0 is maximum performance, P8 idle."), 3, 4)

    g.add(timeseries("Utilisation", [
        prom('100 * nvidia_smi_utilization_gpu_ratio', "gpu", "A"),
        prom('100 * nvidia_smi_utilization_memory_ratio', "memory controller", "B")],
        unit="percent", minimum=0, maximum=100), 12, 8)
    g.add(timeseries("VRAM", [
        prom('nvidia_smi_memory_used_bytes', "used", "A"),
        prom('nvidia_smi_memory_total_bytes', "total", "B")], unit="bytes", minimum=0,
        overrides=[by_name("total", **{"custom.lineStyle": {"fill": "dash", "dash": [10, 10]},
                                       "custom.fillOpacity": 0})]), 12, 8)
    g.add(timeseries("Temperature and fan", [
        prom('nvidia_smi_temperature_gpu', "temperature", "A"),
        prom('100 * nvidia_smi_fan_speed_ratio', "fan %", "B")], unit="celsius",
        overrides=[by_name("fan %", unit="percent")]), 12, 8)
    g.add(timeseries("Power", [
        prom('nvidia_smi_power_draw_watts', "draw", "A"),
        prom('nvidia_smi_enforced_power_limit_watts', "limit", "B")], unit="watt", minimum=0), 12, 8)
    g.add(timeseries("Clocks", [
        prom('nvidia_smi_clocks_current_graphics_clock_hz', "graphics", "A"),
        prom('nvidia_smi_clocks_current_memory_clock_hz', "memory", "B")], unit="hertz"), 12, 7)
    g.add(timeseries("Throttling", [
        prom('nvidia_smi_clocks_event_reasons_sw_power_cap', "power cap", "A"),
        prom('nvidia_smi_clocks_event_reasons_hw_power_brake_slowdown', "hw power brake", "B")],
        desc="1 while the clock is held down for that reason."), 12, 7)
    g.row("GPU host workloads")
    g.add(container_table("Containers on $host", 'host="$host"'), 12, 8)
    g.add(timeseries("Container memory on $host", [prom(
        'sum by (name) (container_memory_working_set_bytes{host="$host", name!=""})', "{{name}}")],
        unit="bytes", stack=True), 12, 8)
    g.add(logs("Errors on $host", f'{{host="$host"}} | {ERRORS}'), 24, 8)

    return dashboard("homelab-gpu", "GPU", g, refresh="30s", time_from="now-6h",
                     variables=[query_var("host", 'label_values(nvidia_smi_gpu_info, host)', label="GPU host")],
                     desc="NVIDIA GPU metrics from nvidia_gpu_exporter.")


# ------------------------------------------------------------------ ingress

def ingress():
    g = Grid()
    cd = 'job="integrations/caddy"'
    tr = 'job="integrations/traefik"'
    g.add(text("", "Request path: **Caddy** on the ingress edge host (TLS, Authelia) → EasyTier → **Traefik** on "
                   "the ingress routing host (fixed and Docker routes) → app. Direct Caddy upstreams skip "
                   "Traefik. `_other` collects requests for names Caddy does not serve (scanners)."), 24, 2)
    g.row("Edge (Caddy)")
    g.add(timeseries("Requests by site", [prom(
        f'sum by (site) (rate(caddy_http_request_duration_seconds_count{{{cd}}}[$__rate_interval]))', "{{site}}")],
        unit="reqps", stack=True, legend="table"), 12, 9)
    g.add(timeseries("Responses by status class", [prom(
        f'sum by (class) (label_replace(rate(caddy_http_request_duration_seconds_count{{{cd}}}[$__rate_interval]), "class", "${{1}}xx", "code", "(.).."))',
        "{{class}}")], unit="reqps", stack=True,
        overrides=[by_name("5xx", color={"mode": "fixed", "fixedColor": "red"}),
                   by_name("4xx", color={"mode": "fixed", "fixedColor": "orange"}),
                   by_name("2xx", color={"mode": "fixed", "fixedColor": "green"})]), 12, 9)
    g.add(timeseries("p95 latency by site", [prom(
        f'histogram_quantile(0.95, sum by (site, le) (rate(caddy_http_request_duration_seconds_bucket{{{cd}}}[5m])))',
        "{{site}}")], unit="s", legend="table"), 12, 9)
    g.add(table("Errors by site (range)", [prom(
        f'sum by (site, code) (increase(caddy_http_request_duration_seconds_count{{{cd}, code=~"4..|5.."}}[$__range])) > 0',
        instant=True, table=True)],
        transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True},
                                                        "renameByName": {"Value": "requests"}}}],
        overrides=[by_name("requests", decimals=0)], sort=("requests", True),
        desc="401/302 on protected routes are normal: they are logins being asked for."), 12, 9)
    g.add(timeseries("Traffic by site", [
        prom(f'sum by (site) (rate(caddy_http_response_size_bytes_sum{{{cd}}}[$__rate_interval]))', "{{site}} out", "A")],
        unit="Bps", legend="table"), 12, 8)
    g.add(timeseries("In-flight requests", [prom(f'sum(caddy_http_requests_in_flight{{{cd}}})', "in flight")]), 12, 8)

    g.row("Private routing (Traefik)")
    g.add(timeseries("Requests by router", [prom(
        f'sum by (router) (rate(traefik_router_requests_total{{{tr}}}[$__rate_interval]))', "{{router}}")],
        unit="reqps", stack=True, legend="table"), 12, 9)
    g.add(timeseries("Responses by code", [prom(
        f'sum by (code) (rate(traefik_router_requests_total{{{tr}}}[$__rate_interval]))', "{{code}}")],
        unit="reqps", stack=True), 12, 9)
    g.add(timeseries("p95 backend latency by service", [prom(
        f'histogram_quantile(0.95, sum by (service, le) (rate(traefik_service_request_duration_seconds_bucket{{{tr}}}[5m])))',
        "{{service}}")], unit="s", legend="table"), 12, 9)
    g.add(table("Backend 5xx (range)", [prom(
        f'sum by (service, code) (increase(traefik_service_requests_total{{{tr}, code=~"5.."}}[$__range])) > 0',
        instant=True, table=True)],
        transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True},
                                                        "renameByName": {"Value": "requests"}}}],
        overrides=[by_name("requests", decimals=0)], sort=("requests", True),
        desc="5xx from Traefik's backends: the app or its port is failing."), 12, 9)

    g.row("Authentication")
    g.add(timeseries("Authelia log lines by level", [loki(
        'sum by (detected_level) (count_over_time({service="authelia"}[$__auto]))', "{{detected_level}}")],
        ds=LOKI, stack=True), 12, 8)
    g.add(logs("Authelia: failed sign-ins and bans", '{service="authelia"} |~ "(?i)unsuccessful|banned|regulat"'), 12, 8)

    return dashboard("homelab-ingress", "Ingress", g, refresh="1m", time_from="now-6h",
                     desc="Public Caddy edge, private Traefik routing and Authelia.")



def main():
    OUT.mkdir(exist_ok=True)
    built = {"home": home(), "host": host(), "container": container(), "logs": logs_overview(),
             "observability-health": health(), "gpu": gpu(), "ingress": ingress()}
    for name, board in built.items():
        (OUT / f"{name}.json").write_text(json.dumps(board, indent=2) + "\n")
        print(f"wrote dashboards/{name}.json ({len(board['panels'])} panels)")


if __name__ == "__main__":
    main()
