$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $root 'data\logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$env:PYTHONPATH = $root
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $root
while ($true) {
    $log = Join-Path $logDir ("server-{0:yyyyMMdd}.log" -f (Get-Date))
    & "$root\.venv\Scripts\python.exe" -m jasmind serve *>&1 | Out-File -Append -Encoding utf8 $log
    Start-Sleep -Seconds 10
}
