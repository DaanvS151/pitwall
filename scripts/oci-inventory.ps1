# Read-only inventory of the Pitwall Oracle Cloud tenancy.
# Needs an OCI CLI session: oci session authenticate --region af-johannesburg-1 --tenancy-name daanjohanvanschalkwyk --profile-name pitwall
# Usage: powershell -File scripts\oci-inventory.ps1
$ErrorActionPreference = 'Continue'
$oci = "$env:USERPROFILE\.venvs\oci-cli\Scripts\oci.exe"
$A = @('--profile', 'pitwall', '--auth', 'security_token')
$T = 'ocid1.tenancy.oc1..aaaaaaaazevw4e3rauf3ilypoxgi7ahrxiuxz6nwj343wy6saqho2gqzm4tq'

function Invoke-Oci {
    $out = & $oci @args @A 2>&1 | Out-String
    if (-not $out.Trim()) { return $null }
    try { return ($out | ConvertFrom-Json).data } catch { Write-Host "  ERR: $($out.Trim().Split("`n")[0])"; return $null }
}
function Show($o) { $o | Format-Table -AutoSize | Out-String -Width 250 | Write-Host }

Write-Host '=== Tenancy / regions ==='
$ten = Invoke-Oci iam tenancy get --tenancy-id $T
Write-Host "  name=$($ten.name) home=$($ten.'home-region-key')"
Show (Invoke-Oci iam region-subscription list --tenancy-id $T | Select-Object 'region-name', 'is-home-region', status)

Write-Host '=== Compartments ==='
$comps = @(Invoke-Oci iam compartment list --compartment-id $T --compartment-id-in-subtree true --all)
Show ($comps | Select-Object name, 'lifecycle-state')
$compIds = @($T) + @($comps | Where-Object { $_ -and $_.'lifecycle-state' -eq 'ACTIVE' } | ForEach-Object { $_.id })
$ads = @(Invoke-Oci iam availability-domain list --compartment-id $T | ForEach-Object { $_.name })
Write-Host "  ADs: $($ads -join ', ')"

Write-Host '=== Instances ==='
$instances = @()
foreach ($c in $compIds) { $instances += @(Invoke-Oci compute instance list --compartment-id $c --all) | Where-Object { $_ } }
$rows = foreach ($i in $instances) {
    $img = Invoke-Oci compute image get --image-id $i.'image-id'
    $vnics = @(Invoke-Oci compute vnic-attachment list --compartment-id $i.'compartment-id' --instance-id $i.id)
    $pub = foreach ($va in $vnics) { if ($va.'vnic-id') { (Invoke-Oci network vnic get --vnic-id $va.'vnic-id').'public-ip' } }
    [pscustomobject]@{
        name = $i.'display-name'; state = $i.'lifecycle-state'; shape = $i.shape
        ocpus = $i.'shape-config'.ocpus; memGB = $i.'shape-config'.'memory-in-gbs'
        image = $img.'display-name'; publicIP = ($pub -join ','); created = $i.'time-created'
    }
}
Show $rows

Write-Host '=== Storage ==='
foreach ($c in $compIds) { foreach ($ad in $ads) {
    Show (Invoke-Oci bv boot-volume list --compartment-id $c --availability-domain $ad | Select-Object 'display-name', 'size-in-gbs', 'vpus-per-gb', 'lifecycle-state')
    Show (Invoke-Oci bv volume list --compartment-id $c --availability-domain $ad | Select-Object 'display-name', 'size-in-gbs', 'lifecycle-state')
}
    Show (Invoke-Oci bv boot-volume-backup list --compartment-id $c | Select-Object 'display-name', 'size-in-gbs', type, 'time-created', 'lifecycle-state')
    Show (Invoke-Oci bv backup list --compartment-id $c | Select-Object 'display-name', 'size-in-gbs', type, 'time-created')
}
$ns = & $oci os ns get @A 2>$null | ConvertFrom-Json
if ($ns) { Write-Host "  Object Storage namespace: $($ns.data)"; Show (Invoke-Oci os bucket list --compartment-id $T --namespace-name $ns.data | Select-Object name, 'time-created') }

Write-Host '=== Networking (security list ingress) ==='
foreach ($c in $compIds) {
    foreach ($v in @(Invoke-Oci network vcn list --compartment-id $c --all)) {
        if (-not $v) { continue }
        Write-Host "  VCN $($v.'display-name') $($v.'cidr-block')"
        foreach ($sl in @(Invoke-Oci network security-list list --compartment-id $c --vcn-id $v.id --all)) {
            Write-Host "   SecList: $($sl.'display-name')"
            foreach ($r in $sl.'ingress-security-rules') {
                $ports = if ($r.'tcp-options') { "tcp $($r.'tcp-options'.'destination-port-range'.min)-$($r.'tcp-options'.'destination-port-range'.max)" } elseif ($r.'udp-options') { "udp $($r.'udp-options'.'destination-port-range'.min)-$($r.'udp-options'.'destination-port-range'.max)" } else { "proto $($r.protocol)" }
                Write-Host "     from $($r.source) : $ports"
            }
        }
        foreach ($nsg in @(Invoke-Oci network nsg list --compartment-id $c --vcn-id $v.id --all)) { if ($nsg) { Write-Host "   NSG: $($nsg.'display-name')" } }
    }
}

Write-Host '=== Compute limits vs usage (AD-scoped) ==='
foreach ($name in 'standard-a1-core-count', 'standard-a1-memory-count', 'vm-standard-e2-1-micro-count') {
    foreach ($ad in $ads) {
        $av = Invoke-Oci limits resource-availability get --compartment-id $T --service-name compute --limit-name $name --availability-domain $ad
        if ($av) { Write-Host ("  {0,-30} used={1} available={2}" -f $name, $av.used, $av.available) }
    }
}

Write-Host '=== Budgets ==='
Show (Invoke-Oci budgets budget budget list --compartment-id $T | Select-Object 'display-name', amount, 'actual-spend', 'forecasted-spend', 'reset-period', 'alert-rule-count')

Write-Host '=== Cost this month and last month (Usage API) ==='
$now = (Get-Date).ToUniversalTime()
$start = (Get-Date -Year $now.Year -Month $now.Month -Day 1).AddMonths(-1).ToString('yyyy-MM-01T00:00:00Z')
$end = $now.Date.ToString('yyyy-MM-ddT00:00:00Z')
$u = Invoke-Oci usage-api usage-summary request-summarized-usages --tenant-id $T --granularity MONTHLY --time-usage-started $start --time-usage-ended $end --query-type COST --group-by '[\"service\"]'
if ($u) { Show ($u.items | Where-Object { $_.'computed-amount' -ne 0 } | Select-Object 'time-usage-started', service, 'computed-amount', currency) ; Write-Host "  (rows with zero cost hidden; $(@($u.items).Count) rows total)" }
