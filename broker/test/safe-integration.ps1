# Read-only toward DWM. Temporarily owns the global controller mutex.
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
if (Get-Process dwmgamma-auto -ErrorAction SilentlyContinue) { throw 'Stop deployed controller gracefully before isolated tests.' }
$runtime=Join-Path $PSScriptRoot runtime
New-Item -ItemType Directory -Force $runtime | Out-Null
Copy-Item (Join-Path $root dwmgamma-auto.exe) $runtime -Force
Copy-Item (Join-Path $root config.json) $runtime -Force
$exe=Join-Path $runtime dwmgamma-auto.exe
$statePath=Join-Path $runtime state.json
$logPath=Join-Path $runtime 'logs\dwmgamma-auto.log'
function Start-Case([string[]]$Arguments) {
    Remove-Item $statePath -ErrorAction SilentlyContinue
    $script:process=Start-Process $exe -ArgumentList $Arguments -PassThru
    $until=(Get-Date).AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 250
        if ($script:process.HasExited) { throw "Controller exited: $($script:process.ExitCode)" }
    } while (!(Test-Path $statePath) -and (Get-Date) -lt $until)
    if (!(Test-Path $statePath)) { throw 'No state' }
    Start-Sleep -Seconds 2
    return Get-Content $statePath -Raw | ConvertFrom-Json
}
function Stop-Case {
    $q=Start-Process $exe -ArgumentList quit -PassThru -Wait
    if (!$script:process.WaitForExit(30000)) { throw 'Cooperative quit timeout' }
    if ($script:process.ExitCode) { throw "Controller failed: $($script:process.ExitCode)" }
}
Start-Transcript -Path (Join-Path $PSScriptRoot safe-integration-results.txt) -Force
$before=@(Get-Process dwm | ForEach-Object { "$($_.Id)/$($_.StartTime.Ticks)" })
try {
    $s=Start-Case @('run','--dll',"`"$(Join-Path $PSScriptRoot dwmcore-corrupt.dll)`"")
    $s | Format-List
    if ($s.state -ne 'BLOCKED_UNSUPPORTED' -or $s.kills_in_window -ne 0) { throw 'T10 state mismatch' }
    $duplicate=Start-Process $exe -ArgumentList run -PassThru -Wait
    if ($duplicate.ExitCode -ne 0) { throw 'Duplicate instance did not exit 0' }
    Stop-Case
    'PASS T10: unsupported, no kills; duplicate instance returns zero'
    $s=Start-Case @('run','--simulate-pending-reboot')
    $s | Format-List
    if ($s.state -ne 'BLOCKED_PENDING_REBOOT' -or $s.kills_in_window -ne 0) { throw 'T11 state mismatch' }
    Stop-Case
    'PASS T11: simulated PE identity mismatch, no kills (simulation, not a real update)'
    $s=Start-Case @('run','--observe-only')
    $s | Format-List
    if ($s.state -ne 'ACTIVE' -or $s.actual -ne 'PATCHED' -or $s.kills_in_window -ne 0) { throw 'T1 adoption mismatch' }
    Stop-Case
    'PASS T1: adopted PATCHED pid, zero restarts'
    $after=@(Get-Process dwm | ForEach-Object { "$($_.Id)/$($_.StartTime.Ticks)" })
    if (Compare-Object $before $after) { throw 'DWM changed during read-only tests' }
    'PASS all safe integration cases: DWM PID and creation time unchanged'
    if (Select-String $logPath -Pattern 'restarting DWM') { throw 'Unexpected kill action in logs' }
} finally {
    if ($script:process -and !$script:process.HasExited) {
        Start-Process $exe -ArgumentList quit -Wait
        $null=$script:process.WaitForExit(30000)
    }
    Stop-Transcript
}
