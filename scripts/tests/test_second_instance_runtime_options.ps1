$ErrorActionPreference='Stop'
$scriptPath=Join-Path $PSScriptRoot '..\start_second_instance.ps1'
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($scriptPath,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'second-script-parse-failed'}
$fn=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Set-SecondRuntimeOptions'},$true)
Invoke-Expression $fn.Extent.Text
$before='-cp synthetic --server.port=18180 --management.server.port=18181 --netty.port=18182 --spring.datasource.url=jdbc:h2:file:./synthetic'
$legacy=Set-SecondRuntimeOptions $before 18190 'synthetic-run'
if($legacy -notmatch 'jdbc:h2:file:./synthetic'){throw 'legacy-datasource-changed'}
$isolated=Set-SecondRuntimeOptions $before 18190 'synthetic-run' $true
if($isolated -match 'jdbc:h2:file:'){throw 'isolated-runtime-still-shares-file-db'}
if($isolated -notmatch '--spring.datasource.url=jdbc:h2:mem:synthetic-run;'){throw 'isolated-memory-url-missing'}
if($isolated -notmatch '--server.port=18190\b' -or $isolated -match '--server.port=18180\b'){throw 'isolated-port-not-rebound'}
if($isolated -notmatch '--local-llm.autostart=false' -or $isolated -notmatch '--dev.reload.watch.enabled=false'){throw 'child-start-guards-lost'}
# Evaluate the existing ownership condition with synthetic process metadata only.
$ownership=$ast.Find({param($n) $n -is [System.Management.Automation.Language.IfStatementAst] -and $n.Clauses[0].Item1.Extent.Text -match 'ExecutablePath.*startedUtc'},$true)
if(-not $ownership){throw 'ownership-contract-not-found'}
$ownershipCondition=$ownership.Clauses[0].Item1.Extent.Text
$stamp=[datetime]::SpecifyKind([datetime]'2026-10-12T14:36:00.1234567',[DateTimeKind]::Utc)
$process=[pscustomobject]@{ExecutablePath='synthetic-java';CreationDate=$stamp;CommandLine='java --awx.runtime.run-id=synthetic-run'}
$owned=[pscustomobject]@{executable='synthetic-java';startedUtc=$stamp;runId='synthetic-run'}
if(Invoke-Expression $ownershipCondition){throw 'matching-datetime-owner-rejected'}
$owned.startedUtc=$stamp.ToString('o')
if(Invoke-Expression $ownershipCondition){throw 'matching-string-owner-rejected'}
$owned.startedUtc=$stamp.AddMilliseconds(1)
if(-not (Invoke-Expression $ownershipCondition)){throw 'reused-pid-time-accepted'}
$owned.startedUtc=$stamp;$owned.executable='another-java'
if(-not (Invoke-Expression $ownershipCondition)){throw 'wrong-executable-accepted'}
$owned.executable='synthetic-java';$owned.runId='another-run'
if(-not (Invoke-Expression $ownershipCondition)){throw 'wrong-run-id-accepted'}
Write-Output 'PASS: 5 runtime-option and 5 ownership contracts; no process started or stopped' 
