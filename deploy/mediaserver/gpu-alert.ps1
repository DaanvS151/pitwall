# MEDIASERVER: phone alert the moment the graphics card (NVIDIA driver) logs an error.
# Run by the scheduled task "Pitwall - GPU alert" on any nvlddmkm event or a display-driver timeout (Display 4101) in
# the System log. Lives at C:\Users\MEDIASERVER\pitwall-backup\gpu-alert.ps1 (source: Pitwall repo, deploy/mediaserver/).
#
# On 2026-12-18 such an error came about a minute before the server froze (Plex was transcoding on the GPU), so this is
# the earliest warning there is. At most one alert per 10 minutes (on 2026-12-06 the driver logged 258 errors).
#   gpu-alert.ps1 -Test   send a test alert
param([switch]$Test)
$ErrorActionPreference = 'Stop'
$Here   = 'C:\Users\MEDIASERVER\pitwall-backup'
$Notify = 'C:\Users\MEDIASERVER\docker\scripts\notify.ps1'
$State  = Join-Path $Here 'gpu-alert-state.json'
$Log    = Join-Path $Here 'gpu-alert.log'
function Write-Log($m) { "$(Get-Date -Format s) $m" | Add-Content -Path $Log -Encoding utf8 }
New-Item -ItemType Directory -Force -Path $Here | Out-Null

if ($Test) {
    & $Notify 'TEST: MEDIASERVER graphics card error' 'This is how the alert looks when the NVIDIA driver logs an error. It comes within seconds; the server may freeze a minute later.' 3
    Write-Log 'test alert sent'
    return
}

$last = 0
if (Test-Path $State) { try { $last = [double](Get-Content $State -Raw | ConvertFrom-Json).last } catch { } }
$now = [DateTimeOffset]::Now.ToUnixTimeSeconds()
$e = Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'nvlddmkm', 'Display'; StartTime = (Get-Date).AddMinutes(-5) } -MaxEvents 1 -ErrorAction SilentlyContinue
$what = if ($e) { '{0} event {1} at {2:HH:mm:ss}' -f $e.ProviderName, $e.Id, $e.TimeCreated } else { 'a graphics driver event' }
if ($now - $last -lt 600) { Write-Log "GPU event ($what): an alert was already sent in the last 10 min"; return }

$plex = ''
try {
    $tok = (Get-ItemProperty 'HKCU:\Software\Plex, Inc.\Plex Media Server').PlexOnlineToken
    $s = Invoke-RestMethod -TimeoutSec 5 -Headers @{ 'X-Plex-Token' = $tok; Accept = 'application/json' } 'http://127.0.0.1:32400/status/sessions'
    $n = @($s.MediaContainer.Metadata | Where-Object { $_ }).Count
    if ($n) { $plex = " Plex has $n stream(s) playing." }
} catch { }

& $Notify 'MEDIASERVER: graphics card error' ("The NVIDIA driver logged an error ($what).$plex On 18 Dec this came a minute before " +
    "the server froze. If 'MEDIASERVER is not answering' follows, it has frozen: hold the power button to restart it.") 5
@{ last = $now } | ConvertTo-Json | Set-Content -Path $State -Encoding utf8
Write-Log "alert sent: $what"
