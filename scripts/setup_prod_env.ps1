[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$SiteAddress,
    [string]$Username = "traveler",
    [string]$Password,
    [string]$LlmProvider = "ollama",
    [string]$LlmBaseUrl = "http://host.docker.internal:11434",
    [string]$LlmModel = "qwen3:8b",
    [string]$LlmApiKey = "",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$EnvFile = Join-Path $ProjectRoot "deploy\.env.prod"
$AppEnvFile = Join-Path $ProjectRoot "deploy\.env.app"

if (((Test-Path $EnvFile) -or (Test-Path $AppEnvFile)) -and -not $Force) {
    throw "deploy/.env.prod or deploy/.env.app already exists. Re-run with -Force to replace them."
}

function New-RandomSecret {
    param([int]$Length = 32)
    $alphabet = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    $bytes = [byte[]]::new($Length)
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    }
    finally {
        $rng.Dispose()
    }
    return (-join ($bytes | ForEach-Object { $alphabet[$_ % $alphabet.Length] }))
}

function New-SessionSecret {
    $bytes = [byte[]]::new(48)
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    }
    finally {
        $rng.Dispose()
    }
    return [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

$generated = $false
if ([string]::IsNullOrWhiteSpace($Password)) {
    $Password = New-RandomSecret -Length 20
    $generated = $true
}
if ($Password.Length -lt 8) {
    throw "Password must contain at least 8 characters."
}

$env:UV_CACHE_DIR = "D:\Codex\uv-cache"
$env:TEMP = "D:\Codex\temp"
$env:TMP = "D:\Codex\temp"
$env:PYTHONIOENCODING = "utf-8"

$hash = ($Password | & uv run python -c "import sys; from travel_agent.services.auth import hash_password; print(hash_password(sys.stdin.read().strip()))")
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($hash)) {
    throw "Failed to hash the password."
}
$hash = $hash.Trim().Replace('$', '$$')
$escapedApiKey = $LlmApiKey.Replace('$', '$$')

$infraLines = @(
    "SITE_ADDRESS=$SiteAddress",
    "HTTP_PORT=80",
    "HTTPS_PORT=443",
    "",
    "MYSQL_ROOT_PASSWORD=$(New-RandomSecret)",
    "MYSQL_PASSWORD=$(New-RandomSecret)",
    "",
    "MAX_CONCURRENT_RUNS=2",
    "SSE_HEARTBEAT_SECONDS=15"
)

$appLines = @(
    "AUTH_ENABLED=true",
    "AUTH_USERNAME=$Username",
    "AUTH_PASSWORD_HASH=$hash",
    "SESSION_SECRET=$(New-SessionSecret)",
    "SESSION_COOKIE_SECURE=true",
    "",
    "LLM_PROVIDER=$LlmProvider",
    "LLM_BASE_URL=$LlmBaseUrl",
    "LLM_MODEL=$LlmModel",
    "LLM_API_KEY=$escapedApiKey",
    "LLM_JSON_MODE=true",
    "AMAP_API_KEY="
)

[System.IO.File]::WriteAllLines(
    $EnvFile,
    [string[]]$infraLines,
    (New-Object System.Text.UTF8Encoding($false))
)
[System.IO.File]::WriteAllLines(
    $AppEnvFile,
    [string[]]$appLines,
    (New-Object System.Text.UTF8Encoding($false))
)

try {
    & icacls $EnvFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
    & icacls $AppEnvFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
}
catch {
    Write-Warning "Could not restrict deploy env file permissions automatically."
}

Write-Host "Infra env written to deploy/.env.prod"
Write-Host "App secrets written to deploy/.env.app"
Write-Host "Site: $SiteAddress"
Write-Host "User: $Username"
if ($generated) {
    Write-Host "Generated password (shown once): $Password"
}
Write-Host "Edit LLM_PROVIDER / LLM_API_KEY in deploy/.env.prod before public use."
