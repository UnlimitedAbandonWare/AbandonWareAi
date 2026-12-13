# dev_reload_watch_tests.ps1 — contract tests for the DevWatch reload router.
# Dot-sources dev_reload_watch.ps1 (its watch loop is guarded by InvocationName)
# and stubs OS/process boundaries, mirroring start_rag_stack_tests.ps1 style.
# Read-only on sources; fixture dirs are created under TEMP and removed.

$ErrorActionPreference = 'Stop'
$watch = Join-Path $PSScriptRoot 'dev_reload_watch.ps1'
if (-not (Test-Path -LiteralPath $watch -PathType Leaf)) { throw 'FAIL: dev reload watcher is missing' }
. $watch

$script:passed = 0
function Assert-WatchTest($Condition, $Name) {
    if (-not $Condition) { throw "FAIL: $Name" }
    $script:passed++
}

Assert-WatchTest ($script:WatchTarget -eq 'dev' -and $script:WatchPort -eq 18190) 'default DevWatch targets dev 18190 when -MetaDisplay is omitted'
Assert-WatchTest ((Split-Path -Leaf $script:StateFile) -eq 'watch.dev.state.json') 'default DevWatch uses isolated watch.dev.state.json'

# --- Test-DevWearRuntime mirrors the launcher's own role/port evidence ---
$script:candidates = @()
$script:portOwners = @{}
$script:ownerRole = 'dev'
function Get-RagSpringCandidates { return $script:candidates }
function Get-RagPortOwner { param($Port) return $script:portOwners[$Port] }
function Get-RagProcessRole { param($ProcessId, $CommandLine = '') return $script:ownerRole }

Assert-WatchTest (-not (Test-DevWearRuntime)) 'empty runtime is not wear'

$script:candidates = @([pscustomobject]@{processId = 11; port = 18180; metaDisplay = $true; role = 'dev'})
Assert-WatchTest (-not (Test-DevWearRuntime)) 'dev meta-display runtime is not wear'

$script:candidates = @([pscustomobject]@{processId = 12; port = 0; metaDisplay = $true; role = 'wear'})
Assert-WatchTest (Test-DevWearRuntime) 'starting wear candidate (not yet listening) still defers restart'

$script:candidates = @()
$script:portOwners = @{ 18181 = [pscustomobject]@{ processId = 13; processName = 'java.exe' } }
$script:ownerRole = 'wear'
Assert-WatchTest (Test-DevWearRuntime) 'wear fixed-port owner defers restart'
$script:ownerRole = 'dev'
Assert-WatchTest (-not (Test-DevWearRuntime)) 'non-wear fixed-port owner does not defer'
$script:portOwners = @{}

# --- Get-DevLatestLauncherReason reads only a fresh launcher result.json ---
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('devwatch-test-' + [guid]::NewGuid().ToString('N'))
$runDir = Join-Path $fixture 'var\rag-launcher\run1'
New-Item -ItemType Directory -Path $runDir -Force | Out-Null
$resultPath = Join-Path $runDir 'result.json'
'{"ok":false,"status":"failed","stage":"PREFLIGHT","reason":"meta-display-wear-runtime-protected"}' |
    Set-Content -LiteralPath $resultPath -Encoding UTF8

$priorRoot = $script:RagRoot
$script:RagRoot = $fixture
try {
    $info = Get-DevLatestLauncherReason
    Assert-WatchTest ($null -ne $info -and $info.reason -eq 'meta-display-wear-runtime-protected') 'fresh launcher result carries refusal reason'

    (Get-Item -LiteralPath $resultPath).LastWriteTime = (Get-Date).AddMinutes(-10)
    Assert-WatchTest ($null -eq (Get-DevLatestLauncherReason)) 'stale launcher result is not attributed to this restart'
    (Get-Item -LiteralPath $resultPath).LastWriteTime = Get-Date
} finally {
    $script:RagRoot = $priorRoot
}

# Log/state capture must be stubbed before any function under test writes to the
# real dev-reload log or watch.state.json.
$script:logged = [Collections.Generic.List[string]]::new()
$script:lastState = $null
function Write-DevReload([string]$Message) { $script:logged.Add($Message) }
function Save-DevReloadState([hashtable]$Data) { $script:lastState = $Data }

# --- Invoke-DevSpringRestart enriches a refused exit with the launcher reason ---
$script:proc = [pscustomobject]@{ ExitCode = 1; HasExited = $true }
$script:processArgs = @()
$script:receiptContamination = $false
$script:receiptRestarts = 0
function Start-Process {
    param($FilePath, $ArgumentList, $WorkingDirectory, [switch]$Wait, [switch]$PassThru, [switch]$NoNewWindow,
          $RedirectStandardOutput, $RedirectStandardError, $WindowStyle)
    $script:processArgs = @($ArgumentList)
    if ($FilePath -like '*powershell.exe' -and (Test-Path -LiteralPath $resultPath) -and
        (Get-Item -LiteralPath $resultPath).LastWriteTimeUtc -gt [datetime]::UtcNow.AddMinutes(-2)) {
        $row = Get-Content -LiteralPath $resultPath -Raw | ConvertFrom-Json
        $row | Add-Member -NotePropertyName caller -NotePropertyValue $env:AWX_CALLER -Force
        $row | Add-Member -NotePropertyName phaseTimings -NotePropertyValue @() -Force
        if ($script:receiptContamination) {
            $row.reason = 'owned-restart-failed'
            $row.stage = 'SPRING'
            $row | Add-Member -NotePropertyName phaseTimings -NotePropertyValue @(@{phase='owned-runtime-stop';status='PASS'}) -Force
            $script:receiptRestarts++
        }
        $row | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $resultPath -Encoding UTF8
        if ($script:receiptContamination) {
            $foreignDir = Join-Path $script:RagRoot 'var\rag-launcher\foreign'
            New-Item -ItemType Directory -Force -Path $foreignDir | Out-Null
            $foreignResult = Join-Path $foreignDir 'result.json'
            '{"caller":"unrelated-launcher","reason":"launcher-already-running","stage":"PREFLIGHT"}' |
                Set-Content -LiteralPath $foreignResult -Encoding UTF8
            (Get-Item -LiteralPath $foreignResult).LastWriteTimeUtc = [datetime]::UtcNow.AddSeconds(1)
        }
    }
    return $script:proc
}

$script:proc.ExitCode = 0
Invoke-DevCompile
Assert-WatchTest ($script:processArgs -contains '-Pawx.splitBuildOutputs=true') 'preflight compile uses split outputs'
Assert-WatchTest ($script:processArgs -contains '-Pawx.buildHostId=desktop-devwatch-verify') 'preflight compile cannot rewrite the live runtime output'
$script:proc.ExitCode = 1

$script:RagRoot = $fixture
$script:WatchTarget = 'main'
$script:WatchPort = 18180
$script:WatchMetaDisplay = $true
try {
    try { Invoke-DevSpringRestart; throw 'unexpected-success' }
    catch {
        Assert-WatchTest ($_.Exception.Message -eq 'spring-restart-failed exit=1 reason=meta-display-wear-runtime-protected stage=PREFLIGHT') ('restart failure carries launcher reason and stage: ' + $_.Exception.Message)
    }
    (Get-Item -LiteralPath $resultPath).LastWriteTime = (Get-Date).AddMinutes(-10)
    try { Invoke-DevSpringRestart; throw 'unexpected-success' }
    catch {
        Assert-WatchTest ($_.Exception.Message -eq 'spring-restart-failed exit=1') 'opaque exit stays opaque without fresh evidence'
    }
    (Get-Item -LiteralPath $resultPath).LastWriteTime = Get-Date

    # Use the real restart function and cycle with a newer foreign deferral.
    # The exact caller's owned-stop receipt must decide both reason and budget.
    $script:receiptContamination = $true
    $script:receiptRestarts = 0
    function Invoke-DevCompile { }
    foreach ($attempt in 1..4) { Invoke-DevReloadCycle @('main\java\Receipt.java') }
    Assert-WatchTest ($script:receiptRestarts -eq 3) 'foreign newest receipt cannot hide three actual restart failures'
    Assert-WatchTest ($script:RestartFailures -eq 3 -and $script:RestartExhausted) 'exact caller receipt controls the terminal budget'
    Assert-WatchTest (($script:logged -join "`n") -match 'FAILED:.*reason=owned-restart-failed') 'foreign deferral cannot replace this invocation failure reason'
} finally {
    $script:receiptContamination = $false
    $script:RestartFailures = 0
    $script:RestartExhausted = $false
    $script:FailStreak = 0
    $script:WatchTarget = 'dev'
    $script:WatchPort = 18190
    $script:WatchMetaDisplay = $false
    $script:RagRoot = $priorRoot
    Remove-Item -LiteralPath $fixture -Recurse -Force -ErrorAction SilentlyContinue
}

# --- Invoke-DevReloadCycle classification: protected refusals defer, real faults count ---
$script:restartError = ''
$script:restartCalled = $false
$script:compileCalls = 0
function Invoke-DevCompile { $script:compileCalls++ }
function Test-DevWearRuntime { return $script:wearPresent }
function Invoke-DevSpringRestart { $script:restartCalled = $true; throw $script:restartError }

# A consumed batch must survive cooldown even when no further file event arrives.
$script:wearPresent = $false
$script:LastRestartUtc = [datetime]::UtcNow
$script:Pending.Clear()
$script:LastEventUtc = [datetime]::MinValue
Invoke-DevReloadCycle @('main\java\First.java')
Assert-WatchTest ($script:Pending.Contains('main\java\First.java')) 'cooldown retains the consumed Java batch'
Invoke-DevReloadCycle @('main\java\Last.java', 'main\java\First.java')
Assert-WatchTest ($script:Pending.Count -eq 2) 'cooldown coalesces changes without losing the final path'
Assert-WatchTest ($script:compileCalls -eq 0 -and -not $script:restartCalled) 'cooldown performs no compile or restart'
Assert-WatchTest ($script:LastEventUtc -ne [datetime]::MinValue) 'retained batch remains eligible for debounce'
$script:Pending.Clear()
$script:LastEventUtc = [datetime]::MinValue
$script:LastRestartUtc = [datetime]::MinValue

# wear runtime present → early skip, restart never attempted
$script:wearPresent = $true
$script:restartCalled = $false
Invoke-DevReloadCycle @('main\java\X.java')
Assert-WatchTest ($script:compileCalls -eq 0) 'wear protection runs before any compile'
Assert-WatchTest (-not $script:restartCalled) 'wear runtime skips the restart call entirely'
Assert-WatchTest (($script:logged -join "`n") -match 'wear runtime holds 18180') 'wear skip is logged as protection, not failure'
Assert-WatchTest ($script:FailStreak -eq 0) 'wear skip does not burn fail streak'

# wear check misses but the launcher refuses → deferred, still not a failure
$script:wearPresent = $false
$script:restartError = 'spring-restart-failed exit=1 reason=meta-display-wear-runtime-protected stage=PREFLIGHT'
Invoke-DevReloadCycle @('main\java\X.java')
Assert-WatchTest ($script:FailStreak -eq 0) 'wear-protected refusal defers without fail streak'
Assert-WatchTest (($script:logged -join "`n") -match 'restart deferred \(meta-display-wear-runtime-protected\)') 'deferred restart logged with launcher reason'
Assert-WatchTest ($script:lastState.status -eq 'deferred') 'deferred status recorded in state file'

# launcher busy → same deferral class
$script:restartError = 'spring-restart-failed exit=1 reason=launcher-already-running stage=PREFLIGHT'
Invoke-DevReloadCycle @('main\java\X.java')
Assert-WatchTest ($script:FailStreak -eq 0) 'launcher-already-running defers without fail streak'

# real conflict still counts as a failure
$script:restartError = 'spring-restart-failed exit=1 reason=meta-display-port-conflict stage=PREFLIGHT'
Invoke-DevReloadCycle @('main\java\X.java')
Assert-WatchTest ($script:FailStreak -eq 1) 'real port conflict still counts toward fail streak'
Assert-WatchTest (($script:logged -join "`n") -match 'FAILED: spring-restart-failed') 'real failure keeps FAILED log line'
Assert-WatchTest ($script:lastState.status -eq 'failed') 'failed status recorded in state file'

# compile failure stays a real failure too
$script:FailStreak = 0
function Invoke-DevCompile { throw 'compile-failed exit=1' }
Invoke-DevReloadCycle @('main\java\X.java')
Assert-WatchTest ($script:FailStreak -eq 1) 'compile failure still counts toward fail streak'

# --- live-test window marker (var\live-test\active.json, live_test_window.py) ---
# Active marker defers the whole cycle before compile; expiry/absence restores.
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('devwatch-livetest-' + [guid]::NewGuid().ToString('N'))
$markerDir = Join-Path $fixture 'var\live-test'
New-Item -ItemType Directory -Path $markerDir -Force | Out-Null
$markerPath = Join-Path $markerDir 'active.json'
$priorRoot = $script:RagRoot
$script:RagRoot = $fixture
try {
    $script:wearPresent = $false
    $script:compileCalls = 0
    $script:restartCalled = $false
    $script:FailStreak = 0
    function Invoke-DevCompile { $script:compileCalls++ }

    # active marker → compile and restart are both skipped as a named deferral
    @{ untilKst = (Get-Date).AddHours(1).ToUniversalTime().ToString('o') } | ConvertTo-Json -Compress | Set-Content -LiteralPath $markerPath -Encoding UTF8
    Invoke-DevReloadCycle @('main\java\X.java')
    Assert-WatchTest ($script:compileCalls -eq 0) 'live test window skips compile entirely'
    Assert-WatchTest (-not $script:restartCalled) 'live test window skips restart entirely'
    Assert-WatchTest ($script:FailStreak -eq 0) 'live test window defer does not burn fail streak'
    Assert-WatchTest ($script:lastState.status -eq 'deferred' -and $script:lastState.reason -eq 'live-test-window-active') 'live test deferral recorded in state file'
    Assert-WatchTest (($script:logged -join "`n") -match 'live-test-window-active') 'live test deferral names its reason'

    # expired marker → the normal restart path runs again
    @{ untilKst = (Get-Date).AddMinutes(-1).ToUniversalTime().ToString('o') } | ConvertTo-Json -Compress | Set-Content -LiteralPath $markerPath -Encoding UTF8
    $script:restartError = 'spring-restart-failed exit=1 reason=launcher-already-running stage=PREFLIGHT'
    Invoke-DevReloadCycle @('main\java\X.java')
    Assert-WatchTest ($script:restartCalled) 'expired marker restores the normal restart path'
    Assert-WatchTest ($script:FailStreak -eq 0) 'launcher-already-running still defers after expiry'

    # launcher refusal carrying the live-test reason also defers without fail streak
    $script:restartCalled = $false
    $script:restartError = 'spring-restart-failed exit=1 reason=live-test-window-active stage=PREFLIGHT'
    Invoke-DevReloadCycle @('main\java\X.java')
    Assert-WatchTest ($script:FailStreak -eq 0) 'live-test-window-active refusal defers without fail streak'
    Assert-WatchTest ($script:lastState.status -eq 'deferred' -and $script:lastState.reason -eq 'live-test-window-active') 'live-test refusal stays a deferral, not a failure'

    # no marker → the normal failure classification resumes
    Remove-Item -LiteralPath $markerPath -Force
    $script:restartError = 'spring-restart-failed exit=1 reason=meta-display-port-conflict stage=PREFLIGHT'
    Invoke-DevReloadCycle @('main\java\X.java')
    Assert-WatchTest ($script:FailStreak -eq 1) 'absent marker keeps the normal failure path'
} finally {
    $script:RagRoot = $priorRoot
    Remove-Item -LiteralPath $fixture -Recurse -Force -ErrorAction SilentlyContinue
}

# Exercise the real watch loop through cooldown expiry, with no new OS event.
# Only time/event/process boundaries are synthetic; batching and dispatch are real.
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('devwatch-cooldown-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path (Join-Path $fixture 'main\java'), (Join-Path $fixture 'main\resources') -Force | Out-Null
$priorRoot = $script:RagRoot
$script:RagRoot = $fixture
$script:waitTurns = 0
$script:compileCalls = 0
$script:restartCalls = 0
$script:staticCalls = 0
$script:FailStreak = 0
$script:wearPresent = $false
$script:Pending.Clear()
function Invoke-DevCompile { $script:compileCalls++ }
function Invoke-DevSpringRestart { $script:restartCalls++ }
function Test-DevSocketReady { return $true }
function Start-Sleep { param($Seconds) }
function Sync-DevStaticToServedLane { param($Paths) $script:staticCalls++ }
function Wait-Event {
    param([int]$Timeout)
    if ($Timeout -eq 0) { return $null }
    $script:waitTurns++
    switch ($script:waitTurns) {
        1 {
            $script:LastRestartUtc = [datetime]::UtcNow
            $script:LastEventUtc = [datetime]::UtcNow.AddMilliseconds(-$DebounceMs - 100)
            [void]$script:Pending.Add('main\java\Last.java')
        }
        2 {
            Assert-WatchTest ($script:Pending.Contains('main\java\Last.java')) 'watch loop preserves the final change during cooldown'
            Assert-WatchTest ($script:compileCalls -eq 0 -and $script:restartCalls -eq 0) 'watch loop does not rebuild inside cooldown'
            $script:LastRestartUtc = [datetime]::UtcNow.AddSeconds(-$RestartCooldownSeconds - 1)
        }
        3 {
            Assert-WatchTest ($script:compileCalls -eq 1 -and $script:restartCalls -eq 1) 'cooldown expiry applies the final change without another event'
            Assert-WatchTest ($script:Pending.Count -eq 0) 'successful cooldown batch drains once'
            [void]$script:Pending.Add('main\resources\static\final.css')
            $script:LastEventUtc = [datetime]::UtcNow.AddMilliseconds(-$DebounceMs - 100)
        }
        4 {
            Assert-WatchTest ($script:staticCalls -eq 1) 'static-only change still syncs during Spring cooldown'
            Assert-WatchTest ($script:compileCalls -eq 1 -and $script:restartCalls -eq 1) 'static change causes no duplicate restart'
            throw 'watch-fixture-complete'
        }
    }
    return $null
}
try {
    try { Invoke-DevReloadWatch; throw 'unexpected-watch-exit' }
    catch { if ($_.Exception.Message -ne 'watch-fixture-complete') { throw } }
} finally {
    $script:RagRoot = $priorRoot
    # Validate the exact synthetic target before recursive fixture cleanup.
    $resolvedFixture = [IO.Path]::GetFullPath($fixture)
    $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    if (-not $resolvedFixture.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase) -or
        (Split-Path -Leaf $resolvedFixture) -notlike 'devwatch-cooldown-*') { throw 'unsafe-fixture-cleanup' }
    Remove-Item -LiteralPath $resolvedFixture -Recurse -Force
}

# A recovery episode ends after three real restart failures. Replayed source
# events must not replenish its budget; static delivery remains independent.
$script:LastRestartUtc = [datetime]::MinValue
$script:FailStreak = 0
$script:restartCalls = 0
$script:compileCalls = 0
$script:sleeps = @()
$script:logged.Clear()
function Test-RagLiveTestWindow { return $false }
function Invoke-DevCompile { $script:compileCalls++ }
function Invoke-DevSpringRestart {
    $script:restartCalls++
    $fault = [InvalidOperationException]::new('spring-restart-failed exit=1 stage=BOOTRUN')
    $fault.Data['restartAttempted'] = $true
    throw $fault
}
function Start-Sleep { param($Seconds) $script:sleeps += $Seconds }
foreach ($attempt in 1..4) { Invoke-DevReloadCycle @('main\java\Episode.java') }
Assert-WatchTest ($script:restartCalls -eq 3) 'exhausted episode never invokes a fourth restart'
Assert-WatchTest ($script:compileCalls -eq 3) 'exhausted episode does not rebuild on replay'
Assert-WatchTest ($script:RestartFailures -eq 3 -and $script:RestartExhausted) 'restart failures exhaust only their episode'
Assert-WatchTest ($script:sleeps -notcontains 300) 'exhaustion does not block the watcher for five minutes'
Assert-WatchTest ($script:lastState.reason -eq 'RESTART_EXHAUSTED') 'terminal reason is explicit'
$staticBefore = $script:staticCalls
Invoke-DevReloadCycle @('main\resources\static\episode.js')
Assert-WatchTest ($script:staticCalls -eq ($staticBefore + 1)) 'static delivery continues after restart exhaustion'

$exhaustedEpisode = $script:RestartEpisodeId
$reset = Reset-DevRestartEpisode -EpisodeId $exhaustedEpisode -Reason explicit-request
Assert-WatchTest (-not $reset -and $script:RestartExhausted) 'same episode cannot reset its own budget'
$reset = Reset-DevRestartEpisode -EpisodeId 'fixture-explicit-resume' -Reason explicit-request
Assert-WatchTest ($reset -and -not $script:RestartExhausted -and $script:RestartFailures -eq 0) 'new explicit request opens a new episode'

# Build failures remain failures but are never restart attempts or restart
# failures, even when repeated three times. Keep the earlier fail-streak assert.
$restartsBefore = $script:restartCalls
function Invoke-DevCompile { throw 'compile-failed exit=1' }
foreach ($attempt in 1..3) { Invoke-DevReloadCycle @('main\java\Compile.java') }
Assert-WatchTest ($script:restartCalls -eq $restartsBefore) 'three compile failures never invoke restart'
Assert-WatchTest ($script:RestartFailures -eq 0 -and -not $script:RestartExhausted) 'compile failures cannot exhaust restart budget'
Assert-WatchTest ($script:lastState.status -eq 'failed') 'compile failure remains failed rather than waiting'

function Invoke-DevCompile { $script:compileCalls++ }
function Invoke-DevSpringRestart { $script:restartCalls++; throw 'spring-restart-failed exit=1 reason=launcher-already-running stage=PREFLIGHT' }
Invoke-DevReloadCycle @('main\java\Deferred.java')
Assert-WatchTest ($script:RestartFailures -eq 0) 'launcher deferral cannot consume restart failure budget'
function Invoke-DevSpringRestart { $script:restartCalls++; throw 'spring-restart-failed exit=1 reason=meta-display-port-conflict stage=PREFLIGHT' }
Invoke-DevReloadCycle @('main\java\Preflight.java')
Assert-WatchTest ($script:RestartFailures -eq 0) 'preflight refusal before restart cannot consume restart budget'

$reset = Reset-DevRestartEpisode -EpisodeId 'fixture-verified-new-cause' -Reason verified-new-cause
Assert-WatchTest ($reset) 'verified new cause may open an independent episode'
function Invoke-DevSpringRestart { $script:restartCalls++ }
function Test-DevSocketReady { return $true }
Invoke-DevReloadCycle @('main\java\Ready.java')
Assert-WatchTest ($script:lastState.status -eq 'ready' -and $script:RestartFailures -eq 0) 'successful restart stays ready and clears consecutive failures'

# --- Production 18180 isolation & static-lane protection checks ---
$fixtureIso = Join-Path ([IO.Path]::GetTempPath()) ('devwatch-iso-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path (Join-Path $fixtureIso 'run\g2-runtime'), (Join-Path $fixtureIso 'build\desktop-meta-display\resources\main\static'), (Join-Path $fixtureIso 'build\desktop-rag-launcher\resources\main\static') | Out-Null
[IO.File]::WriteAllText((Join-Path $fixtureIso 'run\g2-runtime\current.json'), '{"release":"boot-c31807ff610861f4cb59"}')
[IO.File]::WriteAllText((Join-Path $fixtureIso 'run\g2-runtime\source.json'), '{"classpath":"build/desktop-meta-display/resources/main"}')
[IO.File]::WriteAllText((Join-Path $fixtureIso 'run\g2-runtime\dev.json'), '{"release":"boot-4365366f898af0dcbcd5","port":18190}')
$priorRoot = $script:RagRoot
$priorTarget = $script:WatchTarget
$priorPort = $script:WatchPort
$priorMeta = $script:WatchMetaDisplay
$priorAllowMain = $script:WatchAllowMain
try {
    $script:RagRoot = $fixtureIso
    $script:WatchTarget = 'main'
    $script:WatchPort = 18180
    $script:WatchMetaDisplay = $true
    $script:WatchAllowMain = $false
    $compileBefore = $script:compileCalls
    $restartBefore = $script:restartCalls
    $staticBefore = $script:staticCalls
    Invoke-DevReloadCycle @('main\java\MainProtected.java')
    Assert-WatchTest ($script:compileCalls -eq $compileBefore -and $script:restartCalls -eq $restartBefore) 'managed main 18180 skips SPRING compile and restart'
    Assert-WatchTest ($script:lastState.status -eq 'deferred' -and $script:lastState.reason -eq 'managed-main-18180-protected') 'managed main 18180 SPRING deferral recorded'
    Invoke-DevReloadCycle @('main\resources\static\js\chat.js')
    Assert-WatchTest ($script:staticCalls -eq $staticBefore) 'managed main 18180 skips STATIC sync'
    Assert-WatchTest ($null -eq (Resolve-DevServedStaticDir)) 'Resolve-DevServedStaticDir returns null when managed main is protected'

    Remove-Item -LiteralPath (Join-Path $fixtureIso 'run\g2-runtime\current.json') -Force
    Assert-WatchTest ($null -eq (Resolve-DevServedStaticDir)) 'Resolve-DevServedStaticDir protects desktop-meta-display when source.json exists'
    $script:WatchAllowMain = $true
    Assert-WatchTest ($null -eq (Resolve-DevServedStaticDir)) 'Resolve-DevServedStaticDir still protects desktop-meta-display when source.json exists even with -AllowMainWatch'
    $script:WatchAllowMain = $false

    $script:WatchTarget = 'dev'
    $script:WatchPort = 18190
    $script:WatchMetaDisplay = $false
    Assert-WatchTest ($null -eq (Resolve-DevServedStaticDir)) 'Resolve-DevServedStaticDir skips static copy when dev 18190 uses packaged boot-jar release'
} finally {
    $script:RagRoot = $priorRoot
    $script:WatchTarget = $priorTarget
    $script:WatchPort = $priorPort
    $script:WatchMetaDisplay = $priorMeta
    $script:WatchAllowMain = $priorAllowMain
    Remove-Item -LiteralPath $fixtureIso -Recurse -Force -ErrorAction SilentlyContinue
}

# Regression: var\ and out\ runtime/build outputs must match Test-IgnoredPath (tier=NONE) without hiding source names containing var/out.
Assert-WatchTest (Test-IgnoredPath 'C:\AbandonWare\demo-1\demo-1\src\var\port-reload\last-result.json') 'Test-IgnoredPath ignores var directory artifacts'
Assert-WatchTest (Test-IgnoredPath 'C:\AbandonWare\demo-1\demo-1\src\out\build.log') 'Test-IgnoredPath ignores out directory artifacts'
Assert-WatchTest (-not (Test-IgnoredPath 'C:\AbandonWare\demo-1\demo-1\src\main\java\com\example\lms\VarHelper.java')) 'Test-IgnoredPath keeps source files with var in filename'
Assert-WatchTest (-not (Test-IgnoredPath 'main\java\com\example\lms\out\Router.java')) 'Test-IgnoredPath keeps nested source directory named out'
Assert-WatchTest (-not (Test-IgnoredPath 'C:\AbandonWare\demo-1\demo-1\src\main\resources\static\var\view.js')) 'Test-IgnoredPath keeps static directory named var'
Assert-WatchTest ((Get-ReloadTier @('var\dev-reload\dev-reload.log')) -eq 'NONE') 'var writes never trigger a SPRING rebuild'
Assert-WatchTest ((Get-ReloadTier @('out\temp\report.txt')) -eq 'NONE') 'out writes never trigger a SPRING rebuild'
Assert-WatchTest ((Get-ReloadTier @('main\java\com\example\lms\out\Router.java')) -eq 'SPRING') 'nested out Java package triggers SPRING'
Assert-WatchTest ((Get-ReloadTier @('main\resources\static\var\view.js')) -eq 'STATIC') 'nested var static directory triggers STATIC'

Write-Host ("PASS: {0} dev reload watcher contract checks" -f $script:passed)
