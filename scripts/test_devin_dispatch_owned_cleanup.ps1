param(
    [string]$DispatcherPath = (Join-Path $env:USERPROFILE 'grokbot-tools\devin-dispatch\devin_dispatch.ps1')
)

$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($DispatcherPath, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
foreach ($name in @('Read-DispatchExitReceipt','Test-SharedDispatchExitReceipt')) {
    $definition = $ast.Find({
        param($node)
        $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq $name
    }, $false)
    if (-not $definition) { throw "missing dispatcher function $name" }
    . ([scriptblock]::Create($definition.Extent.Text))
}

$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$runId = [guid]::NewGuid().ToString()
$generation = [guid]::NewGuid().ToString()
$argv = @('fixture.exe','--fixture')
$pidFixture = 1600
$recorderFixture = 1601
$now = [datetimeoffset]::UtcNow
$start = $now.AddSeconds(-4).ToString('o')
$launchAt = $now.AddSeconds(-3).ToString('o')
$stopAt = $now.AddSeconds(-2).ToString('o')
$end = $now.AddSeconds(-1).ToString('o')
$cleanup = [ordered]@{policy='windows_job.v1';runId=$runId;launchedPid=$pidFixture;
    observedAt=$stopAt;descendantsConfirmed=$true;portsConfirmed=$true;endpointCount=2;
    remainingProcesses=0;reason='owned_cleanup_confirmed'}
$record = [ordered]@{runId=$runId;status='interrupted';interruptionReason='timeout';exitCode=1;
    startedAt=$start;endedAt=$end;pid=$pidFixture;waitScope='launched_process';
    scope='devin-dispatch';cwd=$Repo;commandArgv=$argv;cleanupPolicy='windows_job.v1';
    ownerRun=@{tool='run_verified_command';runId=$runId;cwd=$Repo;startedAt=$start;recorderPid=$recorderFixture};
    launchObservation=[ordered]@{state='started';confirmed=$true;pid=$pidFixture;observedAt=$launchAt};
    processExit=[ordered]@{scope='launched_process';confirmed=$true;pid=$pidFixture;observedAt=$stopAt};
    ownedCleanup=$cleanup}
$reservation = [ordered]@{receiptContract='run_verified_command.v2';generation=$generation;
    files=@('scripts/fixture.py');expectedRunnerRunId=$runId;expectedLaunchedPid=$pidFixture;
    expectedRecorderPid=$recorderFixture;expectedStartedAt=$start;startedAt=$now.AddSeconds(-5).ToString('o');
    runnerCompletion=[ordered]@{source='observed_runner_api_stdout';runId=$runId;status=$record.status;
        exitCode=1;nativeExitCode=1;verificationExitCode=1;recorderPid=$recorderFixture;
        launchedPid=$pidFixture;startedAt=$start;observedAt=$now.ToString('o');
        processExit=$record.processExit;launchObservation=$record.launchObservation;ownedCleanup=$cleanup}}

function Assert-Decision($expectedReason, $shouldRelease) {
    $observed = Read-DispatchExitReceipt $record $argv $reservation
    if ($observed.reason -cne $expectedReason -or $observed.releaseRunLock -ne $shouldRelease) {
        throw "expected $expectedReason / $shouldRelease, observed $($observed.reason) / $($observed.releaseRunLock)"
    }
}

Assert-Decision 'bound_owned_cleanup_confirmed' $true
$record.interruptionReason = 'cancel'
Assert-Decision 'bound_owned_cleanup_confirmed' $true
$record.ownedCleanup = $null
Assert-Decision 'descendants_unconfirmed' $false
$record.ownedCleanup = $cleanup
$cleanup.runId = [guid]::NewGuid().ToString()
Assert-Decision 'owned_cleanup_receipt_unbound' $false
$cleanup.runId = $runId
$reservation.runnerCompletion.ownedCleanup = $null
Assert-Decision 'owned_cleanup_receipt_unbound' $false
$reservation.runnerCompletion.ownedCleanup = $cleanup
$cleanup.portsConfirmed = $false
$cleanup.reason = 'owned_endpoint_busy'
Assert-Decision 'owned_endpoint_busy' $false
$cleanup.reason = 'port_inventory_unavailable'
Assert-Decision 'port_inventory_unavailable' $false
$cleanup.portsConfirmed = $true
$cleanup.descendantsConfirmed = $false
$cleanup.remainingProcesses = 1
$cleanup.reason = 'descendants_remaining'
Assert-Decision 'descendants_remaining' $false

$shared = @{providerAttempts=1;providerPid=$pidFixture;providerExit=$null;
    providerExitConfirmed=$true;reason='provider_timeout';stop=$cleanup}
if (Test-SharedDispatchExitReceipt $shared) { throw 'shared dispatcher released a surviving descendant' }
$cleanup.descendantsConfirmed = $true
$cleanup.remainingProcesses = 0
$cleanup.reason = 'owned_cleanup_confirmed'
if (-not (Test-SharedDispatchExitReceipt $shared)) { throw 'shared dispatcher rejected confirmed cleanup' }
$shared.providerPid = $null
$cleanup.launchedPid = $null
if (Test-SharedDispatchExitReceipt $shared) { throw 'shared dispatcher accepted missing process identities' }
$shared.providerPid = $pidFixture
$cleanup.launchedPid = $pidFixture
$shared.stop = @{exitConfirmed=$true}
if (Test-SharedDispatchExitReceipt $shared) { throw 'shared dispatcher accepted a parent-only stop' }
$shared.stop = $null
$shared.reason = $null
$shared.providerExit = 0
if (-not (Test-SharedDispatchExitReceipt $shared)) { throw 'shared dispatcher rejected normal exit' }

$directory = Join-Path ([IO.Path]::GetTempPath()) ('devin-reservation-fixture-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($directory)
$lock = Join-Path $directory 'reservation.json'
try {
    Assert-Decision 'bound_owned_cleanup_confirmed' $true
    [IO.File]::WriteAllText($lock, ($reservation | ConvertTo-Json -Depth 10 -Compress), [Text.UTF8Encoding]::new($false))
    $hash = (Get-FileHash -LiteralPath $lock).Hash.ToLowerInvariant()
    $wrongGeneration = Invoke-DispatchReservationMutation -Path $lock -Operation Delete -ExpectedGeneration ([guid]::NewGuid().ToString()) -ExpectedSha256 $hash
    if ($wrongGeneration.applied -or -not (Test-Path -LiteralPath $lock)) { throw 'wrong generation released reservation' }
    $wrongHash = Invoke-DispatchReservationMutation -Path $lock -Operation Delete -ExpectedGeneration $generation -ExpectedSha256 ('0' * 64)
    if ($wrongHash.applied -or -not (Test-Path -LiteralPath $lock)) { throw 'wrong snapshot released reservation' }
    $released = Invoke-DispatchReservationMutation -Path $lock -Operation Delete -ExpectedGeneration $generation -ExpectedSha256 $hash
    if (-not $released.applied -or (Test-Path -LiteralPath $lock)) { throw "confirmed reservation release failed: $($released.reason)" }
}
finally {
    if (Test-Path -LiteralPath $lock) { [IO.File]::Delete($lock) }
    [IO.Directory]::Delete($directory)
}
Write-Output 'PASS dispatch cleanup receipts, hold reasons, shared receipt and same-handle reservation release'
