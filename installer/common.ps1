# Shared by setup.ps1 and uninstall-app.ps1 (the double-click installer and uninstaller).
# Messages are bilingual: Chinese first, English below it.

$AppName  = 'HDR Gamma 2.2'
$AppId    = 'hdr-gamma22'
$UninstallKey = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$AppId"
$StartMenuDir = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\$AppName"
$BrokerTask = 'dwmgamma-auto'
$TrayTask   = 'hdr-gamma22-tray'

function Say([string]$zh, [string]$en = '', [ConsoleColor]$Color = [ConsoleColor]::Gray) {
    Write-Host $zh -ForegroundColor $Color
    if ($en) { Write-Host "  $en" -ForegroundColor DarkGray }
}

function Stop-Here([int]$Code) {
    Write-Host ''
    Read-Host '按回车关闭 / Press Enter to close' | Out-Null
    exit $Code
}

function Confirm-Step([string]$zh, [string]$en) {
    Write-Host ''
    Say $zh $en Yellow
    $answer = Read-Host '继续吗？/ Continue? [Y/n]'
    return ($answer -eq '' -or $answer -match '^(y|yes|是|好)$')
}

# Re-run this script elevated when it is not. Returns only in the elevated copy.
function Request-Elevation([string]$ScriptPath) {
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { return }
    try {
        Start-Process powershell.exe -Verb RunAs -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$ScriptPath`"")
    } catch {
        Say '没有拿到管理员权限，已取消。' 'Administrator rights were not granted; cancelled.' Red
        Stop-Here 1
    }
    exit 0
}

# The scheduled tasks are registered for the account that runs the script. When a standard user
# elevates with another account's password, that would be the wrong account: refuse.
function Assert-SameUserAsDesktop {
    $session = (Get-Process -Id $PID).SessionId
    $shell = Get-CimInstance Win32_Process -Filter "Name='explorer.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.SessionId -eq $session } | Select-Object -First 1
    if (!$shell) { return }
    $owner = (Invoke-CimMethod -InputObject $shell -MethodName GetOwnerSid -ErrorAction SilentlyContinue).Sid
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    if ($owner -and $owner -ne $me) {
        Say '当前登录的账户不是管理员。请用管理员账户登录 Windows 后再运行。' `
            'The signed-in account is not an administrator. Sign in with an administrator account and run this again.' Red
        Stop-Here 1
    }
}

# Root folder of the installation a task points at, or $null.
function Get-TaskRoot([string]$Name) {
    $task = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if (!$task) { return $null }
    $action = $task.Actions | Select-Object -First 1
    if ($Name -eq $BrokerTask) { return Split-Path (Split-Path $action.Execute -Parent) -Parent }  # <root>\broker\dwmgamma-auto.exe
    return Split-Path $action.WorkingDirectory -Parent                                             # <root>\tray
}

function Test-SamePath([string]$a, [string]$b) {
    return [IO.Path]::GetFullPath($a).TrimEnd('\') -ieq [IO.Path]::GetFullPath($b).TrimEnd('\')
}
