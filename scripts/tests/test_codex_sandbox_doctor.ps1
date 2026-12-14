# test_codex_sandbox_doctor.ps1 -- scoped RED->GREEN regression for the
# 2026-10-18 hang / non-converging BriefHeal / ACL-backup accumulation fix.
# Uses only temp dirs: fake BriefDir + fake StateDir. Never touches the real
# Downloads folder or var\codex-sandbox-doctor. Exit 0 = all pass, 1 = fail.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$doctor = Join-Path $root 'scripts\codex_sandbox_doctor.ps1'
$tmp = Join-Path $env:TEMP ('doctor-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$script:results = @()
function Add-Result([string]$Name,[bool]$Ok,[string]$Note) {
  $script:results += [pscustomobject]@{ test=$Name; pass=$Ok; note=$Note }
  "{0} {1} {2}" -f ($(if($Ok){'PASS'}else{'FAIL'})), $Name, $Note
}
function Run-Doctor([string[]]$Extra, [int]$WaitSec = 60, [hashtable]$Env2 = @{}, [string]$WorkingDirectory = '') {
  $all = @('-NoProfile','-ExecutionPolicy','Bypass','-File',$doctor) + $Extra
  $psi = [Diagnostics.ProcessStartInfo]::new()
  $psi.FileName = 'powershell.exe'
  $psi.Arguments = ($all | ForEach-Object { '"' + ($_ -replace '"','\"') + '"' }) -join ' '
  $psi.UseShellExecute = $false
  if ($WorkingDirectory) { $psi.WorkingDirectory = $WorkingDirectory }
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  foreach ($k in $Env2.Keys) { $psi.EnvironmentVariables[$k] = $Env2[$k] }
  $p = [Diagnostics.Process]::Start($psi)
  $outT = $p.StandardOutput.ReadToEndAsync()
  $errT = $p.StandardError.ReadToEndAsync()
  $done = $p.WaitForExit($WaitSec * 1000)
  if (-not $done) {
    try { $p.Kill() } catch {}
    return @{ code=$null; out=''; err='TIMEOUT'; timedOut=$true }
  }
  @{ code=$p.ExitCode; out=$outT.Result; err=$errT.Result; timedOut=$false; pid=$p.Id }
}
function Get-LastLog([string]$StateDir) {
  $lines = @(Get-Content -LiteralPath (Join-Path $StateDir 'doctor.jsonl') -ErrorAction SilentlyContinue)
  if (-not $lines.Count) { return $null }
  $lines[-1] | ConvertFrom-Json
}
try {
  # ---------- T1/T4: inherited-only leaks -> no new ACL backup on 2nd heal;
  #            leak counts split explicit vs inherited-only ------------------
  $p1 = Join-Path $tmp 't1parent'; New-Item -ItemType Directory -Force -Path $p1 | Out-Null
  $b1 = Join-Path $p1 'brief';    New-Item -ItemType Directory -Force -Path $b1 | Out-Null
  $s1 = Join-Path $tmp 't1state'
  icacls $p1 /grant 'CodexSandboxUsers:(OI)(CI)(RX)' | Out-Null   # inherited ACE source
  1..4 | ForEach-Object { [IO.File]::WriteAllText((Join-Path $b1 "f$_.txt"), 'x') }
  [IO.File]::WriteAllText((Join-Path $b1 'explicit-leak.txt'), 'x')
  icacls (Join-Path $b1 'explicit-leak.txt') /grant 'CodexSandboxUsers:(R)' | Out-Null
  $r1 = Run-Doctor @('-BriefRead','-Heal','-BriefDir',$b1,'-StateDir',$s1)
  $nBak1 = @(Get-ChildItem -LiteralPath $s1 -Filter 'acl-briefdir-backup-*.txt' -ErrorAction SilentlyContinue).Count
  $r2 = Run-Doctor @('-BriefRead','-Heal','-BriefDir',$b1,'-StateDir',$s1)
  $nBak2 = @(Get-ChildItem -LiteralPath $s1 -Filter 'acl-briefdir-backup-*.txt' -ErrorAction SilentlyContinue).Count
  # run1 had 1 explicit leak (backup ok); run2 has 0 explicit -> 0 new backups
  Add-Result 'T1-converged-heal-skips-backup' ($r2.code -ne $null -and $nBak2 -eq $nBak1) "run1=$nBak1 run2=$nBak2"
  $lg = Get-LastLog $s1
  $okT4 = $lg -and ($lg.PSObject.Properties['leaksExplicit']) -and ($lg.PSObject.Properties['leaksInheritedOnly']) -and ([int]$lg.leaksExplicit -ge 0) -and ([int]$lg.leaksInheritedOnly -ge 1)
  Add-Result 'T4-leak-counts-split' ([bool]$okT4) ("explicit={0} inheritedOnly={1}" -f $lg.leaksExplicit,$lg.leaksInheritedOnly)

  # ---------- T2: retention plan (dry default) + -PruneBackups real prune ----
  $s2 = Join-Path $tmp 't2state'; New-Item -ItemType Directory -Force -Path $s2 | Out-Null
  $emptyRt = Join-Path $tmp 't2rt'; New-Item -ItemType Directory -Force -Path $emptyRt | Out-Null
  1..15 | ForEach-Object { [IO.File]::WriteAllText((Join-Path $s2 ("acl-briefdir-backup-202601{0:d2}-120000.txt" -f $_)), 'x') }
  1..15 | ForEach-Object { [IO.File]::WriteAllText((Join-Path $s2 ("acl-backup-202601{0:d2}-120000-h.txt" -f $_)), 'x') }
  $r3 = Run-Doctor @('-Action','Heal','-RuntimesRoot',$emptyRt,'-SandboxDir',$emptyRt,'-StateDir',$s2)
  $nAfter = @(Get-ChildItem -LiteralPath $s2 -Filter 'acl-*.txt').Count
  $planOk = ($r3.out -match 'PRUNE_PLAN' -and $r3.out -match 'delete=6') -and $nAfter -eq 30
  $r4 = Run-Doctor @('-Action','Heal','-RuntimesRoot',$emptyRt,'-SandboxDir',$emptyRt,'-StateDir',$s2,'-PruneBackups')
  $nAfter2 = @(Get-ChildItem -LiteralPath $s2 -Filter 'acl-*.txt').Count
  Add-Result 'T2-retention-plan-and-prune' ($planOk -and $nAfter2 -eq 24) "dryleft=$nAfter pruned=$nAfter2 out_has_plan=$($r3.out -match 'PRUNE_PLAN')"

  # ---------- T3: -TimeoutSec -> doctor-timeout log + nonzero exit, no hang --
  $s3 = Join-Path $tmp 't3state'
  $r5 = Run-Doctor @('-Action','Check','-RuntimesRoot',$emptyRt,'-SandboxDir',$emptyRt,'-StateDir',$s3,'-TimeoutSec','3') -WaitSec 30 -Env2 @{ AWX_DOCTOR_TEST_HANG_SEC='60' }
  $lg3 = Get-LastLog $s3
  $okT3 = (-not $r5.timedOut) -and ($r5.code -ne 0) -and $lg3 -and ($lg3.reasonCode -eq 'doctor-timeout')
  Add-Result 'T3-timeout-watchdog' ([bool]$okT3) ("code={0} timedOut={1} reason={2}" -f $r5.code,$r5.timedOut,($(if($lg3){$lg3.reasonCode}else{'<none>'})))

  $brief = Join-Path $tmp 'repeat-brief'; New-Item -ItemType Directory -Path $brief | Out-Null
  $state = Join-Path $tmp 'repeat-state'
  $file = Join-Path $brief 'explicit.txt'; [IO.File]::WriteAllText($file, 'fixture')
  $repeatArgs = @('-BriefRead','-Heal','-BriefDir',$brief,'-StateDir',$state,'-TimeoutSec','45')
  $cycles = @(1..3 | ForEach-Object {
    icacls $file /grant 'CodexSandboxUsers:(R)' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'fixture-ace-grant-failed' }
    Run-Doctor $repeatArgs
    Start-Sleep -Milliseconds 1100
  })
  $captures = @(Get-ChildItem -LiteralPath $state -Filter 'acl-briefdir-backup-*.txt' -File)
  $hashCount = @($captures | Get-FileHash | Group-Object Hash).Count
  $allOk = @($cycles | Where-Object { $_.code -ne 0 }).Count -eq 0
  Add-Result 'T5-identical-complete-backups-reused' ($allOk -and $captures.Count -eq 1) "cycles=$($cycles.Count) files=$($captures.Count) distinct=$hashCount"

  $parentFilter = ($cycles | Where-Object pid | ForEach-Object { 'ParentProcessId=' + $_.pid }) -join ' OR '
  $lingering = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe' AND ($parentFilter)" -Property ProcessId,ParentProcessId -ErrorAction Stop)
  Add-Result 'T6-completed-doctor-releases-watchdog' ($allOk -and $lingering.Count -eq 0) "lingering=$($lingering.Count)"

  [IO.File]::WriteAllText((Join-Path $brief 'new-file.txt'), 'second fixture')
  icacls $file /grant 'CodexSandboxUsers:(R)' | Out-Null
  if ($LASTEXITCODE -ne 0) { throw 'fixture-ace-grant-failed' }
  $changed = Run-Doctor $repeatArgs
  $newCaptures = @(Get-ChildItem -LiteralPath $state -Filter 'acl-briefdir-backup-*.txt' -File)
  $newHashCount = @($newCaptures | Get-FileHash | Group-Object Hash).Count
  Add-Result 'T7-changed-backup-retained' ($changed.code -eq 0 -and $newHashCount -eq 2) "distinct=$newHashCount"

  $older = $captures[0]
  $older.LastWriteTimeUtc = [DateTime]::UtcNow.AddDays(-1)
  Remove-Item -LiteralPath (Join-Path $brief 'new-file.txt')
  icacls $file /grant 'CodexSandboxUsers:(R)' | Out-Null
  if ($LASTEXITCODE -ne 0) { throw 'fixture-ace-grant-failed' }
  $pruned = Run-Doctor @('-BriefRead','-Heal','-BriefDir',$brief,'-StateDir','.\repeat-state',
    '-TimeoutSec','45','-BackupKeep','1','-PruneBackups') -WorkingDirectory $tmp
  $remaining = @(Get-ChildItem -LiteralPath $state -Filter 'acl-briefdir-backup-*.txt' -File)
  Add-Result 'T8-retention-keeps-active-rollback' ($pruned.code -eq 0 -and $remaining.Count -eq 1 -and $remaining[0].FullName -eq $older.FullName) "files=$($remaining.Count)"
} finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
$failed = @($script:results | Where-Object { -not $_.pass })
"TOTAL: $($script:results.Count) pass=$(@($script:results | Where-Object pass).Count) fail=$($failed.Count)"
if ($failed.Count) { exit 1 } else { exit 0 }
