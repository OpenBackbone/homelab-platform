# Minecraft

<!-- deployment-pipeline -->
> **Deployment:** deploy through the instance's `deploy-workloads` pipeline.

Fabric Minecraft server (`itzg/minecraft-server`) on the workload host
(`root@<workload-lan-ip>`), published on port `25565`.

```sh
cd /opt/homelab/workloads/minecraft
docker compose ps
docker compose logs --tail 100 mc
```

- Game version is pinned with `VERSION=1.21.11`; the image tag stays `latest`
  and is pulled on each deployment.
- Mods (`jei`, `fabric-api`) are installed from Modrinth at startup.
- Heap is `2048M`, kept below the host RAM so the JVM does not swap and crash.
- All server state (world, configs, mods, logs) lives in `/data/minecraft`,
  owned by uid/gid 1000.
- `.env` is server-only (see `.env.example`). It is not referenced by
  `compose.yaml`.

Server console: `docker compose exec mc rcon-cli`.
