$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$dir=Join-Path $PSScriptRoot nonadmin-runtime
New-Item -ItemType Directory -Force $dir | Out-Null
Copy-Item (Join-Path $root dwmgamma-auto.exe) (Join-Path $dir dwmgamma-nonadmin.exe) -Force
Remove-Item (Join-Path $dir 'logs\dwmgamma-auto.log') -ErrorAction SilentlyContinue
Start-Transcript -Path (Join-Path $PSScriptRoot nonadmin-results.txt) -Force
try {
    & 'C:\Program Files\LLVM\bin\clang.exe' -O2 -D_CRT_SECURE_NO_WARNINGS `
        (Join-Path $PSScriptRoot nonadmin.c) -o (Join-Path $dir nonadmin.exe) -ladvapi32 -luser32
    if ($LASTEXITCODE) { throw 'Nonadmin helper build failed' }
    $before=@(Get-Process dwm | ForEach-Object Id)
    $output=@(& (Join-Path $dir nonadmin.exe) (Join-Path $dir dwmgamma-nonadmin.exe) 2>&1)
    $code=$LASTEXITCODE
    $output | ForEach-Object { Write-Host $_ }
    if ($code) { throw 'Nonadmin child did not fail as expected (or controller already running)' }
    $log=Get-Content (Join-Path $dir 'logs\dwmgamma-auto.log')
    if (!($log -match 'not_admin')) { throw 'Missing not_admin diagnostic' }
    $log
    $after=@(Get-Process dwm | ForEach-Object Id)
    if (Compare-Object $before $after) { throw 'DWM changed unexpectedly' }
    'PASS T0.6: real restricted medium token rejected before patch engine, error reported, exit=1, no DWM change'
} finally { Stop-Transcript }
