$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

$envFile = Join-Path $repoRoot ".env.selfhosted"
if (Test-Path $envFile) {
    Write-Host ".env.selfhosted already exists; keeping existing secrets."
} else {
    function New-HexSecret([int]$bytes = 32) {
        $buffer = New-Object byte[] $bytes
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buffer)
        return ([System.BitConverter]::ToString($buffer)).Replace("-", "").ToLowerInvariant()
    }

    $content = @"
AEGIS_WEB_PORT=8080
POSTGRES_PASSWORD=$(New-HexSecret 24)
SESSION_SECRET=$(New-HexSecret 48)
S3_ACCESS_KEY=$(New-HexSecret 16)
S3_SECRET_KEY=$(New-HexSecret 32)
S3_BUCKET=aegis-local-evidence
THREAT_INTEL_SYNC_ENABLED=false
VULNERABILITY_SYNC_ENABLED=false
WAZUH_ENABLED=false
WAZUH_INDEXER_URL=
WAZUH_USERNAME=
WAZUH_PASSWORD=
WAZUH_VERIFY_TLS=true
"@
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($envFile, $content, $utf8NoBom)
    Write-Host "Created .env.selfhosted with generated local secrets."
}

docker compose --env-file .env.selfhosted -f compose.selfhosted.yaml up -d --build
if ($LASTEXITCODE -ne 0) { throw "Self-hosted startup failed." }
docker compose --env-file .env.selfhosted -f compose.selfhosted.yaml ps
if ($LASTEXITCODE -ne 0) { throw "Self-hosted status check failed." }
Write-Host "AegisBridge self-hosted stack is starting at http://localhost:8080"
