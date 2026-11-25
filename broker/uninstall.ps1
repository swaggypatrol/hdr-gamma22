param([int]$WaitSeconds=120)
$ErrorActionPreference='Stop'
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
if (!(New-Object Security.Principal.WindowsPrincipal($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script as administrator.'
}
Set-Location $PSScriptRoot
$task=Get-ScheduledTask -TaskName dwmgamma-auto -ErrorAction SilentlyContinue
if ($task) { Disable-ScheduledTask -TaskName dwmgamma-auto | Out-Null }
Write-Warning 'Requesting a gated restore: DWM may restart once (screen blink). Fullscreen/RDP/unsafe conditions defer this action.'
if (!(Get-Process dwmgamma-auto -ErrorAction SilentlyContinue)) {
    # Launch our own supervisor when no task/process exists; still uses every safety gate.
    Start-Process .\dwmgamma-auto.exe -ArgumentList run
    Start-Sleep -Seconds 2
}
$off=Start-Process .\dwmgamma-auto.exe -ArgumentList off -PassThru -Wait
if ($off.ExitCode) { throw 'Could not request persistent pause/restore' }
$until=(Get-Date).AddSeconds($WaitSeconds)
# In these two states the supervisor touches DWM under no circumstances and they outrank PAUSED,
# so waiting for a restore would never end: after a Windows update that it no longer supports,
# uninstalling would be impossible.
$blocked='BLOCKED_UNSUPPORTED','BLOCKED_CONFIG'
do {
    Start-Sleep -Seconds 2
    # The supervisor replaces the file as it changes state: a read can lose that race. Look again.
    try { $s=Get-Content state.json -Raw | ConvertFrom-Json } catch { continue }
    if (($s.state -eq 'PAUSED' -and $s.actual -eq 'ORIGINAL') -or $s.state -in $blocked) { break }
} while ((Get-Date) -lt $until)
if ($s.state -in $blocked) {
    Write-Warning "Supervisor is $($s.state): it does not touch DWM in that state, so nothing was restored. If the desktop is still corrected, it stays so until you sign out."
} elseif ($s.actual -ne 'ORIGINAL' -or $s.state -ne 'PAUSED') {
    throw 'Restore deferred/blocked. Task remains disabled, supervisor safely paused. Exit fullscreen/RDP or resolve logs, then rerun uninstall.'
}
$processes=@(Get-Process dwmgamma-auto -ErrorAction SilentlyContinue)
$q=Start-Process .\dwmgamma-auto.exe -ArgumentList quit -PassThru -Wait
foreach ($p in $processes) { if (!$p.WaitForExit(30000)) { throw 'Controller did not stop gracefully' } }
if ($task) { Unregister-ScheduledTask -TaskName dwmgamma-auto -Confirm:$false }
# The desktop icon that existed until 2026-11-10.
Remove-Item (Join-Path ([Environment]::GetFolderPath('Desktop')) 'HDR Gamma 2.2.lnk') -ErrorAction SilentlyContinue
# Legacy installation was retired by user request; do not resurrect dead legacy shortcuts.
'Uninstalled; project, logs and paused.flag retained. No legacy shortcuts restored.'
