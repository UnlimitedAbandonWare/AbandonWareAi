#requires -Version 5.1
# Mocked service-boundary regression only: never starts a server or model.
param([switch]$IsolationOnly)
$ErrorActionPreference = 'Stop'
$script:RagRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$script:ForbiddenBoundaryHits = [Collections.Generic.List[string]]::new()
$script:ListenerNoGpu = $false
# Import exact function ASTs only. No product top-level code, key loader or launcher entry runs.
$fixtureImports = @(
    @{ file='start_rag_stack.ps1'; names=@('Invoke-RagServices','Start-RagSpring','ConvertTo-RagNoGpuWatcherWarn') },
    @{ file='chat_ui_vibe_lifecycle.ps1'; names=@('Get-StopWatchTargets','Get-AwxObjectProperty','Get-AwxSha256Hex') }
)
foreach ($spec in $fixtureImports) {
    $tokens=$null; $parseErrors=$null
    $ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot $spec.file),[ref]$tokens,[ref]$parseErrors)
    if ($parseErrors.Count) { throw 'fixture-source-parse-failed' }
    foreach ($name in $spec.names) {
        $nodes=@($ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true))
        if ($nodes.Count -ne 1) { throw 'fixture-function-not-unique' }
        . ([scriptblock]::Create($nodes[0].Extent.Text))
    }
}
function Get-ListenerGuardFixture {
    param([object[]]$Statements)
    $index=-1
    for ($i=0; $i -lt $Statements.Count; $i++) {
        if ($Statements[$i].Extent.Text -eq '$listenerWatchTargets = @()') { $index=$i; break }
    }
    if ($index -lt 0 -or $index+2 -ge $Statements.Count) { throw 'fixture-guard-not-found' }
    $selected=@($Statements[$index..($index+2)])
    if ($selected[1] -isnot [Management.Automation.Language.IfStatementAst] -or
        $selected[2].Extent.Text -notmatch "throw 'no-gpu-existing-devwatch'") { throw 'fixture-guard-shape-changed' }
    foreach ($statement in $selected) {
        $calls=@($statement.FindAll({param($node) $node -is [Management.Automation.Language.CommandAst]},$true))
        foreach ($call in $calls) {
            if ($call.GetCommandName() -notin @('Get-StopWatchTargets','Test-Path','Join-Path','Write-Warning')) { throw 'fixture-guard-command-not-allowlisted' }
        }
        if (@($statement.FindAll({param($node) $node -is [Management.Automation.Language.InvokeMemberExpressionAst]},$true)).Count) {
            throw 'fixture-guard-member-call-not-allowlisted'
        }
    }
    return [scriptblock]::Create(($selected | ForEach-Object {$_.Extent.Text}) -join "`n")
}
$tokens=$null; $parseErrors=$null
$listenerAst=[Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'chat_ui_vibe_listener.ps1'),[ref]$tokens,[ref]$parseErrors)
if ($parseErrors.Count) { throw 'fixture-listener-parse-failed' }
$script:ListenerAdmissionGuard=Get-ListenerGuardFixture -Statements @($listenerAst.EndBlock.Statements)
$spawnNodes=@($listenerAst.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Start-ChatUiListener'},$true))
if ($spawnNodes.Count -ne 1) { throw 'fixture-listener-spawn-not-unique' }
$script:ListenerSpawnGuard=Get-ListenerGuardFixture -Statements @($spawnNodes[0].Body.EndBlock.Statements)
$script:ActualStartRagSpring = ${function:Start-RagSpring}
$script:ActualGetStopWatchTargets = ${function:Get-StopWatchTargets}
$script:ListenerFixturePath = Join-Path $PSScriptRoot 'chat_ui_vibe_listener.ps1'

$script:PassCount = 0
$script:FailCount = 0
function Assert-LauncherCase {
    param([string]$Name, [scriptblock]$Body)
    try { & $Body; $script:PassCount++; Write-Output "PASS $Name" }
    catch { $script:FailCount++; Write-Output ("FAIL {0} [{1}]" -f $Name,$_.Exception.Message) }
}
function Assert-Equal { param($Actual, $Expected); if ($Actual -ne $Expected) { throw ('assertion-failed expected={0} actual={1}' -f $Expected,$Actual) } }
function Reset-LauncherMocks {
    $script:OllamaChecks = 0; $script:OllamaStarts = 0; $script:SpringStarts = 0
    $script:Stops = 0; $script:Reuse = $false; $script:WebReady = $true
    $script:OllamaReady = $false; $script:ReceivedNoGpu = $false
    $script:WatchTargets = @(); $script:WatchEvidenceFailure = $false; $script:WatchChecks = 0
    $script:LocalAsrConfigPresent = $true
    $script:HttpChecks = 0; $script:PreparationCalls = 0
}
function Get-StopWatchTargets {
    param([switch]$RequireEvidence)
    $script:WatchChecks++
    if ($script:WatchEvidenceFailure) { throw 'no-gpu-watchers-unproven' }
    return $script:WatchTargets
}
function Write-RagStage { param($Stage,$Status,$Message) }
function Resolve-RagSpring { param($RequestedPort,$MetaDisplay,$Wear,$NoReap); return @{port=18180;processId=100;reuse=$script:Reuse} }
function Test-RagOllama { param($Port); $script:OllamaChecks++; return $script:OllamaReady }
function Start-RagOllama { param($Port,$RunDirectory,$TimeoutSeconds); $script:OllamaStarts++; $script:OllamaReady=$true }
function Stop-RagSpringForRestart { param($MetaDisplay,$Wear); $script:Stops++ }
function Start-RagSpring {
    param($Port,$RunDirectory,$TimeoutSeconds,$MetaDisplay,$Wear,[switch]$NoGpu)
    $script:SpringStarts++; $script:ReceivedNoGpu=[bool]$NoGpu
    return @{port=18180;processId=101;reuse=$false}
}
function Test-RagWeb { param($Port,$MetaDisplay); return $script:WebReady }
function Deny-FixtureBoundary {
    param([string]$Name)
    $script:ForbiddenBoundaryHits.Add($Name)
    throw ('fixture-forbidden-boundary:'+$Name)
}
function Start-Process { Deny-FixtureBoundary 'Start-Process' }
function Stop-Process { Deny-FixtureBoundary 'Stop-Process' }
function Get-CimInstance { Deny-FixtureBoundary 'Get-CimInstance' }
function Get-NetTCPConnection { Deny-FixtureBoundary 'Get-NetTCPConnection' }
function Get-Content { Deny-FixtureBoundary 'Get-Content' }
function Get-Item { Deny-FixtureBoundary 'Get-Item' }
function Start-Sleep { Deny-FixtureBoundary 'Start-Sleep' }
function Invoke-AwxGradleVerification { Deny-FixtureBoundary 'Invoke-AwxGradleVerification' }
function Invoke-AwxVerifiedCleanup { Deny-FixtureBoundary 'Invoke-AwxVerifiedCleanup' }
function Test-Path {
    param($LiteralPath,$PathType)
    $expected=Join-Path $script:RagRoot 'var\meta-display.local.properties'
    if ($LiteralPath -ne $expected -or $PathType -ne 'Leaf') { Deny-FixtureBoundary 'Test-Path' }
    return $script:LocalAsrConfigPresent
}
function Get-RagHttp {
    param($Url,$Method='GET',$Body='',$Headers=@{})
    if ($Url -ne 'http://127.0.0.1:18180/chat' -or $Method -ne 'GET') { Deny-FixtureBoundary 'Get-RagHttp' }
    $script:HttpChecks++
    return @{status=200;content='<script src="/js/chat.js"></script>';contentType='text/html'}
}
function Get-RagBuildInputFingerprint { return 'fixture-input' }
function Get-RagRestartRuntimeGeneration { param($MetaDisplay,$Wear); return 'fixture-generation' }
function Invoke-RagRestartPreparation {
    param($RunDirectory,$MetaDisplay,$Wear)
    $script:PreparationCalls++
    $script:RagRestartPreparation=@{}
    return @{inputFingerprint='fixture-input'}
}
$fixtureBoundaries=@('Start-Process','Stop-Process','Get-CimInstance','Get-NetTCPConnection','Get-Content','Get-Item',
    'Start-Sleep','Invoke-AwxGradleVerification','Invoke-AwxVerifiedCleanup','Get-RagHttp',
    'Get-RagBuildInputFingerprint','Get-RagRestartRuntimeGeneration','Invoke-RagRestartPreparation','Test-Path')
foreach ($boundary in $fixtureBoundaries) {
    if ((Get-Command -Name $boundary -ErrorAction Stop).CommandType -ne 'Function') { throw 'fixture-boundary-not-mocked' }
}
if ($IsolationOnly) {
    Write-Output ('ISOLATION functionOnlyImports=6 listenerGuards=2 mockedBoundaries={0} forbiddenBoundaryHits={1}' -f $fixtureBoundaries.Count,$script:ForbiddenBoundaryHits.Count)
    exit 0
}

Assert-LauncherCase 'NoGpu skips local model and default preload' {
    Reset-LauncherMocks
    $null=Invoke-RagServices -RequestedPort 18180 -OllamaPort 11434 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay -NoGpu -Preload
    Assert-Equal $script:OllamaChecks 0; Assert-Equal $script:OllamaStarts 0
    Assert-Equal $script:SpringStarts 1; Assert-Equal $script:ReceivedNoGpu $true
}
Assert-LauncherCase 'normal mode keeps Ollama startup and health contract' {
    Reset-LauncherMocks
    $null=Invoke-RagServices -RequestedPort 18180 -OllamaPort 11434 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay
    Assert-Equal $script:OllamaStarts 1; Assert-Equal $script:OllamaChecks 2
    Assert-Equal $script:SpringStarts 1; Assert-Equal $script:ReceivedNoGpu $false
}
Assert-LauncherCase 'NoGpu refuses unproven reused JVM' {
    Reset-LauncherMocks; $script:Reuse=$true; $reason=''
    try { $null=Invoke-RagServices -RequestedPort 18180 -OllamaPort 11434 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay -NoGpu }
    catch { $reason=$_.Exception.Message }
    Assert-Equal $reason 'no-gpu-requires-fresh-runtime'; Assert-Equal $script:SpringStarts 0
    Assert-Equal $script:OllamaStarts 0
}
Assert-LauncherCase 'NoGpu preserves unavailable web refusal' {
    Reset-LauncherMocks; $script:WebReady=$false; $reason=''
    try { $null=Invoke-RagServices -RequestedPort 18180 -OllamaPort 11434 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay -NoGpu }
    catch { $reason=$_.Exception.Message }
    Assert-Equal $reason 'rag-web-not-ready'
}
Assert-LauncherCase 'NoGpu final runtime recheck refuses reuse race' {
    Reset-LauncherMocks; $script:Reuse=$true; $reason=''
    try { $null=& $script:ActualStartRagSpring -Port 18180 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay -NoGpu }
    catch { $reason=$_.Exception.Message }
    Assert-Equal $reason 'no-gpu-requires-fresh-runtime'
}
Assert-LauncherCase 'NoGpu check-only cannot start a missing JVM' {
    Reset-LauncherMocks; $reason=''
    try { $null=Invoke-RagServices -RequestedPort 18180 -OllamaPort 11434 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay -NoGpu -CheckOnly }
    catch { $reason=$_.Exception.Message }
    Assert-Equal $reason 'spring-not-running'; Assert-Equal $script:SpringStarts 0
    Assert-Equal $script:OllamaStarts 0
}
Assert-LauncherCase 'existing watcher refuses NoGpu before restart or model startup' {
    Reset-LauncherMocks; $script:WatchTargets=@(@{processId=700;creationDate='fixture'}); $reason=''
    try { $null=Invoke-RagServices -RequestedPort 18180 -OllamaPort 11434 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay -NoGpu -ForceRestart -Preload }
    catch { $reason=$_.Exception.Message }
    Assert-Equal $reason 'no-gpu-existing-devwatch'; Assert-Equal $script:Stops 0
    Assert-Equal $script:SpringStarts 0; Assert-Equal $script:OllamaStarts 0
}
Assert-LauncherCase 'unknown watcher evidence refuses NoGpu' {
    Reset-LauncherMocks; $script:WatchEvidenceFailure=$true; $reason=''
    try { $null=Invoke-RagServices -RequestedPort 18180 -OllamaPort 11434 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay -NoGpu -ForceRestart }
    catch { $reason=$_.Exception.Message }
    Assert-Equal $reason 'no-gpu-watchers-unproven'; Assert-Equal $script:Stops 0
    Assert-Equal $script:SpringStarts 0; Assert-Equal $script:OllamaStarts 0
}
Assert-LauncherCase 'normal mode preserves behavior with existing watcher' {
    Reset-LauncherMocks; $script:WatchTargets=@(@{processId=700;creationDate='fixture'})
    $null=Invoke-RagServices -RequestedPort 18180 -OllamaPort 11434 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay
    Assert-Equal $script:WatchChecks 0; Assert-Equal $script:SpringStarts 1
    Assert-Equal $script:OllamaStarts 1
}
# Keep the real reader: mock only its native process/identity inputs.
function Invoke-ActualWatchReader {
    param([object[]]$Rows, [switch]$RequireEvidence)
    foreach ($row in $Rows) {
        if ([string]::IsNullOrWhiteSpace([string]$row.CommandLine)) { throw 'fixture-empty-command-not-permitted' }
    }
    function Get-CimInstance { param($ClassName,$Filter,$ErrorAction); return $Rows }
    function Get-AwxProcessIdentity { param($ProcessId); return @{processId=$ProcessId;creationDate='fixture'} }
    & $script:ActualGetStopWatchTargets -RequireEvidence:$RequireEvidence
}
Assert-LauncherCase 'real reader refuses relative watcher ownership in NoGpu' {
    $reason=''
    try { $null=Invoke-ActualWatchReader -Rows @(@{ProcessId=700;CommandLine='powershell.exe -File scripts\dev_reload_watch.ps1'}) -RequireEvidence }
    catch { $reason=$_.Exception.Message }
    Assert-Equal $reason 'no-gpu-watchers-unproven'
}
Assert-LauncherCase 'real reader recognizes absolute project watcher' {
    $rows=@(@{ProcessId=700;CommandLine=('powershell.exe -File "'+$script:RagRoot+'\scripts\dev_reload_watch.ps1"')})
    $targets=@(Invoke-ActualWatchReader -Rows $rows -RequireEvidence)
    Assert-Equal $targets.Count 1; Assert-Equal $targets[0].processId 700
}
Assert-LauncherCase 'real reader refuses watcher without project attribution' {
    $reason=''
    try { $null=Invoke-ActualWatchReader -Rows @(@{ProcessId=700;CommandLine='pwsh.exe -File C:\fixture-other\scripts\dev_reload_watch.ps1'}) -RequireEvidence }
    catch { $reason=$_.Exception.Message }
    Assert-Equal $reason 'no-gpu-watchers-unproven'
}
Assert-LauncherCase 'normal stop reader still ignores relative unowned watcher' {
    $targets=@(Invoke-ActualWatchReader -Rows @(@{ProcessId=700;CommandLine='powershell.exe -File scripts\dev_reload_watch.ps1'}))
    Assert-Equal $targets.Count 0
}
Assert-LauncherCase 'real reader accepts an empty process snapshot' {
    $targets=@(Invoke-ActualWatchReader -Rows @() -RequireEvidence)
    Assert-Equal $targets.Count 0
}
# Execute only the actual listener guard ASTs, followed by the existing sentinel.
# Product includes, manifest reads, verification, cleanup, key loading and spawn are excluded.
function Invoke-ListenerAdmissionFixture {
    param([object[]]$Rows, [switch]$NoGpu, [switch]$Spawn)
    foreach ($row in $Rows) {
        if ([string]::IsNullOrWhiteSpace([string]$row.CommandLine)) { throw 'fixture-empty-command-not-permitted' }
    }
    function Get-CimInstance {
        param($ClassName,$Filter,$ErrorAction)
        foreach ($row in $Rows) {
            [pscustomobject]@{ProcessId=$row.ProcessId;CommandLine=$row.CommandLine;
                ParentProcessId=1;Name='powershell.exe';CreationDate=[datetime]'2026-01-01T00:00:00Z'}
        }
    }
    function Get-StopWatchTargets {
        param([switch]$RequireEvidence,$Root)
        & $script:ActualGetStopWatchTargets -RequireEvidence:$RequireEvidence -Root $Root
    }
    function Get-AwxProcessIdentity { param($ProcessId); return @{processId=$ProcessId;creationDate='fixture';processName='powershell.exe'} }
    $root=$script:RagRoot
    $priorNoGpu=$script:ListenerNoGpu
    $script:ListenerNoGpu=[bool]$NoGpu
    $reason=''
    try {
        if ($Spawn) { & $script:ListenerSpawnGuard } else { & $script:ListenerAdmissionGuard }
        throw 'fixture-port-boundary-reached'
    } catch { $reason=$_.Exception.Message }
    finally { $script:ListenerNoGpu=$priorNoGpu }
    return $reason
}
Assert-LauncherCase 'direct NoGpu listener refuses relative watcher before mutation' {
    $reason=Invoke-ListenerAdmissionFixture -Rows @(@{ProcessId=700;CommandLine='powershell.exe -File scripts\dev_reload_watch.ps1'}) -NoGpu
    Assert-Equal $reason 'no-gpu-watchers-unproven'
}
Assert-LauncherCase 'direct NoGpu listener refuses absolute project watcher before mutation' {
    $rows=@(@{ProcessId=700;CommandLine=('powershell.exe -File "'+$script:RagRoot+'\scripts\dev_reload_watch.ps1"')})
    Assert-Equal (Invoke-ListenerAdmissionFixture -Rows $rows -NoGpu) 'no-gpu-existing-devwatch'
}
Assert-LauncherCase 'direct normal listener preserves admission with a relative watcher' {
    $rows=@(@{ProcessId=700;CommandLine='powershell.exe -File scripts\dev_reload_watch.ps1'})
    Assert-Equal (Invoke-ListenerAdmissionFixture -Rows $rows) 'fixture-port-boundary-reached'
}
Assert-LauncherCase 'direct NoGpu listener permits an empty watcher snapshot' {
    Assert-Equal (Invoke-ListenerAdmissionFixture -Rows @() -NoGpu) 'fixture-port-boundary-reached'
}
Assert-LauncherCase 'unknown watcher and absent ASR config refuse before restart preparation' {
    Reset-LauncherMocks; $script:WatchEvidenceFailure=$true; $script:LocalAsrConfigPresent=$false; $reason=''
    try { $null=Invoke-RagServices -RequestedPort 18180 -OllamaPort 11434 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay -NoGpu -ForceRestart }
    catch { $reason=$_.Exception.Message }
    Write-Output ('OBSERVED admission reason={0} preparation={1} stops={2} starts={3} http={4}' -f $reason,$script:PreparationCalls,$script:Stops,$script:SpringStarts,$script:HttpChecks)
    Assert-Equal $script:ForbiddenBoundaryHits.Count 0
    Assert-Equal $reason 'no-gpu-watchers-unproven'
    Assert-Equal $script:PreparationCalls 0; Assert-Equal $script:Stops 0
    Assert-Equal $script:SpringStarts 0; Assert-Equal $script:HttpChecks 0
}
Assert-LauncherCase 'unknown watcher and absent ASR config refuse at final Spring boundary' {
    Reset-LauncherMocks; $script:WatchEvidenceFailure=$true; $script:LocalAsrConfigPresent=$false; $script:Reuse=$true; $reason=''
    try { $null=& $script:ActualStartRagSpring -Port 18180 -RunDirectory 'fixture' -TimeoutSeconds 10 -MetaDisplay -NoGpu }
    catch { $reason=$_.Exception.Message }
    Write-Output ('OBSERVED finalSpring reason={0}' -f $reason)
    Assert-Equal $script:ForbiddenBoundaryHits.Count 0
    Assert-Equal $reason 'no-gpu-watchers-unproven'
}
Assert-LauncherCase 'direct NoGpu listener with absent ASR config refuses relative watcher' {
    Reset-LauncherMocks; $script:LocalAsrConfigPresent=$false
    $reason=Invoke-ListenerAdmissionFixture -Rows @(@{ProcessId=700;CommandLine='powershell.exe -File scripts\dev_reload_watch.ps1'}) -NoGpu
    Write-Output ('OBSERVED listenerAdmission reason={0}' -f $reason)
    Assert-Equal $script:ForbiddenBoundaryHits.Count 0
    Assert-Equal $reason 'no-gpu-watchers-unproven'
}
Assert-LauncherCase 'final listener guard with absent ASR config refuses relative watcher' {
    Reset-LauncherMocks; $script:LocalAsrConfigPresent=$false
    $reason=Invoke-ListenerAdmissionFixture -Rows @(@{ProcessId=700;CommandLine='powershell.exe -File scripts\dev_reload_watch.ps1'}) -NoGpu -Spawn
    Write-Output ('OBSERVED listenerSpawn reason={0}' -f $reason)
    Assert-Equal $script:ForbiddenBoundaryHits.Count 0
    Assert-Equal $reason 'no-gpu-watchers-unproven'
}
Assert-LauncherCase 'fixture never crosses a forbidden external boundary' {
    Assert-Equal $script:ForbiddenBoundaryHits.Count 0
}
Write-Output ('ISOLATION forbiddenBoundaryHits={0}' -f $script:ForbiddenBoundaryHits.Count)
Write-Output ("RESULT pass={0} fail={1}" -f $script:PassCount,$script:FailCount)
if ($script:FailCount) { exit 1 }
exit 0
