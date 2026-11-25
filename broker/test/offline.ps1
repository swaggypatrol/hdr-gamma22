# Does not restart or write to DWM. Test binaries/data stay under the project.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$exe = Join-Path $root dwmgamma.exe
$referencePath = Join-Path $PSScriptRoot 'baseline\original-reference.json'
$reference = Get-Content -LiteralPath $referencePath -Raw | ConvertFrom-Json
$sameDll = (Get-FileHash "$env:windir\System32\dwmcore.dll" -Algorithm SHA256).Hash -eq $reference.dwmcore_sha256
Start-Transcript -Path (Join-Path $PSScriptRoot 'offline-results.txt') -Force
try {
    $new = & $exe check -v
    if ($LASTEXITCODE) { throw 'New check failed' }
    if ($sameDll) {
        if (Compare-Object @($reference.check_verbose) $new) { throw 'T0.1: check -v differs from recorded original' }
        'PASS T0.1: check -v lines match original reference captured before legacy removal'
    } else {
        'SKIP original-build comparison: dwmcore SHA-256 differs from captured baseline; live plan check succeeded'
    }
    $new
    $candidates = @(& $exe candidates)
    $candidates
    $entries = @($candidates | Where-Object { $_ -match '^candidate ' })
    $listed = @($entries | Where-Object { $_ -match 'whitelisted=1$' })
    if ($listed.Count -ne 4) {
        throw 'T0.2 candidate count/whitelist mismatch'
    }
    $newAny = @(& $exe check --any)
    $newAny
    if ($LASTEXITCODE) { throw 'any check failed' }
    if ($sameDll -and (Compare-Object @($reference.check_any) $newAny)) { throw 'any mode differs from captured original' }
    "PASS T0.2 with guide correction: $($entries.Count) candidates, four whitelisted"
    if ($sameDll) { 'PASS any output matches captured original reference' }
    $bytes = [IO.File]::ReadAllBytes("$env:windir\System32\dwmcore.dll")
    $nt = [BitConverter]::ToInt32($bytes,0x3c)
    $sections = [BitConverter]::ToUInt16($bytes,$nt+6)
    $sec = $nt+24+[BitConverter]::ToUInt16($bytes,$nt+20)
    $raw = $null; $va = $null
    for ($i=0;$i -lt $sections;$i++) {
        $off=$sec+40*$i
        if ([Text.Encoding]::ASCII.GetString($bytes,$off,6) -eq '.rdata') {
            $va=[BitConverter]::ToUInt32($bytes,$off+12)
            $raw=[BitConverter]::ToUInt32($bytes,$off+20)
        }
    }
    if ($null -eq $raw) { throw 'No rdata' }
    foreach ($line in $listed) {
        if ($line -notmatch 'rva=0x([0-9a-f]+)') { throw 'Missing RVA' }
        $rva=[Convert]::ToUInt32($Matches[1],16)
        [Array]::Clear($bytes,($rva-$va+$raw+4),16)
    }
    $broken=Join-Path $PSScriptRoot 'dwmcore-corrupt.dll'
    [IO.File]::WriteAllBytes($broken,$bytes)
    & $exe check --dll $broken
    if ($LASTEXITCODE -ne 1) { throw 'T0.3 check should return 1' }
    $bad=@(& $exe candidates --dll $broken)
    $bad
    if (@($bad | Where-Object { $_ -match 'whitelisted=1$' }).Count) { throw 'T0.3 corrupted functions still listed' }
    'PASS T0.3'
    $p=Start-Process "$env:windir\System32\ping.exe" -ArgumentList '-t 127.0.0.1' -WindowStyle Hidden -PassThru
    try {
        Start-Sleep -Milliseconds 300
        $w=@(& $exe _test-watchdog $p.Id)
        $w
        if ($LASTEXITCODE -or $w -notcontains 'OK: watchdog resumed it') { throw 'Watchdog test failed' }
        $crash=@(& $exe _test-crash $p.Id)
        $crash
        if (($crash -join "`n") -notmatch 'force-resumed \(crash\)') { throw 'Crash handler did not resume target' }
        Start-Sleep -Milliseconds 300
        $reasons=@((Get-Process -Id $p.Id).Threads | ForEach-Object { "$($_.ThreadState)/$($_.WaitReason)" })
        "target thread states after crash: $($reasons -join ', ')"
        if ($reasons -match '/Suspended') { throw 'Harmless target remains suspended' }
        'PASS T0.4 (crash intentionally has nonzero exit; crash handler, not watchdog, resumes it)'
    } finally { Stop-Process -Id $p.Id -ErrorAction SilentlyContinue }
    & $exe probe
    & $exe status
    'Historical original file hashes (recorded before removal, not files retained on disk):'
    $reference.original_files | Format-Table name,sha256 -AutoSize
} finally { Stop-Transcript }
