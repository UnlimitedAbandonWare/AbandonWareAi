#requires -Version 5.1
<#
.SYNOPSIS
  STAGED v4 (fix 20261102-0715): launch demo-1 18180 through a one-shot
  /RL LIMITED scheduled task so java/listener/DevWatch all run at Medium IL.
  v4 fixes (20261102-0725 incident): the leftover ONCE trigger fired a
  parallel second run-stack.cmd at /ST (+2min) that died on
  launcher-already-running and stamped Last Result 0x800710E0, which the
  v3 poll read as 'stack ended' -> FAILED 5 while instance 1 was still
  booting (READY 07:27:19). The trigger now sits past the health window
  (/SD explicit), and task Last Result/Status is diagnostic only - the
  startup verdict comes solely from /chat-ui 200 + non-elevated port owner.
  Model catalog readiness is a separate metadata-only receipt, never implied
  by HTTP 200, catalog file size, or the startup PASS verdict.
.DESCRIPTION
  Why: an elevated JVM on 18180 burns Luna/Terra OAuth refresh tokens - the
  refresh temp file is owned by BUILTIN\Administrators while the credentials
  file is owned by the user, so chatgpt_oauth_flow.py fails closed at the
  storage-integrity compare (evidence: data/agent-handoff/
  devin-review-luna-staged-261101v/REPORT.md).
  Mechanism = the repo-proven one in scripts/chatgpt_oauth_refresh_limited.ps1
  (already invoked from the elevated JVM itself): schtasks /Create /SC ONCE
  /RL LIMITED /RU <user> with no /RP (interactive logon token, nothing stored),
  /Run now, poll /Query /V /FO CSV /NH Last Result, /Delete in finally.
  -Restart performs the stop in the CALLER's token: a LIMITED task cannot kill
  an elevated JVM (PROCESS_TERMINATE is denied across integrity levels), so the
  task itself never gets -ForceRestart - it fails cleanly on a port conflict.
  Children inherit the token IL, so powershell -> listener helper -> java all
  stay Medium IL. Verified afterwards via the new var\rag-launcher\<run>
  directory owner (must be the user, not BUILTIN\Administrators) - the same
  signal the 261101v review used.
  NOT INSTALLED. Review with -PlanOnly, then run from the elevated Grok Bot
  shell. No task is installed, nothing is stored, the task self-deletes.
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File Start-RagStack-Limited.ps1 -PlanOnly
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File Start-RagStack-Limited.ps1 -Restart -DevWatch -Reason "post-elevated-boot fix"
#>
[CmdletBinding()]
param(
    [string]$Root = 'C:\AbandonWare\demo-1\demo-1\src',
    [int]$Port = 18180,
    [switch]$Restart,
    [switch]$DevWatch,
    [switch]$Gpu,
    [int]$HealthTimeoutSec = 600,
    [string]$RunAsUser = '',
    [string]$TaskName = '',
    [string]$Reason = '',
    [switch]$PlanOnly,
    [switch]$SelfTest,
    [switch]$Headless
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$rootAbs = (Resolve-Path -LiteralPath $Root).Path
foreach ($need in @('scripts\start_rag_stack.ps1', 'scripts\chat_ui_vibe_listener.ps1')) {
    if (-not (Test-Path -LiteralPath (Join-Path $rootAbs $need) -PathType Leaf)) {
        Write-Error "root guard: missing $need under $rootAbs"; exit 2
    }
}
$me = [Security.Principal.WindowsIdentity]::GetCurrent()
$elevated = ([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $RunAsUser) { $RunAsUser = $me.Name }
if (-not $TaskName) { $TaskName = 'awx-rag-limited-' + [guid]::NewGuid().ToString('N').Substring(0, 10) }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$runDir = Join-Path $rootAbs ("var\nonelevated-launch\" + $stamp)
$logPath = Join-Path $runDir 'stack.out.log'
$cmdPath = Join-Path $runDir 'run-stack.cmd'
$snapPath = Join-Path $runDir 'watch-snapshot.json'

# W16 headless mode: -Headless or any agent/non-interactive marker -> child
# powershell runs -WindowStyle Hidden, JSONL trace records land in
# var\rag-launcher\launcher-trace.jsonl, and a detached alert window pops ONLY
# on a nonzero verdict (AWX_SUPPRESS_UI_ALERTS=1 silences it).
$headlessMode = [bool]($Headless -or (@('AWX_RAG_NO_PAUSE','AWX_NONINTERACTIVE','AWX_HEADLESS','CODEX_THREAD_ID','DEVIN','ANTIGRAVITY') |
    Where-Object { -not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($_,'Process')) } | Select-Object -First 1))
$traceLog = Join-Path $rootAbs 'var\rag-launcher\launcher-trace.jsonl'
$launchClock = [Diagnostics.Stopwatch]::StartNew()
function Write-LimitedLaunchTrace {
    param([int]$ChildPid = 0, [bool]$Reused = $false, $ExitCode = $null, [long]$DurationMs = 0, [string]$ErrorMessage = '', [string]$LogPath = '')
    try {
        $dir = Split-Path -Parent $traceLog
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
        $record = [ordered]@{ traceId=[guid]::NewGuid().ToString('N'); at=(Get-Date).ToUniversalTime().ToString('o');
            script='Start-RagStack-Limited.ps1'; pid=$ChildPid; reused=$Reused; exitCode=$ExitCode;
            durationMs=$DurationMs; errorMessage=$ErrorMessage; logPath=$LogPath }
        Add-Content -LiteralPath $traceLog -Value ($record | ConvertTo-Json -Compress) -Encoding UTF8
    } catch { }
}
function Send-LimitedFailureAlert {
    param([string]$Reason)
    if (-not $headlessMode -or $env:AWX_SUPPRESS_UI_ALERTS -eq '1') { return }
    try {
        $env:AWX_LAUNCH_ALERT_BODY = [string]$Reason
        $alertCmd = '-NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show($env:AWX_LAUNCH_ALERT_BODY,''AWX RAG limited launch failed'',''OK'',''Error'')"'
        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -ArgumentList $alertCmd -WorkingDirectory $rootAbs -WindowStyle Hidden -ErrorAction Stop | Out-Null
    } catch { } finally { Remove-Item Env:AWX_LAUNCH_ALERT_BODY -ErrorAction SilentlyContinue }
}

function Get-PortOwner {
    param([int]$P)
    $pids = @(Get-NetTCPConnection -State Listen -LocalPort $P -ErrorAction SilentlyContinue |
             Select-Object -ExpandProperty OwningProcess -Unique)
    if ($pids.Count -eq 0) { return $null }
    if ($pids.Count -ne 1) { return [pscustomobject]@{ pid = -1; name = 'multiple'; cmd = ''; readable = $false } }
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($pids[0])" -ErrorAction SilentlyContinue
    if ($null -eq $proc) { return $null }
    $c = [string]$proc.CommandLine
    return [pscustomobject]@{ pid = [int]$proc.ProcessId; name = [string]$proc.Name; cmd = $c; readable = ($c.Length -gt 0) }
}

# v4 verdict contract: ONLY /chat-ui readiness + non-elevated owner decide.
# Task-side Last Result/Status is diagnostic - a parallel ONCE-trigger
# instance stamps it (0x800710E0) while the real instance still boots.
function Get-LaunchVerdict {
    param(
        [bool]$Ready, [bool]$TaskEnded, $TaskLastResult, [string]$TaskStatus,
        [bool]$MediumIlProven, [string]$RunDirOwner, [int]$NewPid,
        [int]$TimeoutSec, [string]$LogPath
    )
    $lr = if ($null -eq $TaskLastResult) { 'n/a' } else { $TaskLastResult }
    if (-not $Ready) {
        if ($TaskEnded) { return [pscustomobject]@{ verdict = 'FAILED'; code = 5; why = "stack task ended (status=$TaskStatus lastResult=$lr) before /chat-ui 200; see $LogPath" } }
        return [pscustomobject]@{ verdict = 'FAILED'; code = 6; why = "no /chat-ui 200 within ${TimeoutSec}s (status=$TaskStatus lastResult=$lr); see $LogPath" }
    }
    if (-not $MediumIlProven) { return [pscustomobject]@{ verdict = 'PARTIAL'; code = 7; why = "18180 up but elevation unproven: runDir owner=$RunDirOwner" } }
    return [pscustomobject]@{ verdict = 'PASS'; code = 0; why = "18180 up pid=$NewPid owner=$RunDirOwner (Medium IL)" }
}

# Read only the existing BAT catalog path's file metadata. Never read its body,
# credential sources, owner/account identifiers, or invoke the OAuth producer.
function Get-OAuthCatalogMetadataState {
    param([string]$Root)
    try {
        $path = Join-Path $Root 'data\agent-handoff\chatgpt-oauth\models.json'
        if (-not (Test-Path -LiteralPath $path -ErrorAction Stop)) { return 'missing' }
        $item = Get-Item -LiteralPath $path -ErrorAction Stop
        if ($item.PSIsContainer) { return 'unavailable' }
        if ($item.Length -lt 64) { return 'small' }
        return 'present'
    } catch { return 'unavailable' }
}

# This observes the default BAT path, not the effective Java consumer path.
# Neither presence nor the 64-byte bootstrap heuristic proves ready/not-ready
# for a consumer whose configured catalog source is unobserved.
function Get-LauncherReadinessReceipt {
    param(
        [bool]$ServerReady,
        [ValidateSet('not_checked','missing','small','present','unavailable')]
        [string]$CatalogMetadataState = 'not_checked'
    )
    $stage = 'not_checked'; $bootstrapHint = 'unknown'
    $reason = 'catalog_effective_source_unverified'
    if (-not $ServerReady) { $stage = 'skipped'; $reason = 'server_not_ready' }
    elseif ($CatalogMetadataState -in @('missing','small')) {
        $bootstrapHint = 'sync_if_default_path_is_effective'
    } elseif ($CatalogMetadataState -eq 'unavailable') { $reason = 'catalog_metadata_unavailable' }
    elseif ($CatalogMetadataState -eq 'not_checked') { $reason = 'catalog_not_checked' }
    else { $bootstrapHint = 'none_from_default_path_size' }
    return [pscustomobject][ordered]@{
        schemaVersion = 'awx.rag_limited_readiness.v1'
        serverReady = $ServerReady; modelCatalogReady = 'unknown'
        catalogMetadataState = $CatalogMetadataState; catalogStage = $stage
        catalogMetadataScope = 'default_bat_path_only'; effectiveCatalogPathState = 'unknown'
        catalogBootstrapHint = $bootstrapHint
        catalogValidation = 'not_checked'; catalogSyncAttempted = $false
        modelGeneration = 'not_checked'; reasonCode = $reason
    }
}

$stackArgs = '-MetaDisplay -Preload'
if ($DevWatch) { $stackArgs += ' -DevWatch' }
if (-not $Gpu) { $stackArgs += ' -NoGpu' }
# W16: a headless caller keeps the scheduled child hidden too and tags the
# inner stack launch so its own headless branch (trace + failure alert) fires.
$innerWindow = if ($headlessMode) { ' -WindowStyle Hidden' } else { '' }
if ($headlessMode) { $stackArgs += ' -Headless' }
$cmdBody = "@echo off`r`ncd /d `"$rootAbs`"`r`nset `"AWX_RAG_NO_PAUSE=1`"`r`nset `"AWX_WATCH_SNAPSHOT=$snapPath`"`r`n" +
    "`"$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe`" -NoLogo -NoProfile$innerWindow -ExecutionPolicy Bypass -File `"$rootAbs\scripts\start_rag_stack.ps1`" $stackArgs >> `"$logPath`" 2>&1`r`n" +
    "exit /b %ERRORLEVEL%`r`n"
# The ONCE trigger exists only because schtasks /Create requires one; the
# real start is the manual /Run below. v3 put it +2min out, INSIDE the
# health window: at 07:27 it launched a parallel second run-stack.cmd that
# died on launcher-already-running and stamped Last Result 0x800710E0 -
# the FAILED-5 misjudge. Now it sits past the health window and the task
# self-deletes in finally long before it can fire. /SD gets the locale
# short date so a post-midnight wrap can never yield a past /ST (a past
# ONCE /ST would fire immediately).
$triggerAt = (Get-Date).AddSeconds($HealthTimeoutSec + 300)
$startAt = $triggerAt.ToString('HH:mm')
$startDate = $triggerAt.ToString((Get-Culture).DateTimeFormat.ShortDatePattern)
$createArgs = @('/Create', '/TN', $TaskName, '/TR', "`"$cmdPath`"", '/SC', 'ONCE', '/ST', $startAt, '/SD', $startDate, '/RL', 'LIMITED', '/RU', $RunAsUser, '/F')
$runArgs = @('/Run', '/TN', $TaskName)
$queryArgs = @('/Query', '/TN', $TaskName, '/V', '/FO', 'CSV', '/NH')
$deleteArgs = @('/Delete', '/TN', $TaskName, '/F')

if ($SelfTest) {
    # fake unit test, no task/port touched: the verdict must follow
    # /chat-ui readiness + elevation proof only (20261102-0725 contract).
    $L = 'X:\fake\stack.out.log'
    $t1 = Get-LaunchVerdict -Ready $true  -TaskEnded $true  -TaskLastResult -2147020576 -TaskStatus 'Ready'   -MediumIlProven $true  -RunDirOwner 'DESKTOP-M5NOV6K\nninn'      -NewPid 15476 -TimeoutSec $HealthTimeoutSec -LogPath $L
    $t2 = Get-LaunchVerdict -Ready $false -TaskEnded $true  -TaskLastResult -2147020576 -TaskStatus 'Ready'   -MediumIlProven $false -RunDirOwner ''                       -NewPid 0     -TimeoutSec $HealthTimeoutSec -LogPath $L
    $t3 = Get-LaunchVerdict -Ready $false -TaskEnded $false -TaskLastResult $null          -TaskStatus 'Running' -MediumIlProven $false -RunDirOwner ''                    -NewPid 0     -TimeoutSec $HealthTimeoutSec -LogPath $L
    $t4 = Get-LaunchVerdict -Ready $true  -TaskEnded $true  -TaskLastResult 0            -TaskStatus 'Ready'   -MediumIlProven $false -RunDirOwner 'BUILTIN\Administrators' -NewPid 1     -TimeoutSec $HealthTimeoutSec -LogPath $L
    $ok = ($t1.verdict -eq 'PASS' -and $t1.code -eq 0) -and ($t2.verdict -eq 'FAILED' -and $t2.code -eq 5) -and ($t3.verdict -eq 'FAILED' -and $t3.code -eq 6) -and ($t4.verdict -eq 'PARTIAL' -and $t4.code -eq 7)
    Write-Output ("SELFTEST ended+portReady => {0}/{1} want PASS/0" -f $t1.verdict, $t1.code)
    Write-Output ("SELFTEST ended+noPort    => {0}/{1} want FAILED/5" -f $t2.verdict, $t2.code)
    Write-Output ("SELFTEST timeout+running => {0}/{1} want FAILED/6" -f $t3.verdict, $t3.code)
    Write-Output ("SELFTEST ready+elevated  => {0}/{1} want PARTIAL/7" -f $t4.verdict, $t4.code)
    $missing = Get-LauncherReadinessReceipt -ServerReady $true -CatalogMetadataState 'missing'
    $small = Get-LauncherReadinessReceipt -ServerReady $true -CatalogMetadataState 'small'
    $present = Get-LauncherReadinessReceipt -ServerReady $true -CatalogMetadataState 'present'
    $ok = $ok -and ($missing.serverReady -and $missing.modelCatalogReady -eq 'unknown' -and $missing.catalogStage -eq 'not_checked' -and -not $missing.catalogSyncAttempted)
    $ok = $ok -and ($small.modelCatalogReady -eq 'unknown' -and $small.catalogBootstrapHint -eq 'sync_if_default_path_is_effective')
    $ok = $ok -and ($present.modelCatalogReady -eq 'unknown' -and $present.catalogValidation -eq 'not_checked' -and -not $present.catalogSyncAttempted)
    $ok = $ok -and ($missing.catalogMetadataScope -eq 'default_bat_path_only' -and $missing.effectiveCatalogPathState -eq 'unknown')
    Write-Output 'SELFTEST default catalog missing/small => conditional bootstrap hint; effective-source readiness unknown'
    Write-Output 'SELFTEST present catalog => authorization unknown, never model-ready from size'
    Write-Output ("SELFTEST verdict=" + $(if ($ok) { 'PASS' } else { 'FAIL' }))
    if ($ok) { exit 0 } else { exit 1 }
}

$owner = Get-PortOwner -P $Port
$ownerDesc = if ($null -eq $owner) { 'none' } elseif ($owner.readable) { "pid=$($owner.pid) $($owner.name) cmd-readable" } else { "pid=$($owner.pid) $($owner.name) cmd-UNREADABLE (higher IL)" }

if ($PlanOnly) {
    Write-Output "PLAN caller=$($me.Name) elevated=$elevated runAs=$RunAsUser task=$TaskName"
    Write-Output "PLAN port $Port owner: $ownerDesc"
    Write-Output "PLAN restart=$([bool]$Restart) stop=in-caller-token (LIMITED task cannot kill an elevated JVM)"
    Write-Output "PLAN taskCmd: $($cmdBody -replace "`r`n", ' | ')"
    Write-Output "PLAN headless=$headlessMode (child -WindowStyle Hidden + -Headless; JSONL trace -> $traceLog; alert only on nonzero verdict, AWX_SUPPRESS_UI_ALERTS=1 suppresses)"
    Write-Output "PLAN schtasks $($createArgs -join ' ')"
    Write-Output "PLAN schtasks $($runArgs -join ' ')"
    Write-Output "PLAN poll GET http://127.0.0.1:$Port/chat-ui <= ${HealthTimeoutSec}s (task LastResult/Status = diagnostics only, never a liveness verdict)"
    Write-Output "PLAN verify newest var\rag-launcher\<run> owner==$RunAsUser (not BUILTIN\Administrators)"
    Write-Output 'PLAN default BAT catalog metadata only: missing/small => conditional bootstrap hint; effective source and readiness unknown; sync not invoked'
    Write-Output "PLAN schtasks $($deleteArgs -join ' ')  # finally"
    exit 0
}

$result = [ordered]@{
    schemaVersion = 'awx.rag_limited_launch.v1'; at = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    caller = $me.Name; callerElevated = $elevated; runAs = $RunAsUser; taskName = $TaskName
    port = $Port; restart = [bool]$Restart; devWatch = [bool]$DevWatch; reason = $Reason
    stoppedPid = 0; newPid = 0; runDirOwner = ''; mediumIlProven = $false
    stackLog = $logPath; taskLastResult = $null; taskStatus = ''; taskEnded = $false
    verdictScope = 'server_startup_only'
    readiness = (Get-LauncherReadinessReceipt -ServerReady $false)
    verdict = 'RUNNING'; exitCode = 0
}
function Save-Result { New-Item -ItemType Directory -Force -Path $runDir | Out-Null
    [IO.File]::WriteAllText((Join-Path $runDir 'result.json'), ($result | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false))) }
function Finish([string]$V, [int]$Code, [string]$Why) {
    $result.verdict = $V; $result.exitCode = $Code; $result.why = $Why; Save-Result
    Write-LimitedLaunchTrace -ChildPid ([int]$result.newPid) -ExitCode $Code -DurationMs $launchClock.ElapsedMilliseconds -ErrorMessage $(if ($Code -ne 0) { $Why } else { '' }) -LogPath $logPath
    if ($Code -ne 0) { Send-LimitedFailureAlert -Reason ("verdict=$V exit=$Code " + $Why) }
    Write-Output ("readinessScope=server_startup_only serverReady={0} modelCatalogReady={1} catalogStage={2} catalogSyncAttempted={3}" -f $result.readiness.serverReady, $result.readiness.modelCatalogReady, $result.readiness.catalogStage, $result.readiness.catalogSyncAttempted)
    Write-Output ("verdict={0} exit={1} why={2} result={3}" -f $V, $Code, $Why, (Join-Path $runDir 'result.json')); exit $Code
}

# ---- preflight phase (must complete BEFORE any stop): runDir +
# run-stack.cmd + watch snapshot + schtasks /Create. A failure here must
# never drop the running 18180 - 20261102-0617 the snapshot ForEach-Object
# threw AFTER taskkill had already killed the owner; port stayed dead
# until the elevated manual restart at 06:21.
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
[IO.File]::WriteAllText($cmdPath, $cmdBody, (New-Object Text.UTF8Encoding($false)))

# [AWX-WATCH-SNAPSHOT] The LIMITED task's token can never read elevated
# CommandLines (this caller shell is such a row), so the task-side
# Get-StopWatchTargets -RequireEvidence check is structurally unprovable.
# Capture every powershell/pwsh row's watcher verdict in THIS elevated
# token; the task-side check (patched Get-StopWatchTargets) classifies
# blind rows by pid + creationDate against this snapshot, fail-closed.
# Get-CimInstance Win32_Process.CreationDate is already [DateTime] (or $null),
# never a DMTF string - ManagementDateTimeConverter::ToDateTime threw
# ArgumentOutOfRange at 06:17 for both [string]<DateTime> and $null. A row
# with no usable creationDate emits '', which can never equal a live blind
# row's creationDate, so the task-side snapshot match stays fail-closed.
function ConvertTo-CreationDateIso {
    param($Raw)
    if ($null -eq $Raw) { return '' }
    if ($Raw -is [DateTime]) { return $Raw.ToUniversalTime().ToString('o') }
    try { return ([Management.ManagementDateTimeConverter]::ToDateTime([string]$Raw)).ToUniversalTime().ToString('o') }
    catch { return '' }
}
$prefix = $rootAbs.TrimEnd('\') + '\'
$sha256 = [System.Security.Cryptography.SHA256]::Create()
$watchRows = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe' OR Name='pwsh.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
    $c = [string]$_.CommandLine
    $n = $c.Replace('/', '\')
    [pscustomobject][ordered]@{
        processId = [int]$_.ProcessId
        creationDate = (ConvertTo-CreationDateIso $_.CreationDate)
        name = [string]$_.Name
        commandLen = $c.Length
        commandHash = if ($c.Length -gt 0) { ([System.BitConverter]::ToString($sha256.ComputeHash([Text.Encoding]::UTF8.GetBytes($c))) -replace '-', '').ToLowerInvariant() } else { '' }
        isDevWatch = ($n.IndexOf('dev_reload_watch.ps1', [StringComparison]::OrdinalIgnoreCase) -ge 0)
        rootHit = ($n.IndexOf($prefix, [StringComparison]::OrdinalIgnoreCase) -ge 0)
        metaDisplay = ($c -match '(?:^|\s)-MetaDisplay(?:\s|$)')
    }
})
$sha256.Dispose()
[IO.File]::WriteAllText($snapPath, ([pscustomobject][ordered]@{
    schemaVersion = 'awx.watch_snapshot.v1'
    at = (Get-Date).ToUniversalTime().ToString('o')
    root = $rootAbs
    writerElevated = $elevated
    writerPid = $PID
    rows = $watchRows
} | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))
& schtasks.exe @createArgs | Out-Null
if ($LASTEXITCODE -ne 0) { Finish 'FAILED' 4 "schtasks /Create exit=$LASTEXITCODE" }

try {
    # ---- stop phase (caller token; the LIMITED task can never do this) ----
    if ($Restart -and $null -ne $owner) {
        if ($owner.pid -le 4) { Finish 'REFUSED' 12 "port $Port owner pid=$($owner.pid) is not a user process" }
        if ($owner.name -notmatch '^(?i:java(?:w)?)(?:\.exe)?$') { Finish 'REFUSED' 12 "port $Port owner $($owner.name) is not java" }
        if (-not $owner.readable) {
            if ($elevated) { Finish 'REFUSED' 12 "port $Port owner pid=$($owner.pid) cmdline unreadable even elevated; identity unproven" }
            Finish 'REFUSED' 13 "port $Port owner pid=$($owner.pid) runs above Medium IL; rerun elevated to stop it (LIMITED task cannot)"
        }
        if ($owner.cmd.Replace('/', '\').IndexOf($rootAbs.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase) -lt 0) {
            Finish 'REFUSED' 12 "port $Port owner pid=$($owner.pid) cmdline is outside $rootAbs; not ours"
        }
        Write-Output ("stop: taskkill /F /T /PID {0} ({1})" -f $owner.pid, $owner.name)
        & cmd.exe /c "taskkill /F /T /PID $($owner.pid) >nul 2>&1"
        $deadline = (Get-Date).AddSeconds(45)
        while ((Get-Date) -lt $deadline -and $null -ne (Get-PortOwner -P $Port)) { Start-Sleep -Seconds 1 }
        if ($null -ne (Get-PortOwner -P $Port)) { Finish 'FAILED' 14 "port $Port still bound 45s after stopping pid=$($owner.pid)" }
        $result.stoppedPid = $owner.pid
    } elseif ($null -ne $owner -and -not $Restart) {
        Finish 'REFUSED' 15 "port $Port already owned ($ownerDesc); pass -Restart or free it first - the task would fail on meta-display-port-conflict"
    }

    # ---- run + verify phase ----
    & schtasks.exe @runArgs | Out-Null
    if ($LASTEXITCODE -ne 0) { Finish 'FAILED' 4 "schtasks /Run exit=$LASTEXITCODE" }
    $deadline = (Get-Date).AddSeconds($HealthTimeoutSec)
    $ready = $false
    # v4: the poll exits only on /chat-ui 200 or the deadline - never on a
    # terminal Last Result. A stamped Last Result does NOT prove the stack
    # stopped: the stray ONCE trigger wrote 0x800710E0 at 07:27 while the
    # real instance was still booting (READY 07:27:19), and an ended task
    # can leave an orphaned java finishing boot. Last Result/Status are
    # still recorded for 'why' diagnostics.
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/chat-ui" -UseBasicParsing -TimeoutSec 5
            if ($r.StatusCode -eq 200 -and $r.Content -match '/js/chat\.js|/assets/interview/app\.js') { $ready = $true; break }
        } catch { }
        $out = & schtasks.exe @queryArgs 2>$null
        if ($LASTEXITCODE -eq 0) {
            $cols = ((($out | Select-Object -First 1) -as [string]).Trim() -replace '^"|"$', '') -split '","'
            if ($cols.Count -ge 4) { $result.taskStatus = [string]$cols[3] }
            if ($cols.Count -ge 7) {
                $last = 0
                if ([int]::TryParse($cols[6], [ref]$last) -and $last -ne 267009 -and $last -ne 267011) {
                    $result.taskLastResult = $last
                }
            }
        }
        Start-Sleep -Seconds 5
    }
    $catalogMetadataState = 'not_checked'
    if ($ready) { $catalogMetadataState = Get-OAuthCatalogMetadataState -Root $rootAbs }
    $result.readiness = Get-LauncherReadinessReceipt -ServerReady $ready -CatalogMetadataState $catalogMetadataState
    $np = Get-PortOwner -P $Port
    if ($null -ne $np) { $result.newPid = $np.pid }
    # non-elevation proof: the run dir the launcher just created must be user-owned
    $newest = Get-ChildItem (Join-Path $rootAbs 'var\rag-launcher') -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -ge (Get-Date).AddSeconds(-$HealthTimeoutSec) } |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($null -ne $newest) {
        $result.runDirOwner = (Get-Acl $newest.FullName).Owner
        $result.runDir = $newest.Name
        $result.mediumIlProven = ($result.runDirOwner -notmatch '(?i)Administrators' -and $result.runDirOwner -ieq $RunAsUser)
    }
    # taskEnded feeds 'why' only - proven by the locale-free Task Scheduler
    # state (4=Running 2=Queued), falling back to a terminal Last Result
    # when COM is unavailable. Never consulted while the port can still
    # come up: the loop above already waited the full window.
    if (-not $ready) {
        try {
            $svc = New-Object -ComObject Schedule.Service; $svc.Connect()
            $ts = $svc.GetFolder('\').GetTask($TaskName).State
            $result.taskEnded = ($ts -ne 4 -and $ts -ne 2)
        } catch {
            $result.taskEnded = ($null -ne $result.taskLastResult -and $result.taskLastResult -ne 0)
        }
    }
    $v = Get-LaunchVerdict -Ready $ready -TaskEnded $result.taskEnded -TaskLastResult $result.taskLastResult -TaskStatus $result.taskStatus -MediumIlProven $result.mediumIlProven -RunDirOwner $result.runDirOwner -NewPid $result.newPid -TimeoutSec $HealthTimeoutSec -LogPath $logPath
    Finish $v.verdict $v.code $v.why
} finally {
    & schtasks.exe @deleteArgs 2>$null | Out-Null
}
