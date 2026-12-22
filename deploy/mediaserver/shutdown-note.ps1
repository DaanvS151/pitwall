# MEDIASERVER: tell Pitwall that this machine is being switched off or restarted on purpose, so it isn't reported as down.
# Run by the scheduled task "Pitwall - shutdown note" on event 1074 (User32), which Windows logs the moment a shutdown or
# restart starts. On 2026-12-18 the machine still answered for 21 seconds after that; sending this takes one or two.
# If it doesn't make it, nothing is lost: the outage is reported as usual, once.
# Lives at C:\Users\MEDIASERVER\pitwall-backup\shutdown-note.ps1 (source: Pitwall repo, deploy/mediaserver/).
#   shutdown-note.ps1 -Show   what the last shutdown would have sent; sends nothing
param([switch]$Show)
$ErrorActionPreference = 'Stop'
$Here   = 'C:\Users\MEDIASERVER\pitwall-backup'
$Notify = 'C:\Users\MEDIASERVER\docker\scripts\notify.ps1'
$Log    = Join-Path $Here 'shutdown-note.log'

$filter = @{ LogName = 'System'; ProviderName = 'User32'; Id = 1074 }
if (-not $Show) { $filter.StartTime = (Get-Date).AddMinutes(-2) }
$e = Get-WinEvent -FilterHashtable $filter -MaxEvents 1 -ErrorAction SilentlyContinue
if (-not $e) { if ($Show) { 'no shutdown in the log' }; return }

# The event's fields: 0 program, 1 computer, 2 reason, 3 reason code, 4 "restart" or "power off", 5 comment, 6 user
$field = { param($n) if ($e.Properties.Count -gt $n) { [string]$e.Properties[$n].Value } else { '' } }
$kind = if ((& $field 4) -match 'restart') { 'restart' } else { 'off' }     # Pitwall reads this first word
$by   = ((& $field 0) -split '\\')[-1] -replace '\s*\(.*$', ''
$msg  = '{0}: {1} ({2}), {3:HH:mm}' -f $kind, (& $field 2), $by, $e.TimeCreated
if ($Show) { "MEDIASERVER is shutting down | $msg"; return }
& $Notify 'MEDIASERVER is shutting down' $msg 2
"$(Get-Date -Format s) $msg" | Add-Content -Path $Log -Encoding utf8
