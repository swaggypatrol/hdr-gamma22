# Shared by the maintenance scripts (install.ps1, uninstall.ps1, tray\install.ps1, the installer).

# A release package carries its own Python in ..\runtime (with capstone and numpy);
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
                & $Python -B -c "import ctypes, sys; u=ctypes.windll.user32; u.FindWindowW.restype=ctypes.c_void_p; h=u.FindWindowW('EdgeGamma22Tray', None); sys.exit(0 if h and u.PostMessageW(ctypes.c_void_p(h), 0x0010, 0, 0) else 1)"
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

function Wait-RunningTray([string]$Python, [string]$MenuExe) {
    # A process or a startup error dialog alone isn't proof of readiness. Check the
    # tray window belongs to the expected process and its own renderer is running.
    $deadline = (Get-Date).AddSeconds(30)
    $lastReady = ''
    do {
        Start-Sleep -Milliseconds 500
        $windowPid = & $Python -B -c "import ctypes; from ctypes import wintypes; u=ctypes.windll.user32; u.FindWindowW.restype=wintypes.HWND; u.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]; h=u.FindWindowW('EdgeGamma22Tray', None); p=wintypes.DWORD(); u.GetWindowThreadProcessId(h,ctypes.byref(p)) if h else None; print(p.value)"
        if ($LASTEXITCODE -ne 0) { throw 'Could not check the tray window.' }
        $now = @(Get-TrayProcess | Where-Object { $_.ProcessId -eq $windowPid -and $_.CommandLine -like "*$PSScriptRoot\tray.py*" })
        $renderer = @(Get-CimInstance Win32_Process -Filter "Name='HdrFlyout.exe'" |
            Where-Object { $_.ParentProcessId -eq $windowPid -and $_.ExecutablePath -eq $MenuExe })
        if ($now.Count -eq 1 -and $renderer.Count -eq 1) {
            $ready = '{0}:{1}' -f $windowPid,$renderer[0].ProcessId
            if ($ready -eq $lastReady) { return $now[0] }
            $lastReady = $ready
        } else {
            $lastReady = ''
        }
    } while ((Get-Date) -lt $deadline)
    throw "The tray or its menu did not start; see $PSScriptRoot\edge-gamma22.log"
}

function Install-TrayCutover([string]$Python, [string]$Task, [string]$BuildDir, [string]$MenuDir,
                            [scriptblock]$RegisterNewTask) {
    # When $BuildDir is given (source checkout), prepare a complete replacement before stopping
    # the running tray so files from different builds never mix. When $BuildDir is empty
    # (release package), $MenuDir already holds the prebuilt self-contained menu.
    $replaceMenu = ![string]::IsNullOrWhiteSpace($BuildDir)
    $binDir = Split-Path -Parent $MenuDir
    $suffix = [Guid]::NewGuid().ToString('N')
    $stage = Join-Path $binDir "install-stage-$suffix"
    $backup = Join-Path $binDir "install-backup-$suffix"
    $files = @('HdrFlyout.exe','HdrFlyout.dll','HdrFlyout.deps.json','HdrFlyout.runtimeconfig.json')
    if ($replaceMenu) {
        if (Test-Path -LiteralPath (Join-Path $BuildDir 'HdrFlyout.pdb') -PathType Leaf) { $files += 'HdrFlyout.pdb' }
        foreach ($file in $files) {
            if (!(Test-Path -LiteralPath (Join-Path $BuildDir $file) -PathType Leaf)) {
                throw "Missing completed menu build: $file. Check the build output and antivirus quarantine."
            }
        }
    } elseif (!(Test-Path -LiteralPath (Join-Path $MenuDir 'HdrFlyout.exe') -PathType Leaf)) {
        throw "Missing prebuilt tray menu: $(Join-Path $MenuDir 'HdrFlyout.exe')."
    }

    $existingTask = Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue
    $wasEnabled = $existingTask -and $existingTask.Settings.Enabled
    $wasRunning = $existingTask -and $existingTask.State -eq 'Running'
    $oldTaskXml = if ($existingTask) { Export-ScheduledTask -TaskName $Task }
    $maintenanceStarted = $oldMoved = $newInstalled = $taskReplaced = $success = $false
    try {
        if ($replaceMenu) {
            New-Item -ItemType Directory -Path $stage | Out-Null
            foreach ($file in $files) {
                $source = Join-Path $BuildDir $file
                $destination = Join-Path $stage $file
                Copy-Item -LiteralPath $source -Destination $destination
                if ((Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath $destination).Hash) {
                    throw "Staging verification failed: $file"
                }
            }
        }
        $maintenanceStarted = $true
        if ($existingTask) { Disable-ScheduledTask -TaskName $Task | Out-Null }
        if (Stop-RunningTray $Python) { Write-Host 'Previous tray stopped.' }

        if ($replaceMenu) {
            if (Test-Path -LiteralPath $MenuDir) {
                Move-Item -LiteralPath $MenuDir -Destination $backup
                $oldMoved = $true
            }
            Move-Item -LiteralPath $stage -Destination $MenuDir
            $newInstalled = $true
        }

        $taskReplaced = $true
        & $RegisterNewTask | Out-Null
        Start-ScheduledTask -TaskName $Task
        $now = Wait-RunningTray $Python (Join-Path $MenuDir 'HdrFlyout.exe')
        $success = $true
        return $now
    } catch {
        $failure = $_
        if ($maintenanceStarted) {
            try {
                if ($taskReplaced) {
                    if (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue) {
                        Disable-ScheduledTask -TaskName $Task | Out-Null
                    }
                    Stop-RunningTray $Python | Out-Null
                }
                if ($newInstalled) { Remove-Item -LiteralPath $MenuDir -Recurse -Force }
                if ($oldMoved) { Move-Item -LiteralPath $backup -Destination $MenuDir }
                if ($taskReplaced) {
                    if ($existingTask) {
                        Register-ScheduledTask -TaskName $Task -Xml $oldTaskXml -Force | Out-Null
                    } elseif (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue) {
                        Unregister-ScheduledTask -TaskName $Task -Confirm:$false
                    }
                }
                if ($existingTask) {
                    if ($wasEnabled) { Enable-ScheduledTask -TaskName $Task | Out-Null }
                    else { Disable-ScheduledTask -TaskName $Task | Out-Null }
                    if ($wasEnabled -and $wasRunning -and (Get-ScheduledTask -TaskName $Task).State -ne 'Running') {
                        Start-ScheduledTask -TaskName $Task
                    }
                }
                Write-Warning 'Installation interrupted. Previous menu files and task restored; source files were not changed.'
            } catch {
                throw "Tray installation failed: $failure. Rollback also failed: $_. Existing backup, if any: $backup"
            }
        }
        throw $failure
    } finally {
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
        if ($success -and (Test-Path -LiteralPath $backup)) {
            Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
