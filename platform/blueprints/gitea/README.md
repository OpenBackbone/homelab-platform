# Gitea

Gitea runs on the workload host (`<workload-lan-ip>:3000`, SSH `:222`) from
`docker-compose.yml`; data is `/data/gitea`. The image deliberately stays on
`latest`; there is no version pin.

> **Deployment:** self-deploy through a Gitea deployment workflow on a runner
> outside the Gitea host, so a Gitea restart does not kill the runner executing
> the job. Do not run `docker compose` by hand.

## Deploy

Use the instance's Gitea deploy workflow. For an explicit upgrade or restart
test, pass `--pull` and/or `--recreate` to the deploy runner:

- `--pull` pulls the image before starting Compose; `--recreate` forces
  container recreation.
- The deploy runner starts Compose and waits for `/api/healthz`.

The runner must run on a separate host with a dedicated SSH key authorized on
the workload host for the sync and deploy steps.
