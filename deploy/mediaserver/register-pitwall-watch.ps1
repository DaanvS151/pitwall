# Register the "Pitwall - watch" scheduled task on MEDIASERVER: every 10 minutes (and 2 min after logon), hidden,
# as the logged-in MEDIASERVER user. It is cloned from the media stack's own "Media - heartbeat" task (same
# principal, settings and hidden-run wrapper), with only the name, interval, time limit and script changed.
# Re-running replaces it.
$ErrorActionPreference = 'Stop'
$script = 'C:\Users\MEDIASERVER\pitwall-backup\pitwall-watch.ps1'
$xml = [xml](Export-ScheduledTask -TaskName 'Media - heartbeat')
$ns = New-Object Xml.XmlNamespaceManager $xml.NameTable
$ns.AddNamespace('t', $xml.DocumentElement.NamespaceURI)
function Set-Node($path, $value) { $xml.SelectSingleNode($path, $ns).InnerText = $value }
Set-Node '//t:RegistrationInfo/t:Description' 'Is Pitwall reachable? Phone alert via ntfy after 2 failed checks (Pitwall repo deploy/mediaserver/pitwall-watch.ps1)'
Set-Node '//t:RegistrationInfo/t:URI' '\Pitwall - watch'
Set-Node '//t:Settings/t:ExecutionTimeLimit' 'PT5M'
Set-Node '//t:TimeTrigger/t:Repetition/t:Interval' 'PT10M'
Set-Node '//t:TimeTrigger/t:StartBoundary' ((Get-Date).AddMinutes(1).ToString('s'))
Set-Node '//t:Exec/t:Arguments' ('//B //Nologo "C:\Users\MEDIASERVER\docker\scripts\run-hidden.vbs" "' + $script + '"')
Register-ScheduledTask -TaskName 'Pitwall - watch' -Xml $xml.OuterXml -Force | Out-Null
$t = Get-ScheduledTask -TaskName 'Pitwall - watch'
"registered: state $($t.State), next run $((Get-ScheduledTaskInfo -TaskName 'Pitwall - watch').NextRunTime)"
