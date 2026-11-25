# HDR Gamma 2.2 uninstaller, started by Uninstall.cmd (Settings > Apps, or the Start menu).
# Runs uninstall.ps1 (restores the apps and the desktop, removes both tasks); only when that
# succeeded are the Settings / Start menu entries and the installation folder removed.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
Request-Elevation $PSCommandPath
$Host.UI.RawUI.WindowTitle = "$AppName Uninstall"
$root = Split-Path $PSScriptRoot -Parent

Write-Host ''
Say "卸载 $AppName" "Uninstall $AppName" Cyan
$ok = Confirm-Step '会先把正在运行的应用和桌面还原，屏幕会黑一下。请先退出全屏游戏和全屏视频。' `
                   'Running apps and the desktop are restored first; the screen will blink. Leave full-screen games and videos first.'
if (!$ok) { Say '已取消。' 'Cancelled.'; Stop-Here 0 }

Write-Host ''
try {
    Push-Location $root
    & "$root\uninstall.ps1"
} catch {
    Write-Host ''
    Say "卸载没有完成：$_" "Uninstall did not finish: $_" Red
    Say '多半是正处在全屏或远程桌面里，桌面暂时不能还原。退出全屏后再运行一次卸载即可。' `
        'Usually a full-screen app or Remote Desktop delayed the restore. Leave it and run uninstall again.' Red
    Say "日志：$root\broker\logs\dwmgamma-auto.log 和 $root\tray\edge-gamma22.log" `
        "Logs: $root\broker\logs\dwmgamma-auto.log and $root\tray\edge-gamma22.log"
    Stop-Here 1
} finally { Pop-Location }

# Only the copy that Setup.cmd put in Program Files owns the entries and may delete itself;
# run from a source checkout, this script leaves every file alone.
$installed = Test-SamePath $root (Join-Path $env:ProgramFiles $AppId)
if (!$installed) {
    Say '已卸载（这不是 Setup.cmd 装的副本，文件保留不动）。' 'Uninstalled (not the copy Setup.cmd installed; files are kept).' Green
    Stop-Here 0
}
Remove-Item $StartMenuDir -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item $UninstallKey -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ''
Say '已卸载。关闭这个窗口后，安装目录会被自动删除。' 'Uninstalled. The installation folder is deleted when this window closes.' Green
Write-Host ''
Read-Host '按回车关闭 / Press Enter to close' | Out-Null

# This script and Uninstall.cmd live in the folder; delete it a moment after they have exited.
Set-Location $env:TEMP
[Environment]::CurrentDirectory = $env:TEMP
Start-Process cmd.exe -WindowStyle Hidden -WorkingDirectory $env:TEMP `
    -ArgumentList "/d /c ping -n 4 127.0.0.1 >nul & rd /s /q `"$root`""
exit 0
