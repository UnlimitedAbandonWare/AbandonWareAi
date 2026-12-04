#Requires -Version 5.1
[CmdletBinding()]
param()

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$launcher = Join-Path $PSScriptRoot 'post_boot_rule_breaker.ps1'
$projectRoot = Split-Path -Parent $PSScriptRoot
$powershell = Join-Path $PSHOME 'powershell.exe'

function Assert-Rb([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

foreach ($file in @($launcher, $PSCommandPath)) {
    $tokens = $null
    $errors = $null
    [void][Management.Automation.Language.Parser]::ParseFile($file, [ref]$tokens, [ref]$errors)
    Assert-Rb ($errors.Count -eq 0) "AST parse failed for $file ($errors)"
}
Write-Output 'PASS PowerShell AST parse'

$dryRun = & $powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $launcher -DryRun -Json
Assert-Rb ($LASTEXITCODE -eq 0 -and @($dryRun).Count -eq 1) 'DryRun must emit one JSON receipt and exit zero'
$plan = $dryRun | ConvertFrom-Json
Assert-Rb ($plan.schema -eq 'awx.rule-breaker-post-boot/v1' -and $plan.status -eq 'DRY_RUN' -and $plan.dryRun) 'DryRun receipt structure is invalid'
Assert-Rb ($plan.ollama.positive.port -eq 11437 -and $plan.ollama.positive.context -eq 16384) 'Positive Ollama plan is invalid'
Assert-Rb ($plan.ollama.neutral.port -eq 11438 -and $plan.ollama.neutral.context -eq 8192) 'Neutral Ollama plan is invalid'
Assert-Rb ($plan.server.port -eq 18290 -and $plan.health.url -eq 'http://127.0.0.1:18290/health') 'Server plan is invalid'
Write-Output 'PASS DryRun JSON contract'

$statusOutput = & $powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $launcher -StatusOnly
Assert-Rb (@($statusOutput).Count -eq 1) 'StatusOnly must emit one JSON receipt without -Json'
$status = $statusOutput | ConvertFrom-Json
Assert-Rb ($status.schema -eq $plan.schema -and $status.statusOnly -and -not $status.dryRun) 'StatusOnly receipt structure is invalid'
Assert-Rb (@($status.actions).Count -eq 0) 'StatusOnly attempted a mutation'
Write-Output 'PASS StatusOnly JSON contract'

. $launcher
$sampleHealth = '{"ok":true,"ollama":{"positive":{"ps":{"models":[]}},"neutral":{"ps":{"models":[]}}}}' | ConvertFrom-Json
$probe = [pscustomobject]@{ statusCode = 200; body = $sampleHealth }
Assert-Rb (Test-RbHealth $probe) 'HTTP 200 and both healthy probes should be ready'
$sampleHealth.ollama.neutral.ps = [pscustomobject]@{ error = 'synthetic failure' }
Assert-Rb (-not (Test-RbHealth $probe)) 'An Ollama failure inside HTTP 200 must fail readiness'
$sampleHealth.ollama.neutral.ps = [pscustomobject]@{ models = @() }
$sampleHealth | Add-Member -NotePropertyName ready -NotePropertyValue $false
Assert-Rb (-not (Test-RbHealth $probe)) 'ready=false must fail readiness'
$sampleHealth.ready = $true
$probe.statusCode = 503
Assert-Rb (-not (Test-RbHealth $probe)) 'A non-200 health response must fail readiness'
Write-Output 'PASS Health response contract'

$runtime = 'C:\AbandonWare\rule-breaker'
Assert-Rb (Test-RbNodeCommand '"C:\Program Files\nodejs\node.exe" "C:\AbandonWare\rule-breaker\dist\main.js"' $runtime) 'Absolute deployment entry point must identify the owner'
Assert-Rb (Test-RbNodeCommand 'node dist/main.js' $runtime $runtime) 'Relative entry point needs a verified deployment working directory'
Assert-Rb (-not (Test-RbNodeCommand 'node dist/main.js' $runtime 'C:\Other')) 'A foreign relative entry point must be rejected'
Assert-Rb (-not (Test-RbNodeCommand 'node C:\Other\main.js C:\AbandonWare\rule-breaker\dist\main.js' $runtime)) 'A trailing canonical path must not pass ownership'
if ([Environment]::Is64BitProcess -or -not [Environment]::Is64BitOperatingSystem) {
    $observedDirectory = Get-RbProcessDirectory $PID
    Assert-Rb ($observedDirectory -and $observedDirectory.TrimEnd('\') -ieq [IO.Directory]::GetCurrentDirectory().TrimEnd('\')) 'Legacy working-directory inspection failed'
}
Write-Output 'PASS Canonical Node process identity'

# Exercise the file operations in an isolated directory, never in live var.
& {
    $rbRecoveryDir = Join-Path ([IO.Path]::GetTempPath()) ('awx-rule-breaker-test-' + [guid]::NewGuid())
    [void][IO.Directory]::CreateDirectory($rbRecoveryDir)
    try {
        $receipt = New-RbReceipt
        Write-RbReceipt $receipt
        $receipt.status = 'STARTED'
        Write-RbReceipt $receipt
        $path = Join-Path $rbRecoveryDir 'rule-breaker-latest.json'
        $observed = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        Assert-Rb ($observed.status -eq 'STARTED') 'The latest receipt must replace an existing receipt'

        $lockPath = Join-Path $rbRecoveryDir 'rule-breaker.lock'
        $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
        try {
            $denied = $false
            try { [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None').Dispose() }
            catch [IO.IOException] { $denied = $true }
            Assert-Rb $denied 'A second file handle must be denied while the lock is held'
            $record = '{0} {1}' -f $PID, (Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
            $bytes = [Text.Encoding]::ASCII.GetBytes($record)
            $lock.Write($bytes, 0, $bytes.Length)
            Assert-Rb (Test-RbPendingChild $lock $receipt.server) 'A recorded live child must prevent a second launch'
        } finally {
            $lock.Dispose()
        }
    } finally {
        foreach ($item in [IO.Directory]::GetFiles($rbRecoveryDir)) { [IO.File]::Delete($item) }
        [IO.Directory]::Delete($rbRecoveryDir)
    }
}
Write-Output 'PASS Exclusive file lock, pending child identity, and atomic receipt replacement'

# Mock only OS/HTTP/launch boundaries. The workflow and readiness checks run as shipped.
$script:nodeState = 'owned'
$script:healthy = $true
$script:launchCount = 0
function Get-RbPortOwner($Port, $Kind) {
    if ($Kind -eq 'node') { return [pscustomobject]@{ state = $script:nodeState; pid = 200 } }
    return [pscustomobject]@{ state = 'owned'; pid = $Port }
}
function Get-RbHttp($Url) {
    if ($Url -like '*/api/ps') {
        return [pscustomobject]@{ statusCode = 200; body = [pscustomobject]@{ models = @() } }
    }
    return [pscustomobject]@{
        statusCode = 200
        body = [pscustomobject]@{ ready = $script:healthy; ollama = $sampleHealth.ollama }
    }
}
function Start-RbChild { $script:launchCount++; throw 'Unexpected process start under mock' }

foreach ($expected in @('ALREADY_RUNNING', 'ALREADY_RUNNING', 'FOREIGN_LISTENER')) {
    if ($expected -eq 'FOREIGN_LISTENER') { $script:nodeState = 'foreign' }
    $receipt = New-RbReceipt
    Invoke-RbRecovery $receipt -Observe:$false
    Assert-Rb ($receipt.status -eq $expected) "Expected $expected but got $($receipt.status)"
}
$script:nodeState = 'owned'
$script:healthy = $false
$receipt = New-RbReceipt
Invoke-RbRecovery $receipt -Observe
Assert-Rb ($receipt.status -eq 'NOT_READY') 'An owned unhealthy server must report NOT_READY'
Assert-Rb ($script:launchCount -eq 0) 'Idempotency or foreign-owner check attempted a launch'
Write-Output 'PASS Idempotency, foreign owner refusal, and unhealthy owner status'

foreach ($blockedCode in @(401, 403, 429)) {
    $script:blockedHttpCode = $blockedCode
    function Get-RbPortOwner($Port, $Kind) {
        if ($Kind -eq 'node') { return [pscustomobject]@{ state = 'vacant'; pid = $null } }
        return [pscustomobject]@{ state = 'owned'; pid = $Port }
    }
    function Get-RbHttp($Url) {
        if ($Url -like '*/api/ps') {
            return [pscustomobject]@{ statusCode = $script:blockedHttpCode; body = $null }
        }
        return [pscustomobject]@{ statusCode = 0; body = $null }
    }
    $receipt = New-RbReceipt
    Invoke-RbRecovery $receipt -Observe:$false
    Assert-Rb ($receipt.status -eq 'OLLAMA_BLOCKED') "Ollama HTTP $blockedCode must stop with OLLAMA_BLOCKED"
    Assert-Rb ((Get-RbProperty $receipt 'httpStatus') -eq $blockedCode) "Receipt httpStatus must preserve Ollama HTTP $blockedCode"
    Assert-Rb ((Get-RbProperty $receipt.ollama.positive 'httpStatus') -eq $blockedCode) "Positive branch httpStatus must preserve $blockedCode"
    $jsonText = $receipt | ConvertTo-Json -Depth 6 -Compress
    Assert-Rb ($jsonText -match ('"httpStatus":' + $blockedCode)) "Compressed JSON receipt must contain httpStatus $blockedCode"
}

$script:probeCount = 0
function Get-RbPortOwner($Port, $Kind) {
    if ($Kind -eq 'node') { return [pscustomobject]@{ state = 'vacant'; pid = $null } }
    if ($Port -eq 11437 -and $script:probeCount -ge 1) { return [pscustomobject]@{ state = 'owned'; pid = 11437 } }
    return [pscustomobject]@{ state = 'vacant'; pid = $null }
}
function Get-RbHttp($Url) {
    if ($Url -like '*/api/ps') {
        return [pscustomobject]@{ statusCode = 429; body = $null }
    }
    return [pscustomobject]@{ statusCode = 429; body = $null }
}
function Start-RbChild {
    $script:probeCount++
    return [pscustomobject]@{ HasExited = $false; ExitCode = 0; Id = 999 }
}
$waitBlockedReceipt = New-RbReceipt
Invoke-RbRecovery $waitBlockedReceipt -Observe:$false
Assert-Rb ($waitBlockedReceipt.status -eq 'OLLAMA_BLOCKED' -and (Get-RbProperty $waitBlockedReceipt 'httpStatus') -eq 429) 'Wait-RbOllama 429 must propagate OLLAMA_BLOCKED and httpStatus=429'

function Get-RbPortOwner($Port, $Kind) {
    if ($Kind -eq 'node') { return [pscustomobject]@{ state = 'owned'; pid = 200 } }
    return [pscustomobject]@{ state = 'owned'; pid = $Port }
}
function Get-RbHttp($Url) {
    if ($Url -like '*/api/ps') { return [pscustomobject]@{ statusCode = 200; body = [pscustomobject]@{ models = @() } } }
    return [pscustomobject]@{ statusCode = 403; body = $null }
}
$healthBlockedReceipt = New-RbReceipt
Invoke-RbRecovery $healthBlockedReceipt -Observe:$false
Assert-Rb ($healthBlockedReceipt.status -eq 'HEALTH_HTTP_BLOCKED' -and (Get-RbProperty $healthBlockedReceipt 'httpStatus') -eq 403) 'Health HTTP 403 must record top-level httpStatus'

function Get-RbPortOwner($Port, $Kind) {
    if ($Kind -eq 'node') { return [pscustomobject]@{ state = 'vacant'; pid = $null } }
    if ($Port -eq 11437) { return [pscustomobject]@{ state = 'foreign'; pid = 777 } }
    return [pscustomobject]@{ state = 'owned'; pid = $Port }
}
function Get-RbHttp($Url) {
    if ($Url -like '*11438/api/ps') { return [pscustomobject]@{ statusCode = 429; body = $null } }
    return [pscustomobject]@{ statusCode = 0; body = $null }
}
$multiBlockerReceipt = New-RbReceipt
Invoke-RbRecovery $multiBlockerReceipt -Observe:$false
Assert-Rb ($multiBlockerReceipt.status -eq 'OLLAMA_BLOCKED' -and (Get-RbProperty $multiBlockerReceipt 'httpStatus') -eq 429) 'Foreign positive plus neutral 429 must propagate top-level httpStatus=429'

function Get-RbPortOwner($Port, $Kind) {
    if ($Kind -eq 'node') { return [pscustomobject]@{ state = 'foreign'; pid = 888 } }
    return [pscustomobject]@{ state = 'owned'; pid = $Port }
}
function Get-RbHttp($Url) {
    if ($Url -like '*11438/api/ps') { return [pscustomobject]@{ statusCode = 401; body = $null } }
    if ($Url -like '*11437/api/ps') { return [pscustomobject]@{ statusCode = 200; body = [pscustomobject]@{ models = @() } } }
    return [pscustomobject]@{ statusCode = 0; body = $null }
}
$foreignNodeBlockedReceipt = New-RbReceipt
Invoke-RbRecovery $foreignNodeBlockedReceipt -Observe:$false
Assert-Rb ($foreignNodeBlockedReceipt.status -eq 'FOREIGN_LISTENER' -and (Get-RbProperty $foreignNodeBlockedReceipt 'httpStatus') -eq 401) 'Foreign node plus neutral 401 must propagate top-level httpStatus=401'
Write-Output 'PASS Ollama and Health 401/403/429 terminal HTTP status propagation'

$dropinPath = Join-Path $projectRoot 'configs\post-boot.d\rule-breaker.json'
$dropin = Get-Content -LiteralPath $dropinPath -Raw -Encoding UTF8 | ConvertFrom-Json
Assert-Rb ($dropin.schema -eq 'post-boot-startup-dropin/v1' -and $dropin.id -eq 'rule-breaker') 'Invalid drop-in schema or ID'
Assert-Rb ($dropin.enabled -is [bool] -and $dropin.enabled -and $dropin.tier -eq 'tier2_high') 'Invalid drop-in admission settings'
Assert-Rb (($dropin.ports -join ',') -eq '18290,11437,11438' -and $dropin.healthUrl -eq $plan.health.url) 'Invalid drop-in endpoints'
Assert-Rb ($dropin.launcher -eq 'scripts/post_boot_rule_breaker.ps1' -and $dropin.command[0] -eq $dropin.launcher) 'Drop-in recovery command must invoke the launcher'
Assert-Rb ($dropin.conditions.windowless -and $dropin.command -contains '-Headless' -and $dropin.command -contains '-Json') 'Recovery command must run hidden and emit JSON'
Assert-Rb ($dropin.workingDirectory -eq 'C:/AbandonWare/rule-breaker' -and $dropin.dependsOn.Count -eq 0) 'Invalid working directory or dependencies'
Assert-Rb (($dropin.accountProtection.excluded -join ',') -ceq 'Antigravity') 'Invalid account protection exclusion'
Write-Output 'PASS Drop-in schema'
