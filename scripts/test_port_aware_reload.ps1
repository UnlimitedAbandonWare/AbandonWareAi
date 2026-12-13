#requires -Version 5.1
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'port_aware_reload.ps1')
. (Join-Path $PSScriptRoot 'port_reload/PortWait.ps1')

function Assert($Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function Test-Case([string]$Name, [scriptblock]$Body) {
    $script:calls = @()
    $script:leased = $false
    $script:artifact = 'FRESH'
    try { & $Body; $script:passed++; Write-Host "PASS $Name" }
    catch { $script:failed++; Write-Host "FAIL $Name :: $_" }
}
function Get-PortRegistry { @{ok=$true} }
function Get-PortService { param($Id, $Registry) @{ok=$true; service=@{ports=@{http=25150; companion=25151}}} }
function Get-ChangeImpact { param($Paths, $Registry) @{tier='SPRING'; serviceIds=@('meta-display-spring'); restartServiceIds=@('meta-display-spring'); staticLanes=@()} }
function Test-PrlDevWatchActive { $false }
function Test-PrlGradleBusy { param($Root) $false }
function Test-ReloadAllowed { param($ServiceId) @{allowed=$true} }
function Enter-ReloadLock { param($Owner, $Reason) $script:calls += 'lock'; @{ok=$true} }
function Exit-ReloadLock { param($Owner) $script:calls += 'unlock' }
function Invoke-PrlArtifactProbe { param($Root, $Port) $script:calls += 'probe'; @{artifactVerdict=$script:artifact; verdict='STALE_JVM'} }
function Invoke-PrlCompileGate { param($Root, $LogDir) $script:calls += 'compile'; @{ok=$true; exit=0} }
function Invoke-MetaDisplayLane { param($Impact, $DryRun) $script:calls += 'lane'; @{action='RESTARTED'; reason='ok'} }
function Invoke-PostReloadVerify { param($Tier, $ServiceIds, $DryRun) $script:calls += 'verify'; @{ok=$true; verifyExit=0} }
function Write-ReloadResult { param($Result) $script:calls += 'write' }
function Get-PortLeaseOwner {
    param($Port, $LeaseDir)
    $script:calls += "lease-$Port"
    if ($Port -eq 25151) { if ($script:leased) { 'other-owner' } else { 'lane3' } }
}
$script:passed = 0
$script:failed = 0
$request = @{ Paths=@('main/java/Demo.java'); Owner='lane3'; HelperSpec=@(); Target='main'; AllowMainRestart=$true }

Test-Case 'dry run invokes no lease check, build probe, compile, or lane' {
    $script:leased = $true
    $r = Invoke-PortAwareReload @request -DryRun -SkipBuildIfFresh
    Assert ($r.exitCode -eq 0 -and $r.action -eq 'DRY_RUN') 'wrong dry-run result'
    Assert ($script:calls.Count -eq 0) "dry-run invoked $($script:calls -join ',')"
}
Test-Case 'opt-in skips compile for fresh artifact even when JVM verdict is stale' {
    $r = Invoke-PortAwareReload @request -SkipBuildIfFresh
    Assert ($r.exitCode -eq 0 -and $r.action -eq 'RESTARTED') 'restart did not finish'
    Assert ('probe' -in $script:calls -and 'compile' -notin $script:calls -and 'lane' -in $script:calls) 'wrong lifecycle for fresh artifact'
    Assert (@($r.steps | Where-Object { $_.name -eq 'compile' -and $_.status -eq 'skipped' }).Count -eq 1) 'missing compile skip evidence'
}
Test-Case 'stale or unavailable probe falls back to compile' {
    foreach ($verdict in @('STALE_JAR', $null)) {
        $script:artifact = $verdict
        $script:calls = @()
        $r = Invoke-PortAwareReload @request -SkipBuildIfFresh
        Assert ($r.exitCode -eq 0 -and 'probe' -in $script:calls -and 'compile' -in $script:calls) 'compile fallback missing'
    }
}
Test-Case 'default compiles without probing' {
    $r = Invoke-PortAwareReload @request
    Assert ($r.exitCode -eq 0 -and 'probe' -notin $script:calls -and 'compile' -in $script:calls) 'default compile behavior changed'
}
Test-Case 'foreign lease on companion port refuses before any build or lane' {
    $script:leased = $true
    $r = Invoke-PortAwareReload @request -SkipBuildIfFresh
    Assert ($r.exitCode -eq 2 -and $r.reason -eq 'foreign_port_lease_owner') 'foreign lease was not refused'
    Assert ('lease-25151' -in $script:calls -and 'lane' -notin $script:calls -and 'compile' -notin $script:calls -and 'probe' -notin $script:calls) 'refusal did not protect the lane'
}
Test-Case 'dev target blocks bypassed meta-display-spring impact before lease, build, or lane' {
    $devReq = @{ Paths=@('main/java/Demo.java'); Owner='lane3'; HelperSpec=@(); Target='dev' }
    $r = Invoke-PortAwareReload @devReq
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED' -and $r.reason -eq 'target-service-mismatch') 'dev target did not block main service'
    Assert ((@($script:calls | Where-Object { $_ -ne 'write' }).Count -eq 0) -and ('write' -in $script:calls)) "unexpected calls: $($script:calls -join ',')"
}
Test-Case 'omitted target dot-sourced call blocks bypassed meta-display-spring impact before lease, build, or lane' {
    $omittedReq = @{ Paths=@('main/java/Demo.java'); Owner='lane3'; HelperSpec=@() }
    $r = Invoke-PortAwareReload @omittedReq
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED' -and $r.reason -eq 'target-service-mismatch') 'omitted target did not block bypassed main service'
    Assert ((@($script:calls | Where-Object { $_ -ne 'write' }).Count -eq 0) -and ('write' -in $script:calls)) "unexpected calls: $($script:calls -join ',')"
}
Test-Case 'outside-root path blocks bypassed meta-display-spring impact even with explicit main flags' {
    $badReq = @{ Paths=@('C:/other/project/Demo.java'); Owner='lane3'; HelperSpec=@() }
    $r = Invoke-PortAwareReload @badReq -Target 'main' -AllowMainRestart
    Assert ($r.exitCode -eq 2 -and $r.action -eq 'BLOCKED' -and $r.reason -eq 'unmapped-main-restart-intent') 'outside-root path was not blocked'
    Assert ((@($script:calls | Where-Object { $_ -ne 'write' }).Count -eq 0) -and ('write' -in $script:calls)) "unexpected calls: $($script:calls -join ',')"
}
Write-Host "RESULT pass=$script:passed fail=$script:failed"
if ($script:failed -gt 0 -or $script:passed -ne 8) { exit 1 }
exit 0
