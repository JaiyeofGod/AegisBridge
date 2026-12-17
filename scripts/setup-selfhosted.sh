#!/usr/bin/env sh
set -eu
umask 077

repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$repo_root"

env_file=.env.selfhosted
if [ -f "$env_file" ]; then
  echo ".env.selfhosted already exists; keeping existing secrets."
else
  command -v openssl >/dev/null 2>&1 || {
    echo "openssl is required to generate local secrets." >&2
    exit 1
  }
  cat > "$env_file" <<EOF
AEGIS_WEB_PORT=8080
POSTGRES_PASSWORD=$(openssl rand -hex 24)
SESSION_SECRET=$(openssl rand -hex 48)
S3_ACCESS_KEY=$(openssl rand -hex 16)
S3_SECRET_KEY=$(openssl rand -hex 32)
S3_BUCKET=aegis-local-evidence
THREAT_INTEL_SYNC_ENABLED=false
VULNERABILITY_SYNC_ENABLED=false
WAZUH_ENABLED=false
WAZUH_INDEXER_URL=
WAZUH_USERNAME=
WAZUH_PASSWORD=
WAZUH_VERIFY_TLS=true
EOF
  chmod 600 "$env_file"
  echo "Created .env.selfhosted with generated local secrets."
fi

docker compose --env-file .env.selfhosted -f compose.selfhosted.yaml up -d --build
docker compose --env-file .env.selfhosted -f compose.selfhosted.yaml ps
echo "AegisBridge self-hosted stack is starting at http://localhost:8080"
