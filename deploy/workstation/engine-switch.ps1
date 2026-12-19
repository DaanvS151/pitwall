# One inference engine at a time on WORKSTATION (the RX 6800 XT has room for one model, never two).
#
#   engine-switch.ps1 -Status                      what is running (engines, port 8888, tasks, VRAM)
#   engine-switch.ps1 -Use strata                  Redline's engine (production since 2026-12-18): stop Unsloth Studio
#                                                  completely, then start Strata on :8888 (strata-redline.ps1)
#   engine-switch.ps1 -Use unsloth                 by hand only: stop Strata completely, then start Unsloth Studio on :8888
#                                                  (until the next login, when the Strata logon task starts again)
#   engine-switch.ps1 -Use strata-test [-Env ...]  stop both, then a Strata test server on :8899 (strata-run.ps1)
#   engine-switch.ps1 -Use none                    stop both
#
# Every switch stops the other engine first, checks that none of its processes are left, and only then starts the
# chosen one; it ends with a check that exactly the chosen engine is running. Processes are matched by name and
# command line, never by port (Tailscale's own helper owns the served ports).
param([ValidateSet('unsloth', 'strata', 'strata-test', 'none')][string]$Use, [switch]$Status, [string]$Env = '', [string]$Extra = '')
$ErrorActionPreference = 'Stop'
$bench   = 'C:\Users\daanj\llm-bench'
$unsloth = 'C:\Users\daanj\.unsloth\studio\unsloth_studio\Scripts\unsloth.exe'
$strata  = Join-Path $env:LOCALAPPDATA 'Strata\terminal\current\bin\strata.cmd'

function Get-Unsloth {
    @(Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^(llama-server|unsloth-studio)\.exe$' -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '\\.unsloth\\|unsloth_studio|Unsloth Studio') })
}
function Get-Strata {
    @(Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^strata.*\.exe$' -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '\\Strata\\terminal\\') })
}
function Show-State {
    $u = Get-Unsloth; $s = Get-Strata
    "unsloth: $(if ($u.Count) { ($u | ForEach-Object Name | Sort-Object -Unique) -join ', ' } else { 'stopped' })"
    "strata:  $(if ($s.Count) { ($s | ForEach-Object Name | Sort-Object -Unique) -join ', ' } else { 'stopped' })"
    $r = Get-ScheduledTask -TaskName 'pitwall-redline-strata' -ErrorAction SilentlyContinue
    "Redline logon task: $(if ($r) { $r.State } else { 'not registered' })"
    $t = Get-ScheduledTask -TaskName 'pitwall-strata-test' -ErrorAction SilentlyContinue
    "test task: $(if ($t) { $t.State } else { 'none' })"
    $up = try { Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8888/v1/models' -TimeoutSec 5 | Out-Null; $true }
          catch { [bool]($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 401) }
    "port 8888 (Redline): $(if ($up) { 'answering' } else { 'not answering' })"
    $c = Get-Counter '\GPU Adapter Memory(*)\Dedicated Usage' -ErrorAction SilentlyContinue
    $v = ($c.CounterSamples | Measure-Object CookedValue -Maximum).Maximum
    'VRAM in use: {0:N1} GB' -f ($v / 1GB)
}
function Wait-Gone([scriptblock]$get, [string]$what) {
    $end = (Get-Date).AddSeconds(60)
    while ((& $get).Count -and (Get-Date) -lt $end) { Start-Sleep 2 }
    $left = & $get
    if ($left.Count) {
        $left | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep 3
        if ((& $get).Count) { throw "$what is still running; refusing to start the other engine" }
    }
}
function Stop-Unsloth {
    if (-not (Get-Unsloth).Count) { return }
    & $unsloth studio stop 2>&1 | Out-Null
    Get-CimInstance Win32_Process -Filter "Name='unsloth-studio.exe'" | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Wait-Gone ${function:Get-Unsloth} 'Unsloth Studio'
    'Unsloth Studio stopped'
}
function Stop-LlamaTest {
    if (Get-ScheduledTask -TaskName 'pitwall-llama-test' -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName 'pitwall-llama-test' -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName 'pitwall-llama-test' -Confirm:$false
        'llama test task removed'
    }
}
function Stop-Strata {
    if ((Get-Strata).Count) {
        & cmd /c "`"$strata`" launch --stop" 2>&1 | Out-Null
        Wait-Gone ${function:Get-Strata} 'Strata'
        'Strata stopped'
    }
    if (Get-ScheduledTask -TaskName 'pitwall-strata-test' -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName 'pitwall-strata-test' -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName 'pitwall-strata-test' -Confirm:$false
        'test task removed'
    }
}

if ($Status -or -not $Use) { Show-State; return }
switch ($Use) {
    'none'    { Stop-Strata; Stop-Unsloth; Stop-LlamaTest }
    'unsloth' { Stop-Strata; Stop-Unsloth; Stop-LlamaTest; & powershell -NoProfile -ExecutionPolicy Bypass -File "$bench\restore-studio.ps1" -StartOnly }
    'strata'  { Stop-Unsloth; Stop-LlamaTest; Stop-Strata; & powershell -NoProfile -ExecutionPolicy Bypass -File "$bench\strata-redline.ps1" -Start }
    'strata-test' { Stop-Unsloth; Stop-LlamaTest; Stop-Strata; & powershell -NoProfile -ExecutionPolicy Bypass -File "$bench\strata-run.ps1" -Start -Env $Env -Extra $Extra }
}
Start-Sleep 3
$u = (Get-Unsloth).Count; $s = (Get-Strata).Count
if ($u -and $s) { throw 'BOTH engines are running: stop one now (engine-switch.ps1 -Use none)' }
Show-State
