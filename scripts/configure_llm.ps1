[CmdletBinding()]
param(
    [ValidateSet("ollama", "openai", "openai_compatible", "deepseek", "moonshot", "dashscope", "qwen")]
    [string]$Provider = "deepseek",
    [string]$Model = "deepseek-chat",
    [string]$BaseUrl,
    [string]$ApiKey,
    [switch]$KeepKey
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$EnvFile = Join-Path $ProjectRoot ".env"
$EnvExample = Join-Path $ProjectRoot ".env.example"

if (-not (Test-Path $EnvFile)) {
    Copy-Item -LiteralPath $EnvExample -Destination $EnvFile
}

$presets = @{
    openai = "https://api.openai.com/v1"
    deepseek = "https://api.deepseek.com/v1"
    moonshot = "https://api.moonshot.cn/v1"
    dashscope = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    qwen = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    ollama = "http://127.0.0.1:11434"
}

if ([string]::IsNullOrWhiteSpace($BaseUrl)) {
    if ($presets.ContainsKey($Provider)) {
        $BaseUrl = $presets[$Provider]
    }
    else {
        throw "BaseUrl is required for provider '$Provider'."
    }
}
if ($Provider -eq "openai_compatible" -and [string]::IsNullOrWhiteSpace($BaseUrl)) {
    throw "BaseUrl is required for openai_compatible."
}

$existingKey = ""
$lines = @(Get-Content -LiteralPath $EnvFile -Encoding UTF8)
foreach ($line in $lines) {
    if ($line -match "^LLM_API_KEY=(.*)$") {
        $existingKey = $Matches[1].Trim()
        break
    }
}

if ([string]::IsNullOrWhiteSpace($ApiKey)) {
    if ($KeepKey -and $existingKey) {
        $ApiKey = $existingKey
    }
    elseif ($Provider -ne "ollama") {
        $secure = Read-Host -AsSecureString "API key for $Provider"
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try {
            $ApiKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
        }
        finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
    }
}
if ($Provider -ne "ollama" -and [string]::IsNullOrWhiteSpace($ApiKey)) {
    throw "An API key is required for cloud provider '$Provider'."
}

$managedKeys = @("LLM_PROVIDER", "LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_JSON_MODE")
$kept = foreach ($line in $lines) {
    if ($line -match "^([^=]+)=") {
        if ($managedKeys -contains $Matches[1]) { continue }
    }
    $line
}
$newLines = @($kept)
$newLines += "LLM_PROVIDER=$Provider"
$newLines += "LLM_BASE_URL=$BaseUrl"
$newLines += "LLM_MODEL=$Model"
$newLines += "LLM_API_KEY=$ApiKey"
$newLines += "LLM_JSON_MODE=true"
[System.IO.File]::WriteAllLines(
    $EnvFile,
    [string[]]$newLines,
    (New-Object System.Text.UTF8Encoding($false))
)

Write-Host "LLM configured: $Provider / $Model"
Write-Host "Base URL: $BaseUrl"
Write-Host "API key stored in .env (not printed)."
