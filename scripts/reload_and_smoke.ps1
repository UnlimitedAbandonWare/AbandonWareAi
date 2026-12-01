#requires -Version 5.1
<#
.SYNOPSIS
  reload_and_smoke.ps1 - one-shot ELEVATED 18180 reload + post-reload smoke.
  Staged 2026-10-19 for the go-live of the 49-file unserved backlog.

.DESCRIPTION
  Run from an ELEVATED PowerShell prompt at the repo root. Reuses existing
  pieces only - nothing here re-implements them:
    1. preflight: var\live-test\active.json absent, Gradle slot free,
       no live source-edit lease (source_edit_session.ps1 -Action status -Json)
    2. compile check: gradlew.bat compileJava compileTestJava --offline
    3. reload: Start-RAG.bat -> start_rag_stack.ps1 -MetaDisplay -ForceRestart
       -DevWatch -Preload (Start-RAG.bat:20-22)
    4. wait for HTTP 200 on /chat, then model_default_probe.py --ready
    5. smoke: devin-post-reload-smoke-20261019 smoke.py modes get/send/display
       (SMOKE_v10 items 1,2,4,8a; MANUAL items stay manual)
    6. one summary line + rollback hint (RELOAD_GO_v10 R1/R2)

  -DryRun prints every step and touches nothing (no child process, no socket).
  Refuses non-elevated real runs: the JVM on 18180 was started elevated, so a
  non-elevated Stop-Process inside ForceRestart would be denied
  (devin-reload-readiness-v10-20261019 FOR_CODEX.md item 2, RELOAD_GO_v10 item 7).

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\reload_and_smoke.ps1 -DryRun
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\reload_and_smoke.ps1
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$SkipChatSend,
    [int]$ReadyTimeoutSec = 600,
    [string]$BaseUrl = 'http://127.0.0.1:18180',
    [string]$ExpectV = 'admission-429-failclosed-20261019',
    [string]$SmokeKit = 'data\agent-handoff\devin-post-reload-smoke-20261019\smoke.py',
    [string]$RunDir = '',
    [string]$PythonExe = 'python'
)

$ErrorActionPreference = 'Stop'
$script:Root = Split-Path -Parent $PSScriptRoot
if (-not $RunDir) {
    $RunDir = Join-Path $script:Root 'data\agent-handoff\devin-reload-oneshot-20261019\user-run'
}
$script:Results = New-Object 'System.Collections.Generic.List[object]'

function Add-Result([string]$Name, [string]$Verdict, [string]$Why) {
    $script:Results.Add([pscustomobject]@{ Name = $Name; Verdict = $Verdict; Why = $Why })
    Write-Host ("[{0}] {1} - {2}" -f $Verdict, $Name, $Why)
}

function Stop-Brief([string]$Why, [int]$Code) {
    Write-Host "[ABORT] $Why"
    Write-Host '[HINT] rollback lane: data\agent-handoff\devin-reload-readiness-v10-20261019\RELOAD_GO_v10.md (R1 kill-switch env flags, R2 var\backup\codex-judge*-20261019 restore + rebuild)'
    exit $Code
}

function Test-IsElevated {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        return ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { return $false }
}

$slotFile  = 'data\agent-queue\java-gradle-slot.md'
$leaseTool = '__patch_drop__\source_edit_session.ps1'
$readyTool = 'scripts\model_default_probe.py'

Write-Host '=== reload_and_smoke.ps1 (staged 2026-10-19) ==='
Write-Host ("root={0} dryRun={1} base={2} runDir={3}" -f $script:Root, $DryRun.IsPresent, $BaseUrl, $RunDir)

# --- step 0: root guard -----------------------------------------------------
foreach ($n in @('Start-RAG.bat', 'scripts\start_rag_stack.ps1', 'gradlew.bat', $leaseTool, $readyTool)) {
    if (-not (Test-Path (Join-Path $script:Root $n))) { Stop-Brief "root guard: missing $n (run from the repo root)" 2 }
}
Add-Result 'rootGuard' 'PASS' 'launcher+tools present'

# --- elevation gate ----------------------------------------------------------
$elevated = Test-IsElevated
if (-not $elevated -and -not $DryRun) {
    Write-Host '[REFUSE] not elevated: the 18180 JVM (pid 44988) was started elevated; a non-elevated ForceRestart stop is denied.'
    Write-Host '[REFUSE] open an ELEVATED PowerShell, Set-Location to the repo root, re-run this file. Preview first with -DryRun.'
    exit 3
}
if (-not $elevated) { Write-Host '[DRY] not elevated - allowed because -DryRun runs no commands' }

# --- -DryRun: print every step, touch nothing --------------------------------
if ($DryRun) {
    Write-Host '[DRY] preflight 1/3 require-absent : Test-Path var\live-test\active.json'
    Write-Host "[DRY] preflight 2/3 slot-free      : (Get-Content $slotFile -TotalCount 1) -match '^free'"
    Write-Host "[DRY] preflight 3/3 no-live-lease  : powershell -File $leaseTool -Action status -Json -> sourceLeaseActiveCount -eq 0"
    Write-Host '[DRY] compile check                : .\gradlew.bat compileJava compileTestJava --offline'
    Write-Host '[DRY] reload (elevated)            : .\Start-RAG.bat  # -MetaDisplay -ForceRestart -DevWatch -Preload via Start-RAG.bat:20'
    Write-Host "[DRY] wait 200                     : poll GET $BaseUrl/chat until 200, timeout ${ReadyTimeoutSec}s"
    Write-Host "[DRY] ready gate                   : python -B $readyTool --ready -> NOVA_READY=READY"
    Write-Host "[DRY] smoke get                    : python -B $SmokeKit --mode get --expect-v $ExpectV --out $RunDir\served-after.json"
    if ($SkipChatSend) { Write-Host '[DRY] smoke send                   : SKIPPED (-SkipChatSend)' }
    else               { Write-Host "[DRY] smoke send                   : python -B $SmokeKit --mode send --out $RunDir\send.json" }
    Write-Host "[DRY] smoke display                : python -B $SmokeKit --mode display --out $RunDir\display.json"
    Write-Host '[DRY] summary                      : RELOAD_AND_SMOKE verdict line + rollback hint; exit code = worst stage'
    Write-Host '[DRY] done - no process spawned, no port touched'
    exit 0
}

# --- preflight ---------------------------------------------------------------
if (Test-Path (Join-Path $script:Root 'var\live-test\active.json')) {
    Stop-Brief 'preflight: var\live-test\active.json present (live-test-window-active; launcher would refuse anyway)' 2
}
Add-Result 'preflight.liveTestWindow' 'PASS' 'active.json absent'

$slotPath = Join-Path $script:Root $slotFile
if (-not (Test-Path $slotPath)) { Stop-Brief "preflight: $slotFile missing" 2 }
$slotLine = [string](Get-Content $slotPath -TotalCount 1)
if ($slotLine -notmatch '^\s*free\b') { Stop-Brief "preflight: gradle slot busy -> $slotLine" 2 }
Add-Result 'preflight.gradleSlot' 'PASS' "slot line: $slotLine"

$smokePath = $SmokeKit
if (-not [IO.Path]::IsPathRooted($smokePath)) { $smokePath = Join-Path $script:Root $smokePath }
if (-not (Test-Path $smokePath)) { Stop-Brief "smoke kit missing: $SmokeKit" 2 }
$pythonCommand = Get-Command $PythonExe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $pythonCommand) { Stop-Brief "Python executable unavailable: $PythonExe (smoke kit + ready gate need it)" 2 }
$pythonPath = $pythonCommand.Source

$leaseOut = & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $script:Root $leaseTool) -Action status -Json
$leaseSummary = $null
foreach ($line in @($leaseOut)) {
    try { $o = $line | ConvertFrom-Json } catch { continue }
    if ($null -ne $o.sourceLeaseActiveCount) { $leaseSummary = $o }
}
if ($null -eq $leaseSummary) { Stop-Brief 'preflight: lease status JSON unreadable (source_edit_session status)' 2 }
if ($leaseSummary.sourceLeaseActiveCount -gt 0) {
    Stop-Brief ("preflight: live source lease(s) active -> " + ($leaseSummary.sourceLeaseActiveTopics -join ',')) 2
}
Add-Result 'preflight.leases' 'PASS' ("sourceLeaseActiveCount=0 blocking=" + $leaseSummary.sourceLeaseBlockingCount)

# --- compile check -----------------------------------------------------------
Write-Host '[STEP] compile: gradlew.bat compileJava compileTestJava --offline'
Push-Location $script:Root
try {
    & (Join-Path $script:Root 'gradlew.bat') compileJava compileTestJava --offline
    if ($LASTEXITCODE -ne 0) { Stop-Brief "compile exit=$LASTEXITCODE" 4 }
} finally { Pop-Location }
Add-Result 'compile' 'PASS' 'exit 0'

# --- reload ------------------------------------------------------------------
Write-Host '[STEP] reload: Start-RAG.bat (elevated ForceRestart + DevWatch)'
$env:AWX_RAG_NO_PAUSE = '1'
Push-Location $script:Root
try {
    & (Join-Path $script:Root 'Start-RAG.bat') | Tee-Object -Variable launcherOutput | Out-Host
    $launcherExit = $LASTEXITCODE
    # A concurrent launcher owns the mutex; only readiness and smoke can validate it.
    $launcherBusy = ($launcherOutput -join "`n") -match '(?m)^\S+ \S+ \[PREFLIGHT\] FAILED reason=launcher-already-running(?:\s|$)'
    if ($launcherExit -ne 0 -and -not $launcherBusy) { Stop-Brief "Start-RAG exit=$launcherExit" 5 }
} finally { Pop-Location }
if ($launcherExit -eq 0) { Add-Result 'reload' 'PASS' 'Start-RAG exit 0' }
else { Add-Result 'reload' 'INFO' 'concurrent launcher; health, ready and smoke gates still required' }

# --- wait for 200 ------------------------------------------------------------
Write-Host "[STEP] wait: GET $BaseUrl/chat until HTTP 200 (timeout ${ReadyTimeoutSec}s)"
$deadline = (Get-Date).AddSeconds($ReadyTimeoutSec)
$ok200 = $false
while ((Get-Date) -lt $deadline) {
    try {
        $r = Invoke-WebRequest -Uri "$BaseUrl/chat" -UseBasicParsing -TimeoutSec 10
        if ($r.StatusCode -eq 200) { $ok200 = $true; break }
    } catch { Start-Sleep -Seconds 5 }
}
if (-not $ok200) { Stop-Brief "no HTTP 200 on $BaseUrl/chat within ${ReadyTimeoutSec}s" 6 }
Add-Result 'wait200' 'PASS' 'GET /chat = 200'

# --- ready gate ----------------------------------------------------------------
$readyOut = & $pythonPath -B (Join-Path $script:Root $readyTool) --ready 2>&1 | Out-String
if ($LASTEXITCODE -ne 0 -or $readyOut -notmatch 'NOVA_READY=READY') { Stop-Brief ("ready gate not READY: " + $readyOut.Trim()) 6 }
Add-Result 'readyGate' 'PASS' (($readyOut.Trim() -split "`n")[-1])

# --- smoke ---------------------------------------------------------------------
New-Item -ItemType Directory -Force $RunDir | Out-Null

& $pythonPath -B $smokePath --mode get --base $BaseUrl --root $script:Root --expect-v $ExpectV --out (Join-Path $RunDir 'served-after.json')
$getExit = $LASTEXITCODE
$getVerdict = 'FAIL'; if ($getExit -eq 0) { $getVerdict = 'PASS' }
Add-Result 'smoke.get' $getVerdict "exit=$getExit out=served-after.json"
if ($getExit -ne 0) { Stop-Brief 'smoke get FAIL (fail lane: items 1-2) -> rollback R2' 7 }

if (-not $SkipChatSend) {
    & $pythonPath -B $smokePath --mode send --base $BaseUrl --root $script:Root --out (Join-Path $RunDir 'send.json')
    $sendExit = $LASTEXITCODE
    $sendVerdict = 'FAIL'; if ($sendExit -eq 0) { $sendVerdict = 'PASS' }
    Add-Result 'smoke.send' $sendVerdict "exit=$sendExit out=send.json"
    if ($sendExit -ne 0) { Stop-Brief 'smoke send FAIL (fail lane: item 4) -> rollback R2' 8 }
} else {
    Add-Result 'smoke.send' 'SKIPPED' '-SkipChatSend'
}

& $pythonPath -B $smokePath --mode display --base $BaseUrl --root $script:Root --out (Join-Path $RunDir 'display.json')
$dispExit = $LASTEXITCODE
$dispVerdict = 'FAIL'; if ($dispExit -eq 0) { $dispVerdict = 'PASS' }
Add-Result 'smoke.display' $dispVerdict "exit=$dispExit out=display.json"

# --- summary -------------------------------------------------------------------
$worst = 0
foreach ($r in $script:Results) { if ($r.Verdict -eq 'FAIL') { $worst = 8 } }
$verdict = 'PASS'; if ($worst -ne 0) { $verdict = 'PARTIAL' }
Write-Host '=== SUMMARY ==='
foreach ($r in $script:Results) { Write-Host ("  {0} {1} - {2}" -f $r.Verdict, $r.Name, $r.Why) }
Write-Host ("RELOAD_AND_SMOKE verdict={0} runDir={1}" -f $verdict, $RunDir)
Write-Host 'MANUAL items remain (SMOKE_v10 5-13): browser stop/autoscroll/lens checks per data\agent-handoff\devin-reload-readiness-v10-20261019\SMOKE_v10.md'
Write-Host 'rollback hint: fail lane -> RELOAD_GO_v10.md R1 kill-switch env flags, R2 var\backup\codex-judge*-20261019 restore + rebuild, R3 pre-judge5 tree'
exit $worst
