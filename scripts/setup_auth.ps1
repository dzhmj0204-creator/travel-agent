[CmdletBinding()]
param(
    [string]$Username = "traveler",
    [string]$Password
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$EnvFile = Join-Path $ProjectRoot ".env"
$EnvExample = Join-Path $ProjectRoot ".env.example"

if (-not (Test-Path $EnvFile)) {
    Copy-Item -LiteralPath $EnvExample -Destination $EnvFile
}

function New-RandomPassword {
    param([int]$Length = 20)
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
    $Password = New-RandomPassword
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
$hash = $hash.Trim()
$secret = New-SessionSecret

$managedKeys = @("AUTH_ENABLED", "AUTH_USERNAME", "AUTH_PASSWORD_HASH", "SESSION_SECRET")
$lines = @(Get-Content -LiteralPath $EnvFile -Encoding UTF8)
$kept = foreach ($line in $lines) {
    if ($line -match "^([^=]+)=") {
        if ($managedKeys -contains $Matches[1]) { continue }
    }
    $line
}
$newLines = @($kept)
$newLines += "AUTH_ENABLED=true"
$newLines += "AUTH_USERNAME=$Username"
$newLines += "AUTH_PASSWORD_HASH=$hash"
$newLines += "SESSION_SECRET=$secret"
[System.IO.File]::WriteAllLines(
    $EnvFile,
    [string[]]$newLines,
    (New-Object System.Text.UTF8Encoding($false))
)

Write-Host "Auth configured for user '$Username'."
if ($generated) {
    Write-Host "Generated password (shown once, change it with -Password): $Password"
}
Write-Host "Restart the server to apply. Stored only as a scrypt hash in .env."
