#requires -Version 5.1
<#
.SYNOPSIS
  Bounded non-destructive contract test for check_and_autostart_services.ps1.
.DESCRIPTION
  Validates PowerShell 5.1 parseability, dependency ordering, -Only CSV routing,
  MemSync/LiveState freshness, ticker recovery, and RuleBreaker idempotency.
  Real sweeps use DryRun. Recovery decisions use mocked OS boundaries.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$Target = Join-Path $PSScriptRoot 'check_and_autostart_services.ps1'
$PowerShellExe = Join-Path $PSHOME 'powershell.exe'
$results = New-Object System.Collections.ArrayList

function Add-TestResult([string]$Name, [bool]$Pass, [string]$Detail = '') {
  $status = if ($Pass) { 'PASS' } else { 'FAIL' }
  [void]$results.Add([pscustomobject]@{Name=$Name; Status=$status; Detail=$Detail})
  Write-Output ("{0}: {1}{2}" -f $status, $Name, $(if ($Detail) { ' | ' + $Detail } else { '' }))
}

function Invoke-Sweep([string[]]$ArgumentList) {
  $output = & $PowerShellExe -NoProfile -ExecutionPolicy Bypass -File $Target @ArgumentList 2>&1 | Out-String
  $code = $LASTEXITCODE
  return [pscustomobject]@{ Output = $output; ExitCode = $code }
}

function Get-FirstIndex([string]$Text, [string]$Needle) {
  return $Text.IndexOf($Needle, [StringComparison]::Ordinal)
}

Add-TestResult 'target script exists' (Test-Path -LiteralPath $Target -PathType Leaf) $Target

$parseErrors = $null
$tokens = $null
$ast = $null
if (Test-Path -LiteralPath $Target -PathType Leaf) {
  $ast = [System.Management.Automation.Language.Parser]::ParseFile($Target, [ref]$tokens, [ref]$parseErrors)
}
Add-TestResult 'PowerShell 5.1 parser accepts target' ($null -ne $parseErrors -and $parseErrors.Count -eq 0) ("errors=" + $(if ($null -eq $parseErrors) { 'unavailable' } else { $parseErrors.Count }))

$text = if (Test-Path -LiteralPath $Target -PathType Leaf) { Get-Content -LiteralPath $Target -Raw -Encoding UTF8 } else { '' }
$orderRegex = '\$ComponentOrder\s*=\s*@\(''Caddy'',''Spring'',''Ollama'',''RuleBreaker'',''MemSync'',''LiveState'',''DevinDispatchWatch'',''DevinSubTick''\)'
Add-TestResult 'dependency order contract is exact' ($text -match $orderRegex)
Add-TestResult '-Only string-array parameter exists' ($text -match '\[string\[\]\]\$Only\s*=\s*@\(\)') '[string[]]$Only = @()'
Add-TestResult 'MemSync 600-second stale threshold exists' ($text -match '\$MemSyncMaxHeartbeatAgeSec\s*=\s*600') 'memsync age > 600s is stale'
Add-TestResult 'MemSync strict LastTaskResult check exists' ($text -match 'LastTaskResult\s*-ne\s*0') 'LastTaskResult != 0 is unhealthy'
Add-TestResult 'LiveState boot-time and 1800-second checks exist' (($text -match '\$LiveStateMaxAgeSec\s*=\s*1800') -and ($text -match 'LastBootUpTime') -and ($text -match '\$mtime\s*-lt\s*\$boot')) 'mtime < LastBootUpTime or age > 1800s'
Add-TestResult 'readiness waits are implemented' (([regex]::Matches($text, 'Wait-ForCondition')).Count -ge 8) ("Wait-ForCondition refs=" + ([regex]::Matches($text, 'Wait-ForCondition')).Count)
Add-TestResult 'single-sweep mutex and in-progress reuse guards exist' (($text -match 'AWX-Demo1-Autostart-Sweep-v2') -and ($text -match 'ALREADY_LAUNCHING_PRESERVED') -and ($text -match 'Test-OllamaRecoveryActive')) 'overlap serialization plus launcher-owner reuse'
Add-TestResult 'no process kill/stop primitive in sweep' (($text -notmatch 'Stop-Process') -and ($text -notmatch '\.Kill\s*\(')) 'never kills existing owners'
Add-TestResult 'hidden windowless launch contract exists' (($text -match "WindowStyle='Hidden'") -and ($text -match "'-WindowStyle','Hidden'")) 'W16 hidden child launches'

if ($ast -and $parseErrors.Count -eq 0) {
  & {
    # Load function definitions only. The production sweep entry point stays out of this scope.
    foreach ($definition in $ast.EndBlock.Statements) {
      if ($definition -is [System.Management.Automation.Language.FunctionDefinitionAst]) {
        . ([scriptblock]::Create($definition.Extent.Text))
      }
    }
    $Tools = $Root
    $MemSyncMaxHeartbeatAgeSec = 600
    $LiveStateMaxAgeSec = 1800
    $DryRun = $false
    $HeadlessMode = $true
    $OllamaReadyTimeoutSec = 180
    $mock = @{ TaskState='Ready'; Busy=@{}; PoolAvailable=$true; Ticker=$false; ProcessReadable=$true
      ScriptPresent=$true; SchedulerStarts=0; DetachedStarts=0; Age=600; StatusOk=$true; TaskExit=0
      Health=200; Positive=200; Neutral=200; BranchHealthy=$true; LauncherActive=$false
      Boot=(Get-Date '2026-01-01T00:00:00'); Now=(Get-Date '2026-01-01T01:00:00'); SnapshotAge=1800 }

    function Test-Path { param($LiteralPath,$PathType) $mock.ScriptPresent }
    function Get-ScheduledTask {
      param($TaskName,$ErrorAction)
      if ($mock.TaskState -eq 'UNAVAILABLE') {
        Write-Error 'synthetic scheduler access denied' -Category PermissionDenied -ErrorAction $ErrorAction
      } elseif ($mock.TaskState -ne 'MISSING') {
        [pscustomobject]@{ State=$mock.TaskState }
      }
    }
    function Get-ScheduledTaskInfo {
      param([Parameter(ValueFromPipeline)]$Task)
      process { [pscustomobject]@{ LastTaskResult=$mock.TaskExit } }
    }
    function Find-ManagedProcesses($Needle,$ProcessNames,[switch]$RequireObservation) {
      if ($Needle -eq 'post_boot_rule_breaker.ps1' -and $mock.LauncherActive) { 'existing launcher' }
      if ($Needle -ne 'devin_sub') { return }
      if (-not $mock.ProcessReadable) { throw 'synthetic WMI access denied' }
      if ($mock.Ticker) { [pscustomobject]@{ CommandLine='pythonw.exe -B devin_sub.py tick-loop' } }
    }
    function Read-PythonStatus($ScriptPath,$Subcommand) {
      if ($Subcommand -eq 'pool-status' -and $mock.PoolAvailable) {
        [pscustomobject]@{ ok=$true; schema='managed-agent-pool.v1'; states=$mock.Busy; tickerAlive=0 }
      }
      if ($Subcommand -eq 'status' -and $mock.StatusOk) { [pscustomobject]@{ age_sec=$mock.Age } }
    }
    function Start-ScheduledTask($TaskName,$ErrorAction) { $mock.SchedulerStarts++; $mock.Ticker = $true }
    function Wait-ForCondition($Condition,$TimeoutSeconds,$PollMilliseconds) { & $Condition }
    function Start-Detached($FilePath,$Arguments,$Tag) {
      if ($Tag -ne 'rule-breaker') { throw "unexpected detached launch: $Tag" }
      $mock.DetachedStarts++
      $mock.RuleArgs = $Arguments
      $process = [pscustomobject]@{ ExitCode=0 }
      $process | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($Timeout) $true }
      $process
    }
    function Get-HttpStatus($Url,$TimeoutSeconds,$ValidateJson) {
      $status = switch -Wildcard ($Url) {
        '*:18290/health' { $mock.Health }
        '*:11437/api/ps' { $mock.Positive }
        '*:11438/api/ps' { $mock.Neutral }
        default { throw 'unexpected health URL' }
      }
      if ($status -ne 200 -or -not $ValidateJson) { return $status }
      $models = [pscustomobject]@{ models=@() }
      $body = if ($Url -like '*/health') {
        $neutral = if ($mock.BranchHealthy) { $models } else { [pscustomobject]@{ error='synthetic' } }
        [pscustomobject]@{ ok=$true; ollama=[pscustomobject]@{
          positive=[pscustomobject]@{ ps=$models }; neutral=[pscustomobject]@{ ps=$neutral } } }
      } else { $models }
      if (& $ValidateJson $body) { return 200 }
      return 0
    }
    function Get-CimInstance($ClassName,$Filter,$ErrorAction) {
      if ($ClassName -eq 'Win32_OperatingSystem') {
        if ($null -eq $mock.Boot) { throw 'synthetic boot time access denied' }
        return [pscustomobject]@{ LastBootUpTime=$mock.Boot }
      }
      return [pscustomobject]@{ ProcessId=441; Name='caddy.exe' }
    }
    function Get-Listeners($Port) { [pscustomobject]@{ OwningProcess=441 } }
    function Write-SweepTrace($ChildScript,$ChildPid,$Reused) { }
    function Get-Date { $mock.Now }
    function Get-Item($LiteralPath) { [pscustomobject]@{ LastWriteTime=$mock.Now.AddSeconds(-$mock.SnapshotAge) } }

    $caddy = @((Invoke-CaddyCheck).Status, (Invoke-CaddyCheck).Status)
    Add-TestResult 'healthy Caddy stays preserved across two checks' (($caddy -join ',') -eq 'ALREADY_RUNNING_PRESERVED,ALREADY_RUNNING_PRESERVED')

    $idle = Invoke-DevinSubTickCheck
    $mock.TaskState = 'UNAVAILABLE'
    $idleDenied = Invoke-DevinSubTickCheck
    Add-TestResult 'idle ticker is preserved with Ready task or denied scheduler' (
      $idle.Status -eq 'ALREADY_RUNNING_PRESERVED' -and $idle.Detail -match 'busy runs=0' -and
      $idleDenied.Status -eq 'ALREADY_RUNNING_PRESERVED' -and $idleDenied.Detail -match 'UNAVAILABLE' -and
      $mock.SchedulerStarts -eq 0)
    $mock.Busy = @{ PENDING=1; RUNNING=2; DISPATCHING=3 }
    $mock.ProcessReadable = $false
    Add-TestResult 'busy queue with denied scheduler and WMI never launches' ((Invoke-DevinSubTickCheck).Status -eq 'CHECK_DEFERRED')
    $mock.ProcessReadable = $true
    $mock.TaskState = 'Ready'
    $DryRun = $true
    $tickerPlan = Invoke-DevinSubTickCheck
    Add-TestResult 'Ready task with stranded work plans one repair' (
      $tickerPlan.Status -eq 'DRYRUN_WOULD_REPAIR' -and $tickerPlan.Detail -match 'busy runs=6' -and $mock.SchedulerStarts -eq 0)
    $DryRun = $false
    $repair = Invoke-DevinSubTickCheck
    $preserved = Invoke-DevinSubTickCheck
    Add-TestResult 'stranded work restarts once and a live ticker is reused' (
      $repair.Status -eq 'REPAIRED' -and $preserved.Status -eq 'ALREADY_RUNNING_PRESERVED' -and $mock.SchedulerStarts -eq 1)
    $mock.Ticker = $false
    $mock.PoolAvailable = $false
    Add-TestResult 'unreadable queue is deferred without a launch' (
      (Invoke-DevinSubTickCheck).Status -eq 'CHECK_DEFERRED' -and $mock.SchedulerStarts -eq 1)
    $mock.ScriptPresent = $false
    Add-TestResult 'missing ticker script fails without a launch' ((Invoke-DevinSubTickCheck).Status -eq 'CHECK_FAILED' -and $mock.SchedulerStarts -eq 1)
    $mock.ScriptPresent = $true

    $rb = @((Invoke-RuleBreakerCheck).Status, (Invoke-RuleBreakerCheck).Status)
    Add-TestResult 'healthy RuleBreaker and both GPUs are reused twice' (
      ($rb -join ',') -eq 'ALREADY_RUNNING_PRESERVED,ALREADY_RUNNING_PRESERVED' -and $mock.DetachedStarts -eq 0)
    $DryRun = $true
    $mock.Positive = 503
    $badPositive = (Invoke-RuleBreakerCheck).Status
    $mock.Positive = 200
    $mock.Neutral = 503
    $badNeutral = (Invoke-RuleBreakerCheck).Status
    $mock.Neutral = 200
    $mock.BranchHealthy = $false
    Add-TestResult 'either GPU or unhealthy RuleBreaker JSON requires repair with no DryRun launch' (
      $badPositive -eq 'DRYRUN_WOULD_REPAIR' -and $badNeutral -eq 'DRYRUN_WOULD_REPAIR' -and
      (Invoke-RuleBreakerCheck).Status -eq 'DRYRUN_WOULD_REPAIR' -and $mock.DetachedStarts -eq 0)
    $DryRun = $false
    $mock.Health = 429
    Add-TestResult 'RuleBreaker HTTP denial prevents launch' ((Invoke-RuleBreakerCheck).Status -eq 'CHECK_FAILED' -and $mock.DetachedStarts -eq 0)
    $mock.Health = 200
    $mock.LauncherActive = $true
    Add-TestResult 'RuleBreaker preserves an active recovery launcher' (
      (Invoke-RuleBreakerCheck).Status -eq 'ALREADY_LAUNCHING_PRESERVED' -and $mock.DetachedStarts -eq 0)
    $mock.LauncherActive = $false
    Add-TestResult 'RuleBreaker recovery calls the W11 launcher once with hidden headless arguments' (
      (Invoke-RuleBreakerCheck).Status -eq 'REPAIRED' -and $mock.DetachedStarts -eq 1 -and
      $mock.RuleArgs -contains '-Headless' -and $mock.RuleArgs -contains '-Json' -and
      $mock.RuleArgs -contains 'Hidden' -and $mock.RuleArgs -contains (Join-Path $Root 'scripts\post_boot_rule_breaker.ps1'))

    $mock.TaskState = 'UNAVAILABLE'
    $freshMemSync = (Get-MemSyncObservation).Ready
    $mock.Age = 601
    $staleMemSync = (Get-MemSyncObservation).Ready
    $mock.Age = 600
    $mock.StatusOk = $false
    Add-TestResult 'MemSync requires successful status and a heartbeat age at most 600 seconds' (
      $freshMemSync -and -not $staleMemSync -and -not (Get-MemSyncObservation).Ready)
    $freshLive = (Get-LiveStateObservation).Ready
    $mock.SnapshotAge = 1800.1
    $staleLive = (Get-LiveStateObservation).Ready
    $mock.SnapshotAge = 30
    $mock.Boot = $mock.Now.AddSeconds(-20)
    $prebootLive = (Get-LiveStateObservation).Ready
    $mock.Boot = $null
    Add-TestResult 'LiveState requires snapshot age at most 1800 seconds and verified post-boot mtime' (
      $freshLive -and -not $staleLive -and -not $prebootLive -and -not (Get-LiveStateObservation).Ready)
  }
}

$csvArgs = @('-Only','rulebreaker,livestate','-DryRun','-Headless','-Quiet')
$csvRun = Invoke-Sweep $csvArgs
$csvHasSelected = ($csvRun.Output.IndexOf('RuleBreaker:', [StringComparison]::Ordinal) -ge 0 -and $csvRun.Output.IndexOf('LiveState:', [StringComparison]::Ordinal) -ge 0)
$csvExcludesOthers = ($csvRun.Output.IndexOf('Caddy-HTTPS-443:', [StringComparison]::Ordinal) -lt 0 -and
                      $csvRun.Output.IndexOf('RAG-Backend-18180:', [StringComparison]::Ordinal) -lt 0 -and
                      $csvRun.Output.IndexOf('Ollama-Embed-11435:', [StringComparison]::Ordinal) -lt 0 -and
                      $csvRun.Output.IndexOf('MemSync:', [StringComparison]::Ordinal) -lt 0)
Add-TestResult '-Only CSV selects RuleBreaker and LiveState and -Quiet suppresses INFO' (
  $csvHasSelected -and $csvExcludesOthers -and $csvRun.Output -notmatch '\[INFO\]' -and $csvRun.Output -match 'SWEEP_RESULT:')

$badRun = Invoke-Sweep @('-Only','not-a-component','-DryRun','-Headless')
Add-TestResult '-Only rejects unknown components' ($badRun.ExitCode -ne 0 -and $badRun.Output -match 'INVALID_ONLY') ("exit=$($badRun.ExitCode)")

$dry1 = Invoke-Sweep @('-DryRun','-Headless')
$dryNoMutationStatus = ($dry1.Output -notmatch '\[(AUTOSTART_LAUNCHED|REPAIRED|REFRESHED)\]')
$dryExpectedExit = if ($dry1.Output -match '\[CHECK_FAILED\]') { 1 } else { 0 }
Add-TestResult 'full DryRun reports host health without mutations' (
  $dry1.ExitCode -eq $dryExpectedExit -and $dryNoMutationStatus -and $dry1.Output -match 'SWEEP_RESULT:') ("exit=$($dry1.ExitCode)")

$displayOrder = @('Caddy-HTTPS-443:','RAG-Backend-18180:','Ollama-Embed-11435:','RuleBreaker:','MemSync:','LiveState:','DevinDispatchWatch:','DevinSubTick:')
$indexes = @()
foreach ($name in $displayOrder) { $indexes += (Get-FirstIndex $dry1.Output $name) }
$orderPresent = $true
foreach ($idx in $indexes) { if ($idx -lt 0) { $orderPresent = $false } }
$orderIncreasing = $true
for ($i = 1; $i -lt $indexes.Count; $i++) { if ($indexes[$i] -le $indexes[$i - 1]) { $orderIncreasing = $false } }
Add-TestResult 'runtime output follows dependency order' ($orderPresent -and $orderIncreasing) ("indexes=" + ($indexes -join ','))

$lastSweep = Join-Path $Root 'var\autostart-sweep\last-sweep.json'
$jsonOrderOk = $false
$jsonDetail = 'missing'
if (Test-Path -LiteralPath $lastSweep -PathType Leaf) {
  try {
    $parsed = Get-Content -LiteralPath $lastSweep -Raw -Encoding UTF8 | ConvertFrom-Json -ErrorAction Stop
    $rows = @($parsed | ForEach-Object { $_ })
    $actual = @($rows | ForEach-Object { [string]$_.Component + ':' })
    $jsonOrderOk = ($actual.Count -eq $displayOrder.Count)
    if ($jsonOrderOk) {
      for ($i = 0; $i -lt $displayOrder.Count; $i++) { if ($actual[$i] -ne $displayOrder[$i]) { $jsonOrderOk = $false } }
    }
    $jsonDetail = "rows=$($actual.Count); order=$($actual -join ' -> ')"
  } catch {
    $jsonDetail = 'json parse failed: ' + $_.Exception.Message
  }
}
Add-TestResult 'machine-readable sweep JSON preserves dependency order' $jsonOrderOk $jsonDetail

$failed = @($results | Where-Object { $_.Status -eq 'FAIL' })
$passed = @($results | Where-Object { $_.Status -eq 'PASS' })
Write-Output ("TEST_SUMMARY: {0} pass, {1} fail" -f $passed.Count, $failed.Count)
if ($failed.Count -gt 0) { exit 1 }
exit 0
