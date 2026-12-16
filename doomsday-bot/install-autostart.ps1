<#
Keeps the bot running: starts it at login and restarts it within 5 minutes if
it stops. Runs as you, only while you are logged in, without admin rights.
Use -Remove to undo.
#>
param([switch]$Remove)
$ErrorActionPreference = "Stop"
$name = "Doomsday Bot"

if ($Remove) {
    Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host "Removed '$name'."
    exit 0
}

$python = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $python)) { throw "No .venv here. Run setup-doomsday-bot.ps1 first." }

$action = New-ScheduledTaskAction -Execute $python -Argument "-m doomsday_bot run --log-file bot.log" -WorkingDirectory $PSScriptRoot
# Every 5 minutes; a copy that is already running is left alone (IgnoreNew).
$every5 = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
$triggers = @($every5)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
$me = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

try {
    $logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    Register-ScheduledTask -TaskName $name -Action $action -Trigger @($logon, $every5) -Settings $settings -Principal $me -Force | Out-Null
} catch {
    # Some PCs only let an admin add a login trigger; the 5-minute one is enough.
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $triggers -Settings $settings -Principal $me -Force | Out-Null
}
Start-ScheduledTask -TaskName $name
Write-Host "'$name' is installed and started. Log: $PSScriptRoot\bot.log"
