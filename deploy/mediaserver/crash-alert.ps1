# MEDIASERVER: after a restart, say on the phone whether it crashed or lost power, and when the last GPU error was.
# Run at logon (auto-logon is on) by the scheduled task "Pitwall - crash alert".
# Lives at C:\Users\MEDIASERVER\pitwall-backup\crash-alert.ps1 (source: Pitwall repo, deploy/mediaserver/).
# The pitwall watch (mediaserver-watch) already says "not answering" and "back"; this adds why. A clean restart sends nothing.
$ErrorActionPreference = 'Stop'
$Here   = 'C:\Users\MEDIASERVER\pitwall-backup'
$Notify = 'C:\Users\MEDIASERVER\docker\scripts\notify.ps1'
$Log    = Join-Path $Here 'gpu-alert.log'
function Write-Log($m) { "$(Get-Date -Format s) $m" | Add-Content -Path $Log -Encoding utf8 }
New-Item -ItemType Directory -Force -Path $Here | Out-Null

$boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime
$from = $boot.AddMinutes(-1)
$kp = Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Kernel-Power'; Id = 41; StartTime = $from } -MaxEvents 1 -ErrorAction SilentlyContinue
if (-not $kp) { Write-Log ('restart at {0:s}: clean, no alert' -f $boot); return }

# Windows writes the crash report (bugcheck) a little after boot: wait up to 3 minutes for it.
$bug = $null
for ($i = 0; $i -lt 18 -and -not $bug; $i++) {
    $bug = Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WER-SystemErrorReporting'; Id = 1001; StartTime = $from } -MaxEvents 1 -ErrorAction SilentlyContinue
    if (-not $bug) { Start-Sleep -Seconds 10 }
}
$gpu = Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'nvlddmkm'; StartTime = $boot.AddHours(-3); EndTime = $boot } -MaxEvents 1 -ErrorAction SilentlyContinue
$gpuNote = if ($gpu) { ' Last graphics driver error before it: {0:HH:mm}.' -f $gpu.TimeCreated } else { '' }
$names = @{ '0x00000133' = 'a driver froze the system'; '0x00000116' = 'the graphics driver failed to recover'; '0x00000050' = 'a bad memory access' }
if ($bug) {
    $code = if ($bug.Message -match 'was: (0x[0-9a-fA-F]{8})') { $Matches[1] } else { '?' }
    $why = $names[$code]; if (-not $why) { $why = 'see C:\Windows\Minidump' }
    $msg = 'It started again at {0:HH:mm} after a crash ({1}: {2}).{3}' -f $boot, $code, $why, $gpuNote
    & $Notify 'MEDIASERVER crashed and restarted' $msg 4
} else {
    $msg = 'It started again at {0:HH:mm} without shutting down first: a power cut, or it froze and was reset.{1}' -f $boot, $gpuNote
    & $Notify 'MEDIASERVER restarted unexpectedly' $msg 4
}
Write-Log "alert sent: $msg"
