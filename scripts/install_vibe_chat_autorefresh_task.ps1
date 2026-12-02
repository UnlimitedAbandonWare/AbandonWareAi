#Requires -Version 5.1
<#
.SYNOPSIS
  Install / confirm / uninstall the 'AWX-Chat-Source-Refresh' scheduled task.

.DESCRIPTION
  Registers a per-user (Interactive logon, RunLevel Limited) Task Scheduler
  entry that ticks the chat auto-refresh worker once per minute:

      pythonw.exe -B <root>\scripts\vibe_chat_autorefresh.py tick

  Install order is always baseline first, registration second:

      python.exe -B <root>\scripts\vibe_chat_autorefresh.py initialize --target <dev|main>

  initialize is idempotent: an existing baseline for the same target reports
  ALREADY_INITIALIZED and is never reset. -Target selects which managed
  runtime the worker refreshes; the choice is persisted in the worker state
  file (var\chat-vibe-refresh\automatic\state.json), not in the task action.

  If a task named AWX-Chat-Source-Refresh already exists with the expected
  action and principal it is confirmed in place - no re-register, baseline
  kept. An existing task with the same name but a different identity is
  foreign and left untouched (exit 3). Independent tasks such as
  AWX-G2-Main-Recovery and AWX-G2-Main-Daily-Refresh are never touched.

  -WhatIf prints the plan without changing anything. -Uninstall removes the
  task (worker baseline state is kept).
#>
[CmdletBinding()]
param(
    [switch]$Uninstall,
    [switch]$WhatIf,
    [ValidateSet('dev', 'main')]
    [string]$Target = 'dev',
    [string]$Root = ''
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$TaskName = 'AWX-Chat-Source-Refresh'
$TaskDir = '\'

if ([string]::IsNullOrWhiteSpace($Root)) {
    $scriptDir = $PSScriptRoot
    if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $Root = Split-Path -Parent $scriptDir
}
$rootPath = [IO.Path]::GetFullPath($Root).TrimEnd('\')
$worker = Join-Path $rootPath 'scripts\vibe_chat_autorefresh.py'
if (-not (Test-Path -LiteralPath $worker)) { Write-Error "worker not found: $worker"; exit 2 }

function Resolve-OnPathOrSibling([string]$Name, [string]$SiblingOf) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    if ($SiblingOf) {
        $candidate = Join-Path (Split-Path -Parent $SiblingOf) $Name
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return $null
}

$python = Resolve-OnPathOrSibling 'python.exe' $null
if (-not $python) { Write-Error 'python.exe not found on PATH'; exit 2 }
$pythonw = Resolve-OnPathOrSibling 'pythonw.exe' $python
if (-not $pythonw) { Write-Error "pythonw.exe not found on PATH or next to $python"; exit 2 }
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$userId = $identity.Name

$actionArg = '-B "{0}" tick' -f $worker
$existing = Get-ScheduledTask -TaskPath $TaskDir -TaskName $TaskName -ErrorAction SilentlyContinue

function ConvertTo-CanonicalPath([string]$Value) {
    if ($null -eq $Value) { return '' }
    return $Value.Trim().Trim('"').Replace('/', '\').TrimEnd('\').ToLowerInvariant()
}
function ConvertTo-CanonicalText([string]$Value) {
    if ($null -eq $Value) { return '' }
    return ($Value -replace '\s+', ' ').Trim().Replace('/', '\').ToLowerInvariant()
}
function Test-ExpectedTask($Task) {
    $actions = @($Task.Actions)
    if ($actions.Count -ne 1 -or $null -eq $actions[0]) { return $false }
    $a = $actions[0]
    if ((ConvertTo-CanonicalPath $a.Execute) -ne (ConvertTo-CanonicalPath $pythonw)) { return $false }
    if ((ConvertTo-CanonicalText $a.Arguments) -ne (ConvertTo-CanonicalText $actionArg)) { return $false }
    if ((ConvertTo-CanonicalPath $a.WorkingDirectory) -ne (ConvertTo-CanonicalPath $rootPath)) { return $false }
    if ($Task.Principal.RunLevel -ine 'Limited') { return $false }
    if ($Task.Principal.LogonType -ine 'Interactive') { return $false }
    try {
        $principal = [string]$Task.Principal.UserId
        $sid = if ($principal -match '^S-1-') {
            [System.Security.Principal.SecurityIdentifier]::new($principal)
        } else {
            [System.Security.Principal.NTAccount]::new($principal).Translate([System.Security.Principal.SecurityIdentifier])
        }
        return $sid.Value -eq $identity.User.Value
    } catch {
        return $false
    }
}

if ($Uninstall) {
    if (-not $existing) { Write-Output "NOT_INSTALLED $TaskName"; exit 0 }
    if (-not (Test-ExpectedTask $existing)) {
        [Console]::Error.WriteLine("unexpected existing task identity at $TaskDir$TaskName; refusing to remove")
        exit 3
    }
    if ($WhatIf) { Write-Output "WHATIF uninstall $TaskDir$TaskName (baseline state kept)"; exit 0 }
    Unregister-ScheduledTask -TaskName $TaskName -TaskPath $TaskDir -Confirm:$false
    Write-Output "UNINSTALLED $TaskName"; exit 0
}

if ($WhatIf) {
    Write-Output 'WHATIF: no changes made'
    Write-Output "TaskName : $TaskDir$TaskName"
    Write-Output "Principal: $userId (LogonType Interactive, RunLevel Limited)"
    Write-Output 'Trigger  : -Once + RepetitionInterval PT1M, StartWhenAvailable'
    Write-Output 'Settings : MultipleInstances=IgnoreNew, ExecutionTimeLimit=PT45M'
    Write-Output "Action   : `"$pythonw`" $actionArg"
    Write-Output "WorkDir  : $rootPath"
    Write-Output "Baseline : `"$python`" -B `"$worker`" initialize --target $Target"
    if ($existing) {
        if (Test-ExpectedTask $existing) { Write-Output 'Existing : matching task present -> would CONFIRM only' }
        else { Write-Output 'Existing : foreign identity -> would REFUSE to overwrite (exit 3)' }
    } else {
        Write-Output 'Existing : none -> would initialize baseline then register'
    }
    exit 0
}

if ($existing -and -not (Test-ExpectedTask $existing)) {
    Write-Error "unexpected existing task identity at $TaskDir$TaskName; refusing to overwrite"
    exit 3
}

# Baseline first: idempotent, keeps an existing same-target baseline untouched.
Push-Location -LiteralPath $rootPath
try {
    $initOut = & $python -B $worker initialize --target $Target 2>&1
    $initExit = $LASTEXITCODE
} finally {
    Pop-Location
}
$initOut | ForEach-Object { Write-Output $_ }
if ($initExit -ne 0) { Write-Error "initialize failed (exit $initExit)"; exit $initExit }

if ($existing) {
    Write-Output "CONFIRMED $TaskName already matches expected identity; baseline verified, task untouched"
    exit 0
}

$action = New-ScheduledTaskAction -Execute $pythonw -Argument $actionArg -WorkingDirectory $rootPath
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 45) -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskPath $TaskDir -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal `
    -Description 'demo-1 chat auto-refresh worker (scripts\vibe_chat_autorefresh.py tick, 1-minute)' | Out-Null

$check = Get-ScheduledTask -TaskPath $TaskDir -TaskName $TaskName -ErrorAction Stop
if (-not (Test-ExpectedTask $check)) { Write-Error 'registered task failed identity readback'; exit 1 }
$rep = ($check.Triggers | Where-Object { $_.Repetition -and $_.Repetition.Interval }).Repetition.Interval | Select-Object -First 1
Write-Output ("INSTALLED {0} state={1} rep={2} limit={3} runlevel={4}" -f `
    $TaskName, $check.State, $rep, $check.Settings.ExecutionTimeLimit, $check.Principal.RunLevel)
exit 0
