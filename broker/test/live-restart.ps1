# RESTARTS THE CURRENT SESSION'S DWM ONCE. Announce before invoking this test.
param([switch]$UserNotified)
$ErrorActionPreference='Stop'
if (!$UserNotified) { throw 'Tell the user about the screen blink, then supply -UserNotified.' }
$root=Split-Path $PSScriptRoot -Parent
$exe=Join-Path $root dwmgamma.exe
Start-Transcript -Path (Join-Path $PSScriptRoot live-restart-results.txt) -Force
try {
    $probe=@(& $exe probe); $probe
    if (($probe -join ' ') -notmatch 'desktop unlocked=1 default_input=1 .*remote=0 .*user_state=5 fullscreen=0 ') {
        throw 'Unsafe session/user/fullscreen state; test deferred (no DWM action).'
    }
    $pre=@(& $exe status); $pre
    if ($LASTEXITCODE -or ($pre -join ' ') -notmatch 'PATCHED \(matches') { throw 'DWM must start PATCHED' }
    $session=(Get-Process -Id $PID).SessionId
    $old=@(Get-Process dwm | Where-Object SessionId -eq $session)
    if ($old.Count -ne 1) { throw 'Ambiguous DWM target' }
    $state=Get-Content (Join-Path $root state.json) -Raw | ConvertFrom-Json
    if ($state.state -ne 'ACTIVE' -or $state.actual -ne 'PATCHED') { throw 'Controller is not ACTIVE/PATCHED' }
    $beforeKills=$state.kills_in_window
    $stamp=Get-Date
    Write-Host "Simulate external DWM exit; terminating ONLY session $session PID $($old[0].Id)"
    Stop-Process -Id $old[0].Id -Force
    $seen=New-Object 'Collections.Generic.HashSet[int]'
    $until=(Get-Date).AddSeconds(20)
    do {
        Get-Process dwm -ErrorAction SilentlyContinue | Where-Object SessionId -eq $session |
            ForEach-Object { $null=$seen.Add($_.Id) }
        Start-Sleep -Milliseconds 100
    } while ((Get-Date) -lt $until)
    $post=@(& $exe status); $post
    $s=Get-Content (Join-Path $root state.json) -Raw | ConvertFrom-Json
    $s | Format-List
    if (($post -join ' ') -notmatch 'PATCHED \(matches') { throw 'Early capture did not produce PATCHED' }
    # Get-Process can briefly enumerate the just-terminated old PID. Count replacements, not that stale entry.
    $replacements=@($seen | Where-Object { $_ -ne $old[0].Id })
    if ($replacements.Count -ne 1 -or $replacements[0] -ne $s.dwm_pid) {
        throw "Unexpected replacement PIDs: $($seen -join ',')"
    }
    if ($s.kills_in_window -ne $beforeKills) { throw 'Supervisor performed an extra kill' }
    $log=Get-Content (Join-Path $root 'logs\dwmgamma-auto.log')
    $expected="re-patched pid $($s.dwm_pid) (early,"
    if (!($log | Where-Object { $_.Contains($expected) })) { throw 'Missing early-capture evidence' }
    "PASS T3: old=$($old[0].Id) new=$($s.dwm_pid), exactly one observed replacement, auto kill budget unchanged."
} finally { Stop-Transcript }
