$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$source=Join-Path $root 'scripts\start_rag_stack.ps1'
$before=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
$tokens=$null;$parseErrors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($source,[ref]$tokens,[ref]$parseErrors)
if($parseErrors.Count -ne 0){throw 'source-parse-failed'}
$functionNodes=@($ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -ceq 'Get-RagPortOwner'},$true))
if($functionNodes.Count -ne 1){throw 'source-function-not-unique'}
$body=$functionNodes[0].Extent.Text
# Only the current source function is evaluated. Refuse unexpected external commands.
$allowedCommands=@('Get-NetTCPConnection','Select-Object','Get-AwxProcessIdentity','ForEach-Object')
$sourceCommands=@($functionNodes[0].FindAll({param($n) $n -is [Management.Automation.Language.CommandAst]},$true))
foreach($command in $sourceCommands){
 if($allowedCommands -cnotcontains $command.GetCommandName()){throw 'unsafe-source-command-in-function'}
}
# SYNTHETIC_BOUNDARY: never call an OS command or dot-source the full launcher.
function Get-NetTCPConnection {
 [CmdletBinding()]param([string]$State,[int]$LocalPort)
 $script:mockQueryCalls++
 if($State -cne 'Listen' -or $LocalPort -ne 18180){throw 'mock-query-shape-changed'}
 switch($script:scenario){
  'AccessDenied' {$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([UnauthorizedAccessException]::new('synthetic HRESULT 0x80041003'),'SyntheticAccessDenied',[Management.Automation.ErrorCategory]::PermissionDenied,$null));return}
  'PartialDenied' {[pscustomobject]@{OwningProcess=4242};$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([UnauthorizedAccessException]::new('synthetic partial denial'),'SyntheticAccessDenied',[Management.Automation.ErrorCategory]::PermissionDenied,$null));return}
  'PartialNoMatch' {[pscustomobject]@{OwningProcess=4242};$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([Exception]::new('synthetic partial no-match'),'CmdletizationQuery_NotFound_LocalPort',[Management.Automation.ErrorCategory]::ObjectNotFound,$null));return}
  'ProviderFailure' {$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([InvalidOperationException]::new('synthetic provider failure'),'SyntheticProviderFailure',[Management.Automation.ErrorCategory]::ResourceUnavailable,$null));return}
  'EmptySuccess' {return}
  'NoMatchSuccess' {$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([Exception]::new('synthetic filtered no-match'),'CmdletizationQuery_NotFound_LocalPort',[Management.Automation.ErrorCategory]::ObjectNotFound,$null));return}
  'WrongObjectNotFound' {$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([Exception]::new('synthetic missing provider'),'SyntheticProviderMissing',[Management.Automation.ErrorCategory]::ObjectNotFound,$null));return}
  'OneOwner' {[pscustomobject]@{OwningProcess=4242};[pscustomobject]@{OwningProcess=4242};return}
  'MultipleOwners' {[pscustomobject]@{OwningProcess=4242};[pscustomobject]@{OwningProcess=4343};return}
  'IdentityUnavailable' {[pscustomobject]@{OwningProcess=4242};return}
  'NoMatchBase' {$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([Exception]::new('synthetic base no-match'),'CmdletizationQuery_NotFound',[Management.Automation.ErrorCategory]::ObjectNotFound,$null));return}
  'NoMatchState' {$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([Exception]::new('synthetic state no-match'),'CmdletizationQuery_NotFound_State',[Management.Automation.ErrorCategory]::ObjectNotFound,$null));return}
  'WrongNoMatchSuffix' {$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([Exception]::new('synthetic near-match id'),'CmdletizationQuery_NotFound_LocalPortSuffix',[Management.Automation.ErrorCategory]::ObjectNotFound,$null));return}
  'WrongNoMatchCommand' {$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([Exception]::new('synthetic different command'),'CmdletizationQuery_NotFound_LocalPort,SomeOtherCommand',[Management.Automation.ErrorCategory]::ObjectNotFound,$null));return}
  'WrongNoMatchCategory' {$PSCmdlet.WriteError([Management.Automation.ErrorRecord]::new([UnauthorizedAccessException]::new('synthetic denied no-match id'),'CmdletizationQuery_NotFound_LocalPort',[Management.Automation.ErrorCategory]::PermissionDenied,$null));return}
  'TerminatingProviderFailure' {throw 'synthetic-terminating-provider-failure'}
  default {throw 'unknown-scenario'}
 }
}
function Get-AwxProcessIdentity {
 param([int]$ProcessId)
 $script:mockIdentityCalls++
 if($ProcessId -ne 4242){throw 'unexpected-identity-target'}
 if($script:scenario -eq 'IdentityUnavailable'){return $null}
 return [pscustomobject]@{processId=4242;processName='java.exe';creationDate='2026-11-08T00:00:00Z'}
}
function Get-CimInstance {throw 'UNEXPECTED_REAL_QUERY_PATH'}
$bound=Get-Command Get-NetTCPConnection -CommandType Function
if($bound.Definition -notmatch 'synthetic HRESULT'){throw 'mock-binding-not-proven'}
. ([scriptblock]::Create($body))
$cases=@(
 @{name='AccessDenied';kind='throw';message='port-owner-query-unavailable';identityCalls=0},
 @{name='PartialDenied';kind='throw';message='port-owner-query-unavailable';identityCalls=0},
 @{name='PartialNoMatch';kind='throw';message='port-owner-query-unavailable';identityCalls=0},
 @{name='ProviderFailure';kind='throw';message='port-owner-query-unavailable';identityCalls=0},
 @{name='EmptySuccess';kind='null';identityCalls=0},
 @{name='NoMatchSuccess';kind='null';identityCalls=0},
 @{name='WrongObjectNotFound';kind='throw';message='port-owner-query-unavailable';identityCalls=0},
 @{name='OneOwner';kind='owner';identityCalls=1},
 @{name='MultipleOwners';kind='throw';message='multiple-port-owners';identityCalls=0},
 @{name='NoMatchBase';kind='null';identityCalls=0},
 @{name='NoMatchState';kind='null';identityCalls=0},
 @{name='WrongNoMatchSuffix';kind='throw';message='port-owner-query-unavailable';identityCalls=0},
 @{name='WrongNoMatchCommand';kind='throw';message='port-owner-query-unavailable';identityCalls=0},
 @{name='WrongNoMatchCategory';kind='throw';message='port-owner-query-unavailable';identityCalls=0},
 @{name='TerminatingProviderFailure';kind='throw';message='port-owner-query-unavailable';identityCalls=0},
 @{name='IdentityUnavailable';kind='throw';message='port-owner-identity-unavailable';identityCalls=1}
)
$results=@(foreach($case in $cases){
 $script:scenario=$case.name;$script:mockQueryCalls=0;$script:mockIdentityCalls=0
 $observed='';$message='';$value=$null
 try{$value=Get-RagPortOwner -Port 18180;$observed=if($null -eq $value){'null'}else{'owner'}}catch{$observed='throw';$message=$_.Exception.Message}
 $pass=$observed -ceq $case.kind -and $script:mockQueryCalls -eq 1 -and $script:mockIdentityCalls -eq $case.identityCalls
 if($case.kind -eq 'throw'){$pass=$pass -and $message -ceq $case.message}
 if($case.kind -eq 'owner'){$pass=$pass -and $value.processId -eq 4242 -and $value.processName -ceq 'java.exe'}
 [pscustomobject]@{name=$case.name;pass=$pass;expected=$case.kind;observed=$observed;message=$message;mockQueryCalls=$script:mockQueryCalls;mockIdentityCalls=$script:mockIdentityCalls}
})
$after=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
if($before -cne $after){throw 'canonical-source-changed'}
$failures=@($results|Where-Object {-not $_.pass})
$out=[pscustomobject]@{test='rag-port-owner-query';powershellVersion=$PSVersionTable.PSVersion.ToString();source=$source;sourceSha256=$before;sourceUnchanged=($before -ceq $after);extractedStartLine=$functionNodes[0].Extent.StartLineNumber;extractedEndLine=$functionNodes[0].Extent.EndLineNumber;realOSQueryCount=0;passCount=@($results|Where-Object pass).Count;total=$results.Count;cases=$results}
$out|ConvertTo-Json -Depth 6
if($failures.Count -gt 0){throw ('FAIL: '+($failures.name -join ', '))}
