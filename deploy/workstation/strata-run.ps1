# Start (or stop) a Strata TEST server (:8899, this PC only) on WORKSTATION, in the logged-in user's desktop session (a short-lived
# scheduled task), so it does not depend on the SSH session that asked for it.
#   strata-run.ps1 -Start [-Extra '--set ...'] [-Env 'NAME=VALUE;...']     strata-run.ps1 -Stop
param([switch]$Start, [switch]$Stop, [string]$Extra = '', [string]$Env = '', [string]$Model = 'GSQ-RCO-IQ3_XXS',
      [string]$ModelPath = 'C:\Users\daanj\.cache\huggingface\hub\models--ISTA-DASLab--Qwen4-35B-A3B-GSQ-RCO-GGUF\snapshots\5ad37d0645bfce69cab202c1077fad1243e25bed',
      [string]$Context = '128k', [int]$Port = 8899, [ValidateSet('on','off')][string]$Vision = 'on')
$ErrorActionPreference = 'Stop'
$strata = Join-Path $env:LOCALAPPDATA 'Strata\terminal\current\bin\strata.cmd'
$log = 'C:\Users\daanj\llm-bench\strata-launch.log'
$cmdFile = 'C:\Users\daanj\llm-bench\strata-launch.cmd'
if ($Stop) { & cmd /c "`"$strata`" launch --stop" 2>&1 | Select-Object -Last 3; return }
# One engine at a time: never start Strata while Unsloth Studio / llama.cpp is running (engine-switch.ps1)
$other = Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(llama-server|unsloth-studio)\.exe$' }
if ($other) { throw 'Unsloth Studio / llama.cpp is running: use engine-switch.ps1 -Use strata-test' }
$running = Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^strata.*\.exe$' -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match '\\Strata\\terminal\\') }
if ($running) { throw 'Strata is already running (Redline on :8888?): use engine-switch.ps1 -Use strata-test' }
$lines = @('@echo off')
foreach ($kv in ($Env -split ';' | Where-Object { $_ })) { $lines += "set $kv" }
$lines += "`"$strata`" launch --family qwen4-35b-a3b --model $Model --model-path `"$ModelPath`" --context $Context --vision $Vision --port $Port --access local --yes --no-tui $Extra > `"$log`" 2>&1"
Set-Content -Path $cmdFile -Value $lines -Encoding ascii
$task = 'pitwall-strata-test'
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$cmdFile`""
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $task
"started; log: $log"
