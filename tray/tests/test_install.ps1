# Transaction regression tests: every scheduled-task/process operation is a stub.
# Only disposable fixture files are touched.
$ErrorActionPreference = 'Stop'
. "$(Split-Path -Parent $PSScriptRoot)\task-functions.ps1"

$taskName = 'HdrGamma22-Install-Unit-Only'
$root = Join-Path ([IO.Path]::GetTempPath()) ('hdr-install-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $root | Out-Null

function Assert-That([bool]$Condition, [string]$Message) {
    if (!$Condition) { throw $Message }
}
function Assert-MockTask([string]$Name) {
    Assert-That ($Name -eq $taskName) "Unexpected task: $Name"
}
function Get-ScheduledTask {
    [CmdletBinding()] param([string]$TaskName)
    Assert-MockTask $TaskName
    if ($script:present) {
        [pscustomobject]@{
            State = $(if ($script:running) { 'Running' } else { 'Ready' })
            Settings = [pscustomobject]@{ Enabled = $script:enabled }
        }
    }
}
function Export-ScheduledTask([string]$TaskName) {
    Assert-MockTask $TaskName
    return $script:definition
}
function Disable-ScheduledTask([string]$TaskName) {
    Assert-MockTask $TaskName
    $script:enabled = $false
}
function Enable-ScheduledTask([string]$TaskName) {
    Assert-MockTask $TaskName
    $script:enabled = $true
}
function Register-ScheduledTask([string]$TaskName, [string]$Xml, [switch]$Force) {
    Assert-MockTask $TaskName
    $script:present = $true
    $script:definition = $Xml
    $script:enabled = $true
    $script:running = $false
}
function Unregister-ScheduledTask([string]$TaskName, [switch]$Confirm) {
    Assert-MockTask $TaskName
    $script:present = $false
    $script:enabled = $false
    $script:running = $false
}
function Start-ScheduledTask([string]$TaskName) {
    Assert-MockTask $TaskName
    Assert-That ($script:present -and $script:enabled) 'Started an absent or disabled task'
    $script:running = $true
    $script:starts += "$script:definition/$([IO.File]::ReadAllText((Join-Path $script:menuDir 'HdrFlyout.exe')))"
}
function Stop-RunningTray([string]$Python) {
    Assert-That ($Python -eq 'mock-python') 'Unexpected Python'
    $script:stops++
    $wasRunning = $script:running
    $script:running = $false
    return $wasRunning
}
function Wait-RunningTray([string]$Python, [string]$MenuExe) {
    Assert-That ($Python -eq 'mock-python') 'Unexpected Python'
    Assert-That ($MenuExe -eq (Join-Path $script:menuDir 'HdrFlyout.exe')) 'Unexpected menu executable'
    if ($script:failReady) { throw 'simulated readiness failure' }
    return [pscustomobject]@{ ProcessId = 123 }
}

function New-Fixture([string]$Name, [bool]$Present = $true, [bool]$Enabled = $true, [bool]$Running = $true) {
    $script:caseDir = Join-Path $root $Name
    $script:buildDir = Join-Path $script:caseDir 'Release'
    $script:menuDir = Join-Path $script:caseDir 'installed'
    New-Item -ItemType Directory -Path $script:buildDir -Force | Out-Null
    foreach ($file in @('HdrFlyout.exe','HdrFlyout.dll','HdrFlyout.deps.json','HdrFlyout.runtimeconfig.json')) {
        [IO.File]::WriteAllText((Join-Path $script:buildDir $file), 'new')
    }
    [IO.File]::WriteAllText((Join-Path $script:buildDir 'HdrFlyout.stale.dll'), 'unexpected')
    if ($Present) {
        New-Item -ItemType Directory -Path $script:menuDir | Out-Null
        [IO.File]::WriteAllText((Join-Path $script:menuDir 'HdrFlyout.exe'), 'old')
        [IO.File]::WriteAllText((Join-Path $script:menuDir 'obsolete.txt'), 'old')
    }
    $script:present = $Present
    $script:enabled = $Enabled
    $script:running = $Running
    $script:definition = 'old'
    $script:starts = @()
    $script:stops = 0
    $script:failReady = $false
}
function Invoke-Cutover {
    Install-TrayCutover 'mock-python' $taskName $script:buildDir $script:menuDir {
        Register-ScheduledTask -TaskName $taskName -Xml 'new' -Force
    }
}
function Expect-Failure([string]$Reason) {
    $caught = $null
    try { Invoke-Cutover | Out-Null } catch { $caught = $_ }
    Assert-That ($caught -and $caught.ToString().Contains($Reason)) "Expected $Reason; got $caught"
}
function Assert-NoStaging {
    Assert-That (@(Get-ChildItem -LiteralPath $script:caseDir -Directory -Filter 'install-*').Count -eq 0) 'Left staging or backup directories'
}

try {
    New-Fixture 'success'
    $result = Invoke-Cutover
    Assert-That ($result.ProcessId -eq 123 -and $script:running -and $script:enabled) 'New tray not running'
    Assert-That (($script:starts -join ',') -eq 'new/new') 'Started before installing the complete new build'
    Assert-That (!(Test-Path (Join-Path $script:menuDir 'obsolete.txt'))) 'Old file survived cutover'
    Assert-That (!(Test-Path (Join-Path $script:menuDir 'HdrFlyout.stale.dll'))) 'Stale build file was installed'
    Assert-NoStaging

    New-Fixture 'readiness-failure'
    $script:failReady = $true
    Expect-Failure 'simulated readiness failure'
    Assert-That ($script:definition -eq 'old' -and $script:running -and $script:enabled) 'Old running task not restored'
    Assert-That (($script:starts -join ',') -eq 'new/new,old/old') 'Restarted prior task before restoring its files'
    Assert-That (Test-Path (Join-Path $script:menuDir 'obsolete.txt')) 'Old directory not restored'
    Assert-NoStaging

    New-Fixture 'disabled-task' $true $false $false
    $script:failReady = $true
    Expect-Failure 'simulated readiness failure'
    Assert-That ($script:definition -eq 'old' -and !$script:running -and !$script:enabled) 'Previously disabled task was restarted'
    Assert-That (($script:starts -join ',') -eq 'new/new') 'Unexpected restart of the disabled task'
    Assert-NoStaging

    New-Fixture 'missing-artifact'
    Remove-Item -LiteralPath (Join-Path $script:buildDir 'HdrFlyout.dll')
    Expect-Failure 'Missing completed menu build'
    Assert-That ($script:stops -eq 0 -and $script:starts.Count -eq 0 -and $script:running) 'Incomplete build touched running task'
    Assert-NoStaging

    New-Fixture 'new-install-failure' $false $false $false
    $script:failReady = $true
    Expect-Failure 'simulated readiness failure'
    Assert-That (!$script:present -and !$script:running -and !(Test-Path $script:menuDir)) 'Failed first install left a task or files'
    Assert-NoStaging

    New-Fixture 'prebuilt-success'
    $script:buildDir = ''
    $result = Invoke-Cutover
    Assert-That ($result.ProcessId -eq 123 -and $script:running -and $script:enabled) 'Prebuilt tray not running'
    Assert-That (($script:starts -join ',') -eq 'new/old') 'Prebuilt install unexpectedly replaced menu files'
    Assert-That (Test-Path (Join-Path $script:menuDir 'obsolete.txt')) 'Prebuilt install unexpectedly modified menu directory'
    Assert-NoStaging

    New-Fixture 'prebuilt-readiness-failure'
    $script:buildDir = ''
    $script:failReady = $true
    Expect-Failure 'simulated readiness failure'
    Assert-That ($script:definition -eq 'old' -and $script:running -and $script:enabled) 'Prebuilt rollback did not restore prior task'
    Assert-That (Test-Path (Join-Path $script:menuDir 'HdrFlyout.exe')) 'Prebuilt rollback removed menu files'
    Assert-NoStaging

    '7 installation transaction tests passed (mock tasks, temporary files).'
} finally {
    Remove-Item -LiteralPath $root -Recurse -Force
}
