[CmdletBinding()]
param(
    [switch]$DryRun,
    [ValidateRange(0, 20)][int]$MaxUnits = 3,
    [switch]$AutoCommitEligible,
    [switch]$PushApprovedBranch,
    [switch]$AllowCleanProjection,
    [switch]$VerifyRemoteApi,
    [string]$ExpectedBranch = 'codex/owned-runtime-browser-restart',
    [string]$PythonPath = 'python',
    [string]$Repo
)

$ErrorActionPreference = 'Stop'
if (-not $Repo) { $Repo = Split-Path -Parent $PSScriptRoot }
$Repo = (Get-Item -LiteralPath $Repo).FullName
$utf8 = New-Object System.Text.UTF8Encoding($false)
$working = Join-Path $Repo 'var\git-autocommit'
$runId = [guid]::NewGuid().ToString('N')
$summary = [ordered]@{
    schemaVersion = 'awx.daily-git-autocommit.v1'
    runId = $runId
    startedAtUtc = [DateTime]::UtcNow.ToString('o')
    outcome = 'started'
    dryRun = [bool]$DryRun
    pushRequested = [bool]$PushApprovedBranch
    branch = $ExpectedBranch
    committedCount = 0
    deferredCount = 0
    units = @()
}

function Invoke-JsonPython {
    param([string[]]$Command)
    $raw = & $PythonPath @Command
    $code = $LASTEXITCODE
    $result = ($raw -join "`n") | ConvertFrom-Json
    if ($null -eq $result -or -not $result.outcome) { throw 'invalid-tool-receipt' }
    return @{ ExitCode = $code; Result = $result }
}

function Assert-LocalPath {
    param([string]$Path)
    if (Test-Path -LiteralPath $Path) {
        $item = Get-Item -Force -LiteralPath $Path
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'linked-audit-path' }
    }
}

function Write-DailyReceipt {
    $directory = Join-Path $working 'daily'
    Assert-LocalPath $directory
    [IO.Directory]::CreateDirectory($directory) | Out-Null
    $date = Get-Date -Format 'yyyy-MM-dd'
    $file = Join-Path $directory "$date.json"
    Assert-LocalPath $file
    if ($DryRun -and (Test-Path -LiteralPath $file)) {
        $existing = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($existing.dryRun -eq $false) { $file = Join-Path $directory "$date.dry-run.json" }
    }
    Assert-LocalPath $file
    $temp = Join-Path $directory "$runId.tmp"
    $backup = Join-Path $directory "$runId.previous.tmp"
    try {
        [IO.File]::WriteAllText($temp, ($summary | ConvertTo-Json -Depth 9), $utf8)
        if (Test-Path -LiteralPath $file) { [IO.File]::Replace($temp, $file, $backup) }
        else { [IO.File]::Move($temp, $file) }
    } finally {
        if (Test-Path -LiteralPath $temp) { [IO.File]::Delete($temp) }
        if (Test-Path -LiteralPath $backup) { [IO.File]::Delete($backup) }
    }
    $summary['receipt'] = 'var/git-autocommit/daily/' + [IO.Path]::GetFileName($file)
}

function Write-LockOwner {
    param([string]$Path, $Owner)
    Assert-LocalPath $Path
    $json = $Owner | ConvertTo-Json -Compress
    $bytes = $utf8.GetBytes($json)
    $temp = "$Path.$runId.tmp"
    $backup = "$Path.$runId.previous.tmp"
    try {
        [IO.File]::WriteAllBytes($temp, $bytes)
        $published = $false
        for ($attempt = 0; $attempt -lt 8 -and -not $published; $attempt++) {
            try {
                if ([IO.File]::Exists($Path)) { [IO.File]::Replace($temp, $Path, $backup) }
                else { [IO.File]::Move($temp, $Path) }
                $published = $true
            } catch [IO.IOException] {
                Start-Sleep -Milliseconds 25
            }
        }
        if (-not $published) {
            $stream = [IO.File]::Open($Path, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::Write, ([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
            try {
                $stream.SetLength(0)
                $stream.Write($bytes, 0, $bytes.Length)
                $stream.Flush($true)
            } finally {
                $stream.Dispose()
            }
        }
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
        if ([IO.File]::Exists($backup)) { [IO.File]::Delete($backup) }
    }
}

function Get-QueuedUnits {
    param($SafeUnits)
    $queue = Join-Path $working 'daily-queue'
    Assert-LocalPath $queue
    if (-not (Test-Path -LiteralPath $queue -PathType Container)) { return }
    $safePaths = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::Ordinal)
    foreach ($unit in $SafeUnits) {
        if (-not $unit.dailyEligible) { continue }
        foreach ($path in $unit.paths) { [void]$safePaths.Add($path) }
    }
    $plans = Get-ChildItem -LiteralPath $queue -File -Filter '*.json' | Sort-Object LastWriteTimeUtc, Name
    foreach ($file in $plans) {
        if ($file.BaseName -notmatch '^[a-f0-9]{32}$' -or $file.Length -gt 65536 -or
            ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
        try { $data = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json }
        catch { continue }
        $paths = @($data.paths)
        if ($data.branch -cne $ExpectedBranch -or $paths.Count -eq 0 -or $paths.Count -gt 40 -or
            $null -eq $data.postimages) { continue }
        $matches = @($paths | Where-Object { $safePaths.Contains($_) -and $data.postimages.PSObject.Properties[$_] })
        if ($matches.Count -eq $paths.Count) { $file }
    }
}

function Invoke-DailyUnit {
    param($Plan)
    $command = @('-B', (Join-Path $PSScriptRoot 'git_auto_commit_orchestrator.py'), '--repo', $Repo,
        '--unit-plan', $Plan.FullName, '--task-id', ('daily-' + $Plan.BaseName), '--agent', 'daily-git-autocommit',
        '--auto-verify', '--json')
    if ($DryRun) { $command += '--dry-run' }
    Invoke-JsonPython $command
}

function Invoke-ApprovedPush {
    $command = @('-B', (Join-Path $PSScriptRoot 'git_conditional_push.py'), '--repo', $Repo, '--json')
    if (-not $DryRun) { $command += '--apply' }
    if ($AllowCleanProjection) { $command += '--allow-clean-projection' }
    if ($VerifyRemoteApi) { $command += '--verify-remote-api' }
    Invoke-JsonPython $command
}

$lock = $null
$lockOwner = $null
$exitCode = 0
try {
    Assert-LocalPath (Join-Path $Repo 'var')
    Assert-LocalPath $working
    [IO.Directory]::CreateDirectory($working) | Out-Null
    $lockPath = Join-Path $working 'daily.lock'
    Assert-LocalPath $lockPath
    try {
        $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
    } catch [IO.IOException] {
        throw 'daily-lock-unavailable'
    }
    $lockOwnerPath = $lockPath + '.owner.json'
    $acquiredAt = [DateTime]::UtcNow.ToString('o')
    $lockOwner = [ordered]@{
        pid = $PID
        pidStart = (Get-Process -Id $PID).StartTime.ToFileTimeUtc()
        agent = 'daily-git-autocommit'
        mode = 'scheduled-daily'
        stage = 'daily-triage-commit-push'
        acquiredAtUtc = $acquiredAt
        heartbeatAtUtc = $acquiredAt
        releasedAtUtc = $null
    }
    Write-LockOwner $lockOwnerPath $lockOwner
    $triageArgs = @('-B', (Join-Path $PSScriptRoot 'git_backlog_triage.py'), '--repo', $Repo, '--json')
    if (-not $DryRun) { $triageArgs += '--write-resume-state' }
    $triage = Invoke-JsonPython $triageArgs
    if ($triage.ExitCode -ne 0) { throw ('triage-' + $triage.Result.deferred) }
    if ($triage.Result.branch -cne $ExpectedBranch) { throw 'branch-mismatch' }
    $summary['triage'] = [ordered]@{
        safeUnitCount = @($triage.Result.safeUnits).Count
        deferredCrlfOnly = $triage.Result.deferredCrlfOnly
        deferredBulkDelete = $triage.Result.deferredBulkDelete
        deferredForeignLease = $triage.Result.deferredForeignLease
        excludedTempJunk = $triage.Result.excludedTempJunk
        scan = $triage.Result.scan
    }
    $eligibleSafeUnits = @($triage.Result.safeUnits | Where-Object { $_.dailyEligible })
    $summary['eligibleCount'] = $eligibleSafeUnits.Count
    $eligible = @(Get-QueuedUnits $triage.Result.safeUnits)
    $summary['queuedEligibleCount'] = $eligible.Count
    $processedPaths = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::Ordinal)
    $reconcileStop = $false
    for ($index = 0; $index -lt [Math]::Min($MaxUnits, $eligible.Count); $index++) {
        $planFile = $eligible[$index]
        $unit = Invoke-DailyUnit $planFile
        foreach ($p in @($unit.Result.paths)) { [void]$processedPaths.Add([string]$p) }
        $summary.units += [ordered]@{
            outcome = $unit.Result.outcome; deferred = $unit.Result.deferred; exit = $unit.ExitCode
            committed = $unit.Result.committed; receipt = $unit.Result.receipt; source = 'daily-queue'
        }
        if ($unit.Result.outcome -eq 'committed') { $summary.committedCount++ }
        if ($unit.ExitCode -ne 0) { $summary.deferredCount++ }
        if ($unit.Result.committed -and $unit.Result.outcome -ne 'committed') { $reconcileStop = $true; break }
    }
    if (-not $reconcileStop -and $AutoCommitEligible -and ($summary.committedCount + $summary.deferredCount) -lt $MaxUnits) {
        $autoTaskPrefix = 'daily-auto-' + $runId.Substring(0, 12)
        $autoOrdinal = 0
        foreach ($safeUnit in $eligibleSafeUnits) {
            if (($summary.units.Count) -ge $MaxUnits) { break }
            $unitPaths = @($safeUnit.paths)
            if ($unitPaths.Count -eq 0 -or $unitPaths.Count -gt 40) { continue }
            $already = $false
            foreach ($p in $unitPaths) { if ($processedPaths.Contains([string]$p)) { $already = $true; break } }
            if ($already) { continue }
            $autoOrdinal++
            $cmd = @('-B', (Join-Path $PSScriptRoot 'git_auto_commit_orchestrator.py'), '--repo', $Repo,
                '--task-id', ($autoTaskPrefix + '-' + $autoOrdinal), '--agent', 'daily-git-autocommit',
                '--purpose', ([string]$safeUnit.purpose), '--auto-verify', '--json')
            foreach ($p in $unitPaths) { $cmd += '--path'; $cmd += [string]$p }
            if ($DryRun) { $cmd += '--dry-run' }
            $unit = Invoke-JsonPython $cmd
            foreach ($p in $unitPaths) { [void]$processedPaths.Add([string]$p) }
            $summary.units += [ordered]@{
                outcome = $unit.Result.outcome; deferred = $unit.Result.deferred; exit = $unit.ExitCode
                committed = $unit.Result.committed; receipt = $unit.Result.receipt; source = 'daily-eligible'
            }
            if ($unit.Result.outcome -eq 'committed') { $summary.committedCount++ }
            if ($unit.ExitCode -ne 0) { $summary.deferredCount++ }
            if ($unit.Result.committed -and $unit.Result.outcome -ne 'committed') { break }
        }
    }
    if ($DryRun) {
        $summary.outcome = 'dry-run'
        $summary['statusClass'] = 'plan_only'
        if ($PushApprovedBranch) {
            $push = Invoke-ApprovedPush
            $summary['publish'] = $push.Result
        }
    } elseif ($summary.deferredCount) {
        $summary.outcome = 'deferred'
        $summary['statusClass'] = 'deferred_hold'
        $exitCode = 2
    } elseif ($PushApprovedBranch) {
        $push = Invoke-ApprovedPush
        $summary['publish'] = $push.Result
        if ($push.ExitCode -ne 0 -or $push.Result.outcome -notin @('pushed', 'noop')) {
            $summary.outcome = 'deferred'
            $summary['statusClass'] = $(if ($push.Result.statusClass) { $push.Result.statusClass } else { 'publish_failed' })
            $summary['deferred'] = $(if ($push.Result.deferred) { 'publish-' + $push.Result.deferred } else { 'publish-failed' })
            $exitCode = 2
        } elseif ($push.Result.outcome -eq 'pushed') {
            $summary.outcome = 'pushed'
            $summary['statusClass'] = $(if ($push.Result.statusClass) { $push.Result.statusClass } else { 'published_verified' })
        } elseif ($summary.committedCount) {
            $summary.outcome = 'committed'
            $summary['statusClass'] = 'published_verified'
        } else {
            $summary.outcome = 'noop'
            $summary['statusClass'] = 'noop'
        }
    } elseif ($summary.committedCount) {
        $summary.outcome = 'committed'
        $summary['statusClass'] = 'committed_local'
    } else {
        $summary.outcome = 'noop'
        $summary['statusClass'] = 'noop'
    }
} catch {
    $summary.outcome = 'deferred'
    $summary['deferred'] = 'daily-run-unavailable'
    if ($_.Exception.Message -match '^(?:triage-)?[a-z][a-z-]{1,80}$') {
        $summary.deferred = $_.Exception.Message
    }
    $exitCode = 2
} finally {
    $summary['finishedAtUtc'] = [DateTime]::UtcNow.ToString('o')
    if ($null -ne $lock) {
        try { Write-DailyReceipt }
        catch { $summary.outcome = 'deferred'; $summary['deferred'] = 'daily-receipt-write-failed'; $exitCode = 2 }
        finally {
            try {
                if ($null -ne $lockOwner) {
                    $lockOwner.releasedAtUtc = [DateTime]::UtcNow.ToString('o')
                    $lockOwner.heartbeatAtUtc = $lockOwner.releasedAtUtc
                    $lockOwner.stage = 'released'
                    Write-LockOwner $lockOwnerPath $lockOwner
                }
            } catch {} finally { $lock.Dispose() }
        }
    }
}
$summary | ConvertTo-Json -Compress -Depth 9
exit $exitCode
