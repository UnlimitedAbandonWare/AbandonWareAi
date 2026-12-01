#requires -Version 5.1
<#
DEMO1-DOT-Bounded-Autonomy tick wrapper (t337u-06 trigger-integrator).

One bounded evaluation per invocation. The scheduled task DEMO1-DOT-Bounded-Autonomy
supplies cadence (every 10 minutes, hard expiry 24h from activation,
MultipleInstances=IgnoreNew, current user, runLevel Limited). This script never
loops: each run exits after one gate evaluation plus at most one invoke of the
t337u-01 core CLI (scripts/dot_bounded_autonomy.py, public API plan_tick).

Goal text is untrusted data - the wrapper only copies bounded fields into the
core goals.v1 shape and never executes goal text or builds shell strings from
it. The core (01) owns admission, the shared content-hash lock, goal
serialization, and the dot-cli kit launch; this wrapper owns only the Windows
trigger, the cheap pre-gates, and the 07->01 schema adapter.

Gate order (first failure wins, recorded as decision reason):
  STOP -> EXPIRED -> CORE_MISSING -> GOALS_MISSING|GOALS_BAD_JSON ->
  NO_READY -> BUSY -> RESOURCES_LOW -> INVOKE.

State (generated runtime metadata only, under var/dot-bounded-autonomy):
  activated.json   {activatedAt}            - written at registration/first tick
  STOP             any content              - presence halts all new work
  tick-log.jsonl   one JSON line per tick   - decision + evidence, never secrets
  tick-last.json   last decision summary    - NOTE: state.json belongs to the 01
                                              core (single publisher); never written here
  GOALS.json       adapted goals.v1 rows    - translated from the source goals doc

Usage:
  powershell -NoProfile -File scripts\dot_autonomy_tick.ps1            # one tick
  ... -DryRun                                                        # decide + core --dry-run, never execute
#>
param(
  [switch]$DryRun,
  [string]$Root = 'C:\AbandonWare\demo-1\demo-1\src',
  [string]$StateDir = '',
  [string]$GoalsPath = '',
  [string[]]$CoreArgs = @(),
  [int]$MaxJobs = 3,
  [int]$MinFreeMB = 4096,
  [int]$ExpiryHours = 24,
  [string]$TickId = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

$Root = [IO.Path]::GetFullPath($Root).TrimEnd('\')
if (-not (Test-Path -LiteralPath $Root -PathType Container)) { Write-Output '{"schema":"awx.dot-autonomy-tick.v1","decision":"WRAPPER_FATAL","reason":"root_missing"}'; exit 2 }
if (-not $StateDir) { $StateDir = Join-Path $Root 'var\dot-bounded-autonomy' }
if (-not $GoalsPath) { $GoalsPath = Join-Path $Root 'data\agent-handoff\t337u\07-goals\GOALS.json' }
if (-not $TickId) { $TickId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8) }
$now = [DateTimeOffset]::UtcNow
$AdaptedGoalsPath = Join-Path $StateDir 'GOALS.json'

$KIND_MAP = @{
  'test' = 'test-regression'; 'review' = 'evidence'; 'decision' = 'evidence'
  'patch' = 'patch'; 'test-regression' = 'test-regression'; 'source-failure' = 'source-failure'
  'queued-brief' = 'queued-brief'; 'integration' = 'integration'; 'evidence' = 'evidence'; 'verify' = 'verify'
}
$PRIORITY_MAP = @{ 'high' = 2; 'medium' = 3; 'low' = 4 }

function Write-JsonFile([string]$Path, $Obj) {
  $dir = Split-Path $Path -Parent
  if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
  $tmp = $Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
  [IO.File]::WriteAllText($tmp, ($Obj | ConvertTo-Json -Depth 20 -Compress), [Text.UTF8Encoding]::new($false))
  if (Test-Path -LiteralPath $Path) { [IO.File]::Replace($tmp, $Path, [NullString]::Value) } else { [IO.File]::Move($tmp, $Path) }
}
function Append-TickLog($Record) {
  New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
  $line = ($Record | ConvertTo-Json -Depth 20 -Compress)
  [IO.File]::AppendAllText((Join-Path $StateDir 'tick-log.jsonl'), $line + "`n", [Text.UTF8Encoding]::new($false))
}
function Find-CoreModule {
  # Mirrors t337u-03 producerContract.searchOrder: env override -> lane dir -> scripts -> var state dir.
  $candidates = @()
  if ($env:T337U01_MODULE) { $candidates += $env:T337U01_MODULE }
  $candidates += (Join-Path $Root 'data\agent-handoff\t337u\01-*.py')
  $candidates += (Join-Path $Root 'data\agent-handoff\t337u\01-*\*.py')
  $candidates += (Join-Path $Root 'data\agent-handoff\t337u\01-*\*\*.py')
  $candidates += (Join-Path $Root 'scripts\*.py')
  $candidates += (Join-Path $StateDir '*.py')
  $candidates += (Join-Path $StateDir '*\*.py')
  foreach ($pat in $candidates) {
    foreach ($f in Get-ChildItem -Path $pat -File -ErrorAction SilentlyContinue) {
      try { if (Select-String -LiteralPath $f.FullName -Pattern 'def\s+plan_tick\s*\(' -Quiet) { return $f.FullName } } catch {}
    }
  }
  return $null
}
function Convert-TestCommand([string]$Cmd, [string]$GoalId) {
  # Core allowlist (COMMAND_RULES): single --tests Fqcn or python -B file.py only.
  if (-not $Cmd) { return $null }
  $c = $Cmd.Trim()
  if ($c -match '^(python(\.exe)?\s+-B\s+-m\s+unittest\s+[A-Za-z_][\w.]*|python(\.exe)?\s+-B\s+[\w./\\-]+\.py|\.?[\\/]?gradlew(\.bat)?\s+test\s+--tests\s+"?[\w.*]+"?\s*(--console=plain)?)') {
    if ($c -match '[;&|><`$\r\n{}()\[\]]') { return $null }
    return $c
  }
  # Rebuild gradle multi-flag commands into the allowlisted single-test form.
  $m = [regex]::Match($c, '--tests\s+([A-Za-z_][\w.*]*)')
  if ($m.Success) { return '.\gradlew.bat test --tests ' + $m.Groups[1].Value + ' --console=plain' }
  return $null
}
function Get-DependsCount($g) {
  if (-not $g -or -not $g.PSObject.Properties['depends_on'] -or -not $g.depends_on) { return 0 }
  return @($g.depends_on).Count
}
function Convert-Goal($g) {
  # 07-goals schema -> awx.dot-bounded-autonomy.goals.v1. Fields not translated are dropped on purpose.
  $adapted = [ordered]@{}
  $adapted.id = [string]$g.id
  $adapted.provenActionable = ($g.status -ceq 'READY' -and (Get-DependsCount $g) -eq 0)
  $adapted.ownProject = $true
  $kind = [string]$g.kind
  $adapted.kind = if ($KIND_MAP.ContainsKey($kind)) { $KIND_MAP[$kind] } else { 'evidence' }
  $title = [string]$g.goal
  if (-not $title) { $title = [string]$g.id }
  if ($title.Length -gt 160) { $title = $title.Substring(0, 160) }
  $adapted.title = ($title -replace "[`r`n`t\x00-\x1f]", ' ').Trim()
  $adapted.allowedFiles = @($g.allowed_files | ForEach-Object { ([string]$_).Trim() })
  $hashes = @{}
  if ($g.expected_preimagehash) {
    foreach ($p in $g.expected_preimagehash.PSObject.Properties) {
      $v = [string]$p.Value
      if ($v -ceq 'ABSENT') { $hashes[$p.Name] = $null }
      elseif ($v -match '^sha256:([0-9a-fA-F]{64})$') { $hashes[$p.Name] = $Matches[1].ToLower() }
      elseif ($v -match '^[0-9a-fA-F]{64}$') { $hashes[$p.Name] = $v.ToLower() }
    }
  }
  $adapted.targetHashes = $hashes
  $cmd = Convert-TestCommand ([string]$g.focused_test) ([string]$g.id)
  if ($cmd) { $adapted.testCommand = $cmd }
  $ev = ''
  if ($g.evidence) { $ev = (($g.evidence | ForEach-Object { ([string]$_).Trim() }) -join ' | ') }
  $hint = [string]$g.firstJobSkillHint
  $ev = ($ev + ' | src: ' + $GoalsPath.Substring($Root.Length + 1) + '#' + $g.id + $(if ($hint) { ' hint: ' + $hint } else { '' }))
  if ($ev.Length -gt 200) { $ev = $ev.Substring(0, 200) }
  $adapted.evidence = $ev
  $pri = [string]$g.priority
  $adapted.priority = if ($PRIORITY_MAP.ContainsKey($pri)) { $PRIORITY_MAP[$pri] } else { 3 }
  if ($g.expiresKST) { try { $adapted.deadlineUtc = [DateTimeOffset]::Parse($g.expiresKST).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss+00:00') } catch {} }
  $adapted.issuer = 't337u-06-adapter'
  return $adapted
}
function Get-EligibleGoals($Doc) {
  $eligible = @(); $rejected = @{}
  foreach ($g in @($Doc.goals)) {
    if ($g.status -cne 'READY') { $rejected[$g.id] = 'status_' + $g.status; continue }
    if ((Get-DependsCount $g) -gt 0) { $rejected[$g.id] = 'depends_on_unmet'; continue }
    if ($g.expiresKST) {
      try { if ([DateTimeOffset]::Parse($g.expiresKST) -le $now) { $rejected[$g.id] = 'expired'; continue } } catch { $rejected[$g.id] = 'expires_unparsed' }
    }
    $eligible += $g
  }
  return @{ eligible = $eligible; rejected = $rejected }
}
function Get-ActiveDotJobs {
  # DOT-owned codex exec children (not app-server/exec-server daemons) + ACTIVE dispatch metas.
  $jobs = @{}
  try {
    Get-CimInstance Win32_Process -Filter "Name='codex.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -match '\bexec\b' -and $_.CommandLine -notmatch 'exec-server|app-server' } |
      ForEach-Object { $jobs['pid:' + $_.ProcessId] = @{ pid = $_.ProcessId; kind = 'codex-exec' } }
  } catch {}
  $runs = Join-Path $Root 'var\grokbot-codex-runs'
  foreach ($meta in Get-ChildItem -Path $runs -Filter 'meta.json' -Recurse -ErrorAction SilentlyContinue) {
    try {
      $m = Get-Content -LiteralPath $meta.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
      if ($m.state -ceq 'ACTIVE' -and $m.pid) { $jobs['meta:' + $m.runId] = @{ pid = $m.pid; kind = 'dispatch-meta' } }
    } catch {}
  }
  return $jobs
}

$decision = $null; $reason = ''; $detail = [ordered]@{ tickId = $TickId; dryRun = [bool]$DryRun }
$stopFile = Join-Path $StateDir 'STOP'
$activatedFile = Join-Path $StateDir 'activated.json'

# gate 1: STOP
if (Test-Path -LiteralPath $stopFile) { $decision = 'NOOP'; $reason = 'STOP' }
# gate 2: activation / expiry
if (-not $decision) {
  $activatedAt = $null
  if (Test-Path -LiteralPath $activatedFile) {
    try { $activatedAt = [DateTimeOffset]::Parse((Get-Content -LiteralPath $activatedFile -Raw -Encoding UTF8 | ConvertFrom-Json).activatedAt) } catch {}
  }
  if (-not $activatedAt) {
    $activatedAt = $now
    New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
    Write-JsonFile $activatedFile @{ activatedAt = $now.ToString('o'); task = 'DEMO1-DOT-Bounded-Autonomy' }
    $detail.activationWritten = $true
  }
  $detail.activatedAt = $activatedAt.ToString('o')
  $detail.expiresAt = $activatedAt.AddHours($ExpiryHours).ToString('o')
  if ($now -gt $activatedAt.AddHours($ExpiryHours)) { $decision = 'NOOP'; $reason = 'EXPIRED' }
}
# gate 3: core module present (t337u-01 plan_tick producer)
$core = $null
if (-not $decision) {
  $core = Find-CoreModule
  $detail.core = if ($core) { $core.Substring($Root.Length + 1) } else { $null }
  if (-not $core) { $decision = 'NOOP'; $reason = 'CORE_MISSING' }
}
# gate 4: goals doc readable + READY filter
$eligible = @(); $rejected = @{}
if (-not $decision) {
  if (-not (Test-Path -LiteralPath $GoalsPath -PathType Leaf)) { $decision = 'NOOP'; $reason = 'GOALS_MISSING' }
  else {
    try {
      $doc = Get-Content -LiteralPath $GoalsPath -Raw -Encoding UTF8 | ConvertFrom-Json
      $sel = Get-EligibleGoals $doc
      $eligible = $sel.eligible; $rejected = $sel.rejected
      $detail.goalsPath = $GoalsPath.Substring($Root.Length + 1)
      $detail.goalTotal = @($doc.goals).Count
      $detail.readyCount = $eligible.Count
      $detail.rejected = $rejected
      if ($eligible.Count -eq 0) { $decision = 'NOOP'; $reason = 'NO_READY' }
    } catch { $decision = 'NOOP'; $reason = 'GOALS_BAD_JSON' }
  }
}
# gate 5: capacity (active DOT jobs vs cap)
$active = @{}
if (-not $decision) {
  $active = Get-ActiveDotJobs
  $detail.activeJobs = $active.Count
  $detail.activeIds = @($active.Keys | Sort-Object)
  $detail.maxJobs = $MaxJobs
  if ($active.Count -ge $MaxJobs) { $decision = 'NOOP'; $reason = 'BUSY' }
}
# gate 6: resources (free RAM floor)
if (-not $decision) {
  $freeMB = 0
  try { $freeMB = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024, 0) } catch {}
  $detail.freeMB = $freeMB; $detail.minFreeMB = $MinFreeMB
  if ($freeMB -lt $MinFreeMB) { $decision = 'NOOP'; $reason = 'RESOURCES_LOW' }
}
# adapt + invoke: write goals.v1 rows, one core call, never a loop
$invoke = $null
if (-not $decision) {
  $slots = [math]::Min($MaxJobs - $active.Count, $eligible.Count)
  $detail.slots = $slots
  $detail.selectedIds = @($eligible | Select-Object -First $slots | ForEach-Object { $_.id })
  $adaptedDoc = [ordered]@{
    schemaVersion = 'awx.dot-bounded-autonomy.goals.v1'
    adaptedFrom = $GoalsPath.Substring($Root.Length + 1)
    adaptedAt = $now.ToString('o')
    adapter = 'dot_autonomy_tick.ps1'
    goals = @($doc.goals | ForEach-Object { Convert-Goal $_ })
  }
  Write-JsonFile $AdaptedGoalsPath $adaptedDoc
  $detail.adaptedGoalsPath = $AdaptedGoalsPath.Substring($Root.Length + 1)
  $args0 = if ($CoreArgs.Count -gt 0) { $CoreArgs } else {
    @('--root', $Root, '--goals', $AdaptedGoalsPath, '--max-codex', "$MaxJobs", 'tick', $(if ($DryRun) { '--dry-run' } else { '--execute' }))
  }
  $detail.invokeArgs = @('-B', $core) + $args0
  if ($DryRun) {
    $decision = 'INVOKE'; $reason = 'DRYRUN'
    $out = ''; $code = -1
    try {
      $out = (& python -B $core @args0 2>&1 | Out-String).Trim()
      $code = $LASTEXITCODE
    } catch { $out = $_.Exception.Message; $code = -2 }
    $sha = $null
    if ($out.Length -gt 0) { $h = [Security.Cryptography.SHA256]::Create(); try { $sha = ([BitConverter]::ToString($h.ComputeHash([Text.Encoding]::UTF8.GetBytes($out)))).Replace('-','').ToLowerInvariant() } finally { $h.Dispose() } }
    $invoke = @{ coreExit = $code; stdoutBytes = $out.Length; stdoutSha256 = $sha; mode = 'dry-run' }
    $detail.coreExit = $code
  } else {
    $decision = 'INVOKE'; $reason = 'EXEC'
    $out = ''; $code = -1
    try {
      $out = (& python -B $core @args0 2>&1 | Out-String).Trim()
      $code = $LASTEXITCODE
    } catch { $out = $_.Exception.Message; $code = -2 }
    $sha = $null
    if ($out.Length -gt 0) { $h = [Security.Cryptography.SHA256]::Create(); try { $sha = ([BitConverter]::ToString($h.ComputeHash([Text.Encoding]::UTF8.GetBytes($out)))).Replace('-','').ToLowerInvariant() } finally { $h.Dispose() } }
    $invoke = @{ coreExit = $code; stdoutBytes = $out.Length; stdoutSha256 = $sha; mode = 'execute' }
    $detail.coreExit = $code
  }
}
$record = [ordered]@{
  schema = 'awx.dot-autonomy-tick.v1'; tickId = $TickId; ts = $now.ToString('o')
  decision = $decision; reason = $reason; detail = $detail
}
if ($invoke) { $record.invoke = $invoke }
Append-TickLog $record
Write-JsonFile (Join-Path $StateDir 'tick-last.json') @{ lastTickId = $TickId; lastDecision = $decision; lastReason = $reason; activatedAt = $detail.activatedAt; expiresAt = $detail.expiresAt; at = $now.ToString('o') }
Write-Output ($record | ConvertTo-Json -Depth 20 -Compress)
exit 0
