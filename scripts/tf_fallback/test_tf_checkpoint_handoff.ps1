#requires -Version 5.1
param([string]$Source = 'C:\Users\nninn\grokbot-tools\fleet\tf\tf_fallback.ps1')

$ErrorActionPreference = 'Stop'
. $Source
$ErrorActionPreference = 'Stop'
$base = Join-Path ([IO.Path]::GetTempPath()) ('tf-checkpoint-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -Path $base -ItemType Directory
$utf8 = New-Object Text.UTF8Encoding($false)
$script:replies = @()
$script:models = @()
$script:TfDevinLiveFn = { 0 }
$script:TfCodexLiveFn = { 0 }

function Require([bool]$ok, [string]$label) {
  if (-not $ok) { throw $label }
  Write-Output "PASS $label"
}

function Get-StringSha256([string]$value) {
  $hasher = [Security.Cryptography.SHA256]::Create()
  try { return ([BitConverter]::ToString($hasher.ComputeHash($utf8.GetBytes($value)))).Replace('-', '').ToLowerInvariant() }
  finally { $hasher.Dispose() }
}

function New-Case([string]$name) {
  $root = Join-Path $base $name
  $task = 'synthetic-continuity'
  $ref = 'user:test-tf-handoff'
  $attempt = 'a' * 32
  $stateDir = Join-Path $root "data\agent-handoff\codex-autonomy\$task"
  $run = Join-Path $root "var\grokbot-codex-runs\task-$(Get-StringSha256 $task)-$attempt"
  $null = New-Item -Path $stateDir, $run -ItemType Directory -Force
  $state = Join-Path $stateDir 'state.md'
  $doc = [ordered]@{
    schemaVersion='awx.task-continuity.v1'; taskId=$task; revision=1; instructionRef=$ref
    observedAt=[datetimeoffset]::UtcNow.ToString('o'); goal='Verify synthetic checkpoint receipt'
    nextAction='Examine the sanitized status'; remaining=@('Check the proof') ; nonGoals=@()
    taskStatus='active'; supersedes=$null; deliverables=@(); accessFailures=@()
    blockers=@(); preferenceEvents=@()
  }
  [IO.File]::WriteAllText($state, ('continuity: ' + ($doc | ConvertTo-Json -Depth 8 -Compress)), $utf8)
  $brief = Join-Path $root 'PASTE_CODEX_TF_EXAMPLE.md'
  [IO.File]::WriteAllText($brief, 'OLD_SESSION_MARKER', $utf8)
  $meta = @{
    brief=$brief; runDir=$run; model='gpt-6.2-sol'; effort='ultra'
    continuity=@{taskId=$task; revision=1; stateSha256=(Get-FileHash -LiteralPath $state).Hash.ToLowerInvariant()}
    operation=@{taskId=$task; revision=1; attemptId=$attempt; instructionRefSha256=(Get-StringSha256 $ref)
      deadlineUtc=[datetimeoffset]::UtcNow.AddMinutes(10).ToString('o'); taskAttemptNumber=1; maxTaskAttempts=1}
  }
  [IO.File]::WriteAllText((Join-Path $run 'meta.json'), ($meta | ConvertTo-Json -Depth 8 -Compress), $utf8)
  [IO.File]::WriteAllText((Join-Path $run 'events.jsonl'), '{"type":"turn.failed","error":{"status_code":429,"message":"OLD_EVENT_MARKER"}}', $utf8)
  [IO.File]::WriteAllText((Join-Path $run 'exit_code.txt'), '1', $utf8)
  $script:TfCfgOverride = [ordered]@{
    scopeOwners=@('*'); verdictWaitSec=0; maxAttempts=3; pollSec=1
    paths=[ordered]@{repo=$root; stateDir=(Join-Path $root 'tf'); checkpointPrepare=(Join-Path $PSScriptRoot 'prepare_checkpoint.py')
      devinDispatch=(Join-Path $root 'dispatcher\devin_dispatch.ps1')}
  }
  return @{ root=$root; run=$run; state=$state; cfg=(Get-TfConfig); doc=$doc }
}

function Test-TfDevinFree($cfg, [string]$model) { return $script:free }
function Test-TfFlashFree($cfg) { return $script:free }
function Invoke-TfPsFile($file, $argList, $timeoutSec) {
  $script:models += $argList[-1]
  $script:replies += [IO.File]::ReadAllText($argList[1])
  if ($script:response -notin @('started','started-then-busy')) { return $script:response }
  $started = (@{ok=$true; started=$true; runDir=(Join-Path (Split-Path -Parent $file) 'runs\flash')
    pid=123; command="devin.exe --model $($argList[-1])"; brief=$argList[1]
    hash=(Get-FileHash -LiteralPath $argList[1]).Hash.ToLowerInvariant()} | ConvertTo-Json -Compress)
  if ($script:response -eq 'started-then-busy') {
    return $started + [Environment]::NewLine + '{"ok":false,"reason":"dispatch_in_progress"}'
  }
  return $started
}

try {
  $script:free = $true
  $script:response = 'started'
  $case = New-Case 'valid'
  $sw = [Diagnostics.Stopwatch]::StartNew()
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  $sw.Stop()
  Require ($r.outcome -eq 'ratelimit' -and $r.fallback.action -eq 'launched') (
    "structured_429_selects_flash outcome=$($r.outcome) action=$($r.fallback.action) reason=$($r.fallback.why)")
  Require ($script:models.Count -eq 1 -and $script:models[0] -ceq 'swe-2-1-max') 'exact_promo_or_flash_model'
  Require ($script:replies[0] -match 'Access: read-only' -and $script:replies[0] -match 'Check the proof' -and
    $script:replies[0] -notmatch 'OLD_(?:SESSION|EVENT)_MARKER') 'compact_checkpoint_only'
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  Require ($r.outcome -eq 'already_handled' -and $script:models.Count -eq 1) 'exact_run_only_once'

  $nextAttempt = 'b' * 32
  $nextRun = $case.run.Substring(0, $case.run.Length - 32) + $nextAttempt
  $null = New-Item -Path $nextRun -ItemType Directory
  foreach ($name in @('events.jsonl','exit_code.txt')) {
    Copy-Item -LiteralPath (Join-Path $case.run $name) -Destination (Join-Path $nextRun $name)
  }
  $nextMeta = Get-Content -LiteralPath (Join-Path $case.run 'meta.json') -Raw | ConvertFrom-Json
  $nextMeta.runDir = $nextRun
  $nextMeta.operation.attemptId = $nextAttempt
  $nextMeta.operation.maxTaskAttempts = 2
  $nextMeta.operation.taskAttemptNumber = 2
  [IO.File]::WriteAllText((Join-Path $nextRun 'meta.json'), ($nextMeta | ConvertTo-Json -Depth 8), $utf8)
  $r = Invoke-TfWatch $case.cfg $nextRun 'codex'
  Require ($r.fallback.action -eq 'already_handled' -and $script:models.Count -eq 1) 'same_checkpoint_only_once'

  $case = New-Case 'stale'
  [IO.File]::AppendAllText($case.state, "`nstale", $utf8)
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  Require ($r.fallback.action -eq 'checkpoint_hold' -and $script:models.Count -eq 1) 'stale_checkpoint_holds'

  $case = New-Case 'not-free'
  $script:free = $false
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  Require ($r.fallback.why -in @('managed_free_model_unverified','flash_free_unverified') -and $script:models.Count -eq 1) 'no_free_no_launch'

  $case = New-Case 'deferred-changed'
  $script:free = $true
  $script:response = '{"ok":false,"reason":"dispatch_in_progress"}'
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  Require ($r.fallback.action -eq 'deferred' -and $script:models.Count -eq 2) 'only_admission_block_defers'
  [IO.File]::AppendAllText($case.state, "`nstale", $utf8)
  $r = Invoke-TfDrain $case.cfg
  Require ($r.launched -eq 0 -and $r.held -eq 1 -and $script:models.Count -eq 2) 'deferred_rechecks_checkpoint'

  $case = New-Case 'false-positive'
  [IO.File]::WriteAllText((Join-Path $case.run 'stderr.txt'), 'fixture 429 cases passed', $utf8)
  [IO.File]::WriteAllText((Join-Path $case.run 'exit_code.txt'), '0', $utf8)
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  Require ($r.outcome -eq 'ended_ok' -and $script:models.Count -eq 2) 'successful_run_ignores_incidental_429'

  $oldLimit = '{"type":"turn.failed","error":{"status_code":429}}'
  $turn = '{"type":"turn.started"}'
  $unrelated = '{"type":"turn.failed","error":{"code":"sandbox_error","message":"fixture 429 cases passed"}}'
  Require ((Get-TfCodexFailure @($oldLimit, $turn, $unrelated)) -eq '') 'old_turn_429_excluded'
  $officialShape = '{"type":"error","message":"You''ve hit your usage limit."}'
  Require ((Get-TfCodexFailure @($officialShape)) -eq 'ratelimit') 'codex_exec_error_message_recognized'

  $case = New-Case 'ambiguous'
  $script:response = '{"ok":false,"reason":"dispatch_in_progress","started":true}'
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  $d = Invoke-TfDrain $case.cfg
  Require ($r.fallback.action -eq 'launch_failed' -and $r.fallback.why -eq 'launch_receipt_unconfirmed' -and
    $d.launched -eq 0 -and $script:models.Count -eq 3) 'contradictory_start_never_replays'

  $case = New-Case 'wrong-owner'
  $script:response = '{"ok":true,"started":true,"runDir":"C:\\unrelated\\run","pid":123,"command":"devin.exe --model swe-2-1-max"}'
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  Require ($r.fallback.action -eq 'launch_failed' -and $r.fallback.why -eq 'launch_receipt_unconfirmed') 'unbound_launch_receipt_rejected'

  $case = New-Case 'conflicting-receipts'
  $script:response = 'started-then-busy'
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  $d = Invoke-TfDrain $case.cfg
  Require ($r.fallback.action -eq 'launch_failed' -and $r.fallback.why -eq 'launch_receipt_unconfirmed' -and
    $d.launched -eq 0 -and $d.kept -eq 0) 'multiple_receipts_never_replay'

  $case = New-Case 'new-terminal-receipt'
  $case.cfg.pollSec = 12
  $case.cfg.verdictWaitSec = 5
  $script:response = 'started'
  $exitPath = Join-Path $case.run 'exit_code.txt'
  [IO.File]::Delete($exitPath)
  $metadataPath = Join-Path $case.run 'meta.json'
  $meta = Get-Content -LiteralPath $metadataPath -Raw | ConvertFrom-Json
  $meta | Add-Member -NotePropertyName pid -NotePropertyValue $PID
  [IO.File]::WriteAllText($metadataPath, ($meta | ConvertTo-Json -Depth 8), $utf8)
  $writer = @'
param($RunDir)
while (-not [IO.File]::Exists((Join-Path $RunDir 'tf-watch.pid'))) { Start-Sleep -Milliseconds 25 }
Start-Sleep -Milliseconds 800
$target = Join-Path $RunDir 'exit_code.txt'
[IO.File]::WriteAllText($target, '')
Start-Sleep -Milliseconds 500
[IO.File]::WriteAllText($target, '1')
'@
  $writerPath = Join-Path $case.root 'writer.ps1'
  [IO.File]::WriteAllText($writerPath, $writer, $utf8)
  $proc = Start-Process powershell.exe -ArgumentList @('-NoProfile','-File',('"' + $writerPath + '"'),('"' + $case.run + '"')) -WindowStyle Hidden -PassThru
  try {
    $r = Invoke-TfWatch $case.cfg $case.run 'codex'
    Require ($proc.WaitForExit(3000) -and $proc.ExitCode -eq 0) 'terminal_writer_completed'
    Require ($r.fallback.action -eq 'launched') 'partial_receipt_waits_for_integer'
    $row = Get-Content -LiteralPath (Join-Path $case.cfg.paths.stateDir 'fallback-ledger.jsonl') -Tail 1 | ConvertFrom-Json
    $published = (Get-Item -LiteralPath $exitPath).LastWriteTimeUtc
    $observed = [DateTimeOffset]::Parse([string]$row.timing.terminalObservedAtUtc).UtcDateTime
    $detectMs = ($observed - $published).TotalMilliseconds
    Require ($detectMs -ge 0 -and $detectMs -lt 3000) "terminal_detection_under_3s (ms=$([int]$detectMs))"
  } finally {
    if (-not $proc.HasExited) { $proc.Kill(); $proc.WaitForExit() }
    $proc.Dispose()
  }

  $case = New-Case 'blank-legacy-identity'
  $threw = $false
  try { Register-TfRun $case.cfg @{ runId='legacy-unidentified-test'; lane='codex'; briefName='' } | Out-Null }
  catch { $threw = $_.Exception.Message -eq 'tf_run_identity_unconfirmed' }
  Require ($threw -and -not (Test-Path -LiteralPath (Join-Path $case.cfg.paths.stateDir 'fallback-state.json'))) 'blank_run_identity_cannot_poison_state'

  $case = New-Case 'targeted-drain'
  $script:response = '{"ok":false,"reason":"cpu_wait"}'
  $r = Invoke-TfWatch $case.cfg $case.run 'codex'
  Require ($r.fallback.action -eq 'deferred') 'cpu_no_start_has_owned_queue_entry'
  Invoke-TfStateTx $case.cfg {
    param($st)
    $st.pending += @{ root='foreign-root'; fromRunId='foreign-run'; since='fixture-unprocessed' }
  } | Out-Null
  $script:response = 'started'
  $d = Invoke-TfDrain $case.cfg (Split-Path -Leaf $case.run)
  $same = Invoke-TfStateTx $case.cfg {
    param($st)
    return ($st.pending.Count -eq 1 -and $st.pending[0].fromRunId -eq 'foreign-run' -and
      $null -eq $st.pending[0].drainState)
  }
  Require ($d.launched -eq 1 -and $same) 'targeted_drain_preserves_unrelated_queue_entries'

  Write-Output "fixture_watch_ms=$($sw.ElapsedMilliseconds)"
} finally {
  # Remove only the uniquely named fixture tree under the selected temp root.
  $full = (Resolve-Path -LiteralPath $base).Path
  $parent = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path.TrimEnd('\')
  if ((Split-Path -Parent $full) -eq $parent -and (Split-Path -Leaf $full) -match '^tf-checkpoint-[0-9a-f]{32}$') {
    Remove-Item -LiteralPath $full -Recurse -Force
  }
}
