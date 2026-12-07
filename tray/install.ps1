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

$binDir = "$PSScriptRoot\flyout\bin"
$menuDir = "$binDir\installed"
$csproj = "$PSScriptRoot\flyout\HdrFlyout.csproj"
if (Test-Path -LiteralPath $csproj -PathType Leaf) {
    # Source checkout: build before asking the working tray to stop. The project restores from local SDK packs.
    & dotnet build $csproj -c Release --nologo --disable-build-servers
    if ($LASTEXITCODE) { throw 'Could not build the tray menu. Check the .NET 10 Windows SDK.' }
    $buildDir = "$binDir\Release\net10.0-windows"
} elseif (Test-Path -LiteralPath (Join-Path $menuDir 'HdrFlyout.exe') -PathType Leaf) {
    # Release package: HdrFlyout.exe is prebuilt and self-contained.
    $buildDir = ''
} else {
    throw "Missing tray menu executable ($menuDir\HdrFlyout.exe) and source project ($csproj)."
}

$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$PSScriptRoot\watch.pyw`"" -WorkingDirectory $PSScriptRoot
$logon = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$settings.Priority = 4   # tasks default to 7 (below normal); the agent holds its target suspended while it works

$now = Install-TrayCutover $python $task $buildDir $menuDir {
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $logon -Principal $principal `
        -Settings $settings -Description 'HDR Gamma 2.2 tray (hdr-gamma22)' -Force
}
# The obsolete Startup shortcut is removed only after a successful cutover.
Remove-Item (Join-Path ([Environment]::GetFolderPath('Startup')) 'gammafix.lnk') -ErrorAction SilentlyContinue
"Tray running elevated (PID $($now.ProcessId -join ', ')), task '$task' registered."
