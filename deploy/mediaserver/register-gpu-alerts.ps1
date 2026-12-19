# Register the two MEDIASERVER alert tasks (re-running replaces them). Both are cloned from the media stack's own
# "Media - heartbeat" task (same principal, settings and hidden-run wrapper), like register-pitwall-watch.ps1:
#   "Pitwall - GPU alert"   on any NVIDIA driver event (nvlddmkm) or display-driver timeout (Display 4101) -> gpu-alert.ps1
#   "Pitwall - crash alert" at logon, 1 min after                                                         -> crash-alert.ps1
$ErrorActionPreference = 'Stop'
$Dir = 'C:\Users\MEDIASERVER\pitwall-backup'
$Query = "*[System[(Provider[@Name='nvlddmkm']) or (Provider[@Name='Display'] and EventID=4101)]]"

function New-Task($name, $desc, $script, $limit) {
    $xml = [xml](Export-ScheduledTask -TaskName 'Media - heartbeat')
    $ns = New-Object Xml.XmlNamespaceManager $xml.NameTable
    $ns.AddNamespace('t', $xml.DocumentElement.NamespaceURI)
    $xml.SelectSingleNode('//t:RegistrationInfo/t:Description', $ns).InnerText = $desc
    $xml.SelectSingleNode('//t:RegistrationInfo/t:URI', $ns).InnerText = '\' + $name
    $xml.SelectSingleNode('//t:Settings/t:ExecutionTimeLimit', $ns).InnerText = $limit
    $xml.SelectSingleNode('//t:Exec/t:Arguments', $ns).InnerText = '//B //Nologo "C:\Users\MEDIASERVER\docker\scripts\run-hidden.vbs" "' + (Join-Path $Dir $script) + '"'
    return $xml, $ns
}

# GPU alert: the event trigger replaces the heartbeat's triggers
$xml, $ns = New-Task 'Pitwall - GPU alert' 'Phone alert within seconds of an NVIDIA driver error (Pitwall repo deploy/mediaserver/gpu-alert.ps1)' 'gpu-alert.ps1' 'PT2M'
$triggers = $xml.SelectSingleNode('//t:Triggers', $ns)
$triggers.RemoveAll()
$uri = $xml.DocumentElement.NamespaceURI
$et = $xml.CreateElement('EventTrigger', $uri)
$en = $xml.CreateElement('Enabled', $uri); $en.InnerText = 'true'; [void]$et.AppendChild($en)
$sub = $xml.CreateElement('Subscription', $uri)
$sub.InnerText = "<QueryList><Query Id=`"0`" Path=`"System`"><Select Path=`"System`">$Query</Select></Query></QueryList>"
[void]$et.AppendChild($sub)
[void]$triggers.AppendChild($et)
Register-ScheduledTask -TaskName 'Pitwall - GPU alert' -Xml $xml.OuterXml -Force | Out-Null

# Crash alert: keep only the logon trigger, 1 minute after logon
$xml, $ns = New-Task 'Pitwall - crash alert' 'After a restart: phone alert if it crashed or lost power (Pitwall repo deploy/mediaserver/crash-alert.ps1)' 'crash-alert.ps1' 'PT5M'
$time = $xml.SelectSingleNode('//t:TimeTrigger', $ns)
if ($time) { [void]$time.ParentNode.RemoveChild($time) }
$logon = $xml.SelectSingleNode('//t:LogonTrigger', $ns)
$delay = $xml.SelectSingleNode('//t:LogonTrigger/t:Delay', $ns)
if (-not $delay) { $delay = $xml.CreateElement('Delay', $uri); [void]$logon.AppendChild($delay) }
$delay.InnerText = 'PT1M'
Register-ScheduledTask -TaskName 'Pitwall - crash alert' -Xml $xml.OuterXml -Force | Out-Null

foreach ($n in 'Pitwall - GPU alert', 'Pitwall - crash alert') {
    $t = Get-ScheduledTask -TaskName $n
    '{0}: {1} | triggers: {2}' -f $n, $t.State, (($t.Triggers | ForEach-Object { $_.CimClass.CimClassName -replace 'MSFT_Task', '' }) -join ', ')
}
'query matches these recent events (should list the 18 Dec GPU errors):'
Get-WinEvent -LogName System -FilterXPath $Query -MaxEvents 3 | ForEach-Object { '  {0:yyyy-MM-dd HH:mm:ss} {1} {2}' -f $_.TimeCreated, $_.ProviderName, $_.Id }
