$ErrorActionPreference = 'Stop'
$launcher = Join-Path $PSScriptRoot 'start_rag_stack.ps1'
if (-not (Test-Path -LiteralPath $launcher)) { throw 'FAIL: one-click launcher is missing' }
. $launcher
$realStartSpring = ${function:Start-RagSpring}
$script:passed = 0
function Assert-RagTest($Condition, $Name) {
    if (-not $Condition) { throw "FAIL: $Name" }
    $script:passed++
}
function Expect-RagFailure([scriptblock]$Action, [string]$Reason) {
    try { & $Action; throw 'unexpected-success' } catch {
        Assert-RagTest ($_.Exception.Message -eq $Reason) $Reason
    }
}

# OS and network boundaries are replaced; the orchestration and decisions are real.
function Get-RagPortOwner { param($Port) return $script:owner }
function Get-RagHttp { param($Url, $Method = 'GET', $Body = '')
    if ($Url.EndsWith('/api/version')) { return @{status=200;content='{"version":"0.32.13"}';contentType='application/json'} }
    if ($Url.EndsWith('/api/tags')) { return @{status=200;content='{"models":[]}';contentType='application/json'} }
    if ($Url.EndsWith('/chat-ui')) { return @{status=200;content=$script:page;contentType='text/html'} }
    if ($Url.EndsWith('/chat')) { return @{status=200;content='<script src="/js/chat.js"></script>';contentType='text/html'} }
    return @{status=$script:validationStatus;content='{}';contentType='application/json'}
}
$script:owner = @{processId=42;processName='ollama.exe'}
Assert-RagTest (Test-RagOllama -Port 11435) 'healthy Ollama identity accepted'
$script:owner = @{processId=42;processName='python.exe'}
Assert-RagTest (-not (Test-RagOllama -Port 11435)) 'generic HTTP service rejected as Ollama'
$script:page = '<script src="/assets/interview/app.js"></script>'
$script:validationStatus = 400
Assert-RagTest (Test-RagWeb -Port 8080) 'current RAG Display UI and validation accepted'
$script:page = '<script src="/js/chat.js?v=1"></script>'
Assert-RagTest (Test-RagWeb -Port 8080) 'legacy RAG UI and validation accepted'
$script:validationStatus = 404
Assert-RagTest (-not (Test-RagWeb -Port 8080)) 'page without RAG API rejected'
$script:page = '<html>login</html>'
$script:validationStatus = 400
Assert-RagTest (-not (Test-RagWeb -Port 8080)) 'generic login page rejected'

function Get-RagSpringCandidates { return $script:candidates }
function Test-RagWeb { param($Port) return $script:webReady }
$script:webReady = $true
$script:candidates = @(@{processId=81;port=18176})
$selected = Resolve-RagSpring -RequestedPort 0
Assert-RagTest ($selected.reuse -and $selected.port -eq 18176) 'reuse existing nondefault port'
Expect-RagFailure { Resolve-RagSpring -RequestedPort 8080 } 'existing-spring-port-mismatch'
$script:webReady = $false
Expect-RagFailure { Resolve-RagSpring -RequestedPort 0 } 'existing-spring-not-ready'
$script:candidates = @(@{processId=82;port=18177}, @{processId=81;port=18176})
$script:webReady = $true
$selected = Resolve-RagSpring -RequestedPort 0
Assert-RagTest ($selected.reuse -and $selected.port -eq 18176) 'multiple healthy servers reuse stable lowest port'
$selected = Resolve-RagSpring -RequestedPort 18177
Assert-RagTest ($selected.reuse -and $selected.port -eq 18177) 'explicit existing port wins'
$script:candidates = @()
$script:owner = @{processId=42;processName='python.exe'}
Expect-RagFailure { Resolve-RagSpring -RequestedPort 8080 } 'spring-port-conflict'
$script:owner = $null
$selected = Resolve-RagSpring -RequestedPort 0
Assert-RagTest (-not $selected.reuse -and $selected.port -eq 8080) 'cold default is 8080'

function Write-RagStage { param($Stage,$Status,$Message) }
function Test-RagOllama { param($Port) return $script:ollamaReady }
function Start-RagOllama { param($Port,$RunDirectory,$TimeoutSeconds) $script:events.Add('ollama-start'); $script:ollamaReady=$true }
function Start-RagSpring { param($Port,$RunDirectory,$TimeoutSeconds) $script:events.Add('spring-start'); return @{port=$Port;processId=100;reuse=$false} }
function Test-RagWeb { param($Port) return $true }
function Resolve-RagSpring { param($RequestedPort) return @{port=8080;processId=0;reuse=$script:reuse} }
$script:events = [Collections.Generic.List[string]]::new()
$script:reuse = $false; $script:ollamaReady = $false
$result = Invoke-RagServices -RequestedPort 0 -OllamaPort 11435 -RunDirectory 'unused' -TimeoutSeconds 5
Assert-RagTest (($script:events -join ',') -eq 'ollama-start,spring-start') 'cold dependency order'
Assert-RagTest ($result.port -eq 8080) 'cold result port'
$script:events.Clear(); $script:reuse = $true
$result = Invoke-RagServices -RequestedPort 0 -OllamaPort 11435 -RunDirectory 'unused' -TimeoutSeconds 5
Assert-RagTest ($script:events.Count -eq 0) 'warm rerun starts no process'
$script:ollamaReady = $false; $script:reuse = $false
function Start-RagOllama { param($Port,$RunDirectory,$TimeoutSeconds) throw 'ollama-child-exited' }
Expect-RagFailure { Invoke-RagServices -RequestedPort 0 -OllamaPort 11435 -RunDirectory 'unused' -TimeoutSeconds 5 } 'ollama-child-exited'
Assert-RagTest ($script:events.Count -eq 0) 'Ollama failure prevents Spring launch'
$script:ollamaReady = $true
function Start-RagSpring { param($Port,$RunDirectory,$TimeoutSeconds) throw 'spring-start-failed' }
Expect-RagFailure { Invoke-RagServices -RequestedPort 0 -OllamaPort 11435 -RunDirectory 'unused' -TimeoutSeconds 5 } 'spring-start-failed'
$script:ollamaReady = $false
Expect-RagFailure { Invoke-RagServices -RequestedPort 0 -OllamaPort 11435 -RunDirectory 'unused' -TimeoutSeconds 5 -CheckOnly } 'ollama-not-ready'
# Exercise the real Windows child-process bridge without starting another user service.
# The tiny helper stands in for Gradle/Spring only; quoting, environment inheritance,
# wait/exit handling, per-run paths and helper failure propagation are executed.
${function:Start-RagSpring} = $realStartSpring
function Get-RagSpringCandidates { return @() }
function Get-RagPortOwner { param($Port) return $null }
function Resolve-RagSpring { param($RequestedPort) return @{port=$RequestedPort;processId=0;reuse=$false} }
function Test-AwxOwnedRuntimeIdentity { param($Manifest,$Root) return @{ok=$true;listenerPid=101} }
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('rag launcher test ' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $fixture | Out-Null
$priorHelper = $script:RagListenerScript
$priorAutostart = $env:LOCAL_LLM_AUTOSTART
try {
    $script:RagListenerScript = Join-Path $fixture 'fake listener.ps1'
    @'
param($Port,[switch]$FixedPorts,$StatePath,$BuildHostId,$ProjectCacheDir,$GradleUserHome,$OutDir,$ReadyTimeoutSeconds)
@{ports=@{server=[int]$Port};autostart=$env:LOCAL_LLM_AUTOSTART;fixedPorts=[bool]$FixedPorts;hostId=$BuildHostId} | ConvertTo-Json | Set-Content -LiteralPath $StatePath
exit 0
'@ | Set-Content -LiteralPath $script:RagListenerScript -Encoding UTF8
    $env:LOCAL_LLM_AUTOSTART = 'true'
    $started = Start-RagSpring -Port 18080 -RunDirectory $fixture -TimeoutSeconds 10
    $childProof = Get-Content (Join-Path $fixture 'spring-owned.json') -Raw | ConvertFrom-Json
    Assert-RagTest ($started.processId -eq 101) 'real child bridge completes'
    Assert-RagTest ($childProof.autostart -eq 'false') 'child has one Ollama startup owner'
    Assert-RagTest ($env:LOCAL_LLM_AUTOSTART -eq 'true') 'parent startup environment restored'
    Assert-RagTest ($childProof.fixedPorts -and $childProof.hostId -eq 'desktop-rag-launcher') 'existing helper receives fixed port and isolated build host'
    @'
param($Port,[switch]$FixedPorts,$StatePath,$BuildHostId,$ProjectCacheDir,$GradleUserHome,$OutDir,$ReadyTimeoutSeconds)
@{status='verification-failed'} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $OutDir "chat-ui-vibe-listener-$Port.result.json")
exit 7
'@ | Set-Content -LiteralPath $script:RagListenerScript -Encoding UTF8
    Expect-RagFailure { Start-RagSpring -Port 18080 -RunDirectory $fixture -TimeoutSeconds 10 } 'spring-start-failed'
    @'
param($Port,[switch]$FixedPorts,$StatePath,$BuildHostId,$ProjectCacheDir,$GradleUserHome,$OutDir,$ReadyTimeoutSeconds)
Start-Sleep -Seconds 30
'@ | Set-Content -LiteralPath $script:RagListenerScript -Encoding UTF8
    Expect-RagFailure { Start-RagSpring -Port 18080 -RunDirectory $fixture -TimeoutSeconds 2 } 'spring-start-timeout'
    $remaining = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { ([string]$_.CommandLine).Contains($fixture) })
    Assert-RagTest ($remaining.Count -eq 0) 'timed-out test child cleaned up'
} finally {
    $script:RagListenerScript = $priorHelper
    $env:LOCAL_LLM_AUTOSTART = $priorAutostart
    $resolvedFixture = [IO.Path]::GetFullPath($fixture)
    $tempPrefix = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    if ($resolvedFixture.StartsWith($tempPrefix,[StringComparison]::OrdinalIgnoreCase) -and (Split-Path $resolvedFixture -Leaf).StartsWith('rag launcher test ')) {
        Remove-Item -LiteralPath $resolvedFixture -Recurse -Force
    }
}
# HTTPS remains opt-in, validates the served page, and CheckOnly never starts it.
$script:httpsEnabled = $false
$script:httpsStarts = 0
$script:httpsListenerPresent = $false
function Get-NetTCPConnection {
    param($State, $LocalPort, $ErrorAction)
    if ($script:httpsListenerPresent) { return [pscustomobject]@{LocalPort=$LocalPort} }
}
$script:remotePage = '<html>current-display</html>'
function Test-RagHttpsOptIn { return $script:httpsEnabled }
function Invoke-RagHttpsStart { param($PublicUrl,$BackendPort,$RunDirectory) $script:httpsStarts++ }
function Get-RagHttp { param($Url,$Method='GET',$Body='',$Headers=@{})
    if ($Url.EndsWith('/relay/poll')) {
        if ($Headers.Origin -ne 'http://127.0.0.1:18180' -or $Headers['X-Display-Client'] -ne '1') { return @{status=403;content='{}'} }
        if (($Body | ConvertFrom-Json).clientId -notmatch '^[a-f0-9]{32}$') { return @{status=400;content='{}'} }
        return @{status=200;content=(@{producerConnected=$script:producerConnected}|ConvertTo-Json)}
    }
    return @{status=200;content=$(if($Url.StartsWith('https:')){$script:remotePage}else{'<html>current-display</html>'})}
}
Assert-RagTest ((Ensure-RagDisplayHttps 'https://display.test/assets/display/index.html' 18180) -eq 'not_enabled') 'HTTPS disabled without opt-in'
Assert-RagTest ($script:httpsStarts -eq 0) 'no HTTPS start without opt-in'
$script:httpsEnabled = $true
Assert-RagTest ((Ensure-RagDisplayHttps 'https://display.test/assets/display/index.html' 18180 -CheckOnly) -eq 'tls-and-current-page-verified') 'HTTPS check verifies current page'
Assert-RagTest ($script:httpsStarts -eq 0) 'CheckOnly starts no HTTPS process'
$null = Ensure-RagDisplayHttps 'https://display.test/assets/display/index.html' 18180
Assert-RagTest ($script:httpsStarts -eq 1) 'opt-in starts existing HTTPS helper once'
$script:remotePage = '<html>stale-display</html>'
Expect-RagFailure { Ensure-RagDisplayHttps 'https://display.test/assets/display/index.html' 18180 -CheckOnly } 'meta-display-public-https-not-ready'
$script:producerConnected = $true
Assert-RagTest ((Get-RagDisplayBrowserUrl 'http://127.0.0.1:18180').EndsWith('/meta/index.html')) 'existing Fold6 producer keeps ownership'
$script:producerConnected = $false
Assert-RagTest ((Get-RagDisplayBrowserUrl 'http://127.0.0.1:18180').EndsWith('/display/index.html')) 'unclaimed control remains available'
# HTTPS helper crash/timeout must fail soft (2026-10-12 pipe-inheritance stall);
# the remote-page mismatch still fails hard above.
$script:httpsThrow = $true
function Invoke-RagHttpsStart { param($PublicUrl,$BackendPort,$RunDirectory) if ($script:httpsThrow) { throw 'optional-https-start-timeout' }; $script:httpsStarts++ }
$script:remotePage = '<html>current-display</html>'
Assert-RagTest ((Ensure-RagDisplayHttps 'https://display.test/assets/display/index.html' 18180 -RunDirectory 'unused') -eq 'https-helper-timeout-or-failed') 'HTTPS helper failure fails soft'
Assert-RagTest ((Ensure-RagDisplayHttps 'https://display.test/assets/display/index.html' 18180 -CheckOnly -RunDirectory 'unused') -eq 'tls-and-current-page-verified') 'CheckOnly still verifies the page without the helper'
$script:httpsListenerPresent = $true
Assert-RagTest ((Ensure-RagDisplayHttps 'https://display.test/assets/display/index.html' 18180 -RunDirectory 'unused') -eq 'tls-and-current-page-verified') 'helper warning still probes an existing HTTPS listener'
$script:httpsThrow = $false
# Stale launcher wrapper verdict: a healthy launcher refreshes launcher.log every
# ~10s, so a quiet log past the thresholds marks a zombie (60s after a completed
# result, 180s otherwise; wrapper start time when no log exists).
$slFixture = Join-Path ([IO.Path]::GetTempPath()) ('rag-stale-test-' + [guid]::NewGuid().ToString('N'))
$slRun = Join-Path $slFixture 'var\rag-launcher\20261012-050235-aaaaaaa1'
New-Item -ItemType Directory -Path $slRun -Force | Out-Null
try {
    $now = Get-Date
    @{status='listener-ready'} | ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $slRun 'chat-ui-vibe-listener-18180.result.json') -Encoding UTF8
    'done' | Set-Content -LiteralPath (Join-Path $slRun 'launcher.log') -Encoding UTF8
    (Get-Item -LiteralPath (Join-Path $slRun 'launcher.log')).LastWriteTime = $now.AddSeconds(-65)
    Assert-RagTest (Test-RagStaleLauncherRun -RunDirectory $slRun -ProcessStart $now.AddHours(-5) -Now $now) 'completed run with quiet log is stale'
    (Get-Item -LiteralPath (Join-Path $slRun 'launcher.log')).LastWriteTime = $now.AddSeconds(-5)
    Assert-RagTest (-not (Test-RagStaleLauncherRun -RunDirectory $slRun -ProcessStart $now.AddHours(-5) -Now $now)) '5s-fresh log keeps a live launcher safe'
    Remove-Item -LiteralPath (Join-Path $slRun 'chat-ui-vibe-listener-18180.result.json') -Force
    (Get-Item -LiteralPath (Join-Path $slRun 'launcher.log')).LastWriteTime = $now.AddSeconds(-30)
    Assert-RagTest (-not (Test-RagStaleLauncherRun -RunDirectory $slRun -ProcessStart $now.AddHours(-5) -Now $now)) 'in-progress run under dead-quiet is protected'
    (Get-Item -LiteralPath (Join-Path $slRun 'launcher.log')).LastWriteTime = $now.AddSeconds(-200)
    Assert-RagTest (Test-RagStaleLauncherRun -RunDirectory $slRun -ProcessStart $now.AddHours(-5) -Now $now) 'log quiet beyond dead-quiet is stale without a result'
    Remove-Item -LiteralPath (Join-Path $slRun 'launcher.log') -Force
    Assert-RagTest (Test-RagStaleLauncherRun -RunDirectory $slRun -ProcessStart $now.AddSeconds(-200) -Now $now) 'logless wrapper aged past dead-quiet is stale'
    Assert-RagTest (-not (Test-RagStaleLauncherRun -RunDirectory $slRun -ProcessStart $now.AddSeconds(-30) -Now $now)) 'fresh logless wrapper is protected'
} finally {
    Remove-Item -LiteralPath $slFixture -Recurse -Force -ErrorAction SilentlyContinue
}
# Parent filter: only a Start-*.bat cmd.exe wrapper may be reaped with the zombie.
Assert-RagTest (Test-RagLauncherParentCmd -Name 'cmd.exe' -CommandLine 'cmd /c "C:\AbandonWare\demo-1\demo-1\src\Start-RAG.bat"') 'bat wrapper parent is reapable'
Assert-RagTest (Test-RagLauncherParentCmd -Name 'cmd.exe' -CommandLine 'cmd /c "C:\AbandonWare\demo-1\demo-1\src\Start-Meta-Display.bat"') 'meta bat wrapper parent is reapable'
Assert-RagTest (-not (Test-RagLauncherParentCmd -Name 'cmd.exe' -CommandLine 'cmd /c "C:\AbandonWare\demo-1\demo-1\src\Close-RAG.bat"')) 'unrelated bat is not reapable'
Assert-RagTest (-not (Test-RagLauncherParentCmd -Name 'powershell.exe' -CommandLine 'cmd /c "C:\x\Start-RAG.bat"')) 'non-cmd parent is never reapable'
# Execute the actual summary expressions. A parse-only check accepts "(if ...)"
# as a command and misses its runtime CommandNotFoundException.
$launcherAst = [System.Management.Automation.Language.Parser]::ParseFile($launcher, [ref]$null, [ref]$null)
$summaryAssignment = $launcherAst.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.AssignmentStatementAst] -and
        $node.Left.Extent.Text -eq '$summary' -and $node.Right.Extent.Text.Contains('awx.rag_launcher_result.v1')
}, $true) | Select-Object -First 1
Assert-RagTest ($null -ne $summaryAssignment) 'ready summary expression found'
function Get-RagEvidencePaths { param($RunDirectory) return @() }
$caller = 'test'
$runDirectory = 'C:\synthetic\run'
$spring = @{processId=1;reuse=$false;port=18180}
 $base = 'http://127.0.0.1:18180'
 $managementUrl = 'http://127.0.0.1:18181/actuator/health'
$chosenOllamaPort = 11434
foreach ($case in @(@{wear=$false;meta=$true;role='dev';management=18181},
        @{wear=$true;meta=$true;role='wear';management=18181},
        @{wear=$false;meta=$false;role='rag';management=0})) {
    $Wear=$case.wear; $MetaDisplay=$case.meta
    . ([scriptblock]::Create($summaryAssignment.Extent.Text))
    Assert-RagTest ($summary.role -eq $case.role) "ready summary role $($case.role)"
    Assert-RagTest ($summary.ports.management -eq $case.management) "ready summary ports $($case.role)"
}
# Live-test marker gate: active marker holds launchers, expired/absent restores.
$ltwFixture = Join-Path ([IO.Path]::GetTempPath()) ('rag-ltw-test-' + [guid]::NewGuid().ToString('N'))
$ltwMarkerDir = Join-Path $ltwFixture 'var\live-test'
New-Item -ItemType Directory -Path $ltwMarkerDir -Force | Out-Null
$ltwMarker = Join-Path $ltwMarkerDir 'active.json'
$priorLtwRoot = $script:RagRoot
$script:RagRoot = $ltwFixture
try {
    Assert-RagTest (-not (Test-RagLiveTestWindow)) 'no live-test marker lets the launcher run'
    @{untilKst=(Get-Date).AddHours(1).ToUniversalTime().ToString('o')} | ConvertTo-Json -Compress | Set-Content -LiteralPath $ltwMarker -Encoding UTF8
    Assert-RagTest (Test-RagLiveTestWindow) 'active live-test marker holds the launcher'
    @{untilKst=(Get-Date).AddMinutes(-1).ToUniversalTime().ToString('o')} | ConvertTo-Json -Compress | Set-Content -LiteralPath $ltwMarker -Encoding UTF8
    Assert-RagTest (-not (Test-RagLiveTestWindow)) 'expired marker restores the launcher'
    '{not json' | Set-Content -LiteralPath $ltwMarker -Encoding UTF8
    Assert-RagTest (Test-RagLiveTestWindow) 'fresh corrupt marker errs on protecting a live test'
    (Get-Item -LiteralPath $ltwMarker).LastWriteTime = (Get-Date).AddHours(-25)
    Assert-RagTest (-not (Test-RagLiveTestWindow)) 'stale corrupt marker cannot block forever'
} finally {
    $script:RagRoot = $priorLtwRoot
    Remove-Item -LiteralPath $ltwFixture -Recurse -Force -ErrorAction SilentlyContinue
}
$managedTokens = $null
$managedParseErrors = $null
$managedAst = [System.Management.Automation.Language.Parser]::ParseFile($launcher, [ref]$managedTokens, [ref]$managedParseErrors)
Assert-RagTest ($managedParseErrors.Count -eq 0) 'managed-main launcher parse clean'
$managedParam = $managedAst.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.ParameterAst] -and
        $node.Name.VariablePath.UserPath -eq 'ManagedMain'
}, $true) | Select-Object -First 1
$managedHelperFunction = $managedAst.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-RagManagedMain'
}, $true) | Select-Object -First 1
$managedLauncherFunction = $managedAst.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-RagLauncher'
}, $true) | Select-Object -First 1
Assert-RagTest ($null -ne $managedParam) 'managed-main parameter exposed'
Assert-RagTest ($null -ne $managedHelperFunction) 'managed-main helper present'
Assert-RagTest ($null -ne $managedLauncherFunction) 'launcher function present for managed-main route'
$managedBranch = $managedLauncherFunction.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.IfStatementAst] -and
        $node.Clauses.Count -gt 0 -and
        $node.Clauses[0].Item1.Extent.Text -match '\$ManagedMain'
}, $true) | Select-Object -First 1
Assert-RagTest ($null -ne $managedBranch) 'managed-main route branch present'
$managedCondition = [string]$managedBranch.Clauses[0].Item1.Extent.Text
Assert-RagTest ($managedCondition -match '\$ManagedMain' -and $managedCondition -match '(?:-not\s+\$Wear|!\s*\$Wear)') 'managed-main route excludes wear'
Assert-RagTest ([string]$managedBranch.Clauses[0].Item2.Extent.Text -match 'Invoke-RagManagedMain') 'managed-main branch invokes helper'
$managedLauncherBody = [string]$managedLauncherFunction.Body.Extent.Text
$managedCallIndex = $managedLauncherBody.IndexOf('Invoke-RagManagedMain')
$legacyServicesIndex = $managedLauncherBody.IndexOf('Invoke-RagServices')
Assert-RagTest ($managedCallIndex -ge 0 -and $legacyServicesIndex -ge 0 -and $managedCallIndex -lt $legacyServicesIndex) 'managed launch branches before legacy startup'

$managedFixture = Join-Path ([IO.Path]::GetTempPath()) ('rag-managed-route-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $managedFixture -Force | Out-Null
try {
    $script:RagRoot = $managedFixture
    $script:RagTraceLog = Join-Path $managedFixture 'launcher-trace.jsonl'
    $script:managedCalls = [Collections.Generic.List[object]]::new()
    $script:managedLegacyEvents = [Collections.Generic.List[string]]::new()
    $script:managedHelperExitCode = 0
    function Invoke-RagManagedMain {
        param([switch]$CheckOnly, [switch]$OpenBrowser)
        $script:managedCalls.Add([pscustomobject]@{checkOnly=[bool]$CheckOnly;openBrowser=[bool]$OpenBrowser})
        return $script:managedHelperExitCode
    }
    function Invoke-RagServices {
        param($RequestedPort,$OllamaPort,$RunDirectory,$TimeoutSeconds,[switch]$CheckOnly,[switch]$MetaDisplay,[switch]$ForceRestart,[switch]$Wear,[switch]$Preload,[switch]$NoGpu,[switch]$NoReapConflicts)
        $script:managedLegacyEvents.Add('invoke-rag-services')
        throw 'managed-legacy-fallthrough'
    }
    function Get-Command {
        param($Name,$ErrorAction)
        $script:managedLegacyEvents.Add('get-command')
        throw 'managed-legacy-fallthrough'
    }
    function Start-Process {
        $script:managedLegacyEvents.Add('start-process')
        throw 'managed-process-start-blocked'
    }
    function Stop-Process {
        param($Id,[switch]$Force,$ErrorAction)
        $script:managedLegacyEvents.Add('stop-process')
        throw 'managed-process-stop-blocked'
    }
    function Start-RagOllama {
        param($Port,$RunDirectory,$TimeoutSeconds)
        $script:managedLegacyEvents.Add('start-rag-ollama')
        throw 'managed-legacy-fallthrough'
    }
    function Start-RagSpring {
        param($Port,$RunDirectory,$TimeoutSeconds)
        $script:managedLegacyEvents.Add('start-rag-spring')
        throw 'managed-legacy-fallthrough'
    }
    function Start-RagDevWatch {
        param([switch]$MetaDisplay,$Port)
        $script:managedLegacyEvents.Add('start-rag-devwatch')
        throw 'managed-legacy-fallthrough'
    }
    function Clear-StaleRagLauncher {
        $script:managedLegacyEvents.Add('clear-stale-launcher')
        throw 'managed-legacy-fallthrough'
    }
    function Get-CimInstance { param($ClassName,$Filter,$ErrorAction) return $null }
    function Set-RagManagedRouteState {
        param([bool]$WearValue, [bool]$CheckOnlyValue, [bool]$OpenBrowserValue)
        $script:ManagedMain = $true
        $script:Wear = $WearValue
        $script:CheckOnly = $CheckOnlyValue
        $script:OpenBrowser = $OpenBrowserValue
    }
    $script:Port = 0
    $script:OllamaPort = 0
    $script:DevWatch = $false
    $script:Preload = $false
    $script:ForceRestart = $false
    $script:MetaDisplay = $false
    $script:NoGpu = $false
    $script:UserRequestedRestart = $false
    $script:NoReapConflicts = $false

    Set-RagManagedRouteState -WearValue $false -CheckOnlyValue $false -OpenBrowserValue $false
    $managedOut = @(Invoke-RagLauncher)
    Assert-RagTest ($managedOut.Count -eq 1 -and [int]$managedOut[0] -eq 0) 'managed launch returns helper success'
    Assert-RagTest ($script:managedCalls.Count -eq 1) 'managed launch selects helper once'
    Assert-RagTest ($script:managedLegacyEvents.Count -eq 0) 'managed launch has no legacy fallthrough'
    Assert-RagTest (-not (Test-Path -LiteralPath (Join-Path $managedFixture 'var\rag-launcher'))) 'managed launch skips legacy run directory creation'

    $script:managedCalls.Clear()
    $script:managedLegacyEvents.Clear()
    Set-RagManagedRouteState -WearValue $false -CheckOnlyValue $true -OpenBrowserValue $true
    $managedOut = @(Invoke-RagLauncher)
    Assert-RagTest ($managedOut.Count -eq 1 -and [int]$managedOut[0] -eq 0) 'managed CheckOnly launch returns helper success'
    Assert-RagTest ($script:managedCalls.Count -eq 1 -and $script:managedCalls[0].checkOnly) 'CheckOnly reaches the managed helper with its flag'
    Assert-RagTest ($script:managedCalls[0].openBrowser) 'OpenBrowser reaches the managed helper with its flag'
    Assert-RagTest ($script:managedLegacyEvents.Count -eq 0) 'managed CheckOnly launch has no legacy fallthrough'

    $script:managedCalls.Clear()
    $script:managedLegacyEvents.Clear()
    $script:managedHelperExitCode = 23
    Set-RagManagedRouteState -WearValue $false -CheckOnlyValue $false -OpenBrowserValue $false
    $managedOut = @(Invoke-RagLauncher)
    Assert-RagTest ($managedOut.Count -eq 1 -and [int]$managedOut[0] -eq 23) 'managed failure returns the helper exit code'
    Assert-RagTest ($script:managedCalls.Count -eq 1) 'managed failure still selects helper once'
    Assert-RagTest ($script:managedLegacyEvents.Count -eq 0) 'managed failure has no legacy fallthrough'

    $script:managedCalls.Clear()
    $script:managedLegacyEvents.Clear()
    $script:managedHelperExitCode = 0
    Set-RagManagedRouteState -WearValue $true -CheckOnlyValue $true -OpenBrowserValue $false
    $managedOut = @(Invoke-RagLauncher)
    Assert-RagTest ($script:managedCalls.Count -eq 0) 'wear launch does not select managed helper'
    Assert-RagTest ($script:managedLegacyEvents -contains 'get-command') 'wear launch remains on legacy route'
    Assert-RagTest ($managedOut.Count -eq 1 -and [int]$managedOut[0] -eq 1) 'blocked legacy probe returns launcher failure without process mutation'
} finally {
    $managedFixtureItem = Get-Item -LiteralPath $managedFixture -ErrorAction SilentlyContinue
    $managedTempRoot = (Get-Item -LiteralPath ([IO.Path]::GetTempPath())).FullName
    if ($managedFixtureItem -and $managedFixtureItem.Parent.FullName -ieq $managedTempRoot -and
        $managedFixtureItem.Name -match '^rag-managed-route-test-[a-f0-9]{32}$' -and
        -not ($managedFixtureItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        Remove-Item -LiteralPath $managedFixtureItem.FullName -Recurse -Force -ErrorAction SilentlyContinue
    }
}
Write-Output "PASS: $script:passed launcher behavior checks"
