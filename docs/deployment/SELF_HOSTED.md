# Self-hosted deployment

AegisBridge can run entirely on one workstation without GCP, Coolify, Cloudflare R2,
or any other hosting provider.

## What runs locally

- Nginx + React web application
- FastAPI API
- PostgreSQL 18
- Valkey
- SeaweedFS S3-compatible private object storage
- Celery worker
- Celery Beat
- Alembic migration job

Only the web UI is published to the host by default. PostgreSQL, Valkey, SeaweedFS,
and the API remain on the private Compose network.

## Quick start

Windows PowerShell:

```powershell
.\scripts\setup-selfhosted.ps1
```

Linux/macOS:

```bash
sh scripts/setup-selfhosted.sh
```

The setup script creates `.env.selfhosted` with generated local secrets when the file
does not already exist, then builds and starts the stack.

Open `http://localhost:8080` (or the configured `AEGIS_WEB_PORT`).

For manual setup instead, copy `.env.selfhosted.example` to `.env.selfhosted`, replace
every `CHANGE_ME` value with a strong random value, then run:

```bash
docker compose --env-file .env.selfhosted -f compose.selfhosted.yaml up -d --build
```

The web container proxies `/api` to the private API container, so the browser uses a
same-origin path. No public API domain is required.

## Create the first administrator

Do not store bootstrap credentials in the compose file. Run a one-off API container:

```bash
docker compose --env-file .env.selfhosted -f compose.selfhosted.yaml run --rm \
  -e BOOTSTRAP_ADMIN_EMAIL=operator@example.com \
  -e BOOTSTRAP_ADMIN_PASSWORD='replace-with-a-unique-password' \
  api /app/apps/api/.venv/bin/python -m app.bootstrap
```

Then sign in through the web UI.

## Data persistence

Named volumes hold the durable local state:

- `aegis_postgres_data`
- `aegis_valkey_data`
- `aegis_seaweedfs_data`

`docker compose down` keeps these volumes. Do not use `down -v` unless you intend to
delete the local database, broker state, and stored evidence.

## Backup and restore

The workstation operator owns backups in self-hosted mode.

Create a PostgreSQL backup:

```bash
mkdir -p backups
docker compose --env-file .env.selfhosted -f compose.selfhosted.yaml exec -T postgres \
  pg_dump -U aegis -d aegis -Fc > backups/aegis-postgres.dump
```

Back up the SeaweedFS volume:

```bash
docker run --rm \
  -v aegisbridge-selfhosted_aegis_seaweedfs_data:/data:ro \
  -v "${PWD}/backups:/backup" \
  alpine sh -c 'tar czf /backup/aegis-seaweedfs.tar.gz -C /data .'
```

Keep a protected copy of `.env.selfhosted` with the backup because database and object
storage credentials are not stored in Git.

Restore PostgreSQL into an empty/new database with `pg_restore`. Restore SeaweedFS by
stopping the stack and extracting the archive into the SeaweedFS named volume before
restarting. Test restores periodically; an untested backup is not a recovery plan.

## Internet-independent operation

The application itself does not require cloud hosting. Scheduled external threat and
vulnerability feeds are disabled by default in `.env.selfhosted.example`. Wazuh is
also disabled until configured.

When those flags remain off, normal AegisBridge application operation stays local.
The self-hosted frontend build removes Google Fonts and blocks third-party runtime asset
origins in its Content Security Policy. The first build still needs access to package
registries and container registries unless all required images and packages are already
cached locally.

Manual features that explicitly fetch NVD, CISA KEV, EPSS, MITRE ATT&CK, abuse.ch,
Hugging Face, or other Internet sources still require network access when invoked.

## Wazuh

Wazuh remains a separate security system/lab component. When its indexer is available
from the host, Docker Desktop can normally reach it with
`https://host.docker.internal:<port>`. Set the Wazuh variables in
`.env.selfhosted` only after the local Wazuh stack is ready.

Keep Wazuh and attack traffic inside the isolated cyber-range network. Do not expose
lab management ports to the public Internet.

## Optional cloud deployment

`compose.coolify.yaml`, Render deployment files, and Cloudflare R2 support are kept as
optional deployment targets. They are not required for self-hosted use.

### Local isolation and acceptance

The legacy self-hosted preview now places backend services on an internal Docker network. Only the web service is published to loopback and joins a separate browser network. External feeds and externally hosted Wazuh are not available through that default isolated network. The newer managed local Wazuh integration is tracked separately. This preview still needs real-device acceptance before merge; the CI smoke uses disposable credentials and volumes only.
