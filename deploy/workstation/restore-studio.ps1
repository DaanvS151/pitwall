# Restore Unsloth Studio's engine settings on WORKSTATION from a backup-studio.py folder, then start Studio again
# the way it starts at login (hidden, in the logged-in user's desktop session).
#
#   powershell -NoProfile -File restore-studio.ps1 -BackupDir C:\Users\daanj\pitwall-engine-backups\<folder>
#
# Steps: stop Studio with its own command -> keep the current state in pre-restore-<time>\ -> put studio.db and auth\
# back (and delete the old WAL/SHM files, which belong to the replaced database) -> start Studio -> wait for its API.
# Redline is offline while this runs (about a minute; the model loads again on the next request).
param([string]$BackupDir, [switch]$StartOnly)   # -StartOnly: just start Studio (steps 4-5)
$ErrorActionPreference = 'Stop'
$studio  = 'C:\Users\daanj\.unsloth\studio'
$unsloth = "$studio\unsloth_studio\Scripts\unsloth.exe"
$app     = 'C:\Users\daanj\AppData\Local\Unsloth Studio (Desktop)\unsloth-studio.exe'

if (-not $StartOnly -and -not (Test-Path "$BackupDir\studio.db")) { throw "no studio.db in $BackupDir" }

function Get-StudioProcs {
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^(llama-server|unsloth-studio)\.exe$' -or
        ($_.Name -eq 'python.exe' -and $_.CommandLine -match 'unsloth|studio')
    }
}

# 1. stop Studio
if (-not $StartOnly) {
& $unsloth studio stop 2>&1 | Out-Null
$end = (Get-Date).AddSeconds(60)
while ((Get-StudioProcs) -and (Get-Date) -lt $end) { Start-Sleep 2 }
$left = Get-StudioProcs
if ($left) {
    # Studio's own stop didn't finish: stop exactly these processes (matched by name + command line, never by port)
    $left | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 3
    if (Get-StudioProcs) { throw "Studio is still running; nothing was restored" }
}
"stopped"

# 2. keep the current state
$pre = Join-Path (Split-Path $BackupDir -Parent) ("pre-restore-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory $pre | Out-Null
Copy-Item "$studio\studio.db*" $pre
Copy-Item "$studio\auth" "$pre\auth" -Recurse
"current state kept in $pre"

# 3. restore
Remove-Item "$studio\studio.db-wal", "$studio\studio.db-shm" -ErrorAction SilentlyContinue
Copy-Item "$BackupDir\studio.db" "$studio\studio.db" -Force
Remove-Item "$studio\auth" -Recurse -Force
Copy-Item "$BackupDir\auth" "$studio\auth" -Recurse
if (Test-Path "$BackupDir\desktop_capability_cache.json") { Copy-Item "$BackupDir\desktop_capability_cache.json" $studio -Force }
"restored from $BackupDir"
}

# 4. start Studio in the desktop session, as the login Run key does.
#    One engine at a time: never while Strata is running (engine-switch.ps1 handles switching).
if (Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^strata.*\.exe$' }) {
    throw 'Strata is running: use engine-switch.ps1 -Use unsloth'
}
$task = 'pitwall-start-unsloth-studio'
$action = New-ScheduledTaskAction -Execute $app -Argument '--hidden'
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $task
Start-Sleep 5
Unregister-ScheduledTask -TaskName $task -Confirm:$false

# 5. wait for the API (401 = up and asking for a key)
$end = (Get-Date).AddMinutes(3); $up = $false
while (-not $up -and (Get-Date) -lt $end) {
    try { Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8888/v1/models' -TimeoutSec 5 | Out-Null; $up = $true }
    catch { if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 401) { $up = $true } else { Start-Sleep 3 } }
}
if (-not $up) { throw "Studio did not come back on :8888 within 3 minutes" }
"Studio is up on :8888 (the model loads on the next request)"
