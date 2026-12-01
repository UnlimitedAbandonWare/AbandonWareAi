<#
NOTE 2026-10-18 (Grok Bot, MODEL-SELFHEAL): CANONICAL headless dispatcher = C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1
(model check + auto-fix/retry + [MODEL-*] alerts). This repo copy is the stricter review-receipt variant (used by grokbot-tools\chain\chain.ps1);
model/exe/effort defaults are aligned (gpt-6.1-sol, bundled codex.exe first, effort high) but it has NO self-heal. Backup: *.bak-selfheal-20261018.
#>
<#
Grok Bot -> Codex dispatcher (2026-10-11 v2). Grok Bot writes a PASTE_CODEX_*.txt brief and runs:
  powershell -NoProfile -ExecutionPolicy Bypass -File codex_dispatch.ps1 -Brief <path> [-Effort high|ultra|medium] [-Tag name] [-Profile cli] [-Ephemeral] [-Wait]
Runs `codex exec` non-interactively in the background, in the project root, logs JSONL events and the final message.
User config (~/.codex/config.toml) is NOT changed; per-run overrides use -c / --profile.
v2 additions:
  - -Profile <name>: --profile layered from $CODEX_HOME/<name>.config.toml (default 'cli' when the file exists).
  - -Ephemeral: codex --ephemeral (no session files persisted).
  - summary.json is written at run end by codex_run_summary.py (tokens, warnings, errors, exit, duration).
  - full-hash/task reservations survive exit and unknown handoff; Force never bypasses them.
  - execution requires an explicitly selected task/hash and matching Codex review event evidence.
  - exit/summary/text alone remain EXITED_UNVERIFIED; actual verification is a separate gate.
  - stdin to codex forced to UTF-8 (console + $OutputEncoding) so Korean briefs are not mangled.
#>
param(
  [Parameter(Mandatory=$true)][string]$Brief,
  [ValidateSet('medium','high','ultra')][string]$Effort = 'high',   # 2026-10-18 ledger: default high (was medium)
  [string]$Model = 'gpt-6.1-sol',   # MODEL-SELFHEAL-20261018: same default as canonical dispatcher; never 5.6 silently
  [string]$Tag = '',
  [string]$Root = 'C:\AbandonWare\demo-1\demo-1\src',
  [string]$Profile = '',
  [switch]$Ephemeral,
  [switch]$Force,
  [switch]$Preview,
  [string]$ResumeIntentId = '',
  [string]$ReviewReceipt = '',
  [string]$LogicalTaskId = '',
  [string]$ApprovedBriefSha256 = '',
  [switch]$Wait
)
$ErrorActionPreference = 'Stop'
# stdout JSON stays UTF-8 on cp949 consoles so non-PowerShell callers decode it strictly.
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
function Hash-File([string]$Path) {
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Root-File([string]$Relative) {
  if (-not $Relative -or [IO.Path]::IsPathRooted($Relative) -or $Relative -match '(^|[\\/])(\.\.?|\.secrets|\.env[^\\/]*|auth\.json)([\\/]|$)') { throw 'review_path_invalid' }
  $path = [IO.Path]::GetFullPath((Join-Path $Root $Relative))
  if (-not $path.StartsWith($Root.TrimEnd('\')+'\', [StringComparison]::OrdinalIgnoreCase)) { throw 'review_path_invalid' }
  for ($p = Get-Item -LiteralPath $path; $p -and $p.FullName -ne $Root; $p = $(if ($p -is [IO.FileInfo]) { $p.Directory } else { $p.Parent })) {
    if ($p.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'review_path_link' }
  }
  if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw 'review_path_missing' }
  return $path
}
function Read-Review {
  if (-not $ReviewReceipt -or -not (Test-Path -LiteralPath $ReviewReceipt -PathType Leaf)) { throw 'review_missing' }
  $r = Get-Content -LiteralPath $ReviewReceipt -Raw -Encoding UTF8 | ConvertFrom-Json
  $required = @('schemaVersion','logicalTaskId','reviewId','reviewSessionId','verdict','briefSha256','projectRoot','targets','red','greenCommand','conflict','safety','blockingFindings','notes','remediationRequests','evidencePath','evidenceSha256')
  foreach ($key in $required) { if ($null -eq $r.PSObject.Properties[$key]) { throw 'review_schema' } }
  if ($r.schemaVersion -ne 1 -or $LogicalTaskId -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$' -or $r.logicalTaskId -cne $LogicalTaskId -or $ApprovedBriefSha256 -cnotmatch '^[0-9a-f]{64}$' -or $r.briefSha256 -cne $ApprovedBriefSha256) { throw 'review_scope' }
  if ($r.projectRoot -ine $Root -or $r.briefSha256 -cne (Hash-File $Brief)) { throw 'review_stale_brief' }
  if (($r.schemaVersion -isnot [int] -and $r.schemaVersion -isnot [long]) -or ($r.remediationRequests -isnot [int] -and $r.remediationRequests -isnot [long]) -or $r.remediationRequests -notin @(0,1) -or $r.targets -isnot [array] -or $r.blockingFindings -isnot [array] -or $r.notes -isnot [array] -or $r.greenCommand -isnot [array]) { throw 'review_schema' }
  if ($r.conflict -cne 'PASS' -or $r.safety -cne 'PASS' -or -not $r.reviewId -or -not $r.reviewSessionId -or -not $r.red.description -or @($r.greenCommand).Count -eq 0 -or (ConvertTo-Json -Compress @($r.red.command)) -cne (ConvertTo-Json -Compress @($r.greenCommand))) { throw 'review_checks' }
  if (@($r.targets).Count -eq 0) { throw 'review_targets' }
  $seen = @{}
  foreach ($t in $r.targets) {
    if ($t.sha256 -cnotmatch '^[0-9a-f]{64}$' -or $seen.ContainsKey($t.path)) { throw 'review_targets' }
    $seen[$t.path] = $true
    if ((Hash-File (Root-File $t.path)) -cne $t.sha256) { throw 'review_stale_source' }
  }
  $evidence = Root-File $r.evidencePath
  if ($r.evidenceSha256 -cnotmatch '^[0-9a-f]{64}$' -or (Hash-File $evidence) -cne $r.evidenceSha256) { throw 'review_evidence_hash' }
  $session = ''; $decision = $null
  foreach ($line in Get-Content -LiteralPath $evidence -Encoding UTF8) {
    $event = $line | ConvertFrom-Json
    if ($event.type -eq 'thread.started') { $session = $event.thread_id }
    if ($session -ceq $r.reviewSessionId -and $event.type -eq 'item.completed' -and $event.item.type -eq 'agent_message') {
      try { $candidate = $event.item.text | ConvertFrom-Json } catch { continue }
      $matches = $true
      foreach ($key in $required | Where-Object { $_ -notin @('evidencePath','evidenceSha256') }) {
        if ((ConvertTo-Json -Depth 20 -Compress $candidate.$key) -cne (ConvertTo-Json -Depth 20 -Compress $r.$key)) { $matches = $false; break }
      }
      if ($matches) { $decision = $candidate }
    }
  }
  if (-not $decision) { throw 'review_evidence_decision' }
  $reviewLockDir = Join-Path $Root 'var\grokbot-codex-runs\.locks'
  $reworkLock = Join-Path $reviewLockDir ("task-$LogicalTaskId.review.lock.json")
  if (@($r.blockingFindings).Count -gt 0) {
    New-Item -ItemType Directory -Force -Path $reviewLockDir | Out-Null
    try { Reserve-Run $reworkLock @{logicalTaskId=$LogicalTaskId;briefSha256=$r.briefSha256;reviewId=$r.reviewId;remediationRequests=1;state='REVIEW_REWORK_REQUIRED'} }
    catch { throw 'review_core_hold' }
    # Local request record only: no new reviewer session/provider is created here.
    throw 'review_core_rework_required'
  }
  if ($r.verdict -cne 'PASS') { throw 'review_hold' }
  if ($r.remediationRequests -eq 1) {
    New-Item -ItemType Directory -Force -Path $reviewLockDir | Out-Null
    if (-not (Test-Path -LiteralPath $reworkLock)) { try { Reserve-Run $reworkLock @{logicalTaskId=$LogicalTaskId;remediationRequests=1;reviewId=$r.reviewId;state='REVIEW_REWORK_RECORDED'} } catch {} }
  }
  if (Test-Path -LiteralPath $reworkLock) { $r.remediationRequests = 1 }
  return $r
}
function Write-Record([string]$Path, $Record) {
  $temp = $Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
  [IO.File]::WriteAllText($temp, ($Record | ConvertTo-Json -Depth 20 -Compress), [Text.UTF8Encoding]::new($false))
  if (Test-Path -LiteralPath $Path) { [IO.File]::Replace($temp,$Path,[NullString]::Value) } else { [IO.File]::Move($temp,$Path) }
}
function Reserve-Run([string]$Path, $Record) {
  $stream = [IO.File]::Open($Path,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
  try {
    $bytes = [Text.Encoding]::UTF8.GetBytes(($Record | ConvertTo-Json -Depth 20 -Compress))
    $stream.Write($bytes,0,$bytes.Length); $stream.Flush()
  } finally { $stream.Dispose() }
}
function Close-Dispatch([string]$RunDir, [string]$LockFile, [string]$TaskLock) {
  $m = Get-Content -LiteralPath (Join-Path $RunDir 'meta.json') -Raw -Encoding UTF8 | ConvertFrom-Json
  $m.state = 'UNKNOWN'; $m.reason = 'child_result_unconfirmed'
  $m.sessionId = $null
  $exitPath = Join-Path $RunDir 'exit_code.txt'
  if (Test-Path -LiteralPath $exitPath) {
    $m.exit = [int](Get-Content -LiteralPath $exitPath -Raw)
    $m.state = 'EXITED_UNVERIFIED'; $m.reason = 'acceptance_evidence_required'
  }
  foreach ($line in Get-Content -LiteralPath (Join-Path $RunDir 'events.jsonl') -Encoding UTF8 -ErrorAction SilentlyContinue) {
    try { $e = $line | ConvertFrom-Json } catch { continue }
    if ($e.type -eq 'thread.started' -and $e.thread_id) { $m.sessionId = $e.thread_id }
  }
  if (-not $m.sessionId) { $m.reason = 'ROUTE_HOLD_session_unobserved' }
  $m.endedAt = (Get-Date).ToString('o')
  Write-Record (Join-Path $RunDir 'meta.json') $m
  # Only update reservations that still identify this exact owned run. Never remove them.
  foreach ($path in @($LockFile,$TaskLock)) {
    $owner = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($owner.runId -cne $m.runId) { throw 'reservation_owner_changed' }
    Write-Record $path $m
  }
}
if (-not (Test-Path -LiteralPath $Brief)) { Write-Output '{"ok":false,"reason":"brief_missing"}'; exit 2 }
$budgetFooter = @'

## Dispatch ECONOMY session budget
At 120 minutes or compaction 3: finish the current bounded verification, checkpoint,
write STATUS with one NEXT line, release owned leases, then end this session.
Never kill a session automatically. For the same goal, after PARTIAL/HOLD three
consecutive resumes, write one ticket to data/agent-queue/devin.md and end;
do not start a fourth resume. Missing proof remains NOT_RUN or FAIL.
'@
$briefBytes = [IO.File]::ReadAllBytes([IO.Path]::GetFullPath($Brief))
$hasher = [Security.Cryptography.SHA256]::Create()
try { $readBriefHash = ([BitConverter]::ToString($hasher.ComputeHash($briefBytes))).Replace('-','').ToLowerInvariant() } finally { $hasher.Dispose() }
$briefText = [Text.Encoding]::UTF8.GetString($briefBytes).TrimStart([char]0xfeff)
if ($briefText -notmatch '## Dispatch ECONOMY session budget') { $briefText += $budgetFooter }
if ($Preview) { @{ok=$true;preview=$true;briefText=$briefText}|ConvertTo-Json -Compress; exit 0 }
$Root = [IO.Path]::GetFullPath($Root).TrimEnd('\')
try { $review = Read-Review; if ($review.briefSha256 -cne $readBriefHash) { throw 'brief_snapshot_changed' } } catch { @{ok=$false;reason=$_.Exception.Message}|ConvertTo-Json -Compress; exit 2 }
$reviewReceiptHash = Hash-File $ReviewReceipt
if (-not $Profile) {
  $cliProf = Join-Path $env:USERPROFILE '.codex\cli.config.toml'
  if (Test-Path -LiteralPath $cliProf) { $Profile = 'cli' }
}
if ($Profile -eq 'none') { $Profile = '' }
if ($Profile -and -not (Test-Path -LiteralPath (Join-Path $env:USERPROFILE ".codex\$Profile.config.toml"))) {
  Write-Output (@{ok=$false; reason='profile_missing'; profile=$Profile} | ConvertTo-Json -Compress); exit 2
}

# Force never skips file ownership admission.
$pf = Join-Path $Root 'scripts\friction_kit\brief_preflight.py'
if (-not (Test-Path -LiteralPath $pf)) { Write-Output '{"ok":false,"reason":"preflight_missing"}'; exit 2 }
$intentId = 'dispatch-' + [guid]::NewGuid().ToString('N')
if ($ResumeIntentId) { $intentId = $ResumeIntentId }
if (Test-Path -LiteralPath $pf) {
  $env:PYTHONIOENCODING = 'utf-8'
  $pfArgs = @('-B',$pf,$Brief,'--root',$Root,'--session-id',$intentId,'--register','--json')
  if ($ResumeIntentId) { $pfArgs += '--resume' }
  $pfOut = & python @pfArgs 2>&1 | Out-String
  $pfCode = $LASTEXITCODE
  if ($pfCode -ne 0) { Write-Output (@{ok=$false; reason='launch_admission'; detail=$pfOut.Trim()} | ConvertTo-Json -Compress); exit $pfCode }
}

# Any failure before child handoff closes this admission; queued plans remain WAITING.
$intentHandedOff = $false
try {

# Reserve before child creation. No PID/TTL/Force reclaim, including old prefix locks.
$briefHash = $review.briefSha256
$lockDir = Join-Path $Root 'var\grokbot-codex-runs\.locks'
New-Item -ItemType Directory -Force -Path $lockDir | Out-Null
$lockFile = Join-Path $lockDir "$briefHash.lock.json"
$legacyLock = Join-Path $lockDir ($briefHash.Substring(0,16)+'.lock.json')
if (Test-Path -LiteralPath $legacyLock) { @{ok=$false;reason='legacy_reservation_reconcile_required'}|ConvertTo-Json -Compress; exit 3 }
$runId = [guid]::NewGuid().ToString('N')
$taskLock = Join-Path $lockDir ("task-$LogicalTaskId.lock.json")
$runDir = Join-Path $Root "var\grokbot-codex-runs\$runId"
$meta = [ordered]@{ok=$true;state='LAUNCH_PENDING';reason='reserved';runId=$runId;runDir=$runDir;projectRoot=$Root;logicalTaskId=$LogicalTaskId;reviewId=$review.reviewId;reviewSessionId=$review.reviewSessionId;reviewEvidenceSha256=$review.evidenceSha256;reviewReceiptSha256=$reviewReceiptHash;briefSha256=$briefHash;briefHash=$briefHash;promptSha256=$null;targets=$review.targets;remediationRequests=$review.remediationRequests;pid=$null;sessionId=$null;exit=$null;startedAt=(Get-Date).ToString('o');endedAt=$null}
$meta.brief = $Brief; $meta.effort = $Effort; $meta.model = $Model
$meta.profile = $Profile; $meta.ephemeral = [bool]$Ephemeral
try { Reserve-Run $lockFile $meta } catch { @{ok=$false;reason='duplicate_brief_reserved';briefSha256=$briefHash}|ConvertTo-Json -Compress; exit 3 }
try { Reserve-Run $taskLock $meta } catch {
  $meta.state='REFUSED'; $meta.reason='duplicate_task_reserved'; Write-Record $lockFile $meta
  @{ok=$false;reason=$meta.reason}|ConvertTo-Json -Compress; exit 3
}
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
[IO.File]::WriteAllText((Join-Path $runDir 'BRIEF.txt'), $briefText, [Text.UTF8Encoding]::new($false))
$meta.promptSha256 = Hash-File (Join-Path $runDir 'BRIEF.txt')
Write-Record (Join-Path $runDir 'meta.json') $meta
# Recheck exact input/evidence/source and native admission immediately before handoff.
try {
  if ((Hash-File $ReviewReceipt) -cne $reviewReceiptHash) { throw 'review_changed_before_handoff' }
  $null = Read-Review
  $probeArgs = @($pfArgs | Where-Object { $_ -notin @('--register','--resume') })
  $pfOut = & python @probeArgs 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) { throw 'launch_admission_recheck' }
  $null = Read-Review
} catch {
  $meta.state='REFUSED'; $meta.reason=$_.Exception.Message
  Write-Record (Join-Path $runDir 'meta.json') $meta; Write-Record $lockFile $meta; Write-Record $taskLock $meta
  @{ok=$false;reason=$meta.reason}|ConvertTo-Json -Compress; exit 2
}
$events = Join-Path $runDir 'events.jsonl'
$last = Join-Path $runDir 'last_message.md'
$err = Join-Path $runDir 'stderr.txt'
$codexArgs = @('exec','-C',$Root,'--json','-o',$last,'-c',"model_reasoning_effort=`"$Effort`"")
if ($Profile) { $codexArgs += @('-p', $Profile) }
if ($Ephemeral) { $codexArgs += '--ephemeral' }
if ($Model) { $codexArgs += @('-m',$Model) }
$codexArgs += '-'
$summarizer = Join-Path $PSScriptRoot 'codex_run_summary.py'
$cmd = (Get-ChildItem (Join-Path $env:LOCALAPPDATA 'OpenAI\Codex\bin\*\codex.exe') -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName   # MODEL-SELFHEAL-20261018 bundled first
if (-not $cmd) { $cmd = (Get-Command codex -ErrorAction Stop).Source }
$psi = New-Object Diagnostics.ProcessStartInfo
$psi.FileName = 'powershell.exe'
$quoted = ($codexArgs | ForEach-Object { if ($_ -match '[\s"]') { "'" + ($_ -replace "'","''") + "'" } else { $_ } }) -join ' '
$exitFile = Join-Path $runDir 'exit_code.txt'
$briefCopy = Join-Path $runDir 'BRIEF.txt'
$handoffFile = Join-Path $runDir 'handoff.ready'
$recordFunction = ${function:Write-Record}.ToString()
$closeFunction = ${function:Close-Dispatch}.ToString()
$hashFunction = ${function:Hash-File}.ToString()
$rootFunction = ${function:Root-File}.ToString()
# All inserted paths are quoted as PowerShell literals, including apostrophes.
$q = @{}; foreach ($name in @('Brief','ReviewReceipt','briefCopy','cmd','events','err','exitFile','summarizer','Root','intentId','lockFile','taskLock','runDir','handoffFile')) { $q[$name] = (Get-Variable $name -ValueOnly) -replace "'","''" }
$child = @"
function Write-Record { $recordFunction }
function Close-Dispatch { $closeFunction }
function Hash-File { $hashFunction }
function Root-File { $rootFunction }
`$Root = '$($q.Root)'
[Console]::InputEncoding = [Text.UTF8Encoding]::new(`$false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new(`$false)
`$OutputEncoding = [Console]::InputEncoding
try {
  for (`$i=0; `$i -lt 100 -and -not (Test-Path -LiteralPath '$($q.handoffFile)'); `$i++) { Start-Sleep -Milliseconds 50 }
  if (-not (Test-Path -LiteralPath '$($q.handoffFile)')) { throw 'handoff_unconfirmed' }
  `$binding = Get-Content -LiteralPath '$($q.runDir)\meta.json' -Raw -Encoding UTF8 | ConvertFrom-Json
  if ((Hash-File '$($q.Brief)') -cne `$binding.briefSha256) { throw 'brief_changed_before_exec' }
  if ((Hash-File '$($q.ReviewReceipt)') -cne `$binding.reviewReceiptSha256) { throw 'review_changed_before_exec' }
  if ((Hash-File '$($q.briefCopy)') -cne `$binding.promptSha256) { throw 'payload_changed_before_exec' }
  foreach (`$target in `$binding.targets) {
    if ((Hash-File (Root-File `$target.path)) -cne `$target.sha256) { throw 'source_changed_before_exec' }
  }
  Get-Content -Raw -Encoding UTF8 '$($q.briefCopy)' | & '$($q.cmd)' $quoted 2> '$($q.err)' | Out-File -Encoding utf8 '$($q.events)'
  `$LASTEXITCODE | Out-File -Encoding ascii '$($q.exitFile)'
  if (Test-Path -LiteralPath '$($q.summarizer)') { python '$($q.summarizer)' '$($q.runDir)' | Out-Null }
} finally {
  Close-Dispatch '$($q.runDir)' '$($q.lockFile)' '$($q.taskLock)'
  python -B '$($q.Root)\scripts\orch\intent\intent.py' --root '$($q.Root)' done --session-id '$($q.intentId)' | Out-Null
}
"@
$psi.Arguments = '-NoProfile -ExecutionPolicy Bypass -EncodedCommand ' + [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($child))
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
try {
  $p = [Diagnostics.Process]::Start($psi)
  $intentHandedOff = $true
  $meta.pid = $p.Id; $meta.state = 'ACTIVE'; $meta.reason = 'handoff_ready'
  Write-Record (Join-Path $runDir 'meta.json') $meta; Write-Record $lockFile $meta; Write-Record $taskLock $meta
  [IO.File]::WriteAllText($handoffFile,$runId,[Text.UTF8Encoding]::new($false))
} catch {
  $meta.state='UNKNOWN'; $meta.reason='child_handoff_unconfirmed'
  Write-Record (Join-Path $runDir 'meta.json') $meta; Write-Record $lockFile $meta; Write-Record $taskLock $meta
  throw 'child_handoff_unconfirmed'
}
if ($Wait) { $p.WaitForExit(); Get-Content -LiteralPath (Join-Path $runDir 'meta.json') -Raw -Encoding UTF8 }
else { $meta | ConvertTo-Json -Depth 20 -Compress }
} finally {
  if (-not $intentHandedOff) {
    & python -B (Join-Path $Root 'scripts\orch\intent\intent.py') --root $Root done --session-id $intentId --status ABANDONED | Out-Null
  }
}
