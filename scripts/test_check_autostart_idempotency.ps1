#requires -Version 5.1
<#
.SYNOPSIS
  Bounded non-destructive contract test for check_and_autostart_services.ps1.
.DESCRIPTION
  Validates PowerShell 5.1 parseability, dependency ordering, -Only CSV routing,
  stale MemSync/LiveState detection logic, hidden-window launch contracts, and
  repeated healthy-Caddy invocations without changing the caddy process set.
  The only runtime mode mutating service state would be the production sweep;
  this test uses DryRun except for the healthy Caddy preservation probe, which
  is explicitly a no-touch/readiness check when Caddy is already healthy.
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

function Get-CaddyPidSet {
  return ((@(Get-CimInstance Win32_Process -Filter "Name='caddy.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object { [int]$_.ProcessId } | Sort-Object) -join ','))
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
$orderRegex = '\$ComponentOrder\s*=\s*@\(''Caddy'',''Spring'',''Ollama'',''MemSync'',''LiveState'',''DevinDispatchWatch'',''DevinSubTick''\)'
Add-TestResult 'dependency order contract is exact' ($text -match $orderRegex) 'Caddy -> Spring -> Ollama -> MemSync -> LiveState -> DevinDispatchWatch -> DevinSubTick'
Add-TestResult '-Only string-array parameter exists' ($text -match '\[string\[\]\]\$Only\s*=\s*@\(\)') '[string[]]$Only = @()'
Add-TestResult 'MemSync 600-second stale threshold exists' ($text -match '\$MemSyncMaxHeartbeatAgeSec\s*=\s*600') 'memsync age > 600s is stale'
Add-TestResult 'MemSync strict LastTaskResult check exists' ($text -match 'LastTaskResult\s*-ne\s*0') 'LastTaskResult != 0 is unhealthy'
Add-TestResult 'LiveState boot-time and 1800-second checks exist' (($text -match '\$LiveStateMaxAgeSec\s*=\s*1800') -and ($text -match 'LastBootUpTime') -and ($text -match '\$mtime\s*-lt\s*\$boot')) 'mtime < LastBootUpTime or age > 1800s'
Add-TestResult 'readiness waits are implemented' (([regex]::Matches($text, 'Wait-ForCondition')).Count -ge 8) ("Wait-ForCondition refs=" + ([regex]::Matches($text, 'Wait-ForCondition')).Count)
Add-TestResult 'single-sweep mutex and in-progress reuse guards exist' (($text -match 'AWX-Demo1-Autostart-Sweep-v2') -and ($text -match 'ALREADY_LAUNCHING_PRESERVED') -and ($text -match 'Test-OllamaRecoveryActive')) 'overlap serialization plus launcher-owner reuse'
Add-TestResult 'no process kill/stop primitive in sweep' (($text -notmatch 'Stop-Process') -and ($text -notmatch '\.Kill\s*\(')) 'never kills existing owners'
Add-TestResult 'hidden windowless launch contract exists' (($text -match "WindowStyle='Hidden'") -and ($text -match "'-WindowStyle','Hidden'")) 'W16 hidden child launches'

$beforeCaddy = Get-CaddyPidSet
$caddyCountBefore = if ([string]::IsNullOrWhiteSpace($beforeCaddy)) { 0 } else { @($beforeCaddy -split ',').Count }
if ($caddyCountBefore -eq 0) {
  Add-TestResult 'healthy caddy repeated invocation preserves process set' $true 'SKIP: no caddy.exe process present to compare'
} else {
  $caddyRun1 = Invoke-Sweep @('-Only','caddy','-Headless')
  $midCaddy = Get-CaddyPidSet
  $caddyRun2 = Invoke-Sweep @('-Only','caddy','-Headless')
  $afterCaddy = Get-CaddyPidSet
  $caddyStable = ($beforeCaddy -eq $midCaddy -and $beforeCaddy -eq $afterCaddy)
  $noLaunch = (($caddyRun1.Output + $caddyRun2.Output) -notmatch 'AUTOSTART_LAUNCHED')
  $caddyExitOk = ($caddyRun1.ExitCode -eq 0 -and $caddyRun2.ExitCode -eq 0)
  Add-TestResult 'healthy caddy repeated invocation preserves process set' ($caddyStable -and $noLaunch -and $caddyExitOk) ("pidset=$beforeCaddy; exits=$($caddyRun1.ExitCode),$($caddyRun2.ExitCode); noLaunch=$noLaunch")
}

$csvArgs = @('-Only','memsync,livestate','-DryRun','-Headless')
$csvRun = Invoke-Sweep $csvArgs
$csvHasSelected = ($csvRun.Output.IndexOf('MemSync:', [StringComparison]::Ordinal) -ge 0 -and $csvRun.Output.IndexOf('LiveState:', [StringComparison]::Ordinal) -ge 0)
$csvExcludesOthers = ($csvRun.Output.IndexOf('Caddy-HTTPS-443:', [StringComparison]::Ordinal) -lt 0 -and
                      $csvRun.Output.IndexOf('RAG-Backend-18180:', [StringComparison]::Ordinal) -lt 0 -and
                      $csvRun.Output.IndexOf('Ollama-Embed-11435:', [StringComparison]::Ordinal) -lt 0)
Add-TestResult '-Only CSV selects only requested components' ($csvRun.ExitCode -eq 0 -and $csvHasSelected -and $csvExcludesOthers) ("exit=$($csvRun.ExitCode); selected=$csvHasSelected; excludes=$csvExcludesOthers")

$badRun = Invoke-Sweep @('-Only','not-a-component','-DryRun','-Headless')
Add-TestResult '-Only rejects unknown components' ($badRun.ExitCode -ne 0 -and $badRun.Output -match 'INVALID_ONLY') ("exit=$($badRun.ExitCode)")

$dry1 = Invoke-Sweep @('-DryRun','-Headless')
$dry2 = Invoke-Sweep @('-DryRun','-Headless')
$dryNoMutationStatus = (($dry1.Output + $dry2.Output) -notmatch 'AUTOSTART_LAUNCHED|REPAIRED|REFRESHED')
Add-TestResult 'repeated full DryRun invocations exit zero without mutations' ($dry1.ExitCode -eq 0 -and $dry2.ExitCode -eq 0 -and $dryNoMutationStatus) ("exits=$($dry1.ExitCode),$($dry2.ExitCode); noMutationStatus=$dryNoMutationStatus")

$displayOrder = @('Caddy-HTTPS-443:','RAG-Backend-18180:','Ollama-Embed-11435:','MemSync:','LiveState:','DevinDispatchWatch:','DevinSubTick:')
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
