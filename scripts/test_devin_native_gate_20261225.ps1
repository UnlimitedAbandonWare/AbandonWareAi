param(
  [string]$DispatchPath = (Join-Path $env:USERPROFILE 'grokbot-tools\devin-dispatch\devin_dispatch.ps1')
)

$ErrorActionPreference = 'Stop'
$script:passed = 0
$script:failed = 0

function Confirm-Gate([string]$name, [bool]$condition, [string]$detail = '') {
  if ($condition) {
    $script:passed++
    Write-Output "PASS $name $detail"
  } else {
    $script:failed++
    Write-Output "FAIL $name $detail"
  }
}

function Write-FixtureJson([string]$path, $value) {
  [IO.File]::WriteAllText($path, ($value | ConvertTo-Json -Depth 10 -Compress), $Utf8)
}

function New-FixtureReservation([string]$name, [datetimeoffset]$at) {
  $runDir = Join-Path $RunsDir $name
  [void][IO.Directory]::CreateDirectory((Join-Path $runDir 'runner-output'))
  return @{
    runDir=$runDir; model=$model; generation=$name; startedAt=$at.ToString('o')
    freeStartGapSec=10; freeAdmissionCap=20; orchestrationPriority=5
  }
}

function Write-FixtureNative($reservation, [datetimeoffset]$start, [bool]$confirmed, [bool]$complete = $false) {
  $state = if ($confirmed) { 'started' } else { 'pending' }
  Write-FixtureJson (Join-Path $reservation.runDir 'runner-output\run.json') @{
    runId=$reservation.generation; scope='devin-dispatch'; started=$true
    launchObservation=@{confirmed=$confirmed;state=$state;observedAt=$start.ToString('o')}
    processExit=@{confirmed=$complete;observedAt=$start.AddSeconds(45).ToString('o')}
  }
}

function Test-OwnerWave {
  $ownLive = @{ alpha=1; beta=0 }
  $cands = @(foreach ($owner in @('alpha', 'beta')) {
    foreach ($i in 1..10) {
      $brief = Join-Path $Here ('PASTE_DEVIN_{0}-{1}.txt' -f $owner,$i)
      [IO.File]::WriteAllText($brief, "Owner: $owner", $Utf8)
      Get-Item -LiteralPath $brief
    }
  })
  . $ownerOrdering
  $expectedOwners = @(1..10 | ForEach-Object { 'beta'; 'alpha' })
  Confirm-Gate 'owner-fair-order-10-plus-10' (
    ($rr.owner -join ',') -ceq ($expectedOwners -join ','))

  $state = @{runs=[ordered]@{}}
  $limits = @{model=$model}
  $starts = [Collections.Generic.List[datetimeoffset]]::new()
  $peak = 0
  foreach ($item in $rr) {
    $at = $initial.AddSeconds($starts.Count * 10)
    $script:simulatedActive = @($starts | Where-Object { $_.AddSeconds(45) -gt $at }).Count
    $gate = Get-FreeLaunchGate $state @() $false $model $at $limits
    if (-not $gate.ok) { break }
    $row = New-FixtureReservation ("wave-" + $item.f.BaseName) $at
    $state.runs[$row.generation] = $row
    if (Get-FreeNativeLaunchWait $limits $row $at) { break }
    Write-FixtureNative $row $at $true $true
    $starts.Add($at)
    $peak = [Math]::Max($peak, $script:simulatedActive + 1)
  }
  $script:simulatedActive = 0
  $observed = @(foreach ($row in $state.runs.Values) {
    $native = Read-JsonFast (Join-Path $row.runDir 'runner-output\run.json')
    if ($native.launchObservation.confirmed -and $native.launchObservation.state -ceq 'started') { $native }
  })
  $returned = @($observed | Where-Object { $_.processExit.confirmed }).Count
  $distinct = @($observed.runId | Sort-Object -Unique).Count
  $window = 0
  foreach ($at in $starts) {
    $count = @($starts | Where-Object { $_ -ge $at -and $_ -lt $at.AddSeconds(15) }).Count
    $window = [Math]::Max($window, $count)
  }
  $elapsed = if ($starts.Count) { ($starts[$starts.Count-1] - $initial).TotalSeconds } else { -1 }
  Confirm-Gate 'native-receipt-wave-metrics' (
    $rr.Count -eq 20 -and $state.runs.Count -eq 20 -and $observed.Count -eq 20 -and
    $returned -eq 20 -and $distinct -eq 20 -and $window -eq 2 -and $peak -eq 5 -and $elapsed -eq 190
  ) ('simulated planned={0} reservations={1} confirmedStarts={2} returned={3} distinct={4} max15s={5} peakOverlap={6} first=0s last={7}s complete={8}s' -f
    $rr.Count,$state.runs.Count,$observed.Count,$returned,$distinct,$window,$peak,$elapsed,($elapsed+45))
}

$tokens = $null
$parseErrors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($DispatchPath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count -gt 0) { throw "Dispatcher parse errors: $($parseErrors.Count)" }
$commands = @(
  'Get-RlSetting', 'Get-FreeTimestamp', 'Get-FreeOrchestrationBudget', 'Get-ManagedFreeCeiling',
  'Get-FreeControlState', 'Get-RecoveryDrainState', 'Get-FreeRamp', 'Get-FreeLaunchGate',
  'Get-FreeNativeLaunchWait', 'Get-DispatchProviderWait', 'New-FreeRecoveryWait', 'Test-FreeLaunchPending',
  'ConvertTo-StringHashtable', 'Read-DispatchStateText', 'Read-JsonFast', 'Load-State',
  'Enter-DispatchSingleton', 'Get-BriefOwner', 'Get-ProviderRetryAfter', 'Get-ProviderTextReset',
  'Get-RunProviderLimit', 'Get-StructuredProviderError', 'Read-TailText'
)
foreach ($command in $commands) {
  $wanted = @($ast.FindAll({
    param($node)
    $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq $command
  }, $true))
  if ($wanted.Count -ne 1) { throw "Expected one dispatcher function named $command" }
  . ([scriptblock]::Create($wanted[0].Extent.Text))
}
# Exercise the installed Watch ordering against synthetic candidates only.
$source = [IO.File]::ReadAllText($DispatchPath)
$orderMatch = [regex]::Match($source, '(?ms)^  \$byOwner = \[ordered\]@\{\}.*?(?=^  \$ownerPlan = )')
if (-not $orderMatch.Success) { throw 'Dispatcher owner ordering block missing' }
$ownerOrdering = [scriptblock]::Create($orderMatch.Value)

$base = (Get-Item -LiteralPath ([IO.Path]::GetTempPath())).FullName
$Here = [IO.Directory]::CreateDirectory((Join-Path $base ("devin-native-gate-" + [guid]::NewGuid().ToString('N')))).FullName
if ([IO.Path]::GetDirectoryName($Here) -ine $base.TrimEnd('\','/')) { throw 'Unexpected fixture directory' }
$Utf8 = [Text.UTF8Encoding]::new($false)
$StateF = Join-Path $Here 'state.json'
$RunsDir = Join-Path $Here 'runs'
$LockDir = Join-Path $Here 'locks'
$GlobalLockF = Join-Path $LockDir '_dispatch.singleton.lock'
$DryRun = $true
$model = 'swe-2-1-max'
$initial = [datetimeoffset]'2026-12-25T00:00:00Z'
$script:RlCfg = @{freeMaxConcurrent=20; orchestrationStartsPerHour=30; orchestrationHourlyReserve=1}
$script:cpu = 30
$script:ram = 16
$script:simulatedActive = 0
function Get-CpuPercent { return $script:cpu }
function Get-FreeRamGB([switch]$RequireVerified) { return $script:ram }
function Get-FreshHeadlessDevinCount { return $script:simulatedActive }

try {
  Write-FixtureJson (Join-Path $Here 'recovery-drain.json') @{
    ramp=@{epoch='initial';stage=20;stageEnteredAtUtc=$initial.ToString('o')}
  }
  Confirm-Gate 'dispatcher-lock-first-window' (Enter-DispatchSingleton)
  Confirm-Gate 'dispatcher-lock-overlapping-window-fenced' (-not (Enter-DispatchSingleton))
  $prior = New-FixtureReservation 'first' $initial
  Write-FixtureJson $StateF @{installedAt=$initial.ToString('o');runs=@{first=$prior}}
  $script:GlobalLockHandle.Dispose()
  $script:GlobalLockHandle = $null
  # Both fixture windows use one PID. Remove only this fixture's released marker.
  [IO.File]::Delete($GlobalLockF)
  Confirm-Gate 'dispatcher-lock-second-window' (Enter-DispatchSingleton)
  $state = Load-State
  $wake = $initial.AddSeconds(50)
  Write-FixtureNative $prior $wake $false
  $gate = Get-FreeLaunchGate $state @() $false $model $wake @{}
  Confirm-Gate 'restored-delayed-reservation-fences-second-window' (
    $state.runs.first.generation -ceq $prior.generation -and -not $gate.ok -and
    $gate.reason -ceq 'free_launch_unconfirmed')
  Write-FixtureNative $prior $wake $true
  $script:simulatedActive = 1
  $gap = Get-FreeLaunchGate $state @() $false $model $wake @{}
  $eligible = Get-FreeLaunchGate $state @() $false $model $wake.AddSeconds(10) @{}
  Confirm-Gate 'confirmed-native-gap-allows-overlap' (
    -not $gap.ok -and $gap.reason -ceq 'free_pacing_wait' -and
    [datetimeoffset]$gap.nextEligibleAtUtc -eq $wake.AddSeconds(10) -and $eligible.ok -and $eligible.live -eq 1)
  $script:simulatedActive = 0

  $next = New-FixtureReservation 'second' $wake.AddSeconds(10)
  $limits = @{model=$model; ramp=@{cap=20}}
  $deadline = $wake.AddSeconds(55).ToString('o')
  $limits.account = @{active=$true;cooldownUntilUtc=$deadline}
  $blocked = Get-FreeNativeLaunchWait $limits $next $wake.AddSeconds(10)
  Confirm-Gate 'cooldown-changed-after-reservation' (
    $blocked.reason -ceq 'account_cooldown_wait' -and $blocked.nextEligibleAtUtc -ceq $deadline)
  $limits.account.active = $false
  $limits.rateEpoch = 'fixture-rate-event'
  $limits.recovery = @{probePending=$true;probeGeneration='probe';model=$model;probeScope='account'
    probeDeadlineUtc=$deadline;probeEpoch=$limits.rateEpoch}
  $blocked = Get-FreeNativeLaunchWait $limits $next ([datetimeoffset]$deadline)
  $probe = New-FixtureReservation 'probe' ([datetimeoffset]$deadline)
  $probe.freeRecoveryScope = 'account'
  $probe.freeRecoveryUntilUtc = $deadline
  $probe.freeRecoveryEpoch = $limits.rateEpoch
  $authorized = Get-FreeNativeLaunchWait $limits $probe ([datetimeoffset]$deadline)
  Confirm-Gate 'one-recovery-probe-zero-ordinary-starts' (
    $blocked.reason -ceq 'free_recovery_wait' -and -not $authorized)
  $limits.Remove('recovery')
  $limits.nativeStarts = @(1..29 | ForEach-Object {
    @{id="native-$_";startedAtUtc=$wake.AddSeconds(-$_).ToString('o')}
  })
  $routine = Get-FreeNativeLaunchWait $limits $next $wake
  $next.orchestrationPriority = 1
  $critical = Get-FreeNativeLaunchWait $limits $next $wake
  Confirm-Gate 'hourly-budget-reserve-keeps-priority-slot' (
    $routine.reason -ceq 'dispatch_reserve_wait' -and -not $critical)
  $limits.Remove('nativeStarts')
  $script:cpu = 87
  $cpuGate = Get-FreeLaunchGate $state @() $false $model $wake.AddSeconds(10) $limits
  $nativeCpu = Get-FreeNativeLaunchWait $limits $next $wake.AddSeconds(10)
  Confirm-Gate 'critical-cpu-blocks-normal-admission' (-not $cpuGate.ok -and $cpuGate.reason -ceq 'cpu_peg')
  Confirm-Gate 'critical-cpu-blocks-delayed-native-start' (
    $nativeCpu.reason -ceq 'cpu_peg') "reason=$($nativeCpu.reason)"
  $script:cpu = 30
  $script:ram = 3.5
  $nativeRam = Get-FreeNativeLaunchWait $limits $next $wake.AddSeconds(10)
  Confirm-Gate 'low-ram-blocks-delayed-native-start' (
    $nativeRam.reason -ceq 'lowmem') "reason=$($nativeRam.reason)"
  $script:ram = 16
  # Execute only the generated wait branch. Substitute the complete policy invocation before parsing.
  $from = $source.IndexOf('$freeCooldownReader' + [char]10 + '    `$')
  if ($from -lt 0) { $from = $source.IndexOf('$freeCooldownReader' + [char]13 + [char]10 + '    `$') }
  if ($from -lt 0) { throw 'Generated native check missing' }
  $from = $source.IndexOf('    `$', $from)
  $to = $source.IndexOf('    if (`$wait) {', $from)
  $branch = $source.Substring($from, $to - $from).Replace('`$', '$').Replace('$verifyAccountLiteral', '$true')
  $branch = [regex]::Replace($branch, '(?m)& python [^\r\n]+--refresh --no-write-alert[^\r\n]+', 'Invoke-FixtureRefresh')
  if ($branch.Contains('python') -or -not $branch.Contains('Invoke-FixtureRefresh')) { throw 'Unmocked policy refresh' }
  $guardBlock = [scriptblock]::Create($branch)
  function Get-RateLimitState { return $script:fixtureLimits }
  function Invoke-FixtureRefresh {
    $script:fixtureLimits.account.active = $true
    return '{"ok":true}'
  }
  $script:fixtureLimits = @{model=$model; ramp=@{cap=20}; account=@{
    active=$false; cooldownUntilUtc=[datetimeoffset]::UtcNow.AddMinutes(5).ToString('o')}}
  $reservation = $next
  . $guardBlock
  Confirm-Gate 'cooldown-started-during-account-refresh' (
    $script:fixtureLimits.account.active -and $wait.reason -ceq 'account_cooldown_wait')
  foreach ($size in 8, 20) {
    $file = Join-Path $PSScriptRoot "dispatch_${size}x_devin.ps1"
    $tree = [Management.Automation.Language.Parser]::ParseFile($file, [ref]$null, [ref]$null)
    $parser = $tree.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
      $n.Name -ceq 'Get-DispatchReceipt'}, $true)
    . ([scriptblock]::Create($parser.Extent.Text))
    $reply = Get-DispatchReceipt -OutputLines @('{"ok":false,"reason":"cap","httpStatus":429,"retryAfterSec":45}') -ExitCode 0
    $local = Get-DispatchReceipt -OutputLines @('{"ok":false,"reason":"cpu_wait"}') -ExitCode 0
    Confirm-Gate "direct-${size}x-receipt" ($reply.httpStatus -eq 429 -and $reply.retryAfterSec -eq 45 -and
      $reply.stopNoRetry -and -not $local.stopNoRetry)
  }
  # Extract only the generated child's receipt assignment. No account check or child launch.
  $receiptStart = $source.IndexOf('`$providerSignal = if (')
  $receiptEnd = $source.IndexOf('`$resumeReceipt = New-StoppedRecoveryReceipt', $receiptStart)
  $snippet = $source.Substring($receiptStart, $receiptEnd - $receiptStart).Replace('`$', '$')
  $snippet = $snippet.Replace("'`$runDir'", '$runDir').Replace("'`$dispatchModel'", '$dispatchModel')
  $receiptBlock = [scriptblock]::Create($snippet.Substring(0, $snippet.LastIndexOf('}')))
  $runDir = $prior.runDir
  $dispatchModel = $model
  $record = @{ exitCode=1 }
  $nativeStart = $initial
  $nativeEnd = $initial.AddSeconds(60)
  $fixtureLog = Join-Path $runDir 'stderr.txt'
  foreach ($code in 429, 401, 403) {
    $packet = @{type='provider_error';error=@{status_code=$code;retry_after=45}} | ConvertTo-Json -Compress
    if ($code -ne 429) { $packet += "`n" + '{"type":"provider_error","error":{"status_code":429}}' }
    [IO.File]::WriteAllText($fixtureLog, $packet, $Utf8)
    $stopObservation = @{}
    . $receiptBlock
    $kind = if ($code -eq 429) {'rate_limit'} else {'auth'}
    Confirm-Gate "bound-native-provider-$code" (
      $stopObservation.httpStatus -eq $code -and $stopObservation.providerFailure -eq $kind -and
      [datetimeoffset]$stopObservation.resetUntilUtc -eq $nativeEnd.AddSeconds(45))
  }
  $longWait = '{"type":"provider_error","error":{"status_code":429,"retry_after":172800}}'
  [IO.File]::WriteAllText($fixtureLog, $longWait, $Utf8)
  $stopObservation = @{}
  . $receiptBlock
  Confirm-Gate 'provider-floor-more-than-one-day' (
    [datetimeoffset]$stopObservation.resetUntilUtc -eq $nativeEnd.AddDays(2))
  Test-OwnerWave
} finally {
  if ($script:GlobalLockHandle) { $script:GlobalLockHandle.Dispose() }
  if ([IO.Path]::GetDirectoryName($Here) -ieq $base.TrimEnd('\','/')) { [IO.Directory]::Delete($Here, $true) }
}

Write-Output "RESULT pass=$script:passed fail=$script:failed"
if ($script:failed -gt 0) { exit 1 }
