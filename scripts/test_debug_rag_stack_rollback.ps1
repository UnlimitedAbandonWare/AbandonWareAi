$ErrorActionPreference='Stop'
# Harness for the LIFO compensating-transaction rollback + FileShare.ReadWrite
# reads inside scripts\debug_rag_stack.ps1. SYNTHETIC_BOUNDARY: only the named
# functions are extracted via AST and evaluated; the full script (and its
# stop_rag_stack/start_rag_stack imports) is never dot-sourced. All touched
# resources are temp files, a loopback listener and env vars this test creates.
$source=Join-Path $PSScriptRoot 'debug_rag_stack.ps1'
$before=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
$tokens=$null;$parseErrors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($source,[ref]$tokens,[ref]$parseErrors)
if($parseErrors.Count -ne 0){throw 'source-parse-failed'}
$needed=@('Push-DebugTxCompensation','Get-DebugTxDepth','Invoke-DebugTxStep','Close-DebugTx',
 'Open-DebugSharedRead','Read-DebugSharedText','Get-DebugSharedTailLines','Get-DebugLogWindow')
$missing=@()
foreach($fn in $needed){
 $nodes=@($ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -ceq $fn},$true))
 if($nodes.Count -ne 1){$missing+=$fn;continue}
 . ([scriptblock]::Create($nodes[0].Extent.Text))
}
function Write-DebugStage{param([string]$Stage,[string]$Status,[string]$Message)}
if(-not (Get-Variable -Name DebugTxStack -Scope Script -ErrorAction SilentlyContinue)){$script:DebugTxStack=New-Object 'System.Collections.Generic.List[object]'}
$script:DbgLogMinutes=1000000
$script:DebugLogWindowMaxBytes=8MB
$script:DebugLogWindowMaxLines=20000
$script:DebugTimestampPattern='^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)(?=\s|$)'
$script:results=@()
function Add-Case{param([string]$Name,[scriptblock]$Body)
 if($missing.Count -gt 0){$script:results+=[pscustomobject]@{name=$Name;pass=$false;detail=('missing-functions:'+($missing -join ','))};return}
 $ok=$false;$detail=''
 try{$ok=[bool](& $Body)}catch{$detail=$_.Exception.Message}
 $script:results+=[pscustomobject]@{name=$Name;pass=$ok;detail=$detail}
}
Add-Case 'lifo-order-on-failure' {
 $script:order=New-Object 'System.Collections.Generic.List[string]'
 $m=Get-DebugTxDepth
 [void](Push-DebugTxCompensation -Label 's1' -Action {$script:order.Add('s1')})
 [void](Push-DebugTxCompensation -Label 's2' -Action {$script:order.Add('s2')})
 [void](Push-DebugTxCompensation -Label 's3' -Action {$script:order.Add('s3')})
 Close-DebugTx -Mark $m -Success $false -Reason 't1'
 return ((($script:order) -join ',') -ceq 's3,s2,s1' -and (Get-DebugTxDepth) -eq $m)
}
Add-Case 'commit-runs-always-skips-onfailure' {
 $script:order=New-Object 'System.Collections.Generic.List[string]'
 $m=Get-DebugTxDepth
 [void](Push-DebugTxCompensation -Label 'xf' -Action {$script:order.Add('xf')})
 [void](Push-DebugTxCompensation -Label 'xa' -Mode 'always' -Action {$script:order.Add('xa')})
 Close-DebugTx -Mark $m -Success $true -Reason 't2'
 return ((($script:order) -join ',') -ceq 'xa' -and (Get-DebugTxDepth) -eq $m)
}
Add-Case 'idempotent-and-fault-tolerant-unwind' {
 $script:order=New-Object 'System.Collections.Generic.List[string]'
 $m=Get-DebugTxDepth
 [void](Push-DebugTxCompensation -Label 'a' -Action {$script:order.Add('a')})
 $e=Push-DebugTxCompensation -Label 'boom' -Action {throw 'synthetic-step-failure'}
 [void](Push-DebugTxCompensation -Label 'c' -Action {$script:order.Add('c')})
 Close-DebugTx -Mark $m -Success $false -Reason 't3'
 $firstPass=($script:order) -join ','
 Close-DebugTx -Mark $m -Success $false -Reason 't3-again'
 $rerun=Invoke-DebugTxStep -Entry $e -Reason 'manual'
 return ($firstPass -ceq 'c,a' -and (($script:order) -join ',') -ceq 'c,a' -and -not $rerun)
}
Add-Case 'env-var-restored-on-commit' {
 $name='AWX_TX_TEST_ENV';$orig=[Environment]::GetEnvironmentVariable($name)
 $m=Get-DebugTxDepth
 [Environment]::SetEnvironmentVariable($name,'mutated')
 $n2=$name;$o2=$orig
 [void](Push-DebugTxCompensation -Label ('env:'+$n2) -Mode 'always' -Action {[Environment]::SetEnvironmentVariable($n2,$o2)}.GetNewClosure())
 Close-DebugTx -Mark $m -Success $true -Reason 't4'
 $now=[Environment]::GetEnvironmentVariable($name)
 [Environment]::SetEnvironmentVariable($name,$orig)
 return ($now -ceq $orig)
}
Add-Case 'temp-file-removed-on-failure' {
 $f=Join-Path $env:TEMP ('awx-tx-'+[guid]::NewGuid().Guid+'.tmp')
 [IO.File]::WriteAllText($f,'partial')
 $m=Get-DebugTxDepth;$f2=$f
 [void](Push-DebugTxCompensation -Label 'tmp-del' -Action {if(Test-Path -LiteralPath $f2 -PathType Leaf){Remove-Item -LiteralPath $f2 -Force}}.GetNewClosure())
 Close-DebugTx -Mark $m -Success $false -Reason 't5'
 return (-not (Test-Path -LiteralPath $f))
}
Add-Case 'temp-file-kept-on-commit' {
 $f=Join-Path $env:TEMP ('awx-tx-'+[guid]::NewGuid().Guid+'.tmp')
 [IO.File]::WriteAllText($f,'committed')
 $m=Get-DebugTxDepth;$f2=$f
 [void](Push-DebugTxCompensation -Label 'tmp-del' -Action {if(Test-Path -LiteralPath $f2 -PathType Leaf){Remove-Item -LiteralPath $f2 -Force}}.GetNewClosure())
 Close-DebugTx -Mark $m -Success $true -Reason 't6'
 $kept=Test-Path -LiteralPath $f -PathType Leaf
 if($kept){Remove-Item -LiteralPath $f -Force}
 return $kept
}
Add-Case 'bound-port-released-on-failure' {
 $l=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
 $l.Start()
 $port=[int]($l.LocalEndpoint.Port)
 $m=Get-DebugTxDepth;$l2=$l
 [void](Push-DebugTxCompensation -Label 'listener-stop' -Action {$l2.Stop()}.GetNewClosure())
 Close-DebugTx -Mark $m -Success $false -Reason 't7'
 $ok=$false
 $probe=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$port)
 try{$probe.Start();$ok=$true}catch{$ok=$false}
 try{$probe.Stop()}catch{}
 return $ok
}
Add-Case 'shared-readwrite-log-window' {
 $f=Join-Path $env:TEMP ('awx-tx-'+[guid]::NewGuid().Guid+'.log')
 [IO.File]::WriteAllText($f,"2026-11-13T10:00:00Z line-one`n2026-11-13T10:00:01Z DEBUG line-two`n")
 $writer=[IO.FileStream]::new($f,[IO.FileMode]::Append,[IO.FileAccess]::Write,[IO.FileShare]::Read)
 try{
  $controlFailed=$false
  try{[void][IO.File]::ReadAllText($f)}catch [System.IO.IOException]{$controlFailed=$true}
  $window=@(Get-DebugLogWindow -LogPath $f)
  return ($controlFailed -and $window.Count -ge 2)
 } finally { $writer.Dispose(); Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }
}
Add-Case 'preimage-restored-on-failure' {
 $f=Join-Path $env:TEMP ('awx-tx-'+[guid]::NewGuid().Guid+'.json')
 [IO.File]::WriteAllText($f,'v1')
 $m=Get-DebugTxDepth;$f2=$f;$pre='v1'
 [void](Push-DebugTxCompensation -Label 'preimage' -Action {[IO.File]::WriteAllText($f2,$pre,[Text.UTF8Encoding]::new($false))}.GetNewClosure())
 [IO.File]::WriteAllText($f,'v2-corrupt')
 Close-DebugTx -Mark $m -Success $false -Reason 't9'
 $now=[IO.File]::ReadAllText($f)
 Remove-Item -LiteralPath $f -Force
 return ($now -ceq 'v1')
}
$after=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
if($before -cne $after){throw 'canonical-source-changed'}
$failures=@($script:results|Where-Object {-not $_.pass})
foreach($r in $script:results){Write-Host (('{0} {1} {2}' -f $(if($r.pass){'PASS'}else{'FAIL'}),$r.name,$r.detail))}
$out=[pscustomobject]@{test='debug-rag-stack-rollback';powershellVersion=$PSVersionTable.PSVersion.ToString();source=$source;sourceSha256=$before;sourceUnchanged=($before -ceq $after);passCount=@($script:results|Where-Object pass).Count;total=$script:results.Count;cases=$script:results}
$out|ConvertTo-Json -Depth 6
if($failures.Count -gt 0){exit 1}
exit 0
