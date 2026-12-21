# Vaultwarden credential store

> **Deployment:** Compose project, deploy through the instance's
> `deploy-workloads` pipeline.

Vaultwarden (Bitwarden-compatible) on the workload host, LAN address
`<workload-lan-ip>:8222`. The public route `<route-hostname>` is a
Traefik fixed route to `<mesh-address>:8222` with `access: native`: the Bitwarden
apps and browser extension authenticate against Vaultwarden itself and cannot
pass an Authelia browser redirect. A public route needs a trusted certificate,
which Bitwarden clients require; that is why the vault is published through the
edge instead of being LAN-only.

The admin panel (`/admin`) is disabled: `ADMIN_TOKEN` stays unset. Server
settings live in `compose.yaml` / `.env`; users, organizations and collections
are managed in the web vault by the organization owner.

## Layout

```text
/data/vaultwarden/          Vaultwarden data (db.sqlite3, attachments, sends)
/data/vaultwarden/backups/  nightly gzip dumps of db.sqlite3 (keep 14)
```

## Configuration

`.env` holds `SIGNUPS_ALLOWED` only; it stays on the workload host and is
created from `.env.example` when missing. No secret is committed. Signups are
closed; open them only to create an account and close them again.

`IP_HEADER`/`TRUSTED_PROXIES` are left at their defaults. Requests arrive from
the Traefik host port, so Vaultwarden sees the Docker bridge gateway as the
peer rather than the real client address; login rate limiting therefore applies
per vault rather than per client. Revisit only if lockouts become a problem.

## Backup and restore

The `backup` service runs `sqlite3 .backup` immediately at start and then every
24 h, compresses the result and deletes dumps older than 14 days. Dumps live on
the same disk as the database, so they protect against corruption and bad
upgrades, not against losing the VM or its disk.

Restore:

```sh
cd /opt/homelab/workloads/vaultwarden
docker compose stop vaultwarden
gunzip -c /data/vaultwarden/backups/db-<timestamp>.sqlite3.gz > /data/vaultwarden/db.sqlite3
rm -f /data/vaultwarden/db.sqlite3-wal /data/vaultwarden/db.sqlite3-shm
docker compose up -d --wait
```

Check a dump without restoring it:

```sh
gunzip -c /data/vaultwarden/backups/db-<timestamp>.sqlite3.gz > /tmp/check.sqlite3
sqlite3 /tmp/check.sqlite3 'pragma integrity_check; select count(*) from users; select count(*) from ciphers;'
```

## Accounts

The organization owner manages users, the organization and collections in the
web vault. Give automation a dedicated organization member with read-only access
to the collections it needs, and keep its credentials in a secret manager rather
than in Git.
