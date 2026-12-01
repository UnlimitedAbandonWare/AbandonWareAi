#requires -Version 5.1
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$paths=@{lifecycle=(Join-Path $PSScriptRoot 'chat_ui_vibe_lifecycle.ps1');runner=(Join-Path $PSScriptRoot 'start_rag_stack.ps1')}
function Read-CheckedAst([string]$Path) {
 $tokens=$null;$errors=$null;$a=[Management.Automation.Language.Parser]::ParseFile($Path,[ref]$tokens,[ref]$errors)
 if($errors.Count){throw 'source-parse-failed'};return $a
}
function Read-Function($Ast,[string]$Name){$n=@($Ast.FindAll({param($x)$x -is [Management.Automation.Language.FunctionDefinitionAst] -and $x.Name -ceq $Name},$true));if($n.Count -ne 1){throw 'function-not-unique'};return $n[0]}
$reader=Read-Function (Read-CheckedAst $paths.lifecycle) 'Get-StopWatchTargets'
$tryNodes=@($reader.FindAll({param($x)$x -is [Management.Automation.Language.TryStatementAst]},$true)|Sort-Object {$_.Extent.StartOffset})
if($tryNodes.Count -lt 1 -or $tryNodes[0].CatchClauses.Count -ne 1){throw 'scan-catch-not-unique'}
$catchAst=$tryNodes[0].CatchClauses[0].Body
if(@($catchAst.FindAll({param($x)$x -is [Management.Automation.Language.CommandAst]},$true)).Count -ne 0){throw 'unsafe-catch-command'}
foreach($m in @($catchAst.FindAll({param($x)$x -is [Management.Automation.Language.InvokeMemberExpressionAst]},$true))){if($m.Expression.Extent.Text -cne '[System.Management.Automation.RuntimeException]' -or $m.Member.Value -cne 'new'){throw 'unsafe-catch-method'}}
$catchText=$catchAst.Extent.Text;$catchScript=[scriptblock]::Create($catchText.Substring(1,$catchText.Length-2))
$warn=Read-Function (Read-CheckedAst $paths.runner) 'ConvertTo-RagNoGpuWatcherWarn'
foreach($c in @($warn.FindAll({param($x)$x -is [Management.Automation.Language.CommandAst]},$true))){if($c.GetCommandName() -cnotin @('Test-Path','Join-Path','Write-RagStage')){throw 'unsafe-warn-command'}}
if(@($warn.FindAll({param($x)$x -is [Management.Automation.Language.InvokeMemberExpressionAst]},$true)).Count){throw 'unsafe-warn-method'}
function Test-Path {param([string]$LiteralPath,[string]$PathType);return $script:ConfigPresent}
function Write-RagStage {param($Stage,$Status,$Message);$script:WarnCount++;if($Stage -cne 'ASR' -or $Status -cne 'WARN'){throw 'warning-contract-changed'}}
. ([scriptblock]::Create($warn.Extent.Text))
$script:RagRoot='C:\synthetic-no-gpu-fixture';$script:Checks=[Collections.Generic.List[string]]::new()
function Assert-Reason([string]$Name,[bool]$Ok){if(-not $Ok){throw ('FAIL: '+$Name)};[void]$script:Checks.Add($Name)}
$RequireEvidence=$true;$caught=$null
try{& $catchScript}catch{$caught=$_}
Assert-Reason 'scan-catch-keeps-public-message' ($null -ne $caught -and $caught.Exception.Message -ceq 'no-gpu-watchers-unproven')
Assert-Reason 'scan-catch-adds-exact-internal-reason' ($caught.Exception.Data['RagNoGpuWatcherReason'] -ceq 'scan-unavailable')
$script:ConfigPresent=$false;$script:WarnCount=0
Assert-Reason 'only-tagged-scan-config-absent-warns' ((ConvertTo-RagNoGpuWatcherWarn $caught) -eq $true -and $script:WarnCount -eq 1)
foreach($case in @(@{Name='untagged-ambiguity';Reason=$null;Message='no-gpu-watchers-unproven';Config=$false},@{Name='wrong-reason';Reason='unknown';Message='no-gpu-watchers-unproven';Config=$false},@{Name='config-present';Reason='scan-unavailable';Message='no-gpu-watchers-unproven';Config=$true},@{Name='different-error';Reason='scan-unavailable';Message='synthetic-other-error';Config=$false})){
 $e=[Management.Automation.RuntimeException]::new($case.Message);if($null -ne $case.Reason){$e.Data['RagNoGpuWatcherReason']=$case.Reason};$record=[Management.Automation.ErrorRecord]::new($e,'SyntheticFixture',[Management.Automation.ErrorCategory]::NotSpecified,$null);$script:ConfigPresent=$case.Config;$script:WarnCount=0
 Assert-Reason $case.Name ((ConvertTo-RagNoGpuWatcherWarn $record) -eq $false -and $script:WarnCount -eq 0)
}
[pscustomobject]@{test='no-gpu-watcher-reason';passCount=$script:Checks.Count;cases=$script:Checks.ToArray();realOSQueries=0;productionFilesInvoked=0}|ConvertTo-Json -Depth 4
