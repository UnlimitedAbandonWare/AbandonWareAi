[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
$root=Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$entry=Join-Path $root 'scripts/g2_release_diagnose.ps1'
if(-not (Test-Path -LiteralPath $entry -PathType Leaf)) { Write-Output 'RED: ENTRYPOINT_NOT_IMPLEMENTED'; exit 1 }
if($PSVersionTable.PSVersion.Major -lt 7) { Write-Output 'NOT_RUN: current PowerShell 7 host required; no fallback'; exit 2 }
$hostExe=Join-Path $PSHOME 'pwsh.exe'
if(-not (Test-Path -LiteralPath $hostExe -PathType Leaf)) { throw 'current-host-executable-unavailable' }
$base=Join-Path $root ('data/agent-handoff/g2-release-diagnose-fixtures/'+[guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($base)|Out-Null
$results=[Collections.Generic.List[object]]::new()
function Assert-True($value,[string]$message) { if(-not $value) { throw $message } }
function New-Fixture([string]$name,[string]$selectionStatus='PASS',[int]$selectionExit=0,[string]$publicStatus='PASS',[int]$publicExit=0) {
    $dir=Join-Path $base $name
    [IO.Directory]::CreateDirectory((Join-Path $dir 'scripts'))|Out-Null
    $pub=Join-Path $dir 'data/agent-handoff/g2-public-url-verify-task17-20261105'
    [IO.Directory]::CreateDirectory($pub)|Out-Null
    Copy-Item -LiteralPath $entry -Destination (Join-Path $dir 'scripts/g2_release_diagnose.ps1')
    $selection="import json,sys`nprint(json.dumps({'schema':'fixture.selection.v1','status':'$selectionStatus'}))`nsys.exit($selectionExit)`n"
    [IO.File]::WriteAllText((Join-Path $dir 'scripts/g2_release_test_inventory.py'),$selection)
    $public=@(
      'from pathlib import Path', 'import json,sys',
      "p=Path(__file__).with_name('public-verification.json')",
      "p.write_text(json.dumps({'schema':'fixture.public.v1','status':'$publicStatus','sentinel':'AFTER'}),encoding='utf-8')",
      "Path(__file__).with_name('called.txt').write_text('CALLED',encoding='utf-8')",
      "print(json.dumps({'status':'$publicStatus','sourceHashesStable':True}))",
      "sys.exit($publicExit)"
    ) -join "`n"
    [IO.File]::WriteAllText((Join-Path $pub 'verify_public.py'),$public)
    [IO.File]::WriteAllText((Join-Path $pub 'public-verification.json'),'{"sentinel":"BEFORE"}')
    return $dir
}
function Invoke-Fixture([string]$dir,[switch]$skip,[switch]$second) {
    $psi=[Diagnostics.ProcessStartInfo]::new();$psi.FileName=$hostExe;$psi.UseShellExecute=$false;$psi.CreateNoWindow=$true
    $psi.RedirectStandardOutput=$true;$psi.RedirectStandardError=$true;$psi.WorkingDirectory=$dir
    foreach($a in @('-NoProfile','-NonInteractive','-File',(Join-Path $dir 'scripts/g2_release_diagnose.ps1'))) { $psi.ArgumentList.Add($a) }
    if($skip) { $psi.ArgumentList.Add('-SkipPublic') }
    $p=[Diagnostics.Process]::Start($psi)
    $o=$p.StandardOutput.ReadToEndAsync();$e=$p.StandardError.ReadToEndAsync();$p.WaitForExit()
    $stdout=$o.GetAwaiter().GetResult();$stderr=$e.GetAwaiter().GetResult();$code=$p.ExitCode;$p.Dispose()
    [IO.File]::WriteAllText((Join-Path $dir ('fixture-'+[guid]::NewGuid().ToString('N')+'.stdout.log')),$stdout)
    [IO.File]::WriteAllText((Join-Path $dir ('fixture-'+[guid]::NewGuid().ToString('N')+'.stderr.log')),$stderr)
    $all=@(Get-ChildItem -LiteralPath (Join-Path $dir 'data/agent-handoff/g2-release-diagnostics') -Recurse -File -Filter 'summary.json' | Sort-Object LastWriteTimeUtc)
    Assert-True ($all.Count -eq $(if($second){2}else{1})) 'run-summary-count'
    return @{Code=$code;Summary=(Get-Content -LiteralPath $all[-1].FullName -Raw|ConvertFrom-Json);SummaryPath=$all[-1].FullName}
}
function Case([string]$name,[scriptblock]$body) {
    try { & $body;$results.Add(@{name=$name;status='PASS'}) }
    catch { $results.Add(@{name=$name;status='FAIL';reason=$_.Exception.Message}) }
}
Case 'scoped PASS preserves both tools commands hashes times and old/new artifacts' {
    $r=Invoke-Fixture (New-Fixture 'pass')
    Assert-True ($r.Code -eq 0 -and $r.Summary.status -eq 'PASS' -and $r.Summary.steps.Count -eq 2) 'scoped-pass-required'
    Assert-True ($r.Summary.productCompletion -eq 'NOT_PROVEN' -and $r.Summary.physicalGlasses -eq 'NOT_RUN') 'no-product-or-device-pass'
    foreach($s in $r.Summary.steps) { Assert-True ($s.exitCode -eq 0 -and $s.sourceSha256Before -eq $s.sourceSha256After -and $s.commandArgv.Count -ge 2 -and $s.startedAtUtc -and $s.endedAtUtc) 'exit-identity-command-time' }
    Assert-True ((Get-Content -LiteralPath $r.Summary.steps[1].artifactBefore.path -Raw).Contains('BEFORE')) 'old-artifact-lost'
    Assert-True ((Get-Content -LiteralPath $r.Summary.steps[1].artifactAfter.path -Raw).Contains('AFTER')) 'new-artifact-lost'
}
Case 'native selection failure preserves exit and still runs independent public check' {
    $r=Invoke-Fixture (New-Fixture 'fail' 'FAIL' 1)
    Assert-True ($r.Code -eq 1 -and $r.Summary.status -eq 'FAIL' -and $r.Summary.steps[0].exitCode -eq 1 -and $r.Summary.steps[1].status -eq 'PASS') 'native-failure-erased'
}
Case 'public PARTIAL remains visible with actual exit' {
    $r=Invoke-Fixture (New-Fixture 'partial' 'PASS' 0 'PARTIAL' 1)
    Assert-True ($r.Code -eq 1 -and $r.Summary.steps[1].reportedStatus -eq 'PARTIAL' -and $r.Summary.steps[1].exitCode -eq 1) 'partial-or-exit-lost'
}
Case 'missing tool is NOT_RUN with no invented exit' {
    $dir=New-Fixture 'missing';Remove-Item -LiteralPath (Join-Path $dir 'data/agent-handoff/g2-public-url-verify-task17-20261105/verify_public.py')
    $r=Invoke-Fixture $dir
    Assert-True ($r.Code -eq 2 -and $r.Summary.steps[1].status -eq 'NOT_RUN' -and $null -eq $r.Summary.steps[1].exitCode) 'missing-tool-promoted'
}
Case 'offline does not call public and does not claim whole success' {
    $dir=New-Fixture 'offline';$r=Invoke-Fixture $dir -skip
    Assert-True ($r.Code -eq 2 -and $r.Summary.steps[1].status -eq 'NOT_RUN') 'offline-promoted'
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $dir 'data/agent-handoff/g2-public-url-verify-task17-20261105/called.txt'))) 'public-called-offline'
}
Case 'invalid JSON and zero exit are UNKNOWN' {
    $dir=New-Fixture 'json';[IO.File]::WriteAllText((Join-Path $dir 'scripts/g2_release_test_inventory.py'),"print('not json')`n")
    $r=Invoke-Fixture $dir
    Assert-True ($r.Code -eq 2 -and $r.Summary.steps[0].status -eq 'UNKNOWN' -and $r.Summary.steps[0].exitCode -eq 0) 'invalid-output-promoted'
}
Case 'reported PASS cannot erase native exit3' {
    $r=Invoke-Fixture (New-Fixture 'exit' 'PASS' 3)
    Assert-True ($r.Code -eq 1 -and $r.Summary.steps[0].reportedStatus -eq 'PASS' -and $r.Summary.steps[0].exitCode -eq 3 -and $r.Summary.steps[0].status -eq 'FAIL') 'native-exit-erased'
}
Case 'changed tool source after successful child is UNKNOWN' {
    $dir=New-Fixture 'drift'
    [IO.File]::WriteAllText((Join-Path $dir 'scripts/g2_release_test_inventory.py'),"from pathlib import Path`nimport json`np=Path(__file__);p.write_text(p.read_text()+'# drift'+chr(10))`nprint(json.dumps({'status':'PASS'}))`n")
    $r=Invoke-Fixture $dir
    Assert-True ($r.Code -eq 2 -and $r.Summary.steps[0].status -eq 'UNKNOWN' -and $r.Summary.steps[0].sourceSha256Before -ne $r.Summary.steps[0].sourceSha256After) 'source-drift-promoted'
}
Case 'repeat invocation retains first run bytes' {
    $dir=New-Fixture 'repeat';$first=Invoke-Fixture $dir;$hash=(Get-FileHash -LiteralPath $first.SummaryPath -Algorithm SHA256).Hash
    $second=Invoke-Fixture $dir -second
    Assert-True ($second.Code -eq 0 -and (Get-FileHash -LiteralPath $first.SummaryPath -Algorithm SHA256).Hash -eq $hash) 'first-run-overwritten'
}
$failed=@($results|Where-Object status -eq FAIL).Count
$summary=@{schema='g2.release-diagnose-fixtures.v1';hostVersion=$PSVersionTable.PSVersion.ToString();fixtureRoot=$base;tests=$results.Count;passed=$results.Count-$failed;failed=$failed;network='NOT_RUN';legacyPowerShell51Tests='NOT_RUN';results=@($results)}
$json=$summary|ConvertTo-Json -Depth 8
[IO.File]::WriteAllText((Join-Path $base 'fixture-results.json'),$json)
Write-Output $json
if($failed -gt 0) { exit 1 }
exit 0