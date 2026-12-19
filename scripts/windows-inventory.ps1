# Read-only inventory of a Pitwall Windows host. Prints text; masks things that look like secrets.
# Usage (from DAAN_CANVAS): scp scripts/windows-inventory.ps1 <host>:pitwall-inventory.ps1
#                           ssh <host> powershell -NoProfile -ExecutionPolicy Bypass -File pitwall-inventory.ps1 [-FindModels]
param([switch]$FindModels)
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'

function Hide-Secret([string]$s) {
    if (-not $s) { return $s }
    $s = $s -replace '(?i)(api[_-]?key|apikey|token|password|passwd|secret|X-Plex-Token)(\s*[=:]\s*|\s+)("?)[^\s"&;]+', '$1$2$3***'
    $s = $s -replace '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', '<uuid>'
    $s = $s -replace '\b[0-9a-fA-F]{32,}\b', '<hex>'
    return $s
}
function Write-Section($t) { Write-Output ''; Write-Output "=== $t ===" }
function Out-Tbl { $input | Format-Table -AutoSize | Out-String -Width 300 }

Write-Section 'System'
$cs = Get-CimInstance Win32_ComputerSystem; $os = Get-CimInstance Win32_OperatingSystem
Write-Output "Host: $($cs.Name)  User: $env:USERNAME  RAM: $([math]::Round($cs.TotalPhysicalMemory/1GB,1)) GB"
Write-Output "OS: $($os.Caption) $($os.Version)  Uptime since: $($os.LastBootUpTime)"
Write-Output ("CPU: " + ((Get-CimInstance Win32_Processor).Name -join '; '))
Get-CimInstance Win32_VideoController | ForEach-Object { "GPU: $($_.Name)  driver $($_.DriverVersion)" }
Get-ItemProperty 'HKLM:\SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*' | Where-Object { $_.'HardwareInformation.qwMemorySize' } | ForEach-Object { "VRAM: $($_.DriverDesc) $([math]::Round($_.'HardwareInformation.qwMemorySize'/1GB,1)) GB" }
$fs = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power').HiberbootEnabled
Write-Output "Fast Startup (HiberbootEnabled): $fs"

Write-Section 'Disks'
Get-Volume | Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' } | Select-Object DriveLetter, FileSystemLabel, @{n='SizeGB';e={[math]::Round($_.Size/1GB)}}, @{n='FreeGB';e={[math]::Round($_.SizeRemaining/1GB)}} | Out-Tbl
Get-PhysicalDisk | Select-Object FriendlyName, MediaType, @{n='SizeGB';e={[math]::Round($_.Size/1GB)}}, HealthStatus | Out-Tbl

Write-Section 'Network adapters (+ Wake-on-LAN)'
Get-NetAdapter | Where-Object Status -eq 'Up' | ForEach-Object {
    $pm = Get-NetAdapterPowerManagement -Name $_.Name
    $ip = (Get-NetIPAddress -InterfaceIndex $_.ifIndex -AddressFamily IPv4).IPAddress -join ','
    [pscustomobject]@{ Name = $_.Name; Desc = $_.InterfaceDescription; MAC = $_.MacAddress; IPv4 = $ip; Speed = $_.LinkSpeed; WakeMagic = $pm.WakeOnMagicPacket }
} | Out-Tbl

Write-Section 'Listening TCP ports'
$procs = @{}; Get-Process | ForEach-Object { $procs[$_.Id] = $_ }
Get-NetTCPConnection -State Listen | Sort-Object LocalPort -Unique | ForEach-Object {
    $p = $procs[[int]$_.OwningProcess]
    [pscustomobject]@{ Port = $_.LocalPort; Addr = $_.LocalAddress; PID = $_.OwningProcess; Proc = $p.ProcessName; Path = $p.Path }
} | Where-Object { $_.Port -lt 49152 } | Out-Tbl

Write-Section 'Port proxies (netsh)'
netsh interface portproxy show all

Write-Section 'Non-Microsoft services'
Get-CimInstance Win32_Service | Where-Object { $_.PathName -and $_.PathName -notmatch '(?i)\\Windows\\(system32|SysWOW64|servicing|Microsoft.NET)' -and $_.PathName -notmatch '(?i)Windows Defender|Microsoft' } |
    Select-Object Name, State, StartMode, StartName, @{n='Path';e={Hide-Secret $_.PathName}} | Sort-Object State, Name | Out-Tbl

Write-Section 'Non-Microsoft scheduled tasks'
Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' -and $_.Author -notmatch 'Microsoft' } | ForEach-Object {
    $info = $_ | Get-ScheduledTaskInfo
    $act = ($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)".Trim() }) -join ' && '
    $trig = ($_.Triggers | ForEach-Object { $_.CimClass.CimClassName -replace 'MSFT_Task', '' -replace 'Trigger', '' }) -join ','
    [pscustomobject]@{ Task = "$($_.TaskPath)$($_.TaskName)"; State = $_.State; Trigger = $trig; LastRun = $info.LastRunTime; Result = $info.LastTaskResult; RunAs = $_.Principal.UserId; Action = Hide-Secret $act }
} | Format-List | Out-String -Width 300

Write-Section 'Startup items (Run keys + Startup folders)'
foreach ($k in 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run', 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run') {
    $props = Get-ItemProperty $k; if ($props) { $props.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } | ForEach-Object { "$k :: $($_.Name) = $(Hide-Secret ([string]$_.Value))" } }
}
foreach ($d in "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup", "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Startup") { Get-ChildItem $d | ForEach-Object { "StartupFolder :: $($_.FullName)" } }

Write-Section 'Top processes by memory'
Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 25 Name, Id, @{n='MemMB';e={[math]::Round($_.WorkingSet64/1MB)}}, Path | Out-Tbl

Write-Section 'Installed software (non-Microsoft)'
$keys = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
Get-ItemProperty $keys | Where-Object { $_.DisplayName -and $_.Publisher -notmatch 'Microsoft' -and -not $_.SystemComponent } | Sort-Object DisplayName -Unique | Select-Object DisplayName, DisplayVersion, Publisher | Out-Tbl

Write-Section 'WSL / Docker / runtimes'
$wsl = (wsl.exe -l -v 2>&1 | Out-String) -replace "`0", ''; Write-Output "WSL: $wsl"
if (Get-Command docker -ErrorAction SilentlyContinue) { Write-Output 'Docker containers:'; docker ps -a --format '{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}' 2>&1 } else { Write-Output 'docker: not on PATH' }
foreach ($t in 'python', 'py', 'node', 'git', 'nssm', 'winsw', 'servy', 'llama-server', 'ollama', 'rclone', 'restic') { $c = Get-Command $t -ErrorAction SilentlyContinue; if ($c) { "$t -> $($c.Source)" } }
& 'C:\Program Files\Tailscale\tailscale.exe' version 2>&1 | Select-Object -First 1 | ForEach-Object { "tailscale $_" }

if ($FindModels) {
    Write-Section 'llama.cpp binaries and GGUF models (fixed drives, depth 5)'
    $roots = Get-Volume | Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' } | ForEach-Object { "$($_.DriveLetter):\" }
    foreach ($r in $roots) {
        Get-ChildItem -Path $r -Recurse -Depth 5 -File -Include 'llama-server.exe', '*.gguf', 'llama-swap*.exe', '*.ini' -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notlike '*.ini' -or $_.DirectoryName -match '(?i)llama|model|gguf' } |
            Select-Object FullName, @{n='SizeGB';e={[math]::Round($_.Length/1GB,2)}}, LastWriteTime | Out-Tbl
    }
    Write-Section 'Launch scripts mentioning llama-server (user profile, depth 4)'
    Get-ChildItem -Path $env:USERPROFILE, 'C:\' -Recurse -Depth 4 -File -Include '*.bat', '*.cmd', '*.ps1' -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch '(?i)\\(AppData|Windows|Program Files|node_modules|\.venv)\\' } |
        Select-String -Pattern 'llama-server|llama-swap' -List | ForEach-Object { "--- $($_.Path)"; Hide-Secret ((Get-Content $_.Path -Raw)) }
}
