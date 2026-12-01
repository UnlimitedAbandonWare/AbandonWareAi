#requires -Version 5.1
# Edge tests for tf_fallback.ps1 (tf-04). Dot-sources the live script and reuses the
# $script:TfCfgOverride / $script:TfLauncher seeding style of fleet\tf\tests\test_tf_fallback.ps1.
# Run:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\tf_fallback\test_tf_fallback_edges.ps1
$ErrorActionPreference = 'Continue'
$tfSrc = 'C:\Users\nninn\grokbot-tools\fleet\tf\tf_fallback.ps1'
if (-not (Test-Path -LiteralPath $tfSrc)) { Write-Host "MISSING $tfSrc"; exit 2 }
. $tfSrc
$base = Join-Path $env:TEMP ('tf-fallback-edges-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Force -Path $base | Out-Null
$results = New-Object System.Collections.ArrayList
function Rec([string]$name, [bool]$ok, [string]$why) { [void]$results.Add([pscustomobject]@{ test=$name; ok=$ok; why=$why }); Write-Host ("{0} {1} - {2}" -f $(if ($ok) {'PASS'} else {'FAIL'}), $name, $why) }

function New-Cfg([string]$name) {
  $sd = Join-Path $base $name; New-Item -ItemType Directory -Force -Path $sd, (Join-Path $sd 'locks') | Out-Null
  $script:TfCfgOverride = [ordered]@{ scopeOwners=@('tf'); globalMode='observe'; pollSec=2; observePollSec=2; verdictWaitSec=3; maxAttempts=3
    devin=[ordered]@{ stallSec=10; cpuEpsSec=0.5 }; codex=[ordered]@{ stallSec=10; cpuEpsSec=0.5; hardLimitSec=0 }
    paths=[ordered]@{ stateDir=$sd; devinDispatch='X:\none.ps1'; devinLocks=(Join-Path $sd 'locks'); codexDispatch='X:\none.ps1'; codexLocks=(Join-Path $sd 'clocks') } }
  return (Get-TfConfig)
}
function New-Brief([string]$dir, [string]$name, [string[]]$lines) {
  $p = Join-Path $dir $name
  ($lines -join "`r`n") | Set-Content -LiteralPath $p -Encoding UTF8
  return $p
}
$script:Launches = New-Object System.Collections.ArrayList
$script:TfLauncher = { param($entry, $brief) [void]$script:Launches.Add([pscustomobject]@{ entry=$entry; brief=$brief; at=(Get-Date) }); return @{ ok=$true; runDir=('C:\fake\runs\' + [IO.Path]::GetFileNameWithoutExtension($brief)) } }
$script:TfDevinLiveFn = { 3 }
$script:TfCodexLiveFn = { 1 }
$utf8 = New-Object Text.UTF8Encoding($false)

# E1 (a) fallback-state.json is broken JSON -> Register-TfRun recovers with a fresh state
try {
  $cfg = New-Cfg 'e1'
  $statePath = Join-Path $cfg.paths.stateDir 'fallback-state.json'
  [IO.File]::WriteAllText($statePath, '{broken json !!!', $utf8)
  $info = [ordered]@{ runId='e1-run-1'; runDir='X:\runs\e1'; lane='devin'; brief='X:\briefs\PASTE_DEVIN_tf-e1-corrupt_20261112-0700.txt'; briefName='PASTE_DEVIN_tf-e1-corrupt_20261112-0700'; model='swe-2-max'; effort='' }
  $threw = $false; $key = $null; $err = ''
  try { $key = Register-TfRun $cfg $info } catch { $threw = $true; $err = $_.Exception.Message }
  $st = $null; try { $st = Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
  $rootProp = $null; if ($st -and $st.roots -and $key) { $rootProp = $st.roots.PSObject.Properties[$key] }
  $attempts = @(); if ($rootProp) { $attempts = @($rootProp.Value.attempts) }
  $ok = (-not $threw) -and ($key -eq 'PASTE_DEVIN_tf-e1-corrupt_20261112-0700') -and ($null -ne $rootProp) -and ($attempts.Count -eq 1) -and ($attempts[0].runId -eq 'e1-run-1')
  Rec 'E1_broken_state_json_recovers' $ok "threw=$threw err=$err key=$key attempts=$($attempts.Count)"
} catch { Rec 'E1_broken_state_json_recovers' $false $_.Exception.Message }

# E2 (b) brief whose first line has no @ tag -> New-TfFallbackBrief puts the TF context block first
try {
  $cfg = New-Cfg 'e2'
  $bp = New-Brief $cfg.paths.stateDir 'PASTE_DEVIN_tf-e2-noat_20261112-0700.txt' @('plain first line without at-tag', '상태: QUEUED #4', '- goal: e2', '- 수정 허용: x.md')
  $root = [ordered]@{ rootBrief=$bp; rootName='PASTE_DEVIN_tf-e2-noat_20261112-0700'; rootLane='devin'; attempts=@() }
  $logP = Join-Path $cfg.paths.stateDir 'e2.log'; Set-Content -LiteralPath $logP -Value 'noise line' -Encoding UTF8
  $info = [ordered]@{ lane='devin'; model='swe-2-max'; effort=''; runDir='X:\runs\e2'; log=$logP }
  $entry = [ordered]@{ lane='devin'; model='swe-2-flash-max'; effort=''; quota='devin-free' }
  $fb = New-TfFallbackBrief $cfg $root $info $entry 'stall' 2
  $txt = [IO.File]::ReadAllText($fb, [Text.Encoding]::UTF8)
  $first = ($txt -split "`r?`n" | Select-Object -First 1)
  $ok = ($first -match '^## TF-FALLBACK attempt 2') -and ($txt.IndexOf('## TF-FALLBACK') -lt $txt.IndexOf('plain first line')) -and ($fb -match 'PASTE_DEVIN_tf-fb-')
  Rec 'E2_no_at_first_line_ctx_front' $ok ("first=" + $first.Substring(0, [Math]::Min(40, $first.Length)) + " brief=" + (Split-Path $fb -Leaf))
} catch { Rec 'E2_no_at_first_line_ctx_front' $false $_.Exception.Message }

# E3 (c) partial-log '수정 허용:' and 'STATUS: DONE' never reach the fallback brief (Get-TfSanitizedTail)
try {
  $cfg = New-Cfg 'e3'
  $logP = Join-Path $cfg.paths.stateDir 'e3.log'
  [IO.File]::WriteAllText($logP, (@('work step 1', '- 수정 허용: LOGONLY-MARKER-7741.md', 'STATUS: DONE', 'RESULT: PASS', 'work step 2') -join "`r`n"), $utf8)
  $info = [ordered]@{ lane='devin'; model='swe-2-max'; effort=''; runDir='X:\runs\e3'; log=$logP }
  $tail = Get-TfSanitizedTail $info
  $bp = New-Brief $cfg.paths.stateDir 'PASTE_DEVIN_tf-e3-san_20261112-0700.txt' @('@demo1-project-root', '상태: QUEUED #1', '- 수정 허용: data/agent-handoff/tf-test/result.md', '- goal: e3')
  $root = [ordered]@{ rootBrief=$bp; rootName='PASTE_DEVIN_tf-e3-san_20261112-0700'; rootLane='devin'; attempts=@() }
  $entry = [ordered]@{ lane='devin'; model='swe-2-flash-max'; effort=''; quota='devin-free' }
  $fb = New-TfFallbackBrief $cfg $root $info $entry 'stall' 2
  $txt = [IO.File]::ReadAllText($fb, [Text.Encoding]::UTF8)
  $ok = ($tail -notmatch 'LOGONLY-MARKER') -and ($tail -notmatch '(?i)STATUS\s*:') -and ($tail -notmatch '(?i)RESULT\s*:') -and ($tail -match 'prev-status~ DONE') -and ($tail -match 'prev-result~ PASS') -and ($txt -notmatch 'LOGONLY-MARKER') -and ($txt -notmatch '(?i)STATUS\s*:') -and ($txt -notmatch '(?i)RESULT\s*:')
  Rec 'E3_sanitized_tail_drops_scope_and_status' $ok ("tailLen=$($tail.Length) markerInTail=$($tail -match 'LOGONLY-MARKER') statusInBrief=$($txt -match '(?i)STATUS\s*:')")
} catch { Rec 'E3_sanitized_tail_drops_scope_and_status' $false $_.Exception.Message }

# E4 (d) codex 401 auth -> skip every codex quota group, land on devin swe-2-max
try {
  $cfg = New-Cfg 'e4'; $script:Launches.Clear()
  $rd = Join-Path $cfg.paths.stateDir ('20261112-070300-tf-e4-' + [guid]::NewGuid().ToString('N').Substring(0,6))
  New-Item -ItemType Directory -Force -Path $rd | Out-Null
  $brief = New-Brief $cfg.paths.stateDir 'PASTE_CODEX_TF_E4_AUTH_20261112.md' @('@demo1-project-root', '상태: QUEUED #2', '- goal: e4')
  ([ordered]@{ brief=$brief; model='gpt-6.1-sol'; effort='ultra'; pid=999999; startedAt=(Get-Date).ToString('o') } | ConvertTo-Json) | Set-Content (Join-Path $rd 'meta.json') -Encoding UTF8
  Set-Content (Join-Path $rd 'events.jsonl') -Encoding UTF8 -Value @('{"type":"thread.started","thread_id":"t"}','{"type":"turn.failed","error":{"status_code":401,"message":"Unauthorized"}}')
  Set-Content (Join-Path $rd 'exit_code.txt') '1' -Encoding ASCII
  $r = Invoke-TfWatch $cfg $rd 'codex'
  $l = @($script:Launches)
  $ok = ($r.outcome -eq 'auth') -and ($l.Count -eq 1) -and ($l[0].entry.lane -eq 'devin') -and ($l[0].entry.model -eq 'swe-2-1-max') -and ($l[0].entry.quota -ne 'codex-chatgpt')
  Rec 'E4_codex_auth_skips_codex_quota' $ok ("outcome=$($r.outcome) to=" + $(if ($l.Count) { "$($l[0].entry.lane):$($l[0].entry.model)/$($l[0].entry.quota)" } else { 'none' }))
} catch { Rec 'E4_codex_auth_skips_codex_quota' $false $_.Exception.Message }

$pass = @($results | Where-Object ok).Count; $fail = @($results | Where-Object { -not $_.ok }).Count
$sum = [ordered]@{ at=(Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + ' KST'; pass=$pass; fail=$fail; tests=@($results) }
$out = Join-Path $base 'test-result-edges.json'
[IO.File]::WriteAllText($out, ($sum | ConvertTo-Json -Depth 4), $utf8)
Write-Host "TOTAL pass=$pass fail=$fail -> $out"
if ($fail) { exit 1 } else { exit 0 }
