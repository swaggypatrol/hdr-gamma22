# Registers and (re)starts the tray. Run in an administrator PowerShell.
#   scheduled task "hdr-gamma22-tray": at logon, highest privileges, pythonw watch.pyw
# The tray runs elevated so that its agent can also fix applications that were themselves
# started as administrator (an ordinary process is not allowed to open those).
# Safe to re-run: a running tray is asked to exit first, so this is also how code changes go live.
$ErrorActionPreference = 'Stop'
$task = 'hdr-gamma22-tray'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (!(New-Object Security.Principal.WindowsPrincipal($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script as administrator.'
}
. "$PSScriptRoot\task-functions.ps1"
$python = Get-TrayPython
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
if (!(Test-Path $pythonw)) { throw "pythonw.exe not found next to $python" }

# --- ask a running tray to exit; it finishes any patch in progress first. Never kill it.
$existingTask = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
$wasEnabled = $existingTask -and $existingTask.Settings.Enabled
try {
    if ($existingTask) { Disable-ScheduledTask -TaskName $task | Out-Null }
    if (Stop-RunningTray $python) { 'Previous tray stopped.' }

    # --- the Startup-folder shortcut used before the tray was elevated
    Remove-Item (Join-Path ([Environment]::GetFolderPath('Startup')) 'gammafix.lnk') -ErrorAction SilentlyContinue

    # --- task
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$PSScriptRoot\watch.pyw`"" -WorkingDirectory $PSScriptRoot
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    $settings.Priority = 4   # tasks default to 7 (below normal); the agent holds its target suspended while it works
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $logon -Principal $principal `
        -Settings $settings -Description 'HDR Gamma 2.2 tray (hdr-gamma22)' -Force | Out-Null
} catch {
    if ($wasEnabled) { Enable-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue | Out-Null }
    throw
}
Start-ScheduledTask -TaskName $task

# Wait for the tray's window, not just its process: the process also exists while a start-up
# failure dialog is open, the window only once start-up has succeeded.
$deadline = (Get-Date).AddSeconds(30)
do {
    Start-Sleep -Milliseconds 500
    & $python -c "import ctypes, sys; sys.exit(not ctypes.windll.user32.FindWindowW('EdgeGamma22Tray', None))"
} while ($LASTEXITCODE -and (Get-Date) -lt $deadline)
$now = @(Get-TrayProcess | Where-Object { $_.CommandLine -like "*$PSScriptRoot\tray.py*" })
if ($LASTEXITCODE -or !$now) { throw "The tray did not start; see $PSScriptRoot\edge-gamma22.log" }
"Tray running elevated (PID $($now.ProcessId -join ', ')), task '$task' registered."
