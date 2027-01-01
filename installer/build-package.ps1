# Assembles the release package from a checkout whose broker\*.exe have been built.
# Used by .github/workflows/release.yml; runnable locally too (needs Python 3.12, .NET 10 SDK and internet).
#
#   dist\hdr-gamma22-v<version>\
#     Setup.cmd  README.txt
#     app\       everything that is copied to %ProgramFiles%\hdr-gamma22, including a private
#                Python (runtime\) with the tray's packages and a self-contained Fluent tray menu
#                (tray\flyout\bin\installed\), so users install nothing else.
#   dist\hdr-gamma22-v<version>.zip
param(
    [Parameter(Mandatory)][string]$Version,
    [string]$PythonVersion = '3.12.10',
    [string]$Out = 'dist',
    [string]$FlyoutDir = ''
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$Out = [IO.Path]::GetFullPath((Join-Path $repo $Out))
$name = "hdr-gamma22-v$Version"
$pkg = Join-Path $Out $name
$app = Join-Path $pkg 'app'
if (Test-Path $pkg) { Remove-Item $pkg -Recurse -Force }
New-Item -ItemType Directory -Force $app | Out-Null

function Copy-Into([string]$from, [string]$to) {
    $dest = Join-Path $app $to
    New-Item -ItemType Directory -Force (Split-Path $dest -Parent) | Out-Null
    Copy-Item (Join-Path $repo $from) $dest -Recurse -Force
}

foreach ($exe in 'broker\dwmgamma-auto.exe', 'broker\dwmgamma.exe') {
    if (!(Test-Path (Join-Path $repo $exe))) { throw "$exe is missing: run broker\build.ps1 first" }
}

# --- application files (no sources, tests or build tools: those stay on GitHub)
foreach ($f in 'install.ps1', 'uninstall.ps1', 'README.md', 'LICENSE', 'docs') { Copy-Into $f $f }
foreach ($f in 'dwmgamma-auto.exe', 'dwmgamma.exe', 'config.json', 'install.ps1', 'uninstall.ps1',
               'README.md', 'docs', 'task\dwmgamma-auto.xml', 'test\assets\near_black_steps.bmp') {
    Copy-Into "broker\$f" "broker\$f"
}
Copy-Into 'broker\test\assets\README.md' 'broker\test\assets\README.md'
Copy-Into 'broker\src\LICENSE.dwm_eotf_rs' 'broker\LICENSE.dwm_eotf_rs'
foreach ($f in 'agent.py', 'broker.py', 'flyout_anchor.py', 'flyout_client.py', 'icons.py',
               'resolve.py', 'targets.py', 'tray.py', 'watch.pyw', 'targets.json',
               'requirements.txt', 'task-functions.ps1', 'install.ps1', 'README.md',
               'assets', 'tools') {
    Copy-Into "tray\$f" "tray\$f"
}
foreach ($f in 'common.ps1', 'setup.ps1', 'uninstall-app.ps1') { Copy-Into "installer\$f" "installer\$f" }
Copy-Into 'installer\Uninstall.cmd' 'Uninstall.cmd'
Copy-Item (Join-Path $repo 'installer\Setup.cmd'), (Join-Path $repo 'installer\README.txt') $pkg
[IO.File]::WriteAllText((Join-Path $app 'VERSION'), "$Version`r`n")
Get-ChildItem $app -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force

# --- self-contained WPF Fluent tray menu (no .NET runtime required on the target PC)
$flyoutOut = Join-Path $app 'tray\flyout\bin\installed'
New-Item -ItemType Directory -Force $flyoutOut | Out-Null
if ($FlyoutDir) {
    if (!(Test-Path (Join-Path $FlyoutDir 'HdrFlyout.exe'))) {
        throw "Prebuilt HdrFlyout.exe missing in $FlyoutDir"
    }
    Copy-Item (Join-Path $FlyoutDir '*') $flyoutOut -Recurse -Force
} else {
    $dotnet = (Get-Command dotnet.exe -ErrorAction SilentlyContinue).Source
    if (!$dotnet) { throw 'dotnet.exe not found (.NET 10 SDK is required to package HdrFlyout).' }
    & $dotnet publish (Join-Path $repo 'tray\flyout\HdrFlyout.csproj') `
        -c Release -r win-x64 --self-contained true `
        -p:PublishSingleFile=true -p:EnableCompressionInSingleFile=true `
        -p:DebugType=None -p:DebugSymbols=false `
        -p:RestoreSources=https://api.nuget.org/v3/index.json `
        -o $flyoutOut --nologo --disable-build-servers
    if ($LASTEXITCODE -or !(Test-Path (Join-Path $flyoutOut 'HdrFlyout.exe'))) {
        throw 'dotnet publish failed for tray\flyout\HdrFlyout.csproj'
    }
}
Get-ChildItem $flyoutOut -Filter *.pdb | Remove-Item -Force -ErrorAction SilentlyContinue

# --- private Python: the official embeddable build plus the tray's packages
$cache = Join-Path $Out 'cache'
New-Item -ItemType Directory -Force $cache | Out-Null
$embed = Join-Path $cache "python-$PythonVersion-embed-amd64.zip"
if (!(Test-Path $embed)) {
    $url = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
    Write-Host "Downloading $url"
    Invoke-WebRequest $url -OutFile $embed -UseBasicParsing
}
Write-Host "embeddable Python SHA-256: $((Get-FileHash $embed -Algorithm SHA256).Hash)"
$runtime = Join-Path $app 'runtime'
Expand-Archive $embed $runtime -Force
$tag = ($PythonVersion -split '\.')[0..1] -join ''          # 3.12.10 -> 312
# With a ._pth file Python ignores PYTHONPATH and the script's own folder, so the tray folder
# is listed here; paths are relative to this file.
$pth = "python$tag.zip`r`n.`r`nLib\site-packages`r`n..\tray`r`nimport site`r`n"
[IO.File]::WriteAllText((Join-Path $runtime "python$tag._pth"), $pth)
$site = Join-Path $runtime 'Lib\site-packages'
& python -m pip install --disable-pip-version-check --no-compile --only-binary=:all: `
    --target $site -r (Join-Path $repo 'tray\requirements.txt')
if ($LASTEXITCODE) { throw 'pip install failed' }
Get-ChildItem $site -Directory -Filter bin | Remove-Item -Recurse -Force
& (Join-Path $runtime 'python.exe') -c "import capstone, numpy; print('runtime ok: capstone', capstone.__version__, 'numpy', numpy.__version__)"
if ($LASTEXITCODE) { throw 'the bundled runtime cannot import the tray packages' }

# --- zip (Python's zipfile: forward slashes and UTF-8 names, which every unzip tool reads)
$zip = Join-Path $Out "$name.zip"
if (Test-Path $zip) { Remove-Item $zip }
& python -c "import shutil, sys; shutil.make_archive(sys.argv[1][:-4], 'zip', sys.argv[2], sys.argv[3])" $zip $Out $name
if ($LASTEXITCODE) { throw 'zip failed' }
$hash = (Get-FileHash $zip -Algorithm SHA256).Hash
Set-Content (Join-Path $Out "$name.zip.sha256") "$hash  $name.zip" -Encoding ASCII
Write-Host "$zip  $([math]::Round((Get-Item $zip).Length / 1MB, 1)) MB  SHA-256 $hash"
