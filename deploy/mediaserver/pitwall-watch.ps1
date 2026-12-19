# Pitwall watchdog, run on MEDIASERVER every 10 minutes by the scheduled task "Pitwall - watch".
# Lives at C:\Users\MEDIASERVER\pitwall-backup\pitwall-watch.ps1 (source: Pitwall repo, deploy/mediaserver/).
#
# pitwall checks itself (pitwall-health, every 5 min) but can't report when it is down altogether. This checks it
# from outside, over Tailscale: two failed checks in a row -> one phone alert via the media stack's notify.ps1
# (ntfy), a reminder every 12 h while it stays down, and one "back" alert when it answers again.
$ErrorActionPreference = 'Stop'
$Url    = 'https://pitwall.tailbd2723.ts.net/health'
$Here   = 'C:\Users\MEDIASERVER\pitwall-backup'
$State  = Join-Path $Here 'watch-state.json'
$Log    = Join-Path $Here 'watch.log'
$Notify = 'C:\Users\MEDIASERVER\docker\scripts\notify.ps1'
$RemindEvery = 72   # checks (72 x 10 min = 12 h)

function Write-Log($m) { "$(Get-Date -Format s) $m" | Add-Content -Path $Log -Encoding utf8 }

New-Item -ItemType Directory -Force -Path $Here | Out-Null
$s = @{ fails = 0; alerted = $false }
if (Test-Path $State) {
    try { $j = Get-Content $State -Raw | ConvertFrom-Json; $s.fails = [int]$j.fails; $s.alerted = [bool]$j.alerted } catch { }
}

$ok = $false; $why = ''
try {
    $r = Invoke-WebRequest -UseBasicParsing $Url -TimeoutSec 20
    $ok = ($r.StatusCode -eq 200)
    if (-not $ok) { $why = "HTTP $($r.StatusCode)" }
} catch { $why = $_.Exception.Message }

if ($ok) {
    if ($s.alerted) {
        & $Notify 'Pitwall: back' "Pitwall answers again (checked from MEDIASERVER)." 2
        Write-Log 'back up'
    }
    $s.fails = 0; $s.alerted = $false
} else {
    $s.fails++
    Write-Log "check failed ($($s.fails)): $why"
    if ($s.fails -eq 2 -or ($s.alerted -and ($s.fails % $RemindEvery) -eq 0)) {
        & $Notify 'Pitwall: unreachable' "Pitwall hasn't answered for $($s.fails * 10) min (checked from MEDIASERVER over Tailscale). Last error: $why" 4
        $s.alerted = $true
    }
}
@{ fails = $s.fails; alerted = $s.alerted; checked = (Get-Date -Format s) } | ConvertTo-Json | Set-Content -Path $State -Encoding utf8
