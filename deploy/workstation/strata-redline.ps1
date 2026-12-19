# Redline on Strata: the saved production setup of WORKSTATION's local engine (since 2026-12-18) and how it starts.
# Tested at exactly this setup on 2026-12-18 (docs/workstation-engine.md): ISTA Qwen4-35B-A3B GSQ-RCO IQ3_XXS,
# 192K context, draft layer (MTP) on, vision on (Strata's CPU reader), RDNA2 preset off, conversation cache 1.5 GB.
#
#   strata-redline.ps1 -Install    set up or repair (idempotent; this is also the restore): vision files, Strata's
#                                  run-config keys, the logon task, Unsloth Studio's login autostart off (the same
#                                  switch as Task Manager's "Disable"), then a backup copy of all of it (-Backup)
#   strata-redline.ps1 -Start      start Redline now through the logon task (engine-switch.ps1 -Use strata first
#                                  stops the other engine, then calls this)
#   strata-redline.ps1 -Stop       stop the Strata server
#   strata-redline.ps1 -Status     task, run-config keys, server answer
#   strata-redline.ps1 -Backup     copy the setup (scripts, run config, preset, task) to pitwall-engine-backups
#   strata-redline.ps1 -Uninstall  back to Unsloth Studio at login: remove the task, turn Studio's autostart on again
#   strata-redline.ps1 -Serve      what the logon task runs: the launch line below (log: llm-bench\strata-redline.log)
param([switch]$Install, [switch]$Start, [switch]$Stop, [switch]$Status, [switch]$Backup, [switch]$Uninstall,
      [switch]$Serve)
$ErrorActionPreference = 'Stop'
$bench    = 'C:\Users\daanj\llm-bench'
$backups  = 'C:\Users\daanj\pitwall-engine-backups'
$strata   = Join-Path $env:LOCALAPPDATA 'Strata\terminal\current\bin\strata.cmd'
$snapshot = 'C:\Users\daanj\.cache\huggingface\hub\models--ISTA-DASLab--Qwen4-35B-A3B-GSQ-RCO-GGUF\snapshots\5ad37d0645bfce69cab202c1077fad1243e25bed'
$mmproj   = Join-Path $snapshot 'mmproj-Qwen4-35B-A3B-BF16.gguf'    # ISTA's vision projector, 902,822,048 bytes
$links    = @((Join-Path $snapshot 'mmproj-BF16.gguf'),              # the name in Strata's run config
              (Join-Path $env:LOCALAPPDATA 'Strata\Strata-data\models\Qwen4-35B-A3B-Vision.strata'))  # the name Strata checks
$runCfg   = Join-Path $env:LOCALAPPDATA 'Strata\install\strata-qwen4-35b-a3b-gsq-rco-iq3_xxs.json'
$keyFile  = "$backups\redline-keys.txt"     # "pitwall-key,pi-key": the keys Pitwall and Pi already use (never printed)
$log      = "$bench\strata-redline.log"
$python   = 'C:\Program Files\Python312\python.exe'
$task     = 'pitwall-redline-strata'
$approved = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run'
$port     = 8888

# The configuration. Run-config keys (model-name alias, 45 min idle unload, load on first request) live in
# strata-redline-config.py; strata launch keeps them when it rewrites the run config.
# Conversation cache: up to 1.5 GB of RAM holds a chat aside while another request runs (Pitwall's title and tags
# requests, another chat), so its next turn is not read again. Strata's launcher sets the parking floor to the RAM it
# keeps free for the system (a fifth of the RAM: 7 GB here); with the model loaded about 7 GB is available, so nothing
# could be parked. 5 GB (Strata's own lower bound for that rule) lets the 1.5 GB budget work and still keeps >= 5 GB free.
$launch = "launch --family qwen4-35b-a3b --model GSQ-RCO-IQ3_XXS --model-path `"$snapshot`" --context 196608 " +
          "--vision on --mtp on --tune skip --access local --port $port --api-key-env PITWALL_REDLINE_KEYS " +
          "--set conversation-cache-mib=1536 --set conversation-cache-min-tokens=2048 " +
          "--set conversation-cache-min-free-mib=5120 --set STRATA_RDNA2_PERF=0 " +
          "--save-preset Redline --yes --no-tui"

function Get-Other {   # Unsloth Studio / llama.cpp: the engine Redline used before (one engine at a time)
    @(Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(llama-server|unsloth-studio)\.exe$' -or
        ($_.Name -eq 'python.exe' -and $_.CommandLine -match '\\.unsloth\\|unsloth_studio') })
}
function Test-Api {    # the server answers on the port (401 = up, asking for the key)
    try { Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$port/v1/models" -TimeoutSec 5 | Out-Null; return $true }
    catch { return [bool]($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 401) }
}
function Write-Log([string]$m) { Add-Content -Path $log -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $m) }
function Set-StudioAutostart([bool]$on) {
    # StartupApproved\Run: 02 = enabled, 03 + time = disabled (what Task Manager writes); the Run value itself stays
    $bytes = if ($on) { [byte[]](2,0,0,0,0,0,0,0,0,0,0,0) } else { [byte[]](3,0,0,0) + [BitConverter]::GetBytes((Get-Date).ToFileTime()) }
    Set-ItemProperty -Path $approved -Name 'Unsloth' -Value $bytes -Type Binary
    "Unsloth Studio login autostart: $(if ($on) { 'on' } else { 'off' })"
}

if ($Serve) {
    Write-Log 'Redline start (logon task)'
    if ((Get-Other).Count) { Write-Log 'refused: Unsloth Studio / llama.cpp is running (engine-switch.ps1 -Use strata)'; exit 1 }
    & cmd /c "`"$python`" `"$bench\strata-redline-config.py`" >> `"$log`" 2>&1"
    $env:PITWALL_REDLINE_KEYS = (Get-Content $keyFile -Raw).Trim()
    & cmd /c "`"$strata`" $launch >> `"$log`" 2>&1"
    $code = $LASTEXITCODE
    Remove-Item Env:\PITWALL_REDLINE_KEYS
    Write-Log "launch exit code $code"
    exit $code
}

if ($Install) {
    if ((Get-Item $mmproj).Length -ne 902822048) { throw "vision projector missing or changed: $mmproj" }
    foreach ($l in $links) {
        if (-not (Test-Path $l)) { New-Item -ItemType HardLink -Path $l -Target $mmproj | Out-Null; "vision file linked: $l" }
        elseif ((Get-Item $l).Length -ne 902822048) { throw "unexpected file at $l" }
    }
    $keys = @((Get-Content $keyFile -Raw).Trim().Split(',') | Where-Object { $_.Trim() })
    if ($keys.Count -ne 2) { throw "expected 2 keys in $keyFile" }
    & $python "$bench\strata-redline-config.py"
    if ($LASTEXITCODE) { throw 'run config not written' }
    $action    = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument ("--headless powershell.exe -NoProfile " +
                 "-ExecutionPolicy Bypass -File `"$bench\strata-redline.ps1`" -Serve")
    $trigger   = New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
    $trigger.Delay = 'PT20S'
    # Normal priority (Task Scheduler's default, below normal, makes Strata's model reads crawl). Limited token: the
    # tests ran that way; elevation only adds the large-pages privilege, which this account does not have anyway, and
    # files an elevated Strata writes can lock out a normal run (strata repair-access).
    $principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
    $settings  = New-ScheduledTaskSettingsSet -Priority 4 -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
                 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    Register-ScheduledTask -TaskName $task -Description 'Pitwall Redline: Strata serves the local model on 127.0.0.1:8888 (deploy/workstation/strata-redline.ps1)' `
        -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    "logon task registered: $task"
    Set-StudioAutostart $false
    $Backup = $true
}

if ($Backup) {
    $dest = Join-Path $backups ("strata-redline-" + (Get-Date -Format 'yyyyMMdd-HHmm'))
    New-Item -ItemType Directory $dest -Force | Out-Null
    foreach ($f in 'strata-redline.ps1', 'strata-redline-config.py', 'engine-switch.ps1') { Copy-Item "$bench\$f" $dest }
    Copy-Item $runCfg $dest
    $preset = Join-Path $env:APPDATA 'Strata\launch-presets\redline.json'     # strata launch --save-preset Redline
    if (Test-Path $preset) { Copy-Item $preset "$dest\preset-redline.json" }
    $choices = Join-Path $env:LOCALAPPDATA 'Strata\launch\redline.json'       # the last launch's full run settings
    if (Test-Path $choices) { Copy-Item $choices "$dest\launch-redline.json" }
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Export-ScheduledTask -TaskName $task | Set-Content "$dest\task-$task.xml" -Encoding Unicode }
    & cmd /c "`"$strata`" --version > `"$dest\strata-version.txt`" 2>&1"
    Get-ChildItem $snapshot -File | Select-Object Name, Length | Format-Table -AutoSize | Out-String -Width 200 | Set-Content "$dest\model-files.txt"
    @"
Redline on Strata, saved $(Get-Date -Format 'yyyy-MM-dd HH:mm'). The API keys are in $keyFile (not copied here).
Restore on WORKSTATION (PowerShell):
  copy strata-redline.ps1, strata-redline-config.py and engine-switch.ps1 from this folder to $bench
  powershell -NoProfile -ExecutionPolicy Bypass -File $bench\strata-redline.ps1 -Install
  powershell -NoProfile -ExecutionPolicy Bypass -File $bench\engine-switch.ps1 -Use strata
If Strata itself is gone: install Strata 0.2.34 (strata-version.txt), then the two commands above. The model files are
the Hugging Face cache listed in model-files.txt. Back to Unsloth Studio: strata-redline.ps1 -Uninstall, then
engine-switch.ps1 -Use unsloth (Studio's own backups are the baseline-* and pre-strata-* folders beside this one).
"@ | Set-Content "$dest\README.txt"
    "backup: $dest"
    return
}

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $task -Confirm:$false
        "logon task removed: $task"
    }
    Set-StudioAutostart $true
    'Unsloth Studio starts at the next login; to switch now: engine-switch.ps1 -Use unsloth'
    return
}

if ($Start) {
    if ((Get-Other).Count) { throw 'Unsloth Studio / llama.cpp is running: use engine-switch.ps1 -Use strata' }
    Start-ScheduledTask -TaskName $task
    $end = (Get-Date).AddMinutes(5)
    while (-not (Test-Api) -and (Get-Date) -lt $end) { Start-Sleep 3 }
    if (-not (Test-Api)) { throw "Redline (Strata) did not answer on :$port within 5 minutes; see $log" }
    "Redline (Strata) is up on :$port (the model loads with the first request)"
    return
}

if ($Stop) {
    & cmd /c "`"$strata`" launch --stop" 2>&1 | Select-Object -Last 3
    return
}

# -Status (default)
$t = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
"logon task: $(if ($t) { '{0} (last result {1})' -f $t.State, (Get-ScheduledTaskInfo -TaskName $task).LastTaskResult } else { 'not registered' })"
& $python "$bench\strata-redline-config.py" --check
"server on :${port}: $(if (Test-Api) { 'answering' } else { 'not answering' })"
$a = (Get-ItemProperty -Path $approved -Name 'Unsloth' -ErrorAction SilentlyContinue).Unsloth
"Unsloth Studio login autostart: $(if ($a -and $a[0] -eq 2) { 'on' } elseif ($a) { 'off' } else { 'unknown' })"
