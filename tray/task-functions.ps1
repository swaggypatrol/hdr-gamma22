# Shared by the maintenance scripts (install.ps1, uninstall.ps1, tray\install.ps1, the installer).

# A release package carries its own Python in ..\runtime (with capstone, numpy and pillow);
# a source checkout uses the python.exe on PATH, with tray\requirements.txt installed into it.
function Get-TrayPython {
    $bundled = Join-Path (Split-Path $PSScriptRoot -Parent) 'runtime\python.exe'
    if (Test-Path $bundled) { return $bundled }
    $onPath = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
    if (!$onPath) { throw 'python.exe not found: no runtime\ folder and none on PATH (Python 3.12 is required for the tray).' }
    return $onPath
}

function Get-TrayProcess {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -like "*$PSScriptRoot\tray.py*" -or
                       $_.CommandLine -like "*$PSScriptRoot\watch.pyw*" }
}

function Stop-RunningTray([string]$Python) {
    # Keep a watcher between attempts from launching another tray. A launch already in
    # progress is covered by waiting for both processes, including the old single-process task.
    $guard = [Threading.EventWaitHandle]::new($false, 'ManualReset', 'Local\HdrGamma22TrayMaintenance')
    try {
        $running = @(Get-TrayProcess)
        $wasRunning = $running.Count -gt 0
        $deadline = (Get-Date).AddSeconds(130)
        $closing = @()
        while ($running.Count) {
            $trays = @($running | Where-Object { $_.CommandLine -like "*$PSScriptRoot\tray.py*" })
            if ($trays | Where-Object { $closing -notcontains $_.ProcessId }) {
                & $Python -c "import ctypes, sys; u=ctypes.windll.user32; u.FindWindowW.restype=ctypes.c_void_p; h=u.FindWindowW('EdgeGamma22Tray', None); sys.exit(0 if h and u.PostMessageW(ctypes.c_void_p(h), 0x0010, 0, 0) else 1)"
                if ($LASTEXITCODE -ne 0) {
                    throw 'Running tray window is not accessible from this desktop/session; use a desktop administrator PowerShell.'
                }
                $closing = @($trays.ProcessId)
            }
            if ((Get-Date) -ge $deadline) { throw 'The tray or its watcher did not exit; refusing to continue.' }
            Start-Sleep -Milliseconds 250
            $running = @(Get-TrayProcess)
        }
        return $wasRunning
    } finally {
        $guard.Dispose()
    }
}
