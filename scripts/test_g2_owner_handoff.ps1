#requires -Version 5.1
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSHOME 'Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1') -Force
$root = Split-Path -Parent $PSScriptRoot
$paths = @{
    runner = Join-Path $root 'scripts\start_rag_stack.ps1'
    handoff = Join-Path $root 'scripts\start_g2_owner_token_handoff.ps1'
    bat = Join-Path $root 'Start-G2-Owner-Token.bat'
    portTests = Join-Path $root 'scripts\test_rag_port_owner_query.ps1'
    thisTest = $PSCommandPath
}
$script:Checks = [Collections.Generic.List[string]]::new()
function Assert-Case {
    param([string]$Name, [bool]$Pass)
    if (-not $Pass) { throw ('FAIL: ' + $Name) }
    [void]$script:Checks.Add($Name)
}
function Read-SourceAst {
    param([string]$Path)
    $tokens = $null; $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile($Path, [ref]$tokens, [ref]$errors)
    if ($errors.Count -ne 0) { throw 'source-parse-failed' }
    return $ast
}
function Get-FunctionNode {
    param($Ast, [string]$Name)
    $nodes = @($Ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -ceq $Name}, $true))
    if ($nodes.Count -ne 1) { throw ('function-not-unique: ' + $Name) }
    return $nodes[0]
}
function Get-SafeDefinition {
    param($Ast, [string]$Name, [string[]]$AllowedCommands)
    $node = Get-FunctionNode -Ast $Ast -Name $Name
    foreach ($command in @($node.FindAll({param($n) $n -is [Management.Automation.Language.CommandAst]}, $true))) {
        if ($command.InvocationOperator -ne [Management.Automation.Language.TokenKind]::Unknown -or
            $AllowedCommands -cnotcontains $command.GetCommandName()) {
            throw ('unsafe-evaluated-command: ' + $Name)
        }
    }
    foreach ($member in @($node.FindAll({param($n) $n -is [Management.Automation.Language.InvokeMemberExpressionAst]}, $true))) {
        $safe = $false
        if ($Name -ceq 'Get-G2OwnerJavaOptions') {
            $target = $member.Expression.Extent.Text
            $method = $member.Member.Value
            $safe = ($target -ceq '[regex]' -and $method -ceq 'Replace') -or
                ($target -ceq '$scan' -and $method -ceq 'IndexOf') -or
                ($target -ceq '[string]' -and $method -ceq 'IsNullOrEmpty')
        }
        if (-not $safe) { throw ('unsafe-evaluated-member: ' + $Name) }
    }
    foreach ($variable in @($node.FindAll({param($n) $n -is [Management.Automation.Language.VariableExpressionAst]}, $true))) {
        $nameText = $variable.VariablePath.UserPath
        if ($nameText -match '^(?i:env|global|script):' -and $nameText -cne 'script:RagFixedPorts') {
            throw ('unsafe-evaluated-variable: ' + $Name)
        }
    }
    return $node.Extent.Text
}

# Baseline RED: missing candidate files or any missing propagation anchor fails
# before production functions are evaluated. No files are written by this test.
$before = @{}
foreach ($path in $paths.Values) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw 'candidate-file-missing' }
    $before[$path] = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
}
Assert-Case 'old-16-port-test-file-unchanged' ($before[$paths.portTests].ToLowerInvariant() -ceq 'b7e260c859da9b81627de80df159d5adc71772c3a9691ec83c1f728d6037f99b')

# Latin-1 gives a reversible one-byte mapping, including BOM/newline bytes.
$byteEncoding = [Text.Encoding]::GetEncoding(28591)
$runnerText = $byteEncoding.GetString([IO.File]::ReadAllBytes($paths.runner))
$pairs = @(
    @{
        Old = '    [switch]$UserRequestedRestart'
        New = '    [switch]$UserRequestedRestart,' + "`n" + '    [switch]$NoReapConflicts'
    },
    @{
        Old = '    param([int]$Port, [string]$RunDirectory, [int]$TimeoutSeconds, [switch]$MetaDisplay, [switch]$Wear, [switch]$NoGpu)'
        New = '    param([int]$Port, [string]$RunDirectory, [int]$TimeoutSeconds, [switch]$MetaDisplay, [switch]$Wear, [switch]$NoGpu, [switch]$NoReapConflicts)'
    },
    @{
        Old = '    $decision = Resolve-RagSpring -RequestedPort $Port -MetaDisplay:$MetaDisplay -Wear:$Wear'
        New = '    $decision = Resolve-RagSpring -RequestedPort $Port -MetaDisplay:$MetaDisplay -Wear:$Wear -NoReap:$NoReapConflicts'
    },
    @{
        Old = '    param([int]$RequestedPort, [int]$OllamaPort, [string]$RunDirectory, [int]$TimeoutSeconds, [switch]$CheckOnly, [switch]$MetaDisplay, [switch]$ForceRestart, [switch]$Wear, [switch]$Preload, [switch]$NoGpu)'
        New = '    param([int]$RequestedPort, [int]$OllamaPort, [string]$RunDirectory, [int]$TimeoutSeconds, [switch]$CheckOnly, [switch]$MetaDisplay, [switch]$ForceRestart, [switch]$Wear, [switch]$Preload, [switch]$NoGpu, [switch]$NoReapConflicts)'
    },
    @{
        Old = '    $spring = Resolve-RagSpring -RequestedPort $RequestedPort -MetaDisplay:$MetaDisplay -Wear:$Wear -NoReap:$CheckOnly'
        New = '    $spring = Resolve-RagSpring -RequestedPort $RequestedPort -MetaDisplay:$MetaDisplay -Wear:$Wear -NoReap:($CheckOnly -or $NoReapConflicts)'
    },
    @{
        Old = '        $spring = Start-RagSpring -Port $spring.port -RunDirectory $RunDirectory -TimeoutSeconds $TimeoutSeconds -MetaDisplay:$MetaDisplay -Wear:$Wear -NoGpu:$NoGpu'
        New = '        $spring = Start-RagSpring -Port $spring.port -RunDirectory $RunDirectory -TimeoutSeconds $TimeoutSeconds -MetaDisplay:$MetaDisplay -Wear:$Wear -NoGpu:$NoGpu -NoReapConflicts:$NoReapConflicts'
    },
    @{
        Old = '        $spring = Invoke-RagServices -RequestedPort $chosenPort -OllamaPort $chosenOllamaPort -RunDirectory $runDirectory -TimeoutSeconds $TimeoutSeconds -CheckOnly:$CheckOnly -MetaDisplay:$MetaDisplay -ForceRestart:$ForceRestart -Wear:$Wear -Preload:$Preload -NoGpu:$NoGpu'
        New = '        $spring = Invoke-RagServices -RequestedPort $chosenPort -OllamaPort $chosenOllamaPort -RunDirectory $runDirectory -TimeoutSeconds $TimeoutSeconds -CheckOnly:$CheckOnly -MetaDisplay:$MetaDisplay -ForceRestart:$ForceRestart -Wear:$Wear -Preload:$Preload -NoGpu:$NoGpu -NoReapConflicts:$NoReapConflicts'
    }
)
$reconstructed = $runnerText
for ($i = 0; $i -lt $pairs.Count; $i++) {
    $needle = [string]$pairs[$i].New
    $first = $reconstructed.IndexOf($needle, [StringComparison]::Ordinal)
    Assert-Case ('propagation-anchor-' + ($i + 1)) ($first -ge 0 -and $first -eq $reconstructed.LastIndexOf($needle, [StringComparison]::Ordinal))
    $reconstructed = $reconstructed.Replace($needle, [string]$pairs[$i].Old)
}
$sha = [Security.Cryptography.SHA256]::Create()
try { $originalHash = [BitConverter]::ToString($sha.ComputeHash($byteEncoding.GetBytes($reconstructed))).Replace('-', '').ToLowerInvariant() }
finally { $sha.Dispose() }
Assert-Case 'only-seven-runner-edits-and-all-protected-bytes-preserved' ($originalHash -ceq '0c841844d6bbd9cac5d66fb54d960dd88928373a75ec2b971ac33f36d640405a')

$runnerAst = Read-SourceAst $paths.runner
$handoffAst = Read-SourceAst $paths.handoff
$handoffText = [IO.File]::ReadAllText($paths.handoff, [Text.Encoding]::UTF8)
$batText = [IO.File]::ReadAllText($paths.bat, [Text.Encoding]::UTF8)
$publicFlag = @($runnerAst.ParamBlock.Parameters | Where-Object {$_.Name.VariablePath.UserPath -ceq 'NoReapConflicts'})
Assert-Case 'public-switch-default-false' ($publicFlag.Count -eq 1 -and $null -eq $publicFlag[0].DefaultValue -and $publicFlag[0].Extent.Text.Contains('[switch]$NoReapConflicts'))
Assert-Case 'handoff-only-manual-switch' ($handoffAst.ParamBlock.Parameters.Count -eq 1 -and $handoffAst.ParamBlock.Parameters[0].Name.VariablePath.UserPath -ceq 'ConfirmManualStart' -and $null -eq $handoffAst.ParamBlock.Parameters[0].DefaultValue)
Assert-Case 'handoff-ascii-windowsps51-safe' (-not [regex]::IsMatch($handoffText, '[^\x00-\x7F]'))
Assert-Case 'production-entry-requires-explicit-switch' ($handoffAst.EndBlock.Statements[-1].Extent.Text -ceq 'exit (Invoke-G2OwnerHandoff -ConfirmManualStart:$ConfirmManualStart)')
foreach ($forbidden in @('UserRequestedRestart', '-Wear', '-ExecutionPolicy', 'setx', 'Invoke-Expression')) {
    Assert-Case ('handoff-absent-' + $forbidden) ($handoffText.IndexOf($forbidden, [StringComparison]::OrdinalIgnoreCase) -lt 0)
}
$expectedBat = @'
@echo off
setlocal
cd /d "%~dp0" || exit /b 2
echo [MANUAL ONLY] A human Windows Yes confirmation is required.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -File "%~dp0scripts\start_g2_owner_token_handoff.ps1" -ConfirmManualStart
set "G2_OWNER_EXIT=%ERRORLEVEL%"
echo [HANDOFF RESULT] exit=%G2_OWNER_EXIT%
pause
exit /b %G2_OWNER_EXIT%
'@
Assert-Case 'bat-exact-manual-only-contract-and-exit' ($batText.Replace("`r`n", "`n").TrimEnd([char[]]"`r`n") -ceq $expectedBat.Replace("`r`n", "`n").TrimEnd([char[]]"`r`n"))
$confirmText = (Get-FunctionNode $handoffAst 'Confirm-G2OwnerManualStart').Extent.Text
foreach ($required in @('Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1', '[Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT', '[System.Windows.Forms.MessageBox]::Show(', '[System.Windows.Forms.MessageBoxButtons]::YesNoCancel', '[System.Windows.Forms.MessageBoxDefaultButton]::Button2', '[System.Windows.Forms.DialogResult]::Yes', 'https://abandonwareai.kro.kr', 'builds/restarts the development service on fixed port 18180', 'G2 owner-token issuance', 'Meta screen may be interrupted')) {
    Assert-Case ('native-confirm-contract-' + $script:Checks.Count) $confirmText.Contains($required)
}
$nativeNode = Get-FunctionNode $handoffAst 'Invoke-G2OwnerNativeRunner'
Assert-Case 'private-native-runner-no-injected-parameters' ($null -eq $nativeNode.Body.ParamBlock)
foreach ($required in @("'System32\WindowsPowerShell\v1.0\powershell.exe'", "Join-Path `$PSScriptRoot 'start_rag_stack.ps1'", 'Get-G2OwnerRunnerArguments -RunnerPath $runner', '$global:LASTEXITCODE = $null', '& $shell @arguments *> $null', "if (`$null -eq `$global:LASTEXITCODE) { throw 'runner-exit-unavailable' }", 'return [int]$global:LASTEXITCODE', '$ErrorActionPreference = ''Continue''')) {
    Assert-Case ('native-exit-contract-' + $script:Checks.Count) $nativeNode.Extent.Text.Contains($required)
}
Assert-Case 'getter-process-only' ((Get-FunctionNode $handoffAst 'Get-G2OwnerProcessJavaOptions').Extent.Text.Contains("[Environment]::GetEnvironmentVariable('JAVA_TOOL_OPTIONS', 'Process')"))
Assert-Case 'setter-process-only' ((Get-FunctionNode $handoffAst 'Set-G2OwnerProcessJavaOptions').Extent.Text.Contains("[Environment]::SetEnvironmentVariable('JAVA_TOOL_OPTIONS', `$Value, 'Process')"))
$productionCommands = @('Import-Module', 'Add-Type', 'Join-Path', 'Get-G2OwnerRunnerArguments', 'Confirm-G2OwnerManualStart', 'Get-G2OwnerProcessJavaOptions', 'Get-G2OwnerJavaOptions', 'Set-G2OwnerProcessJavaOptions', 'Invoke-G2OwnerNativeRunner', 'Write-Host', 'Invoke-G2OwnerHandoff')
$nativeCallCount = 0
foreach ($command in @($handoffAst.FindAll({param($n) $n -is [Management.Automation.Language.CommandAst]}, $true))) {
    if ($command.InvocationOperator -eq [Management.Automation.Language.TokenKind]::Ampersand) {
        Assert-Case 'only-fixed-native-command-target' ($command.CommandElements.Count -eq 2 -and $command.CommandElements[0].Extent.Text -ceq '$shell' -and $command.CommandElements[1].Extent.Text -ceq '@arguments')
        $nativeCallCount++
    } else {
        Assert-Case ('production-command-allowlist-' + $script:Checks.Count) ($command.InvocationOperator -eq [Management.Automation.Language.TokenKind]::Unknown -and $productionCommands -ccontains $command.GetCommandName())
    }
}
Assert-Case 'one-native-call-no-retry' ($nativeCallCount -eq 1)

# SYNTHETIC_BOUNDARY: never invoke the full handoff/runner, native UI, native
# process, real environment accessor, token endpoint or OS ownership query.
# Only the guarded definitions below are evaluated, at this script's scope.
$imports = @(
    @{Ast=$handoffAst; Name='Get-G2OwnerJavaOptions'; Allowed=@()},
    @{Ast=$handoffAst; Name='Get-G2OwnerRunnerArguments'; Allowed=@()},
    @{Ast=$handoffAst; Name='Invoke-G2OwnerHandoff'; Allowed=@('Write-Host', 'Confirm-G2OwnerManualStart', 'Get-G2OwnerProcessJavaOptions', 'Get-G2OwnerJavaOptions', 'Set-G2OwnerProcessJavaOptions', 'Invoke-G2OwnerNativeRunner')},
    @{Ast=$runnerAst; Name='Resolve-RagSpring'; Allowed=@('Get-RagSpringCandidates', 'Where-Object', 'Get-AwxObjectProperty', 'Get-RagPortOwner', 'Write-RagStage', 'Clear-RagPortConflict', 'Test-RagWeb', 'Sort-Object')}
)
foreach ($import in $imports) {
    $definition = Get-SafeDefinition -Ast $import.Ast -Name $import.Name -AllowedCommands $import.Allowed
    . ([scriptblock]::Create($definition))
}
$script:FixtureRunner = 'C:\fixture with space\scripts\start_rag_stack.ps1'
$script:SecretSentinel = 'PRIVATE_FIXTURE_VALUE'
$expectedArgs = @('-NoProfile', '-File', $script:FixtureRunner, '-MetaDisplay', '-NoGpu', '-ForceRestart', '-Port', '18180', '-NoReapConflicts', '-TimeoutSeconds', '600')
Assert-Case 'pure-argv-exact-including-space-path' ((@(Get-G2OwnerRunnerArguments -RunnerPath $script:FixtureRunner) -join "`0") -ceq ($expectedArgs -join "`0"))
Assert-Case 'pure-env-keeps-original-prefix' ((Get-G2OwnerJavaOptions -Previous '  -Xmx1g  ') -ceq '  -Xmx1g   -Dawx.g2.pc-owner.enabled=true')

function Write-Host {
    # SYNTHETIC_ONLY
    param([Parameter(ValueFromRemainingArguments=$true)][object[]]$Object)
    [void]$script:Console.Add(($Object -join ' '))
}
function Confirm-G2OwnerManualStart {
    # SYNTHETIC_ONLY
    $script:ConfirmCalls++
    if ($script:Choice -ceq 'Throw') { throw $script:SecretSentinel }
    return ($script:Choice -ceq 'Yes')
}
function Get-G2OwnerProcessJavaOptions {
    # SYNTHETIC_ONLY
    $script:GetCalls++
    return $script:FakeOptions
}
function Set-G2OwnerProcessJavaOptions {
    # SYNTHETIC_ONLY
    param([AllowNull()][AllowEmptyString()][object]$Value)
    $script:SetCalls++
    $script:FakeOptions = $Value
    if ($script:SetThrowsOnce) {
        $script:SetThrowsOnce = $false
        throw $script:SecretSentinel
    }
}
function Invoke-G2OwnerNativeRunner {
    # SYNTHETIC_ONLY
    $script:RunnerCalls++
    $script:ObservedOptions = $script:FakeOptions
    $script:ObservedArguments = @(Get-G2OwnerRunnerArguments -RunnerPath $script:FixtureRunner)
    if ($script:RunnerThrows) { throw $script:SecretSentinel }
    return $script:RunnerExit
}
function Reset-HandoffFixture {
    param([AllowNull()][AllowEmptyString()][object]$Previous, [string]$Choice='Yes', [int]$ExitCode=0, [switch]$RunnerThrows, [switch]$SetThrows)
    $script:FakeOptions=$Previous; $script:Choice=$Choice; $script:RunnerExit=$ExitCode
    $script:RunnerThrows=[bool]$RunnerThrows; $script:SetThrowsOnce=[bool]$SetThrows
    $script:ConfirmCalls=0; $script:GetCalls=0; $script:SetCalls=0; $script:RunnerCalls=0
    $script:ObservedOptions=$null; $script:ObservedArguments=@()
    $script:Console=[Collections.Generic.List[string]]::new()
}
function Assert-SanitizedConsole {
    param([string]$Name)
    Assert-Case $Name (($script:Console -join "`n").IndexOf($script:SecretSentinel, [StringComparison]::Ordinal) -lt 0)
}
foreach ($mock in @('Write-Host', 'Confirm-G2OwnerManualStart', 'Get-G2OwnerProcessJavaOptions', 'Set-G2OwnerProcessJavaOptions', 'Invoke-G2OwnerNativeRunner')) {
    Assert-Case ('mock-bound-' + $mock) ((Get-Command $mock -CommandType Function).Definition.Contains('SYNTHETIC_ONLY'))
}
Reset-HandoffFixture -Previous $script:SecretSentinel
$code = Invoke-G2OwnerHandoff
Assert-Case 'missing-switch-no-confirm-no-runner-no-env' ($code -eq 2 -and $script:ConfirmCalls -eq 0 -and $script:RunnerCalls -eq 0 -and $script:GetCalls -eq 0 -and $script:SetCalls -eq 0 -and $script:FakeOptions -ceq $script:SecretSentinel)
foreach ($choice in @('No', 'Cancel', 'Throw')) {
    Reset-HandoffFixture -Previous $script:SecretSentinel -Choice $choice
    $code = Invoke-G2OwnerHandoff -ConfirmManualStart
    Assert-Case ('declined-or-unavailable-' + $choice) ($code -eq 2 -and $script:ConfirmCalls -eq 1 -and $script:RunnerCalls -eq 0 -and $script:GetCalls -eq 0 -and $script:SetCalls -eq 0 -and $script:FakeOptions -ceq $script:SecretSentinel)
    Assert-SanitizedConsole ('decline-no-env-output-' + $choice)
}
foreach ($previous in @($null, '', '  ', ('-Xmx1g -Dexample.value=' + $script:SecretSentinel))) {
    Reset-HandoffFixture -Previous $previous
    $code = Invoke-G2OwnerHandoff -ConfirmManualStart
    Assert-Case ('confirmed-zero-exit-and-restore-' + $script:Checks.Count) ($code -eq 0 -and $script:ConfirmCalls -eq 1 -and $script:GetCalls -eq 1 -and $script:RunnerCalls -eq 1 -and $script:SetCalls -eq 2 -and [object]::Equals($script:FakeOptions, $previous))
    Assert-Case ('confirmed-fixed-args-' + $script:Checks.Count) (($script:ObservedArguments -join "`0") -ceq ($expectedArgs -join "`0"))
    Assert-Case ('confirmed-only-exact-appended-flag-' + $script:Checks.Count) ($script:ObservedOptions -ceq (Get-G2OwnerJavaOptions -Previous $previous))
    Assert-Case ('success-status-and-url-only-' + $script:Checks.Count) ($script:Console.Count -eq 2 -and $script:Console[0] -ceq '[READY] runner-exit=0; public/status/token/device verification pending.' -and $script:Console[1] -ceq 'https://abandonwareai.kro.kr/assets/g2-connect/index.html')
    Assert-SanitizedConsole ('success-no-env-output-' + $script:Checks.Count)
}
Reset-HandoffFixture -Previous $script:SecretSentinel -ExitCode 37
$code = Invoke-G2OwnerHandoff -ConfirmManualStart
Assert-Case 'synthetic-native-nonzero-propagates-and-restores' ($code -eq 37 -and $script:RunnerCalls -eq 1 -and $script:SetCalls -eq 2 -and $script:FakeOptions -ceq $script:SecretSentinel)
Assert-SanitizedConsole 'nonzero-no-env-output'
Reset-HandoffFixture -Previous $script:SecretSentinel -RunnerThrows
$code = Invoke-G2OwnerHandoff -ConfirmManualStart
Assert-Case 'runner-exception-finally-restores' ($code -eq 1 -and $script:RunnerCalls -eq 1 -and $script:SetCalls -eq 2 -and $script:FakeOptions -ceq $script:SecretSentinel)
Assert-SanitizedConsole 'runner-exception-no-env-output'
Reset-HandoffFixture -Previous $script:SecretSentinel -SetThrows
$code = Invoke-G2OwnerHandoff -ConfirmManualStart
Assert-Case 'setter-exception-finally-restores' ($code -eq 1 -and $script:RunnerCalls -eq 0 -and $script:SetCalls -eq 2 -and $script:FakeOptions -ceq $script:SecretSentinel)
Assert-SanitizedConsole 'setter-exception-no-env-output'
foreach ($property in @('-Dawx.g2.pc-owner.enabled=false', '-Dawx.g2.pc-owner.enabled=true', '-Dawx.g2.pc-owner.enabled=true -Dawx.g2.pc-owner.enabled=false', '"-DAWX.G2.PC-OWNER.ENABLED=false"', '-Dawx.g2.pc-"owner".enabled=false', '-D awx.g2.pc-owner.enabled = false')) {
    $previous = $property + ' ' + $script:SecretSentinel
    Reset-HandoffFixture -Previous $previous
    $code = Invoke-G2OwnerHandoff -ConfirmManualStart
    Assert-Case ('existing-or-ambiguous-property-rejected-' + $script:Checks.Count) ($code -eq 1 -and $script:GetCalls -eq 1 -and $script:RunnerCalls -eq 0 -and $script:SetCalls -eq 0 -and $script:FakeOptions -ceq $previous)
    Assert-SanitizedConsole ('property-rejection-no-env-output-' + $script:Checks.Count)
}

function Get-RagSpringCandidates {
    # SYNTHETIC_ONLY
    if ($script:WearCandidate) { return [pscustomobject]@{processId=4242; port=18180; metaDisplay=$true; role='wear'} }
    return @()
}
function Get-AwxObjectProperty {
    # SYNTHETIC_ONLY
    param($Object, [string]$Name)
    if ($null -eq $Object) { return $null }
    return $Object.$Name
}
function Get-RagPortOwner {
    # SYNTHETIC_ONLY
    param([int]$Port)
    $script:PortQueryCalls++
    if ($script:QueryThrows) { throw 'port-owner-query-unavailable' }
    if ($Port -eq 18180 -and $script:OwnerPresent) { return [pscustomobject]@{processId=4242; processName='java.exe'} }
    return $null
}
function Write-RagStage {
    # SYNTHETIC_ONLY
    param([string]$Stage, [string]$Status, [string]$Message)
}
function Clear-RagPortConflict {
    # SYNTHETIC_ONLY
    param([int]$Port, $Owner, [switch]$Wear)
    $script:ClearCalls++
    $script:OwnerPresent=$false
    return $true
}
function Test-RagWeb {
    # SYNTHETIC_ONLY
    param([int]$Port, [switch]$MetaDisplay)
    return $true
}
function Reset-RagFixture {
    param([switch]$WearCandidate, [switch]$QueryThrows, [switch]$OwnerMissing)
    $script:RagFixedPorts=@(18180,18181,18182)
    $script:WearCandidate=[bool]$WearCandidate; $script:QueryThrows=[bool]$QueryThrows
    $script:OwnerPresent=-not $OwnerMissing; $script:ClearCalls=0; $script:PortQueryCalls=0
}
foreach ($mock in @('Get-RagSpringCandidates', 'Get-AwxObjectProperty', 'Get-RagPortOwner', 'Write-RagStage', 'Clear-RagPortConflict', 'Test-RagWeb')) {
    Assert-Case ('mock-bound-' + $mock) ((Get-Command $mock -CommandType Function).Definition.Contains('SYNTHETIC_ONLY'))
}
foreach ($case in @(
    @{Name='strict-meta'; Meta=$true; Strict=$true; Clear=0; Error='meta-display-port-conflict'},
    @{Name='strict-general'; Meta=$false; Strict=$true; Clear=0; Error='spring-port-conflict'},
    @{Name='default-meta'; Meta=$true; Strict=$false; Clear=1; Error=''},
    @{Name='default-general'; Meta=$false; Strict=$false; Clear=1; Error=''}
)) {
    Reset-RagFixture
    $message=''; $decision=$null
    try { $decision=Resolve-RagSpring -RequestedPort 18180 -MetaDisplay:([bool]$case.Meta) -NoReap:([bool]$case.Strict) }
    catch { $message=$_.Exception.Message }
    Assert-Case $case.Name ($message -ceq $case.Error -and $script:ClearCalls -eq $case.Clear -and $script:PortQueryCalls -gt 0)
    if ($case.Error -ceq '') { Assert-Case ($case.Name + '-decision') ($decision.port -eq 18180 -and -not $decision.reuse) }
}
foreach ($strict in @($false, $true)) {
    Reset-RagFixture -WearCandidate
    $message=''
    try { $null=Resolve-RagSpring -RequestedPort 18180 -MetaDisplay -NoReap:$strict }
    catch { $message=$_.Exception.Message }
    Assert-Case ('wear-protected-strict-' + $strict) ($message -ceq 'meta-display-wear-runtime-protected' -and $script:ClearCalls -eq 0)
}
foreach ($meta in @($false, $true)) {
    Reset-RagFixture -QueryThrows
    $message=''
    try { $null=Resolve-RagSpring -RequestedPort 18180 -MetaDisplay:$meta -NoReap }
    catch { $message=$_.Exception.Message }
    Assert-Case ('query-failure-stays-failed-meta-' + $meta) ($message -ceq 'port-owner-query-unavailable' -and $script:ClearCalls -eq 0)
    Reset-RagFixture -OwnerMissing
    $decision=Resolve-RagSpring -RequestedPort 18180 -MetaDisplay:$meta -NoReap
    Assert-Case ('strict-free-port-meta-' + $meta) ($decision.port -eq 18180 -and -not $decision.reuse -and $script:ClearCalls -eq 0)
}
foreach ($path in $paths.Values) {
    Assert-Case ('input-file-unchanged-' + [IO.Path]::GetFileName($path)) ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ceq $before[$path])
}
[pscustomobject]@{
    test='g2-owner-manual-handoff'
    syntheticOnly=$true
    productionFilesInvoked=0
    nativeConfirmations=0
    nativeLaunches=0
    socketProcessQueries=0
    realEnvironmentAccesses=0
    tokenRequests=0
    passCount=$script:Checks.Count
    assertions=$script:Checks.ToArray()
} | ConvertTo-Json -Depth 4
