# Register the scheduled task "Pitwall - shutdown note" on MEDIASERVER (re-running replaces it). Cloned from the media
# stack's own "Media - heartbeat" task (same principal, settings and hidden-run wrapper), like register-gpu-alerts.ps1.
# First point MEDIASERVER's alerts at Pitwall (docs/alerts.md), or every restart would show up on the phone.
#   -RemoveOldWatch   also remove "Pitwall - watch", once healthchecks.io watches Pitwall from outside
param([switch]$RemoveOldWatch)
$ErrorActionPreference = 'Stop'
$Name   = 'Pitwall - shutdown note'
$Script = 'C:\Users\MEDIASERVER\pitwall-backup\shutdown-note.ps1'
$Topic  = 'C:\Users\MEDIASERVER\docker\alerts-topic.txt'
$Query  = "*[System[Provider[@Name='User32'] and EventID=1074]]"

if (-not (Test-Path $Script)) { throw "copy shutdown-note.ps1 to $Script first" }
if ((Get-Content $Topic -TotalCount 1) -notlike 'pitwall-events-*') {
    throw "MEDIASERVER's alerts still go straight to the phone. Do that step of docs/alerts.md first."
}
$xml = [xml](Export-ScheduledTask -TaskName 'Media - heartbeat')
$uri = $xml.DocumentElement.NamespaceURI
$ns = New-Object Xml.XmlNamespaceManager $xml.NameTable
$ns.AddNamespace('t', $uri)
function Set-Node($path, $value) { $xml.SelectSingleNode($path, $ns).InnerText = $value }
Set-Node '//t:RegistrationInfo/t:Description' 'Tells Pitwall that a shutdown or restart is on purpose (Pitwall repo deploy/mediaserver/shutdown-note.ps1)'
Set-Node '//t:RegistrationInfo/t:URI' "\$Name"
Set-Node '//t:Settings/t:ExecutionTimeLimit' 'PT1M'
Set-Node '//t:Exec/t:Arguments' ('//B //Nologo "C:\Users\MEDIASERVER\docker\scripts\run-hidden.vbs" "' + $Script + '"')
$triggers = $xml.SelectSingleNode('//t:Triggers', $ns)
$triggers.RemoveAll()
$et = $xml.CreateElement('EventTrigger', $uri)
$en = $xml.CreateElement('Enabled', $uri); $en.InnerText = 'true'; [void]$et.AppendChild($en)
$sub = $xml.CreateElement('Subscription', $uri)
$sub.InnerText = "<QueryList><Query Id=`"0`" Path=`"System`"><Select Path=`"System`">$Query</Select></Query></QueryList>"
[void]$et.AppendChild($sub)
[void]$triggers.AppendChild($et)
Register-ScheduledTask -TaskName $Name -Xml $xml.OuterXml -Force | Out-Null

'{0}: {1}' -f $Name, (Get-ScheduledTask -TaskName $Name).State
if ($RemoveOldWatch -and (Get-ScheduledTask -TaskName 'Pitwall - watch' -ErrorAction SilentlyContinue)) {
    Unregister-ScheduledTask -TaskName 'Pitwall - watch' -Confirm:$false
    'Pitwall - watch: removed'
}
'the last shutdown would have sent:'
'  ' + (& $Script -Show)
