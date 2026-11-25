param([switch]$AllowInitialRestart)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
if (!(New-Object Security.Principal.WindowsPrincipal($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script as administrator.'
}
if (!(Test-Path '.\dwmgamma-auto.exe') -or !(Test-Path '.\dwmgamma.exe')) { throw 'Run build.ps1 first' }
$status=@(& .\dwmgamma.exe status)
$status | Write-Host
if ($LASTEXITCODE) { throw 'Cannot inspect DWM; refusing installation/start' }
if (!$AllowInitialRestart -and !($status -match 'PATCHED \(matches')) {
    throw 'Current DWM is not PATCHED. Installation may blink the screen. Check fullscreen/RDP, then rerun with -AllowInitialRestart.'
}
$old=Get-ScheduledTask -TaskName dwmgamma-auto -ErrorAction SilentlyContinue
if ($old) {
    $backup=Join-Path $PSScriptRoot ("task\backup-{0}.xml" -f (Get-Date -Format yyyyMMdd-HHmmss))
    Export-ScheduledTask -TaskName dwmgamma-auto | Out-File $backup -Encoding utf8
    Disable-ScheduledTask -TaskName dwmgamma-auto | Out-Null
    $running=@(Get-Process dwmgamma-auto -ErrorAction SilentlyContinue)
    $q=Start-Process .\dwmgamma-auto.exe -ArgumentList quit -PassThru -Wait
    if ($q.ExitCode) { throw 'Graceful shutdown request failed' }
    foreach ($p in $running) {
        if (!$p.WaitForExit(30000)) { throw 'Refusing to force-stop controller while it might be patching.' }
    }
    Unregister-ScheduledTask -TaskName dwmgamma-auto -Confirm:$false
}
# The file is a template: this machine's SID, paths and start boundary go into the registered
# task only, never back into the file.
[xml]$xml=Get-Content .\task\dwmgamma-auto.xml -Raw
# Task Scheduler consumes a UTF-16 BSTR; an UTF-8 declaration in that BSTR is rejected.
$xml.FirstChild.Encoding='UTF-16'
$ns=New-Object Xml.XmlNamespaceManager($xml.NameTable)
$ns.AddNamespace('t','http://schemas.microsoft.com/windows/2004/02/mit/task')
foreach ($node in $xml.SelectNodes('//t:UserId',$ns)) { $node.InnerText=$identity.User.Value }
$xml.SelectSingleNode('//t:Exec/t:Command',$ns).InnerText=Join-Path $PSScriptRoot dwmgamma-auto.exe
$xml.SelectSingleNode('//t:Exec/t:WorkingDirectory',$ns).InnerText=$PSScriptRoot
# A past boundary keeps the 10-minute rescue trigger valid indefinitely.
$xml.SelectSingleNode('//t:TimeTrigger/t:StartBoundary',$ns).InnerText=(Get-Date).Date.ToString('yyyy-MM-ddTHH:mm:ss')
Register-ScheduledTask -TaskName dwmgamma-auto -Xml $xml.OuterXml -ErrorAction Stop | Out-Null
# No desktop icon: the tray is the console. Other control via
# `dwmgamma-auto.exe on|off|status|quit`; the controller itself only speaks up (dialog)
# when something is wrong.
Start-ScheduledTask -TaskName dwmgamma-auto
$deadline=(Get-Date).AddSeconds(30)
do {
    Start-Sleep -Seconds 1
    if (Test-Path state.json) {
        try { $state=Get-Content state.json -Raw | ConvertFrom-Json } catch { continue }
        if ([datetime]$state.started_at -gt (Get-Date).AddSeconds(-40)) { break }
    }
} while ((Get-Date) -lt $deadline)
Get-ScheduledTask -TaskName dwmgamma-auto | Select-Object TaskName,State
if (!$state -or [datetime]$state.started_at -lt (Get-Date).AddSeconds(-40)) { throw 'Controller did not publish fresh state' }
$state | Format-List
& .\dwmgamma.exe status
if ($LASTEXITCODE) { throw 'Live status failed' }
