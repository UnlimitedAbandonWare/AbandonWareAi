[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$shell = Join-Path $PSHOME 'powershell.exe'
$runner = Join-Path $PSScriptRoot 'run_daily_git_autocommit.ps1'
$installer = Join-Path $PSScriptRoot 'install_daily_git_autocommit_task.ps1'
$tempParent = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
$fixture = Join-Path $tempParent ('awx-daily-fixture-' + [guid]::NewGuid().ToString('N'))
$branch = 'codex/test-daily'
$checks = 0

function Assert-True($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
    $script:checks++
}

try {
    $preview = & $shell -NoProfile -ExecutionPolicy Bypass -File $installer -DryRun | ConvertFrom-Json
    Assert-True ($LASTEXITCODE -eq 0 -and $preview.state -eq 'Plan') 'installer preview failed'
    Assert-True ($preview.dailyLocalTime -eq '04:30' -and -not $preview.pushEnabled) 'unsafe task settings'
    $pushPreview = & $shell -NoProfile -ExecutionPolicy Bypass -File $installer -DryRun -AutoCommitEligible -PushApprovedBranch -AllowCleanProjection -VerifyRemoteApi | ConvertFrom-Json
    Assert-True ($LASTEXITCODE -eq 0 -and $pushPreview.pushEnabled -and $pushPreview.allowCleanProjection -and $pushPreview.verifyRemoteApi -and $pushPreview.autoCommitEligible -and $pushPreview.publishApprovedEnv) 'approved push installer preview failed'
    [IO.Directory]::CreateDirectory($fixture) | Out-Null
    & git -C $fixture init -q -b $branch
    Assert-True ($LASTEXITCODE -eq 0) 'fixture init failed'
    & git -C $fixture config --local demo1.gittest fixture
    $call = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $runner, '-Repo', $fixture,
        '-ExpectedBranch', $branch, '-DryRun', '-MaxUnits', '0')
    $preview = & $shell @call | ConvertFrom-Json
    Assert-True ($LASTEXITCODE -eq 0 -and $preview.outcome -eq 'dry-run') 'runner preview failed'
    Assert-True ($preview.committedCount -eq 0 -and -not $preview.pushRequested) 'preview mutated repository'
    Assert-True ((Test-Path -LiteralPath (Join-Path $fixture $preview.receipt))) 'daily evidence missing'
    $lockPath = Join-Path $fixture 'var\git-autocommit\daily.lock'
    $lock = [IO.File]::Open($lockPath, 'Open', 'ReadWrite', 'None')
    try {
        $held = & $shell @call | ConvertFrom-Json
        Assert-True ($LASTEXITCODE -eq 2 -and $held.deferred -eq 'daily-lock-unavailable') 'runner did not respect lock'
    } finally { $lock.Dispose() }
    $again = & $shell @call | ConvertFrom-Json
    Assert-True ($LASTEXITCODE -eq 0 -and $again.outcome -eq 'dry-run') 'runner could not reacquire lock'
    $utf8 = New-Object Text.UTF8Encoding($false)
    $ownerPath = $lockPath + '.owner.json'
    $ownerGate = Join-Path $fixture 'daily-test-release'
    $pythonShim = Join-Path $fixture 'daily-test-python.ps1'
    [IO.File]::WriteAllText($pythonShim, @'
    $gate = Join-Path $PSScriptRoot 'daily-test-release'
    $deadline = [DateTime]::UtcNow.AddSeconds(35)
    while (-not [IO.File]::Exists($gate)) {
        if ([DateTime]::UtcNow -ge $deadline) { throw 'daily-test-gate-timeout' }
        Start-Sleep -Milliseconds 40
    }
    & python @args
    exit $LASTEXITCODE
'@, $utf8)
    $job = Start-Job -ScriptBlock {
        param($Shell, $Runner, $Fixture, $Branch, $Shim)
        & $Shell -NoProfile -ExecutionPolicy Bypass -File $Runner -Repo $Fixture -ExpectedBranch $Branch -DryRun -MaxUnits 0 -PythonPath $Shim
        if ($LASTEXITCODE -ne 0) { throw "daily-runner-exit-$LASTEXITCODE" }
    } -ArgumentList $shell, $runner, $fixture, $branch, $pythonShim
    try {
        $deadline = [DateTime]::UtcNow.AddSeconds(20)
        $owner = $null
        do {
            if (Test-Path -LiteralPath $ownerPath) {
                try {
                    $owner = [IO.File]::ReadAllText($ownerPath, $utf8) | ConvertFrom-Json
                    if ($owner.stage -eq 'daily-triage-commit-push') { break }
                } catch {}
            }
            Start-Sleep -Milliseconds 40
        } while ([DateTime]::UtcNow -lt $deadline -and $job.State -in @('NotStarted', 'Running'))
        Assert-True ($owner.stage -eq 'daily-triage-commit-push' -and $owner.pid -gt 0 -and
            $owner.pidStart -gt 0 -and $owner.agent -eq 'daily-git-autocommit' -and
            $owner.mode -eq 'scheduled-daily' -and $null -eq $owner.releasedAtUtc -and
            $owner.acquiredAtUtc -eq $owner.heartbeatAtUtc) 'active owner sidecar is missing'
        $contender = @'
import json, sys
sys.path.insert(0, sys.argv[1])
from git_ship_concurrency import ShipLock, ShipLockTimeout
try:
    with ShipLock(sys.argv[2], timeout_s=0.2):
        raise AssertionError("acquired active daily lock")
except ShipLockTimeout as exc:
    print(json.dumps(exc.diagnostics))
'@ | & python -B - $PSScriptRoot $fixture | ConvertFrom-Json
        Assert-True ($LASTEXITCODE -eq 0 -and $contender.lockPath -eq 'var/git-autocommit/daily.lock' -and
            $contender.category -eq 'active_owner' -and $contender.ownerPid -eq $owner.pid -and
            $contender.ownerStage -eq $owner.stage) 'python ship did not classify the active daily lock'
    } finally {
        [IO.File]::WriteAllText($ownerGate, 'release', $utf8)
        Wait-Job -Job $job -Timeout 45 | Out-Null
        $jobState = $job.State
        $jobReceipt = Receive-Job -Job $job
        Remove-Job -Job $job
    }
    $released = [IO.File]::ReadAllText($ownerPath, $utf8) | ConvertFrom-Json
    Assert-True ($jobState -eq 'Completed' -and ($jobReceipt | ConvertFrom-Json).outcome -eq 'dry-run') 'held daily run failed'
    Assert-True ($released.stage -eq 'released' -and $released.releasedAtUtc -and
        $released.heartbeatAtUtc -eq $released.releasedAtUtc -and $released.pid -eq $owner.pid -and
        $released.acquiredAtUtc -eq $owner.acquiredAtUtc) 'daily lock release sidecar is missing'
    $readOnlyReader = [IO.File]::Open($ownerPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        Start-Sleep -Milliseconds 25
        $contendedRun = & $shell @call | ConvertFrom-Json
        Assert-True ($LASTEXITCODE -eq 0 -and $contendedRun.outcome -eq 'dry-run') 'reader without FileShare.Delete blocked daily lock sidecar'
        $afterContended = [IO.File]::ReadAllText($ownerPath, $utf8) | ConvertFrom-Json
        Assert-True ($afterContended.stage -eq 'released' -and $afterContended.releasedAtUtc -and
            ([DateTimeOffset]::Parse($afterContended.releasedAtUtc) -gt [DateTimeOffset]::Parse($released.releasedAtUtc))) 'contended release sidecar was not refreshed'
    } finally {
        $readOnlyReader.Dispose()
    }
    $inverse = @'
import json, subprocess, sys
sys.path.insert(0, sys.argv[1])
from git_ship_concurrency import ShipLock
root, shell, runner, branch = sys.argv[2:]
with ShipLock(root):
    child = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", runner,
                            "-Repo", root, "-ExpectedBranch", branch, "-DryRun", "-MaxUnits", "0"],
                           capture_output=True, encoding="utf-8", timeout=20)
    receipt = json.loads(child.stdout)
    print(json.dumps({"exit": child.returncode, "deferred": receipt.get("deferred")}))
'@ | & python -B - $PSScriptRoot $fixture $shell $runner $branch | ConvertFrom-Json
    Assert-True ($LASTEXITCODE -eq 0 -and $inverse.exit -eq 2 -and
        $inverse.deferred -eq 'daily-lock-unavailable') 'daily runner did not respect the python ship lock'
    [IO.File]::Delete($ownerGate)
    [IO.File]::Delete($pythonShim)
    [IO.Directory]::CreateDirectory((Join-Path $fixture '.githooks')) | Out-Null
    [IO.Directory]::CreateDirectory((Join-Path $fixture 'scripts')) | Out-Null
    [IO.File]::WriteAllText((Join-Path $fixture '.githooks/pre-commit'), "#!/bin/sh`nexit 0`n", $utf8)
    [IO.File]::WriteAllText((Join-Path $fixture 'scripts/sample.py'), "VALUE = 1`n", $utf8)
    [IO.File]::WriteAllText((Join-Path $fixture 'scripts/test_sample.py'), "from sample import VALUE`nassert VALUE == 1`n", $utf8)
    & git -C $fixture config --local core.hooksPath .githooks
    $call[-1] = '1'
    $unqueued = & $shell @call | ConvertFrom-Json
    Assert-True ($LASTEXITCODE -eq 0 -and $unqueued.eligibleCount -eq 1 -and
        $unqueued.queuedEligibleCount -eq 0) 'unqueued backlog became commit eligible'
    $orchestrator = Join-Path $PSScriptRoot 'git_auto_commit_orchestrator.py'
    $queued = & python -B $orchestrator --repo $fixture --path scripts/sample.py --path scripts/test_sample.py `
        --task-id fixture-daily --purpose 'Test reviewed queue' --auto-verify --dry-run --queue-daily --json | ConvertFrom-Json
    Assert-True ($LASTEXITCODE -eq 0 -and $queued.queuedUnit) 'reviewed unit was not queued'
    $queue = Split-Path -Parent (Join-Path $fixture $queued.queuedUnit)
    for ($index = 0; $index -lt 250; $index++) {
        $old = Join-Path $queue ('{0:x32}.json' -f $index)
        [IO.File]::WriteAllText($old, '{"branch":"codex/old-branch"}', $utf8)
        [IO.File]::SetLastWriteTimeUtc($old, [DateTime]::UtcNow.AddDays(-1))
    }
    $planned = & $shell @call | ConvertFrom-Json
    Assert-True ($LASTEXITCODE -eq 0 -and $planned.queuedEligibleCount -eq 1 -and
        $planned.units[0].outcome -eq 'plan') 'older ineligible entries masked a reviewed unit'
    [IO.File]::WriteAllText((Join-Path $fixture 'scripts/sample.py'), "VALUE = 2`n", $utf8)
    $changed = & $shell @call | ConvertFrom-Json
    Assert-True ($LASTEXITCODE -eq 0 -and $changed.units[0].deferred -eq 'unit-postimage-changed') 'runner accepted changed postimages'
    @{ passed = $checks; total = 20 } | ConvertTo-Json -Compress
} finally {
    $absolute = [IO.Path]::GetFullPath($fixture)
    $parent = [IO.Path]::GetDirectoryName($absolute)
    if ($parent.TrimEnd('\') -eq $tempParent.TrimEnd('\') -and
        [IO.Path]::GetFileName($absolute) -match '^awx-daily-fixture-[a-f0-9]{32}$' -and
        (Test-Path -LiteralPath $absolute)) {
        Remove-Item -LiteralPath $absolute -Recurse -Force
    }
}
