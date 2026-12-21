#!/bin/sh
# Writes each running container's Docker healthcheck status to Alloy's textfile
# collector directory every 30 seconds. cAdvisor does not export health, so a
# container that is running but failing its healthcheck is otherwise invisible.
# Runs as the `docker-health` sidecar in compose.yaml.
set -u

dir=${1:?usage: docker-health-textfile.sh <textfile-dir>}
out="$dir/docker_health.prom"
mkdir -p "$dir"

while :; do
    tmp="$dir/.docker_health.$$"
    if ids=$(docker ps -q 2>/dev/null); then
        {
            echo "# HELP homelab_container_health_status 1 for the current healthcheck status of each running container that has one."
            echo "# TYPE homelab_container_health_status gauge"
            # A container can exit between `ps` and `inspect`; ignore those.
            [ -n "$ids" ] && docker inspect --format '{{.Name}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}' $ids 2>/dev/null |
                while IFS='|' read -r name status; do
                    [ -n "$status" ] || continue
                    printf 'homelab_container_health_status{name="%s",status="%s"} 1\n' "${name#/}" "$status"
                done
            echo "# HELP homelab_container_health_last_run_timestamp_seconds When the Docker API was last read successfully."
            echo "# TYPE homelab_container_health_last_run_timestamp_seconds gauge"
            echo "homelab_container_health_last_run_timestamp_seconds $(date +%s)"
        } > "$tmp"
        chmod 0644 "$tmp"
        mv -f "$tmp" "$out"
    fi
    sleep 30
done
