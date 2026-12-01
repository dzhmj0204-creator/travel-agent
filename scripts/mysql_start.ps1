[CmdletBinding()]
param(
    [switch]$SkipMigrate
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$MysqlHome = "D:\Codex\mysql"
$DataDir = Join-Path $MysqlHome "data"
$LogDir = Join-Path $MysqlHome "logs"
$ConfigFile = Join-Path $MysqlHome "my.ini"
$PidFile = Join-Path $MysqlHome "mysql.pid"
$RootPasswordFile = Join-Path $MysqlHome ".root-password"
$EnvFile = Join-Path $ProjectRoot ".env"
$Port = 3307

$Mysqld = Join-Path $MysqlHome "bin\mysqld.exe"
$Mysql = Join-Path $MysqlHome "bin\mysql.exe"
$Mysqladmin = Join-Path $MysqlHome "bin\mysqladmin.exe"

if (-not (Test-Path $Mysqld)) {
    throw "Missing $Mysqld. Extract MySQL 8.4 portable to D:\Codex\mysql first."
}

$env:UV_CACHE_DIR = "D:\Codex\uv-cache"
$env:TEMP = "D:\Codex\temp"
$env:TMP = "D:\Codex\temp"
New-Item -ItemType Directory -Force "D:\Codex\temp" | Out-Null
New-Item -ItemType Directory -Force $LogDir | Out-Null

function New-Secret {
    param([int]$Length = 28)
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

function Test-MysqlPort {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(400)) {
            return $false
        }
        $client.EndConnect($async)
        return $true
    }
    catch {
        return $false
    }
    finally {
        $client.Close()
    }
}

function Wait-MysqlPort {
    param([int]$TimeoutSeconds = 90)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-MysqlPort) { return }
        Start-Sleep -Milliseconds 500
    }
    throw "MySQL did not listen on 127.0.0.1:$Port within $TimeoutSeconds seconds. See $LogDir\mysql-error.log"
}

if (-not (Test-Path $ConfigFile)) {
    $config = @"
[mysqld]
basedir=D:/Codex/mysql
datadir=D:/Codex/mysql/data
port=$Port
bind-address=127.0.0.1
character-set-server=utf8mb4
collation-server=utf8mb4_0900_ai_ci
default-time-zone=+00:00
mysqlx=0
log-error=D:/Codex/mysql/logs/mysql-error.log
pid-file=D:/Codex/mysql/mysql.pid

[client]
port=$Port
default-character-set=utf8mb4
"@
    Set-Content -LiteralPath $ConfigFile -Value $config -Encoding ascii
}

if (-not (Test-Path (Join-Path $DataDir "mysql"))) {
    Write-Host "Initializing MySQL data directory: $DataDir"
    & $Mysqld --defaults-file=$ConfigFile --initialize-insecure --console
    if ($LASTEXITCODE -ne 0) {
        throw "MySQL initialization failed with exit code $LASTEXITCODE"
    }
}

if (Test-MysqlPort) {
    Write-Host "MySQL is already listening on 127.0.0.1:$Port."
}
else {
    Write-Host "Starting MySQL 8.4: $Mysqld"
    $process = Start-Process -FilePath $Mysqld `
        -ArgumentList "--defaults-file=$ConfigFile" `
        -WindowStyle Hidden `
        -PassThru
    Set-Content -LiteralPath $PidFile -Value $process.Id -Encoding ascii
    Wait-MysqlPort
}

if (-not (Test-Path $EnvFile)) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot ".env.example") -Destination $EnvFile
}

$envLines = @(Get-Content -LiteralPath $EnvFile -Encoding UTF8)
$appPassword = ""
foreach ($line in $envLines) {
    if ($line -match "^MYSQL_APP_PASSWORD=(.*)$") {
        $appPassword = $Matches[1].Trim()
        break
    }
}
if ([string]::IsNullOrWhiteSpace($appPassword)) {
    $appPassword = New-Secret
}

$storedRootPassword = ""
if (Test-Path $RootPasswordFile) {
    $storedRootPassword = (Get-Content -LiteralPath $RootPasswordFile -Raw).Trim()
}
$rootPassword = if ($storedRootPassword) { $storedRootPassword } else { New-Secret }
$rootCredential = if ($storedRootPassword) { $storedRootPassword } else { "" }

$escapedApp = $appPassword.Replace("'", "''")
$escapedRoot = $rootPassword.Replace("'", "''")
$sql = @"
CREATE DATABASE IF NOT EXISTS travel_agent CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS travel_agent_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'travel_app'@'localhost' IDENTIFIED BY '$escapedApp';
ALTER USER 'travel_app'@'localhost' IDENTIFIED BY '$escapedApp';
CREATE USER IF NOT EXISTS 'travel_app'@'127.0.0.1' IDENTIFIED BY '$escapedApp';
ALTER USER 'travel_app'@'127.0.0.1' IDENTIFIED BY '$escapedApp';
GRANT ALL PRIVILEGES ON travel_agent.* TO 'travel_app'@'localhost';
GRANT ALL PRIVILEGES ON travel_agent.* TO 'travel_app'@'127.0.0.1';
GRANT ALL PRIVILEGES ON travel_agent_test.* TO 'travel_app'@'localhost';
GRANT ALL PRIVILEGES ON travel_agent_test.* TO 'travel_app'@'127.0.0.1';
"@
if (-not $storedRootPassword) {
    $sql += "`nALTER USER 'root'@'localhost' IDENTIFIED BY '$escapedRoot';"
}
$sql += "`nFLUSH PRIVILEGES;"

& $Mysql --protocol=TCP -h 127.0.0.1 -P $Port -u root "--password=$rootCredential" `
    --default-character-set=utf8mb4 -e $sql
if ($LASTEXITCODE -ne 0) {
    throw "Failed to create the application account, exit code $LASTEXITCODE"
}
if (-not $storedRootPassword) {
    Set-Content -LiteralPath $RootPasswordFile -Value $rootPassword -NoNewline -Encoding ascii
}

$managedKeys = @("DATABASE_URL", "CHECKPOINT_DB_PATH", "MYSQL_APP_PASSWORD")
$kept = foreach ($line in $envLines) {
    if ($line -match "^([^=]+)=") {
        if ($managedKeys -contains $Matches[1]) { continue }
    }
    $line
}
$encodedPassword = [uri]::EscapeDataString($appPassword)
$newLines = @($kept)
$newLines += "MYSQL_APP_PASSWORD=$appPassword"
$newLines += "DATABASE_URL=mysql+pymysql://travel_app:$encodedPassword@127.0.0.1:$Port/travel_agent?charset=utf8mb4"
$newLines += "CHECKPOINT_DB_PATH=D:\Codex\travel-agent\checkpoints.sqlite"
[System.IO.File]::WriteAllLines(
    $EnvFile,
    [string[]]$newLines,
    (New-Object System.Text.UTF8Encoding($false))
)

Write-Host "MySQL is ready: 127.0.0.1:$Port / travel_agent"
Write-Host "DATABASE_URL written to $EnvFile (password not printed)."

if (-not $SkipMigrate) {
    Push-Location $ProjectRoot
    try {
        & uv run alembic upgrade head
        if ($LASTEXITCODE -ne 0) {
            throw "Alembic migration failed with exit code $LASTEXITCODE"
        }
    }
    finally {
        Pop-Location
    }
}
