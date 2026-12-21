# SiYuan notebook

> **Deployment:** Compose project, deploy through the instance's
> `deploy-workloads` pipeline.

SiYuan on the workload host (`<workload-lan-ip>:6806`). The public route
`<route-hostname>` is a Traefik fixed route to
`<mesh-address>:6806` and uses SiYuan's own access code (`access: native`).

## Configuration

`.env` holds the access code and stays on the workload host; `.env.example` is
the placeholder. The access code is passed as `--accessAuthCode` and is never
committed.

## Deploy

`platform/apply/apply.py` runs on the workload host, creates `/data/siyuan`,
starts Compose and waits for the container.
