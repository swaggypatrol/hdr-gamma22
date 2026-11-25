# Resume observation of the existing 2026-11-01 test. No additional process is killed.
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
Start-Transcript -Path (Join-Path $PSScriptRoot revival-reviewed-results.txt) -Force
try {
    $killTime=[datetime]'2026-11-01T09:03:45'
    $until=$killTime.AddMinutes(11)
    do {
        $new=Get-Process dwmgamma-auto -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -eq (Join-Path $root dwmgamma-auto.exe) }
        if (!$new) { Start-Sleep -Seconds 2 }
    } while (!$new -and (Get-Date) -lt $until)
    if (!$new) { throw 'No real deployed controller revived' }
    Start-Sleep -Seconds 3
    $s=Get-Content (Join-Path $root state.json) -Raw | ConvertFrom-Json
    $s | Format-List
    if ($s.actual -ne 'PATCHED' -or $s.state -ne 'ACTIVE' -or $s.dwm_pid -ne 23236 -or
        $s.kills_in_window -ne 0 -or [datetime]$s.started_at -lt $killTime -or
        (Get-Date)-[datetime]$s.updated_at -gt [timespan]::FromSeconds(90)) { # unchanged state refreshes every 60 s
        throw 'Fresh deployed state not confirmed'
    }
    $seconds=($new.StartTime-$killTime).TotalSeconds
    if ($seconds -gt 600) { throw 'Revival exceeded 10 minutes' }
    "PASS T12 verified: deployed pid=$($new.Id), start=$($new.StartTime.ToString('s')), about $seconds seconds after kill; DWM pid23236 unchanged, kills=0."
    'Initial observer erroneously counted the isolated nonadmin test process and stale state; that first result is invalid, preserved for audit.'
    Get-ScheduledTaskInfo -TaskName dwmgamma-auto | Format-List LastRunTime,LastTaskResult,NextRunTime
} finally { Stop-Transcript }
