[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$MysqlHome = "D:\Codex\mysql"
$ConfigFile = Join-Path $MysqlHome "my.ini"
$RootPasswordFile = Join-Path $MysqlHome ".root-password"
$Mysqladmin = Join-Path $MysqlHome "bin\mysqladmin.exe"
$Port = 3307

if (-not (Test-Path $Mysqladmin)) {
    throw "Missing $Mysqladmin."
}

$rootPassword = ""
if (Test-Path $RootPasswordFile) {
    $rootPassword = (Get-Content -LiteralPath $RootPasswordFile -Raw).Trim()
}

& $Mysqladmin --protocol=TCP -h 127.0.0.1 -P $Port -u root `
    "--password=$rootPassword" shutdown
if ($LASTEXITCODE -ne 0) {
    throw "Failed to stop MySQL, exit code $LASTEXITCODE. Check whether the server is still running."
}

$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $deadline) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(300)) {
            Write-Host "MySQL stopped."
            exit 0
        }
        $client.EndConnect($async)
    }
    catch {
        Write-Host "MySQL stopped."
        exit 0
    }
    finally {
        $client.Close()
    }
    Start-Sleep -Milliseconds 300
}

throw "MySQL is still listening on 127.0.0.1:$Port."
