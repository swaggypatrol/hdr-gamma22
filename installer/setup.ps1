# HDR Gamma 2.2 installer, started by Setup.cmd at the top of the release package.
#   1. checks the machine, 2. stops a previous version gracefully, 3. copies the package to
#   %ProgramFiles%\hdr-gamma22, 4. adds Settings > Apps and Start menu entries,
#   5. runs install.ps1 there (registers and starts the two logon tasks).
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
Request-Elevation $PSCommandPath
$Host.UI.RawUI.WindowTitle = "$AppName Setup"

$source  = Split-Path $PSScriptRoot -Parent          # the package's app\ folder
$target  = Join-Path $env:ProgramFiles $AppId
$version = (Get-Content (Join-Path $source 'VERSION') -Raw).Trim()

Write-Host ''
Say "$AppName v$version setup" Cyan
Write-Host ''

# --- 1. checks ----------------------------------------------------------------------------
Assert-SameUserAsDesktop
foreach ($file in 'install.ps1', 'broker\dwmgamma-auto.exe', 'broker\dwmgamma.exe', 'runtime\pythonw.exe', 'tray\tray.py', 'tray\flyout\bin\installed\HdrFlyout.exe') {
    if (!(Test-Path (Join-Path $source $file))) {
        Say "The package is incomplete ($file is missing). Extract the whole zip first, then run Setup.cmd." Red
        Stop-Here 1
    }
}
if ([Environment]::OSVersion.Version.Build -lt 22000) {
    Say 'Windows 11 is required.' Red; Stop-Here 1
}
if ([Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    Say 'Only x64 (Intel / AMD) PCs are supported, not ARM.' Red; Stop-Here 1
}
if ($env:SESSIONNAME -like 'RDP-*') {
    Say 'Install at the PC itself, not over Remote Desktop.' Red; Stop-Here 1
}
$dwmgamma = Join-Path $source 'broker\dwmgamma.exe'
Unblock-File -LiteralPath $dwmgamma -ErrorAction SilentlyContinue
$checkOut = @(& $dwmgamma check)
if ($LASTEXITCODE -ne 0) {
    $checkOut | Write-Host
    Say 'This Windows build''s dwmcore.dll is not supported yet. Setup cancelled; nothing was changed.' Red
    Stop-Here 1
}

foreach ($name in $BrokerTask, $TrayTask) {
    $other = Get-TaskRoot $name
    if ($other -and !(Test-SamePath $other $target)) {
        Say "Another copy is already installed from: $other" Red
        Say 'Run .\uninstall.ps1 there in an administrator PowerShell first, then run this setup again.' Red
        Stop-Here 1
    }
}

$upgrade = (Test-Path (Join-Path $target 'install.ps1'))
$old = if ($upgrade -and (Test-Path (Join-Path $target 'VERSION'))) { (Get-Content (Join-Path $target 'VERSION') -Raw).Trim() } else { '?' }

if ($upgrade) {
    $ok = Confirm-Step "v$old is installed and will be upgraded to v$version. The tray icon will disappear briefly."
} else {
    Say "Install location: $target"
    Say 'Starts at every sign-in; look for the γ icon in the notification area'
    Say 'The screens may briefly go black when the desktop restarts.'
    Say 'Designed for HDR. App correction has its own switch.'
    $ok = Confirm-Step 'Leave full-screen games and videos and save your work first.'
}
if (!$ok) { Say 'Cancelled; nothing was changed.'; Stop-Here 0 }

# --- 2. stop a previous version (never kill: either process may be holding a target suspended)
$stopped = $false
if ($upgrade) {
    Write-Host ''
    Say 'Stopping the previous version...'
    $brokerWasEnabled = (Get-ScheduledTask -TaskName $BrokerTask -ErrorAction SilentlyContinue).Settings.Enabled
    $trayWasEnabled   = (Get-ScheduledTask -TaskName $TrayTask -ErrorAction SilentlyContinue).Settings.Enabled
    try {
        if ($trayWasEnabled) { Disable-ScheduledTask -TaskName $TrayTask | Out-Null }
        if (Test-Path "$target\tray\task-functions.ps1") {
            . "$target\tray\task-functions.ps1"
            Stop-RunningTray (Get-TrayPython) | Out-Null
        }
        $oldMenuExe = Join-Path $target 'tray\flyout\bin\installed\HdrFlyout.exe'
        $menuDeadline = (Get-Date).AddSeconds(10)
        while ((Get-CimInstance Win32_Process -Filter "Name='HdrFlyout.exe'" -ErrorAction SilentlyContinue |
                Where-Object { $_.ExecutablePath -ieq $oldMenuExe }) -and (Get-Date) -lt $menuDeadline) {
            Start-Sleep -Milliseconds 250
        }
        if (Get-CimInstance Win32_Process -Filter "Name='HdrFlyout.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.ExecutablePath -ieq $oldMenuExe }) {
            throw 'the tray menu process did not exit within 10 s'
        }
        if ($brokerWasEnabled) { Disable-ScheduledTask -TaskName $BrokerTask | Out-Null }
        $running = @(Get-Process dwmgamma-auto -ErrorAction SilentlyContinue)
        if ($running) {
            $quit = Start-Process "$target\broker\dwmgamma-auto.exe" -ArgumentList quit -PassThru -Wait
            if ($quit.ExitCode) { throw 'the desktop background process did not accept the quit request' }
            foreach ($p in $running) {
                if (!$p.WaitForExit(30000)) { throw 'the desktop background process did not exit within 30 s' }
            }
        }
        $stopped = $true
    } catch {
        $failure = $_
        if ($brokerWasEnabled) { Enable-ScheduledTask -TaskName $BrokerTask -ErrorAction SilentlyContinue | Out-Null; Start-ScheduledTask -TaskName $BrokerTask -ErrorAction SilentlyContinue }
        if ($trayWasEnabled)   { Enable-ScheduledTask -TaskName $TrayTask -ErrorAction SilentlyContinue | Out-Null; Start-ScheduledTask -TaskName $TrayTask -ErrorAction SilentlyContinue }
        Say "The previous version did not stop ($failure). Upgrade cancelled; the old version is running again. Sign out and in, then retry." Red
        Stop-Here 1
    }
}

# --- 3. copy ------------------------------------------------------------------------------
Say 'Copying files...'
New-Item -ItemType Directory -Force $target | Out-Null
# Runtime state written by the two processes, and the user's own broker settings, are kept.
$keep = @('state.json', 'budget.json', 'paused.flag', 'settings.json', 'suspended.json', 'edge-gamma22.log', 'edge-gamma22.old.log')
if (Test-Path "$target\broker\config.json") { $keep += 'config.json' }
$oldTargets = if (Test-Path "$target\tray\targets.json") { Get-Content "$target\tray\targets.json" -Raw } else { $null }
& robocopy.exe $source $target /E /R:2 /W:1 /NFL /NDL /NJH /NJS /NP /XD logs cache runtime flyout /XF @keep | Out-Null
if ($LASTEXITCODE -ge 8) { Say "Copy failed (robocopy $LASTEXITCODE)." Red; Stop-Here 1 }
& robocopy.exe "$source\runtime" "$target\runtime" /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Say "Copy failed (robocopy $LASTEXITCODE)." Red; Stop-Here 1 }
New-Item -ItemType Directory -Force "$target\tray\flyout\bin\installed" | Out-Null
& robocopy.exe "$source\tray\flyout\bin\installed" "$target\tray\flyout\bin\installed" /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Say "Copy failed (robocopy $LASTEXITCODE)." Red; Stop-Here 1 }
if ($oldTargets -and $oldTargets -ne (Get-Content "$target\tray\targets.json" -Raw)) {
    Set-Content "$target\tray\targets.json.old" $oldTargets -NoNewline -Encoding UTF8
    Say 'Your edited app list was saved as tray\targets.json.old; the new version uses the new targets.json.' Yellow
}
# Files from a downloaded zip carry the internet zone mark; the tasks must start them silently.
Get-ChildItem $target -Recurse -File | Unblock-File

# --- 4. Settings > Apps, Start menu -------------------------------------------------------
$icon = Join-Path $target 'tray\assets\gamma-on-dark.ico'
New-Item -Force $UninstallKey | Out-Null
$size = [int]((Get-ChildItem $target -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
$values = @{
    DisplayName = $AppName; DisplayVersion = $version; Publisher = 'swaggypatrol'
    InstallLocation = $target; DisplayIcon = $icon
    UninstallString = "`"$target\Uninstall.cmd`""
    URLInfoAbout = 'https://github.com/swaggypatrol/hdr-gamma22'
}
foreach ($k in $values.Keys) { Set-ItemProperty $UninstallKey -Name $k -Value $values[$k] }
foreach ($k in 'NoModify', 'NoRepair') { Set-ItemProperty $UninstallKey -Name $k -Value 1 -Type DWord }
Set-ItemProperty $UninstallKey -Name EstimatedSize -Value $size -Type DWord

New-Item -ItemType Directory -Force $StartMenuDir | Out-Null
$shell = New-Object -ComObject WScript.Shell
# Retire only our older bilingual shortcuts that still point to this installation.
if ($upgrade) {
    foreach ($item in Get-ChildItem -LiteralPath $StartMenuDir -Filter '*.lnk' -File) {
        if ($item.Name -notmatch ' \((Tray|Uninstall)\)\.lnk$') { continue }
        $oldLink = $shell.CreateShortcut($item.FullName)
        if (($oldLink.TargetPath -eq "$env:SystemRoot\System32\schtasks.exe" -and
             $oldLink.Arguments -eq "/run /tn $TrayTask") -or
            $oldLink.TargetPath -eq "$target\Uninstall.cmd") {
            Remove-Item -LiteralPath $item.FullName -ErrorAction SilentlyContinue
        }
    }
}
# A task the user registered may be started by them without elevation: no UAC prompt.
$link = $shell.CreateShortcut((Join-Path $StartMenuDir "$AppName Tray.lnk"))
$link.TargetPath = "$env:SystemRoot\System32\schtasks.exe"
$link.Arguments = "/run /tn $TrayTask"
$link.IconLocation = $icon
$link.WindowStyle = 7
$link.Description = 'Reopen the tray icon'
$link.Save()
$link = $shell.CreateShortcut((Join-Path $StartMenuDir "Uninstall $AppName.lnk"))
$link.TargetPath = Join-Path $target 'Uninstall.cmd'
$link.IconLocation = "$env:SystemRoot\System32\shell32.dll,31"
$link.Save()

# --- 5. register and start the two tasks ---------------------------------------------------
Write-Host ''
Say 'Registering and starting the background tasks (the screen may blink)...'
try {
    Push-Location $target
    & "$target\install.ps1" -AllowInitialRestart
} catch {
    Write-Host ''
    Say "Setup did not finish: $_" Red
    Say "Files are in $target. Fix the cause and run Setup.cmd again, or uninstall from Settings > Apps." Red
    Say "Logs: $target\broker\logs\dwmgamma-auto.log and $target\tray\edge-gamma22.log"
    Stop-Here 1
} finally { Pop-Location }

Write-Host ''
Say 'Done!' Green
Say 'The γ icon in the notification area (maybe behind ^) is the app. Click it for status and switches.'
Say 'Check the tray for desktop status. Supported apps are checked as they start.'
Say "To uninstall: Settings > Apps > Installed apps > $AppName, or the Start menu entry."
Stop-Here 0
