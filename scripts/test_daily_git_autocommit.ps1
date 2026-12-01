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
    @{ passed = $checks; total = 13 } | ConvertTo-Json -Compress
} finally {
    $absolute = [IO.Path]::GetFullPath($fixture)
    $parent = [IO.Path]::GetDirectoryName($absolute)
    if ($parent.TrimEnd('\') -eq $tempParent.TrimEnd('\') -and
        [IO.Path]::GetFileName($absolute) -match '^awx-daily-fixture-[a-f0-9]{32}$' -and
        (Test-Path -LiteralPath $absolute)) {
        Remove-Item -LiteralPath $absolute -Recurse -Force
    }
}
