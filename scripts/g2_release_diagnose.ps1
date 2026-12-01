<# User-invoked diagnostic only. Reuses the existing tools; no schedule, build, restart, deployment or device action. #>
[CmdletBinding()]
param(
    [switch]$SkipPublic,
    [string]$OutputRoot='data/agent-handoff/g2-release-diagnostics'
)
$ErrorActionPreference='Stop'
if($PSVersionTable.PSVersion.Major -lt 7) {
    Write-Output '{"status":"NOT_RUN","reason":"current-PowerShell-7-host-required-no-fallback","productCompletion":"NOT_PROVEN"}'
    exit 2
}
$root=Split-Path $PSScriptRoot -Parent
$started=[DateTimeOffset]::UtcNow.ToString('o')
$runId=[guid]::NewGuid().ToString('N')
$utf8=[Text.UTF8Encoding]::new($false)
function Save-Json($value,[string]$path) { [IO.File]::WriteAllText($path,($value|ConvertTo-Json -Depth 30),$utf8) }
function Snapshot([string]$sourcePath,[string]$destination) {
    if(-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) { return $null }
    Copy-Item -LiteralPath $sourcePath -Destination $destination -ErrorAction Stop
    return @{path=$destination;sha256=(Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant();observedAtUtc=[DateTimeOffset]::UtcNow.ToString('o')}
}
try {
    $allowed=[IO.Path]::GetFullPath((Join-Path $root 'data/agent-handoff')).TrimEnd([IO.Path]::DirectorySeparatorChar)+[IO.Path]::DirectorySeparatorChar
    $outputBase=[IO.Path]::GetFullPath((Join-Path $root $OutputRoot))
    if(-not $outputBase.StartsWith($allowed,[StringComparison]::OrdinalIgnoreCase)) { throw 'output-root-outside-handoff' }
    $cursor=$outputBase
    while($cursor) {
        if((Test-Path -LiteralPath $cursor) -and ((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'reparse-output-root' }
        $parent=Split-Path $cursor -Parent
        if($parent -eq $cursor) { break }
        $cursor=$parent
    }
    $output=Join-Path $outputBase (([DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ'))+'-'+$runId)
    [IO.Directory]::CreateDirectory($output)|Out-Null
} catch {
    Write-Output '{"status":"NOT_RUN","reason":"output-unavailable-or-outside-handoff","productCompletion":"NOT_PROVEN"}'
    exit 2
}
$python=Get-Command python -CommandType Application -ErrorAction SilentlyContinue|Select-Object -First 1
$pythonVersion=$null;$pythonVersionExit=$null
if($python) {
    $pythonVersion=(& $python.Source --version 2>&1|Out-String).Trim()
    $pythonVersionExit=$LASTEXITCODE
}
function Invoke-ExistingTool([string]$id,[string]$relative,[string[]]$toolArguments,[bool]$skip,[string]$sideArtifact='') {
    $tool=Join-Path $root $relative
    $step=[ordered]@{id=$id;toolPath=$relative;status='NOT_RUN';reportedStatus=$null;exitCode=$null;reason=$null;cwd=$root;executable=$(if($python){$python.Source}else{$null});commandArgv=@('-B',$tool)+@($toolArguments);startedAtUtc=[DateTimeOffset]::UtcNow.ToString('o');endedAtUtc=$null;sourceSha256Before=$null;sourceSha256After=$null;toolResultSchema=$null;stdoutLog=$null;stderrLog=$null;stdoutSha256=$null;stderrSha256=$null;artifactBefore=$null;artifactAfter=$null;artifactAttribution='supplemental existing-tool side artifact; native stdout and exit are the invocation receipt'}
    try {
        if($skip) { $step.reason='explicitly-skipped'; return [pscustomobject]$step }
        if(-not $python) { $step.reason='python-unavailable'; return [pscustomobject]$step }
        if(-not (Test-Path -LiteralPath $tool -PathType Leaf)) { $step.reason='tool-missing'; return [pscustomobject]$step }
        if((Get-Item -LiteralPath $tool -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { $step.reason='tool-reparse-path'; return [pscustomobject]$step }
        $step.sourceSha256Before=(Get-FileHash -LiteralPath $tool -Algorithm SHA256).Hash.ToLowerInvariant()
        if($sideArtifact) { $step.artifactBefore=Snapshot $sideArtifact (Join-Path $output ($id+'.artifact.before.json')) }
        $psi=[Diagnostics.ProcessStartInfo]::new();$psi.FileName=$python.Source;$psi.WorkingDirectory=$root
        $psi.UseShellExecute=$false;$psi.CreateNoWindow=$true;$psi.RedirectStandardOutput=$true;$psi.RedirectStandardError=$true
        $psi.StandardOutputEncoding=$utf8;$psi.StandardErrorEncoding=$utf8
        foreach($argument in $step.commandArgv) { $psi.ArgumentList.Add($argument) }
        $process=[Diagnostics.Process]::Start($psi)
        $stdoutTask=$process.StandardOutput.ReadToEndAsync();$stderrTask=$process.StandardError.ReadToEndAsync()
        $timedOut=-not $process.WaitForExit(120000)
        if($timedOut) { $process.Kill();$process.WaitForExit() }
        $stdout=$stdoutTask.GetAwaiter().GetResult();$stderr=$stderrTask.GetAwaiter().GetResult()
        $step.exitCode=$process.ExitCode;$process.Dispose()
        $step.stdoutLog=Join-Path $output ($id+'.stdout.log');$step.stderrLog=Join-Path $output ($id+'.stderr.log')
        [IO.File]::WriteAllText($step.stdoutLog,$stdout,$utf8);[IO.File]::WriteAllText($step.stderrLog,$stderr,$utf8)
        $step.stdoutSha256=(Get-FileHash -LiteralPath $step.stdoutLog -Algorithm SHA256).Hash.ToLowerInvariant()
        $step.stderrSha256=(Get-FileHash -LiteralPath $step.stderrLog -Algorithm SHA256).Hash.ToLowerInvariant()
        $step.sourceSha256After=(Get-FileHash -LiteralPath $tool -Algorithm SHA256).Hash.ToLowerInvariant()
        if($sideArtifact) { $step.artifactAfter=Snapshot $sideArtifact (Join-Path $output ($id+'.artifact.after.json')) }
        $data=$null
        try { $data=$stdout|ConvertFrom-Json -ErrorAction Stop } catch { }
        if($data -is [pscustomobject]) {
            if($data.PSObject.Properties['status']) { $step.reportedStatus=[string]$data.status }
            if($data.PSObject.Properties['schema']) { $step.toolResultSchema=[string]$data.schema }
        }
        if($timedOut) { $step.status='UNKNOWN';$step.reason='diagnostic-child-timeout' }
        elseif($step.exitCode -ne 0) { $step.status='FAIL';$step.reason='native-exit-nonzero' }
        elseif($step.sourceSha256Before -ne $step.sourceSha256After) { $step.status='UNKNOWN';$step.reason='tool-source-changed' }
        elseif($step.reportedStatus -eq 'PASS') { $step.status='PASS';$step.reason='existing-tool-scoped-pass' }
        elseif($step.reportedStatus -in @('FAIL','PARTIAL')) { $step.status='FAIL';$step.reason='existing-tool-reported-problem' }
        else { $step.status='UNKNOWN';$step.reason='missing-or-unrecognized-tool-result' }
    } catch {
        $step.status=$(if($null -eq $step.exitCode){'NOT_RUN'}else{'UNKNOWN'})
        $step.reason='diagnostic-invocation-or-evidence-unavailable'
    } finally { $step.endedAtUtc=[DateTimeOffset]::UtcNow.ToString('o') }
    return [pscustomobject]$step
}
$inventory=Invoke-ExistingTool 'test-selection' 'scripts/g2_release_test_inventory.py' @('--app',(Join-Path $root 'data/agent-handoff/devin-g2stage-telemetry-261104/app')) $false
$public=Invoke-ExistingTool 'public' 'data/agent-handoff/g2-public-url-verify-task17-20261105/verify_public.py' @() ([bool]$SkipPublic) (Join-Path $root 'data/agent-handoff/g2-public-url-verify-task17-20261105/public-verification.json')
$steps=@($inventory,$public)
$exitCode=0;$status='PASS'
if(@($steps|Where-Object status -eq FAIL).Count -gt 0) { $status='FAIL';$exitCode=1 }
elseif(@($steps|Where-Object status -ne PASS).Count -gt 0) { $status='PARTIAL';$exitCode=2 }
$summary=[ordered]@{schema='g2.release-diagnose.v1';runId=$runId;status=$status;exitCode=$exitCode;scope='existing test-selection and current-public diagnostics only';startedAtUtc=$started;endedAtUtc=[DateTimeOffset]::UtcNow.ToString('o');cwd=$root;entrypointSha256=(Get-FileHash -LiteralPath $PSCommandPath -Algorithm SHA256).Hash.ToLowerInvariant();powerShellVersion=$PSVersionTable.PSVersion.ToString();pythonVersion=$pythonVersion;pythonVersionExit=$pythonVersionExit;steps=$steps;testExecution='NOT_RUN';build='NOT_RUN';packageInterior='NOT_RUN';physicalPhone='NOT_RUN';physicalGlasses='NOT_RUN';serverRestart='NOT_RUN';deployment='NOT_RUN';productCompletion='NOT_PROVEN';automaticSchedule='NONE'}
$summaryPath=Join-Path $output 'summary.json'
Save-Json $summary $summaryPath
Write-Output (@{status=$status;exitCode=$exitCode;summaryPath=$summaryPath;steps=@($steps|Select-Object id,status,reportedStatus,exitCode,reason);productCompletion='NOT_PROVEN'}|ConvertTo-Json -Depth 8)
exit $exitCode