# Pitwall bootstrap: give the Pitwall agent SSH access to this Windows machine.
# Run ONCE in an *Administrator* PowerShell on MEDIASERVER and on WORKSTATION.
# Paste the whole file into the console (pasting avoids execution-policy blocks).
#
# What it does:
#   - Installs/enables the built-in Windows OpenSSH Server (sshd), automatic start.
#   - Authorises ONE key (the Pitwall agent key on DAAN_CANVAS) for administrator logins.
#   - Disables password logins over SSH (key only).
#   - Restricts the SSH firewall rule to Tailscale addresses only (no LAN / internet).
#   - Makes PowerShell the default SSH shell.
# To revoke access later: delete the pitwall-agent line from
#   C:\ProgramData\ssh\administrators_authorized_keys   (or: Stop-Service sshd; Set-Service sshd -StartupType Disabled)

$ErrorActionPreference = 'Stop'
$PubKey = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAII4mCG9NddeVWSuX3BmF9vH3+kwaeDcobu93g2u207mQ pitwall-agent@daan-canvas'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw 'Run this in an Administrator PowerShell window.' }

# 1. OpenSSH Server
$cap = Get-WindowsCapability -Online -Name 'OpenSSH.Server*' | Select-Object -First 1
if ($cap.State -ne 'Installed') { Write-Host 'Installing OpenSSH Server...'; Add-WindowsCapability -Online -Name $cap.Name | Out-Null }
Set-Service -Name sshd -StartupType Automatic
Start-Service sshd   # first start generates host keys and the default sshd_config

# 2. Authorise the Pitwall key for administrator accounts
$ak = Join-Path $env:ProgramData 'ssh\administrators_authorized_keys'
if (-not (Test-Path $ak) -or -not (Select-String -Path $ak -SimpleMatch $PubKey -Quiet)) { Add-Content -Path $ak -Value $PubKey -Encoding ascii }
icacls.exe $ak /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null   # Administrators + SYSTEM only (required by sshd)

# 3. Key-only logins
$cfg = Join-Path $env:ProgramData 'ssh\sshd_config'
$lines = Get-Content $cfg
if ($lines -match '^\s*#?\s*PasswordAuthentication\s') { $lines = $lines -replace '^\s*#?\s*PasswordAuthentication\s+\w+', 'PasswordAuthentication no' }
else { $lines = @('PasswordAuthentication no') + $lines }
Set-Content -Path $cfg -Value $lines -Encoding ascii

# 4. PowerShell as the SSH shell
New-ItemProperty -Path 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell -Value "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -PropertyType String -Force | Out-Null

# 5. Firewall: SSH from Tailscale only
if (-not (Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -DisplayName 'OpenSSH Server (sshd)' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 | Out-Null
}
Set-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -RemoteAddress @('100.64.0.0/10', 'fd7a:115c:a1e0::/48') -Profile Any -Enabled True

Restart-Service sshd
Write-Host ''
Write-Host "PITWALL SSH READY on $env:COMPUTERNAME  -  login user: $env:USERNAME  -  sshd: $((Get-Service sshd).Status)" -ForegroundColor Green
