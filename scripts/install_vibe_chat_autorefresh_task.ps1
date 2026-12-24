#Requires -Version 5.1
<#
.SYNOPSIS
  Install, confirm, or uninstall the DEV or private PREVIEW refresh task.

.DESCRIPTION
  Registers a per-user (Interactive logon, RunLevel Limited) Task Scheduler
  entry that ticks the selected refresh worker once per minute:

      pythonw.exe -B <root>\scripts\vibe_chat_autorefresh.py tick

  DEV initializes its independent baseline before task registration:

      python.exe -B <root>\scripts\vibe_chat_autorefresh.py initialize-dev

  PREVIEW uses AWX-Preview-Refresh and preview_runtime.py. Its worker manages
  the configured KST windows and checks for an owner refresh request.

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
    [ValidateSet('dev', 'preview')]
    [string]$Target = 'dev',
    [string]$Root = ''
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$TaskName = if ($Target -eq 'preview') { 'AWX-Preview-Refresh' } else { 'AWX-Chat-Source-Refresh' }
$TaskDir = '\'

if ([string]::IsNullOrWhiteSpace($Root)) {
    $scriptDir = $PSScriptRoot
    if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $Root = Split-Path -Parent $scriptDir
}
$rootPath = [IO.Path]::GetFullPath($Root).TrimEnd('\')
$workerName = if ($Target -eq 'preview') { 'preview_runtime.py' } else { 'vibe_chat_autorefresh.py' }
$worker = Join-Path $rootPath ('scripts\' + $workerName)
$initAction = if ($Target -eq 'preview') { 'status' } else { 'initialize-dev' }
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
if ($Target -eq 'dev') {
    try {
        $existing = Get-ScheduledTask -TaskPath $TaskDir -TaskName $TaskName -ErrorAction Stop
    } catch {
        if ($_.FullyQualifiedErrorId -notmatch '^CmdletizationQuery_NotFound(?:_TaskName)?,Get-ScheduledTask$') {
            throw 'LOOKUP_FAILED: chat refresh task identity unavailable'
        }
        $existing = $null
    }
} else {
    $existing = Get-ScheduledTask -TaskPath $TaskDir -TaskName $TaskName -ErrorAction SilentlyContinue
}

function ConvertTo-CanonicalPath([string]$Value) {
    if ($null -eq $Value) { return '' }
    return $Value.Trim().Trim('"').Replace('/', '\').TrimEnd('\').ToLowerInvariant()
}
function ConvertTo-CanonicalText([string]$Value) {
    if ($null -eq $Value) { return '' }
    return ($Value -replace '\s+', ' ').Trim().Replace('/', '\').ToLowerInvariant()
}
function Test-WindowlessChatAction($Task, $Action) {
    if ($Target -ne 'dev' -or $Task.TaskPath -ne '\' -or $Task.TaskName -ne $TaskName) { return $false }
    $venv = Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent\venv'
    $child = Join-Path $venv 'Scripts\pythonw.exe'
    $entry = Join-Path $rootPath 'scripts\windowless_task.py'
    $expected = '-I -S -B "{0}" "{1}" {2}' -f $entry, $child, $actionArg
    if ($Action.Arguments -cne $expected) { return $false }
    try {
        $triggers = @($Task.Triggers)
        if ($triggers.Count -ne 1 -or $triggers[0].Repetition.Interval -ne 'PT1M' -or
            $Task.Settings.MultipleInstances -ne 'IgnoreNew' -or $Task.Settings.ExecutionTimeLimit -ne 'PT45M') {
            return $false
        }
        $uv = Join-Path $env:APPDATA 'uv\python'
        $homes = @(Get-Content -LiteralPath (Join-Path $venv 'pyvenv.cfg') -Encoding UTF8 |
            ForEach-Object { if ($_ -match '^home\s*=\s*(.+?)\s*$') { $Matches[1] } })
        if ($homes.Count -ne 1 -or [IO.Path]::GetDirectoryName($homes[0]) -ine $uv) { return $false }
        $base = Get-Item -LiteralPath $homes[0]
        if ($base.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            if ($base.LinkType -ne 'Junction' -or @($base.Target).Count -ne 1) { return $false }
            $dest = [string](@($base.Target)[0])
            if ([IO.Path]::GetDirectoryName($dest) -ine $uv) { return $false }
            $base = Get-Item -LiteralPath $dest
        }
        if ($base.Name -notlike 'cpython-*' -or ($base.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return $false }
        $gui = Join-Path $base.FullName 'pythonw.exe'
        if ($Action.Execute -ine $gui) { return $false }
        foreach ($path in @($gui, $child, $entry, (Join-Path $rootPath 'scripts\owned_windows_process.py'))) {
            $item = Get-Item -LiteralPath $path
            if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return $false }
        }
        return $true
    } catch { return $false }
}

function Test-ExpectedTask($Task, [switch]$Windowless) {
    $actions = @($Task.Actions)
    if ($actions.Count -ne 1 -or $null -eq $actions[0]) { return $false }
    $a = $actions[0]
    if ($Windowless) {
        if (-not (Test-WindowlessChatAction $Task $a)) { return $false }
    } else {
        if ((ConvertTo-CanonicalPath $a.Execute) -ne (ConvertTo-CanonicalPath $pythonw)) { return $false }
        if ((ConvertTo-CanonicalText $a.Arguments) -ne (ConvertTo-CanonicalText $actionArg)) { return $false }
    }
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

if ($Target -eq 'dev' -and $existing -and (Test-ExpectedTask $existing -Windowless)) {
    if ($Uninstall) { exit 3 }
    $result = if ($WhatIf) { 'WHATIF' } else { 'CONFIRMED' }
    Write-Output "$result WINDOWLESS $TaskName identity only; task and baseline untouched"
    exit 0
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
    Write-Output "Baseline : `"$python`" -B `"$worker`" $initAction"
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
    $initOut = & $python -B $worker $initAction 2>&1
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
    -Description ('demo-1 ' + $Target + ' refresh worker (1-minute tick)') | Out-Null

$check = Get-ScheduledTask -TaskPath $TaskDir -TaskName $TaskName -ErrorAction Stop
if (-not (Test-ExpectedTask $check)) { Write-Error 'registered task failed identity readback'; exit 1 }
$rep = ($check.Triggers | Where-Object { $_.Repetition -and $_.Repetition.Interval }).Repetition.Interval | Select-Object -First 1
Write-Output ("INSTALLED {0} state={1} rep={2} limit={3} runlevel={4}" -f `
    $TaskName, $check.State, $rep, $check.Settings.ExecutionTimeLimit, $check.Principal.RunLevel)
exit 0
