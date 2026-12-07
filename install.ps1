# Installs both halves of hdr-gamma22. Run in an administrator PowerShell.
#   broker\  -> scheduled task "dwmgamma-auto" (highest privileges, at logon)
#   tray\    -> scheduled task "hdr-gamma22-tray" (highest privileges, at logon)
param([switch]$AllowInitialRestart)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (!(New-Object Security.Principal.WindowsPrincipal($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script as administrator.'
}

# --- tray prerequisites, checked first so a missing package is reported before anything changes
. "$root\tray\task-functions.ps1"
$python = Get-TrayPython
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
if (!(Test-Path $pythonw)) { throw "pythonw.exe not found next to $python" }
& $python -c "import capstone, numpy, PIL"   # no 2>$null: under 'Stop', PowerShell 5.1 would end the script on python's first error line
if ($LASTEXITCODE) { throw "Missing Python packages. Run: `"$python`" -m pip install -r `"$root\tray\requirements.txt`"" }
& $python -c "import sys; sys.path.insert(0, r'$root\tray'); import targets; targets.load()"
if ($LASTEXITCODE) { throw 'tray\targets.json is not valid.' }
if (Test-Path -LiteralPath "$root\tray\flyout\HdrFlyout.csproj" -PathType Leaf) {
    $dotnet = (Get-Command dotnet.exe -ErrorAction SilentlyContinue).Source
    if (!$dotnet) { throw 'Install the .NET 10 SDK for the WPF tray menu.' }
    $sdks = & $dotnet --list-sdks
    if ($LASTEXITCODE -or !($sdks -match '^10\.')) { throw 'Install the .NET 10 SDK for the WPF tray menu.' }
} elseif (!(Test-Path -LiteralPath "$root\tray\flyout\bin\installed\HdrFlyout.exe" -PathType Leaf)) {
    throw 'Missing prebuilt tray menu: tray\flyout\bin\installed\HdrFlyout.exe'
}

# --- broker: build if needed, then register and start its task
if (!(Test-Path "$root\broker\dwmgamma-auto.exe") -or !(Test-Path "$root\broker\dwmgamma.exe")) {
    & "$root\broker\build.ps1" -NoRestart
}
if ($AllowInitialRestart) { & "$root\broker\install.ps1" -AllowInitialRestart } else { & "$root\broker\install.ps1" }

# --- tray: register its task and (re)start it
& "$root\tray\install.ps1"
