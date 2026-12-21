#!/bin/sh
# Reapply bind-mounted Prometheus and Grafana configuration after a deploy.
# `docker compose up -d` only recreates a container when its definition changes,
# so an edited config would otherwise sit on disk unread until the next restart.
set -eu
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
    echo "missing $PWD/.env" >&2
    exit 2
fi

curl -fsS --max-time 10 -X POST http://127.0.0.1:9090/-/reload >/dev/null
printf '%-12s config reloaded\n' prometheus

# Validate the config through the running exporter, then reload it so a
# config-only deployment takes effect without recreating the container.
sudo docker exec blackbox blackbox_exporter --config.check     --config.file=/etc/blackbox/blackbox.yml >/dev/null
sudo docker kill -s HUP blackbox >/dev/null
printf '%-12s config reloaded\n' blackbox

admin_password=$(sed -n 's/^GRAFANA_ADMIN_PASSWORD=//p' .env | head -n1)
if [ -z "$admin_password" ]; then
    echo "GRAFANA_ADMIN_PASSWORD is empty in .env; cannot reload provisioning" >&2
    exit 1
fi
for kind in alerting dashboards; do
    curl -fsS --max-time 10 -u "admin:$admin_password" \
        -X POST "http://127.0.0.1:3000/api/admin/provisioning/$kind/reload" >/dev/null
done
printf '%-12s provisioning reloaded\n' grafana
