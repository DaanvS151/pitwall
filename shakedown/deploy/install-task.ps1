# Registers the "Shakedown - tool server" scheduled task on MEDIASERVER (run as MEDIASERVER).
# Same pattern as "Media - host metrics": starts at logon (1 min delay), re-triggers every 5 min and
# is ignored while still running, so it comes back by itself if it ever stops. Runs as the logged-on
# user WITHOUT admin rights (Limited); pythonw = no window. A second copy can't bind the port and exits.
$ErrorActionPreference = 'Stop'
$app = 'C:\Users\MEDIASERVER\shakedown\app'
$user = (whoami)
$action = New-ScheduledTaskAction -Execute "$app\.venv\Scripts\pythonw.exe" -Argument '-m shakedown' -WorkingDirectory $app
$logon = New-ScheduledTaskTrigger -AtLogOn -User $user
$logon.Delay = 'PT1M'
$every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName 'Shakedown - tool server' -Action $action -Trigger @($logon, $every5) `
  -Principal $principal -Settings $settings -Description 'Shakedown MCP tool server for Pitwall (pitwall repo: shakedown/)' -Force | Out-Null
Start-ScheduledTask -TaskName 'Shakedown - tool server'
'registered and started'
