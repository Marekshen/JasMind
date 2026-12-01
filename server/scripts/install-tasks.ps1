$scripts = $PSScriptRoot
foreach ($item in @(@{ Name = 'JasMind Server'; File = 'start-server.ps1' }, @{ Name = 'JasMind Tunnel'; File = 'start-tunnel.ps1' })) {
    $action = New-ScheduledTaskAction -Execute 'C:\WINDOWS\System32\conhost.exe' `
        -Argument "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$scripts\$($item.File)`""
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $item.Name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Start-ScheduledTask -TaskName $item.Name
    Write-Output "$($item.Name) 已安裝並啟動"
}
