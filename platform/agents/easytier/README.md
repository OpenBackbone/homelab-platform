# EasyTier

<!-- deployment-pipeline -->
> **Deployment:** host agent, not a service pipeline. Deploy Compose on each
> node with its host TOML in `/data/easytier` (see below); the workload deploy
> runner does not manage EasyTier.

One `compose.yaml` is used on the public node and on Linux container nodes. Run
Compose on each host separately. The host's TOML configuration determines its
role: the public node has no seed peer; home nodes connect to the public IP.

Runtime configuration lives in `/data/easytier/mesh.toml`, outside Git, with
mode `0600`. The network name and secret must match on every node. `.env` selects
the image and configuration path; it is also ignored by Git.

## Nodes

| Node | Deployment | Configuration |
| --- | --- | --- |
| Public node | `compose.yaml` | `/data/easytier/mesh.toml` |
| Linux home nodes | `compose.yaml` | `/data/easytier/mesh.toml` |
| macOS (native) | [`macos/`](macos/README.md) | `/usr/local/etc/easytier/mesh.toml` |
| Native Linux (systemd) | [`native-linux/`](native-linux/README.md) | `/etc/easytier/mesh.toml` |

The native deployments are exceptions to the container convention for hosts
without Docker. They run EasyTier as a root service and use the same network
configuration. See [macOS setup](macos/README.md) and
[native Linux setup](native-linux/README.md).

The public node must keep a stable overlay address because home nodes use its
public IP as their seed. Host-specific `.env` and TOML files remain outside Git.

## New deployment

```sh
cp .env.example .env
sudo install -d -m 700 /data/easytier
# Choose one template, then set the hostname, unique address, and shared secret.
sudo install -m 600 config.home.example.toml /data/easytier/mesh.toml
# On the public server, use config.public.example.toml instead.
sudoedit /data/easytier/mesh.toml
docker compose config --quiet
docker compose pull
./deploy.sh
```

All nodes use the `latest` image tag. Compose checks the registry on every
deployment with `pull_policy: always`; `./deploy.sh` pulls and applies the latest
image. Update one host at a time and check connectivity after each. Alternative
images can be selected with `EASYTIER_IMAGE` in `.env`, using the `:latest` tag.

The container retains host networking and privileged mode. Docker supplies
automatic restarts and bounded logs. No published Docker ports are needed with
host networking. The healthcheck tests local CLI access; application
connectivity still requires separate checks.

## Migrating an existing container

Before stopping it, save its inspection metadata and effective configuration
in a root-only backup directory. Export the running config with
`docker exec easytier-service easytier-cli -o json node config`: v2.6.4 returns
a JSON string containing TOML; v2.4.5 returns TOML directly. Preserve the
listeners, secret, instance ID, and other settings. Set `dhcp = false` and the
current overlay address. The public node must not seed a connection to itself.
Record the running image's repository digest for rollback. Create `.env`
using the `:latest` image tag and pull before switching.

Validate Compose and confirm the image is available locally before switching.
Stop and rename the original container to a dated backup name, and disable its
restart policy so it cannot compete with the new container after a reboot.
Then start the replacement:

```sh
docker compose pull
docker compose up -d --pull never --wait --wait-timeout 90
docker compose ps
docker compose exec easytier easytier-cli peer
```

Migrate one host at a time using its management SSH address. Validate the fixed
address, peers, and actual application traffic after each host.

For rollback, stop/remove only this Compose project, rename the original
container back to `easytier-service`, restore its saved restart policy, and
start it. Keep the backup metadata and stopped original container until
recovery and sustained connectivity have been checked.

## Operations

Compose explicitly binds management RPC to `127.0.0.1:15888`. Override
`EASYTIER_RPC_PORTAL` in the ignored `.env` only when remote management is
deliberately required. This is a CLI setting in 2.6.4, not a TOML field.
See `platform/ingress/` for the ingress routes.

```sh
./deploy.sh                          # Pull latest, deploy, and wait for readiness
docker compose ps
docker compose logs --tail 100 easytier
docker compose exec easytier easytier-cli peer
docker compose restart easytier     # Reload an edited TOML config
```

A Git pull updates deployment definitions; `./deploy.sh` applies them and
checks for the latest image. Containers update when deployment is run; this
does not schedule background updates. Keep old image digests available for
rollback.

## Registry access

A node's Docker daemon may use a Docker Hub registry mirror configured in its
`daemon.json`. When a verified image is preloaded,
`./deploy.sh --pull never` deploys it without a registry request.
