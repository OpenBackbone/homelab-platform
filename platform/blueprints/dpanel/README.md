# DPanel

<!-- deployment-pipeline -->
> **Deployment:** deploy through the instance's `deploy-workloads` pipeline. Do
> not run `platform/apply/apply.py` or `docker compose` by hand.

Docker Compose deployment for the workload host (`root@<workload-lan-ip>`). The
deployed files live at `/opt/homelab/workloads/dpanel`.

The `latest` tag is the Standard edition. Only the management port is published.
Standard edition domain forwarding ports 80/443 are not published by this
blueprint. See the [upstream installation guide](https://dpanel.cc/docs/en-US/install/docker).

`platform/apply/apply.py` runs on the workload host, uses the cached image,
starts Compose and waits for health. Upgrade deliberately by changing the image
tag or digest, never implicitly.

It preserves container name `dpanel-service`, port `8807:8080`, the default
Docker bridge network, writable Docker socket, and restart policy `always`.
The healthcheck verifies the local web endpoint. The data directory contains
the database, configuration, certificates, and Compose files.

| Host path | Container path | Purpose |
| --- | --- | --- |
| `/data/dpanel` | `/dpanel` | Application data |
| `/data/dpanel/ssh` | `/root/.ssh` | Persistent SSH trust state |
| `/var/run/docker.sock` | `/var/run/docker.sock` | Local Docker management |

## External Compose tasks

The panel mounts the directory named by `APP_CONTAINERS_DIR` (configured in
`config/workloads/dpanel.yaml`) read-only at the **same absolute path** inside
the container. Every project in that checkout is visible, including server-only
`.env` files. New folders and files replaced by Git or an editor become visible
without recreating DPanel. DPanel discovers external tasks from containers'
Compose labels after they are started; the mount alone does not deploy a
project. This follows the path-matching approach in the
[upstream external-task instructions](https://dpanel.cc/docs/en-US/manual/compose-create-outpath).

Example task layout:

| Task | Compose file on host and in DPanel | Environment file |
| --- | --- | --- |
| `dpanel` | `$APP_CONTAINERS_DIR/projects/dpanel/compose.yaml` | None |
| `<project>` | `$APP_CONTAINERS_DIR/projects/<project>/compose.yaml` | Optional `.env` |
| Public `<project>` | `/config/<project>/compose.yaml` | `/config/<project>/.env` |

Keep configuration edits in the original files; panel edits cannot write through
these mounts. The configured `APP_CONTAINERS_DIR` checkout must exist before
deployment. The environment files stay on the server and are ignored by Git.
Application data does not need to be mounted into DPanel. If Git or an editor
replaces a mounted file, recreate DPanel with
`docker compose up -d --pull never --force-recreate --wait` to refresh the
mount. The read-only checkout still allows DPanel to read secrets in `.env`;
keep panel access restricted to trusted administrators.

### New project layout

```text
$APP_CONTAINERS_DIR/projects/<project>/compose.yaml  # Reviewed configuration
$APP_CONTAINERS_DIR/projects/<project>/.env          # Server-only environment
/data/<project>/                                     # Persistent application data
```

Start each project from its directory on the target host so Docker records the
mounted absolute configuration path in its labels. Keep persistent bind paths
absolute under `/data/<project>`. Each deployment host needs its own checkout.

### Public configuration sync

`sync-public.sh` runs on the workload host. It mirrors Compose files and `.env`
files from a restricted public configuration directory into the mounted mirror.
Application data stays on the public host. The public files are the source of
truth; edit and deploy there. This sync does not deploy containers.

`dpanel-public-sync.timer` runs at boot and every minute after the preceding
sync finishes. Delayed rsync updates replace files inside the existing directory
so new projects and replacements become visible without recreating DPanel.
If the public host is unreachable, the last successful mirror remains and
the timer retries. Refresh explicitly before using DPanel after a change:

```sh
systemctl start dpanel-public-sync.service
systemctl show dpanel-public-sync.service -p Result
systemctl list-timers dpanel-public-sync.timer
journalctl -u dpanel-public-sync.service --since today
```

The rendered workload `.env` carries `DPANEL_REMOTE_NAME` from
`config/workloads/dpanel.yaml` and `DPANEL_SYNC_TARGET` from the blueprint
`service.yaml` template (the ingress edge mesh address). The pre-deploy hook
installs it to `/data/dpanel/sync.env` with mode `0600` when present, and
`dpanel-public-sync.service` loads that file through `EnvironmentFile`.
The dedicated identity and pinned public-host key are under `/data/dpanel/sync`
with restricted permissions. The public authorized key permits connections
from the workload host's overlay address only, with forwarding disabled and a
forced [`rrsync -ro`](https://download.samba.org/pub/rsync/rrsync.1) command
over the public configuration directory. It cannot run shell commands or upload
files.

The mirror is mounted read-only at `/config` inside DPanel. Select the Docker
endpoint named by `DPANEL_REMOTE_NAME` when managing these tasks.

For a new installation, provision that restricted key and trust file first,
then run `sync-public.sh` to create the mirror before deploying DPanel. Install
the included units on the workload host:

```sh
install -m 644 dpanel-public-sync.service dpanel-public-sync.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now dpanel-public-sync.timer
systemctl start dpanel-public-sync.service
```

## Deployment prerequisites

Bind directories must already exist; Compose refuses to create empty replacement
directories. On a fresh host, create the data directory and a root-owned SSH
directory at `/data/dpanel/ssh` with mode `0700` before deployment.

Optional environment variables (or a local `.env`) are `DPANEL_IMAGE`,
`DPANEL_PORT`, `DPANEL_DATA_DIR`, `DPANEL_SSH_DIR`, and
`DPANEL_REMOTE_NAME`; `DPANEL_SYNC_TARGET` is rendered from the blueprint
`service.yaml` env template (`{role.ingress_edge.mesh}`). To upgrade, select an
explicit image tag or digest with `DPANEL_IMAGE` and redeploy through the
workflow; Compose pulls an image the host does not have. Back up the data before
upgrading.
