param([switch]$NoRestart, [switch]$BuildOnly)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$clang = 'C:\Program Files\LLVM\bin\clang.exe'
if (!(Test-Path $clang)) { throw "Missing compiler: $clang" }
$common = @('-O2','-std=c11','-Wall','-Wextra','-Wno-missing-field-initializers',
    '-D_CRT_SECURE_NO_WARNINGS','src\dwmgamma.c','src\DXBCChecksum.c',
    '-lwtsapi32','-lwinmm','-luser32','-ladvapi32','-lshell32','-lole32','-lbcrypt','-lversion','-ldwmapi',
    '-Xlinker','/MANIFEST:EMBED','-Xlinker','/MANIFESTINPUT:src\app.manifest')

# Compile first into distinct files. A compiler error must not stop the working broker.
# A missing output after a successful compiler exit is also a failure (e.g. quarantine).
foreach ($file in @('dwmgamma.new.exe','dwmgamma-auto.new.exe')) {
    if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force }
}
& $clang @common -o dwmgamma.new.exe
if ($LASTEXITCODE -or !(Test-Path -LiteralPath 'dwmgamma.new.exe')) { throw 'Console build failed or output is missing' }
& $clang @common -DAUTO_GUI -o dwmgamma-auto.new.exe -Xlinker /SUBSYSTEM:WINDOWS -Xlinker /ENTRY:wmainCRTStartup
if ($LASTEXITCODE -or !(Test-Path -LiteralPath 'dwmgamma-auto.new.exe')) { throw 'GUI build failed or output is missing' }
if ($BuildOnly) {
    Get-Item dwmgamma.new.exe,dwmgamma-auto.new.exe | Select-Object Name,Length,LastWriteTime
    return
}

$task = Get-ScheduledTask -TaskName dwmgamma-auto -ErrorAction SilentlyContinue
$wasRunning = $task -and $task.State -eq 'Running'
$wasEnabled = $task -and $task.Settings.Enabled
try {
    if ($task) { Disable-ScheduledTask -TaskName dwmgamma-auto | Out-Null }
    # Cooperative shutdown first. Never terminate a patching process while it may hold DWM suspended.
    $p = Get-Process dwmgamma-auto -ErrorAction SilentlyContinue
    if ($p) {
        $q=Start-Process "$PSScriptRoot\dwmgamma-auto.exe" -ArgumentList quit -Wait -PassThru
        if ($q.ExitCode) { throw 'Could not request graceful shutdown' }
    }
    foreach ($process in $p) {
        if (!$process.WaitForExit(30000)) { throw 'Controller did not exit. Refusing forced termination/rebuild.' }
    }

    Move-Item -Force dwmgamma.new.exe dwmgamma.exe
    Move-Item -Force dwmgamma-auto.new.exe dwmgamma-auto.exe
} finally {
    if ($wasEnabled) { Enable-ScheduledTask -TaskName dwmgamma-auto | Out-Null }
    if ($wasRunning -and !$NoRestart) { Start-ScheduledTask -TaskName dwmgamma-auto }
}
Get-Item dwmgamma.exe,dwmgamma-auto.exe | Select-Object Name,Length,LastWriteTime
