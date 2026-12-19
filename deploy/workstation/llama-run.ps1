# Start (or stop) a test llama-server on WORKSTATION with Redline's exact production flags (from the 11:15 backup's
# command line), on 127.0.0.1:8890 without a key, in the desktop session (short-lived scheduled task).
#   llama-run.ps1 -Start [-NCpuMoe 15] [-Extra '--no-mmproj-offload']     llama-run.ps1 -Stop
# Refuses to start while Unsloth Studio, Strata or another llama-server runs (one engine at a time).
param([switch]$Start, [switch]$Stop, [int]$NCpuMoe = 15, [string]$Extra = '', [int]$Port = 8890)
$ErrorActionPreference = 'Stop'
$bin  = 'C:\Users\daanj\.unsloth\llama.cpp\build\bin\Release\llama-server.exe'
$snap = 'C:\Users\daanj\.cache\huggingface\hub\models--ISTA-DASLab--Qwen4-35B-A3B-GSQ-RCO-GGUF\snapshots\5ad37d0645bfce69cab202c1077fad1243e25bed'
$log  = 'C:\Users\daanj\llm-bench\llama-test.log'
$cmdFile = 'C:\Users\daanj\llm-bench\llama-test.cmd'
$task = 'pitwall-llama-test'
if ($Stop) {
    Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | Where-Object { $_.CommandLine -match "--port $Port" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $task -Confirm:$false }
    'stopped'; return
}
$other = Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(llama-server|unsloth-studio|strata.*)\.exe$' }
if ($other) { throw "another engine is running ($(@($other.Name) -join ', ')): use engine-switch.ps1 -Use none first" }
$a = "`"$bin`" -m `"$snap\Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-00001-of-00002.gguf`" --host 127.0.0.1 --port $Port --parallel 1 " +
     "--flash-attn on --no-context-shift -c 131000 --batch-size 2047 --ubatch-size 2048 --video-fps 1 --video-timestamp-interval 2000 " +
     "--alias ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF --gpu-layers 42 --fit off --n-cpu-moe $NCpuMoe --metrics --jinja --verbosity 4 " +
     "--cache-type-k q8_0 --cache-type-v q8_0 --spec-type draft-mtp --spec-draft-n-max 3 --spec-draft-sampling probabilistic " +
     "--reasoning on --chat-template-kwargs `"{\`"preserve_thinking\`": true}`" --mmproj `"$snap\mmproj-Qwen4-35B-A3B-BF16.gguf`" " +
     "--ctx-checkpoints 25 --spec-draft-n-ubatch 256 $Extra"
Set-Content -Path $cmdFile -Value @('@echo off', "$a > `"$log`" 2>&1") -Encoding ascii
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$cmdFile`""
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 3)
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $task
"started on :$Port (n-cpu-moe $NCpuMoe; extra: $Extra)"
