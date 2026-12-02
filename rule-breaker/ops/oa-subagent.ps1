#requires -Version 5.1
<#
.SYNOPSIS
  oa-subagent — 평시 OAuth 하위 에이전트 런처 (judge|reviewer|fixer|explorer via `codex exec`).

.DESCRIPTION
  ChatGPT OAuth 로그인(gpt-6.2-sol)으로 하위 에이전트 하나를 띄운다. 토큰/자격증명 파일은 절대 열지 않고
  `codex login status` 출력만 본다. 시작 전 pc_codex_gate.ps1 Assert-PcCodexSlot로 슬롯을 확인하고,
  만석(pc_codex_cap)이면 30초 간격 최대 10분 기다린 뒤 GATE_TIMEOUT으로 끝낸다. 프로세스는 절대 kill하지 않는다.
  401/403/429/usage limit은 재시도 없이 errorClass만 meta.json에 남긴다.
  -DryRun은 실행할 명령줄만 출력하고 아무것도 실행하지 않는다(로그인/게이트 확인도 건너뜀).

.EXAMPLE
  powershell -NoProfile -File ops\oa-subagent.ps1 -Role judge -Prompt brief.md -Workdir . -DryRun
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [ValidateSet('judge', 'reviewer', 'fixer', 'explorer')]
  [string]$Role,
  [Parameter(Mandatory = $true)][string]$Prompt,
  [Parameter(Mandatory = $true)][string]$Workdir,
  [ValidateSet('high', 'ultra')][string]$Effort = 'ultra',
  [int]$GateWaitSec = 600,
  [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$rbRoot = Split-Path -Parent $PSScriptRoot
$gateScript = 'C:\Users\nninn\grokbot-tools\agent-pool\pc_codex_gate.ps1'
$personaFile = Join-Path $rbRoot 'personas\judge-sol.md'
$model = 'gpt-6.2-sol'
$sandbox = if ($Role -eq 'fixer') { 'workspace-write' } else { 'read-only' }
$ts = Get-Date -Format 'yyyyMMdd-HHmmss'
$runDir = Join-Path $rbRoot ("runs\${ts}_${Role}_" + [guid]::NewGuid().ToString('N'))
$lastMd = Join-Path $runDir 'last.md'
$workdirPath = (Resolve-Path -LiteralPath $Workdir).Path
$promptPath = (Resolve-Path -LiteralPath $Prompt).Path
$script:t0 = Get-Date -Format 'yyyy-MM-dd HH:mm KST'
$codexArgs = @('exec', '--skip-git-repo-check', '-C', $workdirPath, '--json', '-o', $lastMd,
  '-m', $model, '-c', "model_reasoning_effort=`"$Effort`"", '-s', $sandbox, '-')

if ($DryRun) { Write-Output ('codex ' + ($codexArgs -join ' ')); exit 0 }

function Write-Meta([int]$code, [string]$errClass) {
  New-Item -ItemType Directory -Force -Path $runDir | Out-Null
  $m = [ordered]@{
    role = $Role; model = "$model@$Effort"; sandbox = $sandbox
    workdir = $workdirPath; prompt = $promptPath; runDir = $runDir
    startedKst = $script:t0; endedKst = (Get-Date -Format 'yyyy-MM-dd HH:mm KST')
    exit = $code; errorClass = $errClass
  }
  [IO.File]::WriteAllText((Join-Path $runDir 'meta.json'), ($m | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
}

function Get-Persona([string]$r) {
  $roles = @('judge', 'reviewer', 'fixer', 'explorer')
  $lines = [IO.File]::ReadAllLines($personaFile)
  $start = if ($r -eq 'judge') { 0 } else { -1 }
  $end = $lines.Count
  for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match '^##\s+(\S+)') {
      $n = $Matches[1].ToLower()
      if ($n -eq $r) { $start = $i }
      elseif ($start -ge 0 -and $i -gt $start -and $roles -contains $n) { $end = $i; break }
    }
  }
  if ($start -lt 0) { throw "persona section '$r' missing in personas\judge-sol.md" }
  return ($lines[$start..($end - 1)] -join "`n")
}

try {
# Native stderr is a normal output stream on Windows PowerShell 5.1;
# inspect the exit code ourselves rather than treating stderr as a script exception.
$savedPreference = $ErrorActionPreference
try {
  $ErrorActionPreference = 'Continue'
  $loginOut = (& codex login status 2>&1 | ForEach-Object { $_.ToString() } | Out-String)
  $loginCode = $LASTEXITCODE
} finally { $ErrorActionPreference = $savedPreference }
if ($loginCode -ne 0 -or $loginOut -notmatch '(?im)^\s*Logged in using ChatGPT\s*$') {
  Write-Meta 2 'codex_not_chatgpt_login'
  [Console]::Error.WriteLine('codex login status is not ChatGPT OAuth — refusing to launch')
  exit 2
}

# 2) PC 슬롯 게이트 — 만석이면 30초 간격 최대 GateWaitSec(기본 600초), 초과 시 GATE_TIMEOUT. kill 금지.
. $gateScript
$waited = 0
while ($true) {
  $g = Assert-PcCodexSlot
  if ($g.ok) { break }
  if ($g.reason -ne 'pc_codex_cap') {
    Write-Meta 3 "codex_gate_refused $($g.reason)"
    [Console]::Error.WriteLine("gate refused: $($g.reason)")
    exit 3
  }
  if ($waited -ge $GateWaitSec) {
    Write-Meta 4 'GATE_TIMEOUT'
    [Console]::Error.WriteLine("GATE_TIMEOUT after ${GateWaitSec}s")
    exit 4
  }
  $step = [Math]::Min(30, $GateWaitSec - $waited)
  Start-Sleep -Seconds $step
  $waited += $step
}

# 3) 실행 — stdin = 역할 페르소나 + 프롬프트. 결과는 runs\<ts>_<role>_<id>\ 에 기록.
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$stdinText = (Get-Persona $Role) + "`n`n---`n" + [IO.File]::ReadAllText($promptPath)
$OutputEncoding = [Text.UTF8Encoding]::new($false)
$events = Join-Path $runDir 'events.jsonl'
$errLog = Join-Path $runDir 'stderr.log'
$savedPreference = $ErrorActionPreference
try {
  $ErrorActionPreference = 'Continue'
  $stdinText | & codex @codexArgs > $events 2> $errLog
  $code = $LASTEXITCODE
} finally { $ErrorActionPreference = $savedPreference }

# 4) 분류 — 401/403/429/usage limit 줄이 보이면 재시도 없이 errorClass 기록 후 종료.
$errText = if (Test-Path $errLog) { [IO.File]::ReadAllText($errLog) } else { '' }
$failureText = $errText
# Only failure events count; ordinary assistant text may discuss an HTTP status.
foreach ($line in [IO.File]::ReadAllLines($events)) {
  try {
    $event = $line | ConvertFrom-Json
    if ($event.type -in @('error', 'turn.failed')) { $failureText += "`n" + ($event | ConvertTo-Json -Compress -Depth 8) }
  } catch { <# Non-JSON diagnostics are not failure events. #> }
}
if ($failureText -match '(?i)\b(401|403|429)\b|rate.?limit|usage.?limit|unauthori') {
  Write-Meta 5 'codex_auth_or_rate_limit_no_retry'
  exit 5
}
Write-Meta $code $(if ($code -eq 0) { 'none' } else { "codex_exit_$code" })
exit $code
} catch {
  Write-Meta 1 'launcher_error'
  [Console]::Error.WriteLine('launcher_error')
  exit 1
}
