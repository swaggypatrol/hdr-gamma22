# Removes both halves of hdr-gamma22. Run in an administrator PowerShell.
# Order matters: applications first (instant), then the desktop (a gated DWM restart).
param([int]$WaitSeconds = 120)
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (!(New-Object Security.Principal.WindowsPrincipal($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script as administrator.'
}
$root = $PSScriptRoot
. "$root\tray\task-functions.ps1"
try { $python = Get-TrayPython } catch { throw "$_ Cannot verify application restore. No tasks removed." }

# Stop automatic starts while asking the tray to finish and restoring applications.
$trayTask = Get-ScheduledTask -TaskName hdr-gamma22-tray -ErrorAction SilentlyContinue
$trayWasEnabled = $trayTask -and $trayTask.Settings.Enabled
$stoppedRunningTray = $false
try {
    if ($trayTask) { Disable-ScheduledTask -TaskName hdr-gamma22-tray | Out-Null }
    $stoppedRunningTray = Stop-RunningTray $python
    if ($stoppedRunningTray) { 'Tray stopped.' }
    Push-Location "$root\tray"
    try {
        & $python agent.py restore
        if ($LASTEXITCODE -ne 0) { throw 'Application restore incomplete. Check tray\edge-gamma22.log and rerun uninstall.' }
    } finally { Pop-Location }
    if ($trayTask) { Unregister-ScheduledTask -TaskName hdr-gamma22-tray -Confirm:$false }
} catch {
    if ($trayWasEnabled) {
        $failure = $_
        try {
            Enable-ScheduledTask -TaskName hdr-gamma22-tray | Out-Null
            if ($stoppedRunningTray) { Start-ScheduledTask -TaskName hdr-gamma22-tray }
            $current = Get-ScheduledTask -TaskName hdr-gamma22-tray
            Write-Warning "Uninstall interrupted. Tray task enabled=$($current.Settings.Enabled), state=$($current.State)."
        } catch {
            throw "Uninstall failed: $failure. Restoring the tray task also failed: $_"
        }
    } elseif ($trayTask) {
        Write-Warning 'Uninstall interrupted. The tray task was already disabled and remains disabled.'
    }
    if ($stoppedRunningTray -and !$trayWasEnabled) { Write-Warning 'The previously running tray is stopped.' }
    throw
}
'Running applications restored (see tray\edge-gamma22.log).'
# the Startup-folder shortcut used before the tray was elevated
Remove-Item (Join-Path ([Environment]::GetFolderPath('Startup')) 'gammafix.lnk') -ErrorAction SilentlyContinue

# --- broker: its own script requests a gated restore and removes the task
& "$root\broker\uninstall.ps1" -WaitSeconds $WaitSeconds
