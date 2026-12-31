$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$dir=Join-Path $PSScriptRoot unit-runtime
New-Item -ItemType Directory -Force $dir | Out-Null
Start-Transcript -Path (Join-Path $PSScriptRoot unit-results.txt) -Force
try {
    & 'C:\Program Files\LLVM\bin\clang.exe' -O1 -g -std=c11 -D_CRT_SECURE_NO_WARNINGS `
        (Join-Path $PSScriptRoot unit.c) (Join-Path $root src\DXBCChecksum.c) `
        -o (Join-Path $dir unit.exe) -lwtsapi32 -lwinmm -luser32 -ladvapi32 -lshell32 -lbcrypt -lversion -lole32 -ldwmapi
    if ($LASTEXITCODE) { throw 'Unit build failed' }
    $output=@(& (Join-Path $dir unit.exe) 2>&1)
    $code=$LASTEXITCODE
    $output | ForEach-Object { Write-Host $_ }
    if ($code) { throw 'Unit test failed' }
} finally { Stop-Transcript }
