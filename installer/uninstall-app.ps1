# HDR Gamma 2.2 uninstaller, started by Uninstall.cmd (Settings > Apps, or the Start menu).
# Runs uninstall.ps1 (restores the apps and the desktop, removes both tasks); only when that
# succeeded are the Settings / Start menu entries and the installation folder removed.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
Request-Elevation $PSCommandPath
$Host.UI.RawUI.WindowTitle = "$AppName Uninstall"
$root = Split-Path $PSScriptRoot -Parent

Write-Host ''
Say "Uninstall $AppName" Cyan
$ok = Confirm-Step 'Running apps and the desktop will be restored first. The screen may blink. Leave full-screen games and videos first.'
if (!$ok) { Say 'Cancelled.'; Stop-Here 0 }

Write-Host ''
try {
    Push-Location $root
    & "$root\uninstall.ps1"
} catch {
    Write-Host ''
    Say "Uninstall did not finish: $_" Red
    Say 'Usually a full-screen app or Remote Desktop delayed the restore. Leave it and run uninstall again.' Red
    Say "Logs: $root\broker\logs\dwmgamma-auto.log and $root\tray\edge-gamma22.log"
    Stop-Here 1
} finally { Pop-Location }

# Only the copy that Setup.cmd put in Program Files owns the entries and may delete itself;
# run from a source checkout, this script leaves every file alone.
$installed = Test-SamePath $root (Join-Path $env:ProgramFiles $AppId)
if (!$installed) {
    Say 'Uninstalled (not the copy Setup.cmd installed; files are kept).' Green
    Stop-Here 0
}
Remove-Item $StartMenuDir -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item $UninstallKey -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ''
Say 'Uninstalled. The installation folder is deleted when this window closes.' Green
Write-Host ''
Read-Host 'Press Enter to close' | Out-Null

# This script and Uninstall.cmd live in the folder; delete it a moment after they have exited.
Set-Location $env:TEMP
[Environment]::CurrentDirectory = $env:TEMP
Start-Process cmd.exe -WindowStyle Hidden -WorkingDirectory $env:TEMP `
    -ArgumentList "/d /c ping -n 4 127.0.0.1 >nul & rd /s /q `"$root`""
exit 0
