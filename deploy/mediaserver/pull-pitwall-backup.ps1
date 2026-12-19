# Pitwall: copy the encrypted Pitwall backups from the pitwall VM into Google Drive.
# Lives at C:\Users\MEDIASERVER\pitwall-backup\pull-pitwall-backup.ps1 (source: Pitwall repo,
# deploy/mediaserver/). Run daily at 02:30 by the scheduled task "Pitwall - pull backup".
#
# - Read-only SFTP as pitbackup@pitwall (key C:\Users\MEDIASERVER\.ssh\pitwall-backup; on pitwall the key is
#   forced to "sftp-server -R -d /srv/pitwall-backups": it can only read that folder).
# - Files are age-encrypted on pitwall; this PC never sees plaintext. Decryption key: password manager.
# - Alerts via the media stack's notify.ps1 (ntfy) on failure or when the newest backup is > 30 h old.
$ErrorActionPreference = 'Stop'
$Key = 'C:\Users\MEDIASERVER\.ssh\pitwall-backup'
$Remote = 'pitbackup@pitwall.tailbd2723.ts.net'
$Keep = 14
$MaxAgeHours = 30
$Here = 'C:\Users\MEDIASERVER\pitwall-backup'
$Log = Join-Path $Here 'pull.log'
$Notify = 'C:\Users\MEDIASERVER\docker\scripts\notify.ps1'
$Pattern = '^pitwall-(\d{8}T\d{4}Z)\.tar\.gz\.age$'

function Write-Log($m) { "$(Get-Date -Format s) $m" | Add-Content -Path $Log -Encoding utf8 }
function Invoke-Sftp([string[]]$Commands) {
    $batch = Join-Path $env:TEMP 'pitwall-pull.sftp'
    $Commands | Set-Content -Path $batch -Encoding ascii
    $out = & sftp -q -i $Key -o BatchMode=yes -o ConnectTimeout=20 -b $batch $Remote 2>&1
    if ($LASTEXITCODE -ne 0) { throw "sftp failed ($LASTEXITCODE): $($out -join ' | ')" }
    Remove-Item $batch -Force
    return $out
}

try {
    New-Item -ItemType Directory -Force -Path $Here | Out-Null
    $gd = Get-PSDrive -PSProvider FileSystem | Where-Object Description -eq 'Google Drive' | Select-Object -First 1
    if (-not $gd) { throw 'Google Drive for desktop is not running (no Google Drive drive letter)' }
    $dest = Join-Path $gd.Root 'My Drive\Pitwall Backup'
    New-Item -ItemType Directory -Force -Path $dest | Out-Null

    $remoteFiles = @(Invoke-Sftp @('ls -1') | ForEach-Object { "$_".Trim() } | Where-Object { $_ -match $Pattern })
    if (-not $remoteFiles) { throw 'no backups found on pitwall' }
    $new = @($remoteFiles | Where-Object { -not (Test-Path (Join-Path $dest $_)) })
    foreach ($f in $new) {
        $tmp = Join-Path $env:TEMP $f
        Invoke-Sftp @("get $f `"$tmp`"") | Out-Null
        Move-Item -Path $tmp -Destination (Join-Path $dest $f) -Force
        Write-Log "copied $f ($([math]::Round((Get-Item (Join-Path $dest $f)).Length / 1KB)) KB)"
    }

    Get-ChildItem -Path $dest -Filter 'pitwall-*.tar.gz.age' | Sort-Object Name -Descending |
        Select-Object -Skip $Keep | ForEach-Object { Remove-Item $_.FullName -Force; Write-Log "pruned $($_.Name)" }

    $newest = Get-ChildItem -Path $dest -Filter 'pitwall-*.tar.gz.age' | Sort-Object Name -Descending | Select-Object -First 1
    $stamp = [datetime]::ParseExact(($newest.Name -replace $Pattern, '$1'), "yyyyMMdd'T'HHmm'Z'",
        [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]'AssumeUniversal,AdjustToUniversal')
    $age = ((Get-Date).ToUniversalTime() - $stamp).TotalHours
    if ($age -gt $MaxAgeHours) { throw "newest Pitwall backup is $([int]$age) h old ($($newest.Name))" }
    Write-Log "ok: $($new.Count) new, newest $($newest.Name) ($([int]$age) h old)"
} catch {
    Write-Log "FAILED: $($_.Exception.Message)"
    if (Test-Path $Notify) { & $Notify 'Pitwall backup problem' "$($_.Exception.Message)" 4 }
    exit 1
}
