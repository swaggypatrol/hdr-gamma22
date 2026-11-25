param([switch]$NoRestart)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$clang = 'C:\Program Files\LLVM\bin\clang.exe'
if (!(Test-Path $clang)) { throw "Missing compiler: $clang" }
$task = Get-ScheduledTask -TaskName dwmgamma-auto -ErrorAction SilentlyContinue
$wasRunning = $task -and $task.State -eq 'Running'
$wasEnabled = $task -and $task.Settings.Enabled
$common = @('-O2','-std=c11','-Wall','-Wextra','-Wno-missing-field-initializers',
    '-D_CRT_SECURE_NO_WARNINGS','src\dwmgamma.c','src\DXBCChecksum.c',
    '-lwtsapi32','-lwinmm','-luser32','-ladvapi32','-lshell32','-lole32','-lbcrypt','-lversion',
    '-Xlinker','/MANIFEST:EMBED','-Xlinker','/MANIFESTINPUT:src\app.manifest')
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

    # Build temporary outputs first; preserve the last working executables on a compiler error.
    & $clang @common -o dwmgamma.new.exe
    if ($LASTEXITCODE) { throw 'Console build failed' }
    & $clang @common -DAUTO_GUI -o dwmgamma-auto.new.exe -Xlinker /SUBSYSTEM:WINDOWS -Xlinker /ENTRY:wmainCRTStartup
    if ($LASTEXITCODE) { throw 'GUI build failed' }
    Move-Item -Force dwmgamma.new.exe dwmgamma.exe
    Move-Item -Force dwmgamma-auto.new.exe dwmgamma-auto.exe
} finally {
    if ($wasEnabled) { Enable-ScheduledTask -TaskName dwmgamma-auto | Out-Null }
    if ($wasRunning -and !$NoRestart) { Start-ScheduledTask -TaskName dwmgamma-auto }
}
Get-Item dwmgamma.exe,dwmgamma-auto.exe | Select-Object Name,Length,LastWriteTime
