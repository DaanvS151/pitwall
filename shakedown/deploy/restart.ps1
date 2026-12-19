# Restart Shakedown on MEDIASERVER: stop ONLY its own Python processes (matched by command line, never by
# port: Tailscale's helper also listens on 8765 for the tailnet side), then start the scheduled task.
$ErrorActionPreference = 'Stop'
Get-CimInstance Win32_Process | Where-Object {
  ($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') -and $_.CommandLine -match '-m shakedown(\s|$)' -and $_.ProcessId -ne $PID
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; "stopped $($_.ProcessId)" }
Start-Sleep 2
Start-ScheduledTask -TaskName 'Shakedown - tool server'
Start-Sleep 6
$l = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
"listening on 127.0.0.1:8765: pid $($l.OwningProcess -join ',')"
Get-Content 'C:\Users\MEDIASERVER\shakedown\logs\shakedown.log' -Tail 2
