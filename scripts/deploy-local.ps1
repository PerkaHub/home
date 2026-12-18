param(
    [Parameter(Mandatory)]
    [ValidatePattern('^sha-[0-9a-f]{7,40}$')]
    [string]$Tag,
    [switch]$Rollback
)

$ErrorActionPreference = 'Stop'
$env:LAB_IMAGE = "127.0.0.1:5500/domprozrachno:$Tag"

function Invoke-Stage {
    docker compose -p domprozrachno-staging -f compose.staging.yaml @args
    if ($LASTEXITCODE -ne 0) {
        throw "Compose завершился с кодом $LASTEXITCODE."
    }
}

Invoke-Stage pull
if (-not $Rollback) {
    Invoke-Stage run --rm --no-deps api alembic upgrade head
}
Invoke-Stage up -d --wait
$stagePort = if ($env:STAGING_PORT) { $env:STAGING_PORT } else { '8090' }
$result = Invoke-RestMethod -Uri "http://127.0.0.1:$stagePort/version" -TimeoutSec 5
if ($result.version -ne $Tag) {
    throw "После развёртывания /version не совпал с выбранной меткой."
}
$result | ConvertTo-Json -Compress
