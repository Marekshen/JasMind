$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $root 'data\logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$config = Join-Path $env:USERPROFILE '.cloudflared\jasmind.yml'
while ($true) {
    $log = Join-Path $logDir ("tunnel-{0:yyyyMMdd}.log" -f (Get-Date))
    & 'C:\Program Files (x86)\cloudflared\cloudflared.exe' tunnel --config $config run jasmind *>&1 | Out-File -Append -Encoding utf8 $log
    Start-Sleep -Seconds 10
}
