# orchestrator_tests.ps1 - prl-04 lane (PORT-AWARE-RELOAD-CONTRACT D04)
# Mock injection only; temp ports 25000-25999; no live server / real gradle. PS 5.1.
$ErrorActionPreference = 'Stop'
$testsDir = $PSScriptRoot
$portReloadDir = Split-Path $testsDir -Parent
$scriptsDir = Split-Path $portReloadDir -Parent
$modPath = Join-Path $scriptsDir 'port_aware_reload.ps1'

$script:pass = 0; $script:fail = 0
function T([string]$name, [scriptblock]$body) {
    try { & $body; $script:pass++; Write-Output "PASS $name" }
    catch { $script:fail++; Write-Output ("FAIL {0} :: {1}" -f $name, $_.Exception.Message) }
}
function Assert($cond, [string]$msg) { if (-not $cond) { throw $msg } }

if (Test-Path -LiteralPath $modPath) { . $modPath }

# ---- mock state + injected helpers (contract section 3 signatures) ----
function New-MockState {
    @{
        impact=[pscustomobject]@{tier='SPRING';serviceIds=@('meta-display-spring');restartServiceIds=@('meta-display-spring');staticLanes=@();ignored=@();reasons=@('mock')}
        registry=[pscustomobject]@{ok=$true;reason='ok';schema='awx.port-registry.v1';services=@();raw=$null}
        allowed=[pscustomobject]@{allowed=$true;reason='ok';retryAfterSec=0}
        lockEnter=[pscustomobject]@{ok=$true;lockPath='var\port-reload\reload.lock.json'}
        lane=[pscustomobject]@{lane='meta-display';action='RESTARTED';reason='ok';ports=@(25001);health=[pscustomobject]@{ok=$true;status=200};evidence=@('mock')}
        verify=[pscustomobject]@{ok=$true;verifyExit=0;smoke=@();freshness=@();evidence=@()}
        compile=[pscustomobject]@{ok=$true;exit=0;reason='ok';ms=1}
        devwatch=$false; gradleBusy=$false
        lockEntered=0; lockExited=0; metaCalled=0; g2Called=0; llmCalled=0; bridgeCalled=0; bridgeTargets=@()
        bridgeResult=@{lane='bridge-dev';action='RESTARTED';reason='STARTED';target='dev';port=18190;ports=@(18190,18191)}
        verifyCalled=0; verifyTier=''; verifySvcIds=@(); verifyPaths=@(); written=0; lastResult=$null; compileCalled=0
        impactPaths=@(); allowedSvcIds=@()
    }
}
$script:M = New-MockState

function Get-PortRegistry { param([string]$Path) $script:M.registry }
function Get-PortService { param([string]$Id,$Registry) [pscustomobject]@{ok=$true;reason='ok';service=$null} }
function Test-PortRegistry { param($Registry) [pscustomobject]@{ok=$true;errors=@()} }
function Get-PortOwner { param([int]$Port) $null }
function Wait-PortFree { param([int]$Port,[int]$TimeoutSec,[int]$PollMs) [pscustomobject]@{ok=$true;waitedMs=0;owner=$null} }
function Wait-PortListen { param([int]$Port,[int]$TimeoutSec) [pscustomobject]@{ok=$true;waitedMs=0;owner=$null} }
function Test-HttpHealth { param([string]$Url,[int]$ExpectStatus,[int]$TimeoutSec) [pscustomobject]@{ok=$true;status=200;ms=1;error=$null} }
function Wait-ServiceReady { param([int[]]$Ports,[string[]]$HealthUrls,[int]$TimeoutSec) [pscustomobject]@{ok=$true;ports=@();health=@();waitedMs=0} }
function Get-ChangeImpact { param([string[]]$Paths,$Registry) $script:M.impactPaths=@($Paths); $script:M.impact }
function Test-ReloadAllowed { param([string]$ServiceId,[bool]$Elevated) $script:M.allowedSvcIds+=$ServiceId; $script:M.allowed }
function Enter-ReloadLock { param([string]$Owner,[string]$Reason,[int]$TimeoutSec) $script:M.lockEntered++; $script:M.lockEnter }
function Exit-ReloadLock { param([string]$Owner) $script:M.lockExited++; [pscustomobject]@{ok=$true} }
function Add-ReloadRequest { [pscustomobject]@{ok=$true} }
function Get-DebouncedBatch { param([int]$DebounceSec) [pscustomobject]@{ok=$true;paths=@()} }
function Invoke-MetaDisplayLane { param($Impact,[switch]$DryRun) $script:M.metaCalled++; $script:M.lane }
function Invoke-G2Lane { param($Impact,[switch]$DryRun) $script:M.g2Called++; $script:M.lane }
function Invoke-LlmRagLane { param($Impact,[switch]$DryRun) $script:M.llmCalled++; $script:M.lane }
function Invoke-PostReloadVerify { param([string]$Tier,[string[]]$ServiceIds,[string[]]$Paths=@(),[switch]$DryRun) $script:M.verifyCalled++; $script:M.verifyTier=$Tier; $script:M.verifySvcIds=@($ServiceIds); $script:M.verifyPaths=@($Paths); $script:M.verify }
$realInvokePrlBridge = ${function:Invoke-PrlBridge}
function Write-ReloadResult { param($Result) $script:M.written++; $script:M.lastResult=$Result; [pscustomobject]@{ok=$true} }
# Orchestrator-internal probes/gates (overridden here so tests never touch live processes or gradle)
function Test-PrlDevWatchActive { param([string[]]$ServiceIds=@()) $script:M.devwatch }
function Test-PrlGradleBusy { param([string]$Root) $script:M.gradleBusy }
function Invoke-PrlCompileGate { param([string]$Root,[string]$LogDir) $script:M.compileCalled++; $script:M.compile }
function Invoke-PrlBridge { param([string]$Target='main',[string]$Caller='orchestrator',[switch]$Force) $script:M.bridgeCalled++; $script:M.bridgeTargets+=$Target; $script:M.bridgeResult }

# ---------------- cases ----------------
T 'spring-restart-happy-exit0' {
    $script:M = New-MockState
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 0) "exit=$($r.exitCode) reason=$($r.reason)"
    Assert ($r.action -eq 'RESTARTED') "action=$($r.action)"
    Assert ($script:M.metaCalled -eq 1) "metaCalled=$($script:M.metaCalled)"
    Assert ($script:M.lockEntered -eq 1 -and $script:M.lockExited -eq 1) "lock enter=$($script:M.lockEntered) exit=$($script:M.lockExited)"
    Assert ($script:M.written -ge 1) "written=$($script:M.written)"
}
T 'none-tier-noop-exit0' {
    $script:M = New-MockState
    $script:M.impact = [pscustomobject]@{tier='NONE';serviceIds=@();restartServiceIds=@();staticLanes=@();ignored=@();reasons=@('docs')}
    $r = Invoke-PortAwareReload -Paths 'docs\a.md' -Owner 't'
    Assert ($r.exitCode -eq 0) "exit=$($r.exitCode)"
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($script:M.metaCalled -eq 0 -and $script:M.lockEntered -eq 0) "no lane/lock expected"
}
T 'static-tier-verify-only-exit0' {
    $script:M = New-MockState
    $script:M.impact = [pscustomobject]@{tier='STATIC';serviceIds=@('g2-display-static');restartServiceIds=@();staticLanes=@('g2-display-static');ignored=@();reasons=@('static')}
    $r = Invoke-PortAwareReload -Paths 'main\resources\static\assets\g2-display\a.js' -Owner 't'
    Assert ($r.exitCode -eq 0) "exit=$($r.exitCode)"
    Assert ($r.action -eq 'VERIFY_ONLY') "action=$($r.action)"
    Assert ($script:M.verifyCalled -eq 1 -and $script:M.verifyTier -eq 'STATIC') "verifyTier=$($script:M.verifyTier)"
    Assert (@($script:M.verifyPaths) -contains 'main\resources\static\assets\g2-display\a.js') "verifyPaths=$($script:M.verifyPaths -join ',')"
    Assert ($script:M.lockEntered -eq 0) "static must not take lock"
}
T 'static-verify-fail-exit5' {
    $script:M = New-MockState
    $script:M.impact = [pscustomobject]@{tier='STATIC';serviceIds=@('g2-display-static');restartServiceIds=@();staticLanes=@('g2-display-static');ignored=@();reasons=@()}
    $script:M.verify = [pscustomobject]@{ok=$false;verifyExit=1;smoke=@();freshness=@();evidence=@()}
    $r = Invoke-PortAwareReload -Paths 'main\resources\static\x.js' -Owner 't'
    Assert ($r.exitCode -eq 5) "exit=$($r.exitCode)"
}
T 'devwatch-active-noop-exit0' {
    $script:M = New-MockState
    $script:M.devwatch = $true
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 0) "exit=$($r.exitCode)"
    Assert ($r.reason -eq 'devwatch-active') "reason=$($r.reason)"
    Assert ($script:M.lockEntered -eq 0 -and $script:M.metaCalled -eq 0) "devwatch noop must skip lock+lane"
}
T 'reload-not-allowed-deferred-exit2' {
    $script:M = New-MockState
    $script:M.allowed = [pscustomobject]@{allowed=$false;reason='live-test-window-active';retryAfterSec=60}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 2) "exit=$($r.exitCode)"
    Assert ($r.action -eq 'DEFERRED') "action=$($r.action)"
    Assert ($script:M.lockEntered -eq 0) "refused before lock"
}
T 'lock-busy-deferred-exit2' {
    $script:M = New-MockState
    $script:M.lockEnter = [pscustomobject]@{ok=$false;lockPath=''}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 2) "exit=$($r.exitCode)"
    Assert ($script:M.lockExited -eq 0) "no unlock when lock not held"
    Assert ($script:M.metaCalled -eq 0) "lane must not run"
}
T 'gradle-busy-deferred-exit2' {
    $script:M = New-MockState
    $script:M.gradleBusy = $true
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 2) "exit=$($r.exitCode)"
    Assert ($r.reason -eq 'gradle-busy') "reason=$($r.reason)"
    Assert ($script:M.lockExited -eq 1) "lock must release after deferral"
    Assert ($script:M.compileCalled -eq 0) "compile must not run"
}
T 'compile-fail-exit3' {
    $script:M = New-MockState
    $script:M.compile = [pscustomobject]@{ok=$false;exit=1;reason='compile-failed';ms=1}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 3) "exit=$($r.exitCode)"
    Assert ($script:M.metaCalled -eq 0) "lane must not run on compile fail"
    Assert ($script:M.lockExited -eq 1) "lock released"
    Assert ($script:M.written -ge 1) "result still recorded"
}
T 'lane-blocked-exit4' {
    $script:M = New-MockState
    $script:M.lane = [pscustomobject]@{lane='meta-display';action='BLOCKED';reason='BLOCKED_PORT_CONFLICT';ports=@();health=$null;evidence=@()}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 4) "exit=$($r.exitCode)"
    Assert ($script:M.lockExited -eq 1) "lock released"
}
T 'lane-deferred-exit2' {
    $script:M = New-MockState
    $script:M.lane = [pscustomobject]@{lane='meta-display';action='DEFERRED';reason='launcher-already-running';ports=@();health=$null;evidence=@()}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 2) "exit=$($r.exitCode)"
    Assert ($r.action -eq 'DEFERRED') "action=$($r.action)"
}
T 'verify-fail-exit5' {
    $script:M = New-MockState
    $script:M.verify = [pscustomobject]@{ok=$false;verifyExit=6;smoke=@();freshness=@();evidence=@()}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 5) "exit=$($r.exitCode)"
    Assert ($script:M.lockExited -eq 1) "lock released"
}
T 'lock-released-on-lane-throw' {
    $script:M = New-MockState
    function Invoke-MetaDisplayLane { param($Impact,[switch]$DryRun) $script:M.metaCalled++; throw 'lane-crash' }
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 4) "exit=$($r.exitCode)"
    Assert ($script:M.lockExited -eq 1) "finally must Exit-ReloadLock on exception"
}
T 'dependency-missing-exit10' {
    $script:M = New-MockState
    $spec = @([pscustomobject]@{file='FakeMissingLane.ps1';functions=@('Invoke-FakeMissingLane')})
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -HelperSpec $spec
    Assert ($r.exitCode -eq 10) "exit=$($r.exitCode)"
    Assert (@($r.missing) -contains 'FakeMissingLane.ps1') "missing=$($r.missing -join ',')"
    Assert ($script:M.lockEntered -eq 0) "must fail before lock"
}
T 'dryrun-plans-and-executes-nothing' {
    $script:M = New-MockState
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -DryRun
    Assert ($r.exitCode -eq 0) "exit=$($r.exitCode)"
    Assert ($r.action -eq 'DRY_RUN') "action=$($r.action)"
    Assert (@($r.steps).Count -ge 3) "plan steps=$(@($r.steps).Count)"
    Assert ($script:M.lockEntered -eq 0 -and $script:M.metaCalled -eq 0 -and $script:M.compileCalled -eq 0 -and $script:M.written -eq 0) "dry-run executed something"
}
T 'frompending-collects-paths' {
    $script:M = New-MockState
    $pd = Join-Path $env:TEMP ("prl04-pend-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $pd | Out-Null
    try {
        $req = [pscustomobject]@{schema='awx.port-reload-request.v1';owner='x';paths=@('main\java\Pending.java');at='2026-11-10T00:00:00+09:00';note='t'}
        [IO.File]::WriteAllText((Join-Path $pd 'a.json'), ($req | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-PortAwareReload -FromPending -PendingDir $pd -Owner 't' -Target 'main' -AllowMainRestart
        Assert ($r.exitCode -eq 0) "exit=$($r.exitCode)"
        Assert (@($script:M.impactPaths) -contains 'main\java\Pending.java') "paths=$($script:M.impactPaths -join ',')"
    } finally { Remove-Item -LiteralPath $pd -Recurse -Force -ErrorAction SilentlyContinue }
}
T 'multi-service-dedup-lanes' {
    $script:M = New-MockState
    function Invoke-MetaDisplayLane { param($Impact,[switch]$DryRun) $script:M.metaCalled++; $script:M.lane }
    $script:M.impact = [pscustomobject]@{tier='SPRING';serviceIds=@('meta-display-spring','g2-preview-18790');restartServiceIds=@('meta-display-spring','g2-preview-18790');staticLanes=@();ignored=@();reasons=@()}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 0) "exit=$($r.exitCode) reason=$($r.reason)"
    Assert ($script:M.metaCalled -eq 1 -and $script:M.g2Called -eq 1) "meta=$($script:M.metaCalled) g2=$($script:M.g2Called)"
}
T 'no-lane-for-service-exit4' {
    $script:M = New-MockState
    $script:M.impact = [pscustomobject]@{tier='SPRING';serviceIds=@('mystery-svc');restartServiceIds=@('mystery-svc');staticLanes=@();ignored=@();reasons=@()}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't'
    Assert ($r.exitCode -eq 4) "exit=$($r.exitCode)"
}
T 'entry-file-dryrun-single-json' {
    # -File + -DryRun -Json: one JSON on stdout, process exit == json.exitCode.
    # Safe at any lane-landing state (deps missing -> exit 10 JSON; all present -> DRY_RUN plan).
    $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $out = & $ps -NoLogo -NoProfile -ExecutionPolicy Bypass -File $modPath -Paths 'main\java\X.java' -DryRun -Json 2>$null
    $code = $LASTEXITCODE
    $lines = @($out | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) })
    Assert ($lines.Count -eq 1) "stdout lines=$($lines.Count) expected 1 :: $($out -join '|')"
    $j = $lines[0] | ConvertFrom-Json
    Assert ($j.schema -eq 'awx.port-reload-result.v1') "schema=$($j.schema)"
    Assert ($code -eq $j.exitCode) "proc exit=$code json exitCode=$($j.exitCode)"
    Assert ($j.action -in @('DRY_RUN','BLOCKED')) "action=$($j.action)"
}
T 'result-schema-fields' {
    $script:M = New-MockState
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Reason 'why'
    $j = $r | ConvertTo-Json -Depth 10 -Compress | ConvertFrom-Json
    Assert ($j.schema -eq 'awx.port-reload-result.v1') "schema=$($j.schema)"
    Assert ($null -ne $j.exitCode -and $null -ne $j.tier -and $null -ne $j.steps) "missing fields"
}
T 'spring-dev-routes-to-dev-bridge-18190-zero-main-calls' {
    $script:M = New-MockState
    $script:M.impact = [pscustomobject]@{tier='SPRING';target='dev';ownerServiceIds=@('meta-display-spring','spring-dev');serviceIds=@('spring-dev');restartServiceIds=@('spring-dev');staticLanes=@();holdReasons=@();ignored=@();reasons=@('dev')}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'dev'
    Assert ($r.exitCode -eq 0 -and $r.action -eq 'RESTARTED') "exit=$($r.exitCode) action=$($r.action) reason=$($r.reason)"
    Assert ($script:M.bridgeCalled -eq 1 -and $script:M.bridgeTargets[0] -eq 'dev') "bridgeTargets=$($script:M.bridgeTargets -join ',')"
    Assert ($script:M.metaCalled -eq 0) "metaCalled must be 0, got $($script:M.metaCalled)"
}
T 'bypassed-classifier-main-on-dev-target-blocked-exit2' {
    $script:M = New-MockState
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'dev'
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED') "exit=$($r.exitCode) action=$($r.action)"
    Assert ($r.reason -eq 'target-service-mismatch') "reason=$($r.reason)"
    Assert ($script:M.lockEntered -eq 0 -and $script:M.compileCalled -eq 0 -and $script:M.metaCalled -eq 0) 'must block before lock/compile/lane'
}
T 'bypassed-classifier-unmapped-config-blocks-main-exit2' {
    $script:M = New-MockState
    $r = Invoke-PortAwareReload -Paths 'configs\agent-test-model-policy.yaml' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED') "exit=$($r.exitCode) action=$($r.action)"
    Assert ($r.reason -eq 'unmapped-main-restart-intent') "reason=$($r.reason)"
    Assert ($script:M.lockEntered -eq 0 -and $script:M.compileCalled -eq 0 -and $script:M.metaCalled -eq 0) 'unmapped path must make 0 main calls'
}
T 'bypassed-classifier-outside-root-blocks-main-exit2' {
    $script:M = New-MockState
    $r = Invoke-PortAwareReload -Paths 'C:\other\place\X.java' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED') "exit=$($r.exitCode) action=$($r.action)"
    Assert ($r.reason -eq 'unmapped-main-restart-intent') "reason=$($r.reason)"
    Assert ($script:M.metaCalled -eq 0 -and $script:M.compileCalled -eq 0) 'outside-root path must make 0 main calls'
}
T 'bypassed-classifier-prod-artifact-blocks-main-exit2' {
    $script:M = New-MockState
    $r = Invoke-PortAwareReload -Paths 'run\g2-runtime\releases\boot-c31807ff610861f4cb59\app.jar' -Owner 't' -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED') "exit=$($r.exitCode) action=$($r.action)"
    Assert ($script:M.metaCalled -eq 0 -and $script:M.lockEntered -eq 0) 'prod release artifact must make 0 main calls'
}
T 'strict-missing-main-intent-blocked-exit2' {
    $script:M = New-MockState
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main'
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED' -and $r.reason -eq 'main-restart-requires-explicit-main-intent') "exit=$($r.exitCode) reason=$($r.reason)"
    $rUser = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't' -Target 'main' -Caller 'user'
    Assert ($rUser.exitCode -eq 2 -and $rUser.action -eq 'BLOCKED' -and $rUser.reason -eq 'main-restart-requires-explicit-main-intent') "caller=user without -AllowMainRestart must still block: exit=$($rUser.exitCode) reason=$($rUser.reason)"
    Assert ($script:M.metaCalled -eq 0 -and $script:M.lockEntered -eq 0) 'target=main without -AllowMainRestart must make 0 calls'
}
T 'dot-sourced-omitted-target-blocks-legacy-main-classifier-exit2' {
    $script:M = New-MockState
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't'
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED' -and $r.reason -eq 'target-service-mismatch') "exit=$($r.exitCode) reason=$($r.reason)"
    Assert ($script:M.metaCalled -eq 0 -and $script:M.lockEntered -eq 0 -and $script:M.compileCalled -eq 0) 'omitted target must block legacy main classifier before lock'
}
T 'bridge-main-blocks-when-pending-main-reconcile-marker-present' {
    $tmp = Join-Path $env:TEMP ("prl04-reconcile-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path (Join-Path $tmp 'run\g2-runtime') | Out-Null
    try {
        [IO.File]::WriteAllText((Join-Path $tmp 'run\g2-runtime\pending-main-launch.json'), '{"pid":45724}', (New-Object System.Text.UTF8Encoding($false)))
        $br = & $realInvokePrlBridge -Target 'main' -Root $tmp
        Assert ($br.action -eq 'BLOCKED' -and $br.reason -eq 'runtime-requires-reconciliation:pending-main-launch') "action=$($br.action) reason=$($br.reason)"
    } finally { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
}
T 'mixed-main-and-dev-targets-blocked-exit2' {
    $script:M = New-MockState
    $script:M.impact = [pscustomobject]@{tier='SPRING';serviceIds=@('meta-display-spring','spring-dev');restartServiceIds=@('meta-display-spring','spring-dev');staticLanes=@();ignored=@();reasons=@()}
    $r = Invoke-PortAwareReload -Paths 'main\java\Foo.java' -Owner 't'
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED' -and $r.reason -eq 'mixed-deployment-targets') "exit=$($r.exitCode) reason=$($r.reason)"
    Assert ($script:M.metaCalled -eq 0 -and $script:M.bridgeCalled -eq 0) 'mixed targets must execute 0 lanes'
}
T 'real-cli-dryrun-verifies-ports-commands-and-holds' {
    $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $jDev = (& $ps -NoLogo -NoProfile -ExecutionPolicy Bypass -File $modPath -Paths 'main\java\X.java' -DryRun -Json 2>$null | Select-Object -Last 1) | ConvertFrom-Json
    Assert (@($jDev.restartServiceIds) -contains 'spring-dev' -and @($jDev.restartServiceIds) -notcontains 'meta-display-spring') "dev restartServiceIds=$($jDev.restartServiceIds -join ',')"
    Assert (@($jDev.targetPorts) -contains 18190 -and @($jDev.targetPorts) -notcontains 18180) "dev targetPorts=$($jDev.targetPorts -join ',')"
    Assert (($jDev.plannedCommands -join ' ') -match '--target dev') "dev plannedCommands=$($jDev.plannedCommands -join ';')"

    $jUnmapped = (& $ps -NoLogo -NoProfile -ExecutionPolicy Bypass -File $modPath -Paths 'configs\agent-test-model-policy.yaml' -DryRun -Json 2>$null | Select-Object -Last 1) | ConvertFrom-Json
    Assert (@($jUnmapped.restartServiceIds).Count -eq 0) "unmapped restartServiceIds=$($jUnmapped.restartServiceIds -join ',')"
    Assert (($jUnmapped.holdReasons -join ';') -match 'unmapped-path') "unmapped holdReasons=$($jUnmapped.holdReasons -join ';')"

    $jOutside = (& $ps -NoLogo -NoProfile -ExecutionPolicy Bypass -File $modPath -Paths 'C:\other\place\X.java' -DryRun -Json 2>$null | Select-Object -Last 1) | ConvertFrom-Json
    Assert (@($jOutside.restartServiceIds).Count -eq 0) "outside restartServiceIds=$($jOutside.restartServiceIds -join ',')"
    Assert (($jOutside.holdReasons -join ';') -match 'outside-root') "outside holdReasons=$($jOutside.holdReasons -join ';')"
}

Write-Output "RESULT pass=$script:pass fail=$script:fail"
if ($script:fail -gt 0) { exit 1 } else { exit 0 }
