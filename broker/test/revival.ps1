# Kills only an idle supervisor, NOT DWM. Task Scheduler must revive it.
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
Start-Transcript -Path (Join-Path $PSScriptRoot revival-results.txt) -Force
try {
    $s=Get-Content (Join-Path $root state.json) -Raw | ConvertFrom-Json
    # last_action_time is empty for a supervisor that has only adopted a DWM: that one is idle.
    if ($s.state -ne 'ACTIVE' -or $s.actual -ne 'PATCHED' -or ($s.last_action_time -and
        (Get-Date)-[datetime]$s.last_action_time -lt [timespan]::FromSeconds(20))) { throw 'Wait until controller is idle' }
    $before=@(Get-Process dwm | ForEach-Object { "$($_.Id)/$($_.StartTime.Ticks)" })
    $old=Get-Process dwmgamma-auto
    if (@($old).Count -ne 1) { throw 'Expected one controller' }
    "Killing idle controller pid=$($old.Id); DWM is not targeted"
    $start=Get-Date
    Stop-Process -Id $old.Id -Force
    $until=$start.AddMinutes(11)
    do {
        Start-Sleep -Seconds 3
        $new=Get-Process dwmgamma-auto -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -eq (Join-Path $root dwmgamma-auto.exe) }
    } while (!$new -and (Get-Date) -lt $until)
    if (!$new) { throw 'Task did not revive within 11 minutes' }
    Start-Sleep -Seconds 4
    $after=@(Get-Process dwm | ForEach-Object { "$($_.Id)/$($_.StartTime.Ticks)" })
    if (Compare-Object $before $after) { throw 'DWM changed during revival' }
    $s=Get-Content (Join-Path $root state.json) -Raw | ConvertFrom-Json
    if ($s.actual -ne 'PATCHED' -or $s.state -ne 'ACTIVE' -or [datetime]$s.started_at -lt $start -or
        (Get-Date)-[datetime]$s.updated_at -gt [timespan]::FromSeconds(90)) { # unchanged state refreshes every 60 s
        throw 'Revived process did not publish fresh ACTIVE/PATCHED state'
    }
    "PASS T12: old=$($old.Id) new=$($new.Id), revival seconds=$([math]::Round(((Get-Date)-$start).TotalSeconds,1)); no DWM restart"
    $s | Format-List
} finally { Stop-Transcript }
