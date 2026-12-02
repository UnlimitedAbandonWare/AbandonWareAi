<#
.SYNOPSIS
  restart_apply_timing_probe.ps1 - read-only timing probe for a ForceRestart-RAG.bat / Start-RAG.bat apply.

.DESCRIPTION
  Reconstructs the timing chain of an ALREADY-performed RAG stack restart. This
  script never stops, starts, or restarts anything; it only reads traces:

    compile artifacts -> bat ledger begin/end -> launcher start -> first 18180 OK -> live GET

  Sources (all read-only):
    var\bat-runs\*.jsonl              bat_run_ledger receipts (phase,bat,ts_kst,runKey,exit,duration_s)
    var\rag-launcher\<ts>-<id>\       launcher.log ([PREFLIGHT] START .. [READY] OK Spring server)
                                      + chat-ui-vibe-listener-*.phases.json (UTC phase timings)
    build\libs, app\build\libs        newest *.jar LastWriteTime  (~ jar/bundle finish)
      (+ build\dispatch-*\libs, app\build\dispatch-*\libs per-run roots)
    build\classes, app\build\classes  newest *.class LastWriteTime (~ javac finish)
      (+ dispatch classes roots)
    http://127.0.0.1:<Port>/chat      ONE GET: status code + wall clock only (-DryRun skips it)

  Output: one JSON line appended to <LedgerDir>\probe.jsonl and echoed to stdout.

.PARAMETER LedgerDir
  Directory receiving probe.jsonl. Default is this task's dispatch ledger.

.PARAMETER Port
  HTTP port for the single readiness GET. Default 18180.

.PARAMETER DryRun
  Collects all log/mtime evidence but skips the live GET and does NOT append
  probe.jsonl; prints the JSON line only.

.NOTES
  Windows PowerShell 5.1. Repo writes: only <LedgerDir>\probe.jsonl (skipped by -DryRun).
#>
[CmdletBinding()]
param(
    [string]$LedgerDir = 'data\agent-handoff\devin-dothelp-restart-timing-probe-261105dh',
    [int]$Port = 18180,
    [switch]$DryRun
)

$ErrorActionPreference = 'Continue'
$script:RagRoot = Split-Path -Parent $PSScriptRoot
$Kst = [TimeSpan]::FromHours(9)
$notes = New-Object System.Collections.Generic.List[string]

function KstNow { [DateTimeOffset]::Now.ToOffset($Kst).ToString("yyyy-MM-dd'T'HH:mm:sszzz") }
function IsoOf($dto) { if ($null -eq $dto) { return $null }; $dto.ToOffset($Kst).ToString("yyyy-MM-dd'T'HH:mm:sszzz") }
function Parse-Dto($s) {
    if ([string]::IsNullOrWhiteSpace($s)) { return $null }
    $dto = [DateTimeOffset]::MinValue
    if ([DateTimeOffset]::TryParse($s, [ref]$dto)) { return $dto }
    return $null
}
function Parse-LogTs($line) {  # 'yyyy-MM-dd HH:mm:ss ...' naive KST wall clock
    if ($line -match '^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})') {
        $dt = [datetime]::MinValue
        if ([datetime]::TryParseExact($Matches[1], 'yyyy-MM-dd HH:mm:ss', $null, 'None', [ref]$dt)) {
            return New-Object DateTimeOffset($dt, $Kst)
        }
    }
    return $null
}

# --- 1) bat ledger: newest ForceRestart/Start begin+end pair ------------------
$bat = [ordered]@{ bat = $null; begin_at = $null; end_at = $null; exit = $null; duration_s = $null; runKey = $null; ledger_file = $null }
$batLedgerDir = Join-Path $script:RagRoot 'var\bat-runs'
$ledgerFiles = @(Get-ChildItem $batLedgerDir -Filter '*.jsonl' -File -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 4)
$entries = New-Object System.Collections.Generic.List[object]
foreach ($f in $ledgerFiles) {
    foreach ($line in [IO.File]::ReadLines($f.FullName)) {
        $t = $line.Trim(); if ($t -eq '') { continue }
        try { $o = $t | ConvertFrom-Json -ErrorAction Stop } catch { continue }
        if ($o.bat -in @('ForceRestart-RAG.bat', 'Start-RAG.bat')) { $entries.Add($o) | Out-Null }
    }
}
if ($entries.Count -gt 0) {
    $begin = $entries | Where-Object { $_.phase -eq 'begin' } | Sort-Object { (Parse-Dto $_.ts_kst).UtcTicks } | Select-Object -Last 1
    if ($begin) {
        $end = $entries | Where-Object { $_.phase -eq 'end' -and $_.runKey -eq $begin.runKey } | Select-Object -Last 1
        $bat.bat = [string]$begin.bat; $bat.runKey = [string]$begin.runKey
        $bat.begin_at = IsoOf (Parse-Dto $begin.ts_kst)
        if ($end) { $bat.end_at = IsoOf (Parse-Dto $end.ts_kst); $bat.exit = $end.exit; $bat.duration_s = $end.duration_s }
        $bat.ledger_file = 'var\bat-runs'
    }
} else { $notes.Add('no ForceRestart-RAG/Start-RAG entries in var\bat-runs') | Out-Null }

# --- 2) newest launcher run dir: start + first READY OK -----------------------
$run = [ordered]@{ run_dir = $null; started_at = $null; first_200_log_at = $null; verify_started_utc = $null; verify_ended_utc = $null; boot_probe_elapsed_ms = $null }
$runDir = Get-ChildItem (Join-Path $script:RagRoot 'var\rag-launcher') -Directory -ErrorAction SilentlyContinue |
    Sort-Object Name -Descending | Select-Object -First 1
if ($runDir) {
    $run.run_dir = 'var\rag-launcher\' + $runDir.Name
    $launcher = Join-Path $runDir.FullName 'launcher.log'
    if (Test-Path -LiteralPath $launcher -PathType Leaf) {
        foreach ($line in [IO.File]::ReadLines($launcher)) {
            if ($null -eq $run.started_at -and $line -match '\[PREFLIGHT\] START') { $run.started_at = IsoOf (Parse-LogTs $line) }
            if ($line -match '\[READY\] OK Spring server') { $run.first_200_log_at = IsoOf (Parse-LogTs $line); break }
        }
    } else { $notes.Add('launcher.log missing in newest run dir') | Out-Null }
    $phasesFile = Get-ChildItem $runDir.FullName -Filter 'chat-ui-vibe-listener-*.phases.json' -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($phasesFile) {
        try {
            $ph = Get-Content -LiteralPath $phasesFile.FullName -Raw | ConvertFrom-Json
            $v = @($ph.phaseTimings | Where-Object { $_.phase -eq 'verification' }) | Select-Object -Last 1
            $b = @($ph.phaseTimings | Where-Object { $_.phase -eq 'boot-and-http-probe' }) | Select-Object -Last 1
            if ($v) { $run.verify_started_utc = [string]$v.startedAtUtc; $run.verify_ended_utc = [string]$v.endedAtUtc }
            if ($b) { $run.boot_probe_elapsed_ms = $b.elapsedMs }
        } catch { $notes.Add('phases.json parse failed') | Out-Null }
    }
} else { $notes.Add('no var\rag-launcher run dirs') | Out-Null }

# --- 3) build artifact mtimes --------------------------------------------------
$build = [ordered]@{ jar_path = $null; jar_mtime = $null; classes_root = $null; newest_class_mtime = $null; classes_scanned = 0 }
$jarRoots = @('build\libs', 'app\build\libs')
$jarRoots += @(Get-ChildItem (Join-Path $script:RagRoot 'build') -Directory -Filter 'dispatch-*' -ErrorAction SilentlyContinue | ForEach-Object { 'build\' + $_.Name + '\libs' })
$jarRoots += @(Get-ChildItem (Join-Path $script:RagRoot 'app\build') -Directory -Filter 'dispatch-*' -ErrorAction SilentlyContinue | ForEach-Object { 'app\build\' + $_.Name + '\libs' })
$newestJar = $null
foreach ($r in $jarRoots) {
    $p = Join-Path $script:RagRoot $r
    if (-not (Test-Path -LiteralPath $p -PathType Container)) { continue }
    foreach ($j in @(Get-ChildItem $p -Filter '*.jar' -File -ErrorAction SilentlyContinue)) {
        if ($null -eq $newestJar -or $j.LastWriteTime -gt $newestJar.LastWriteTime) { $newestJar = $j }
    }
}
if ($newestJar) { $build.jar_path = $newestJar.FullName.Replace($script:RagRoot + '\', ''); $build.jar_mtime = IsoOf (New-Object DateTimeOffset($newestJar.LastWriteTime, $Kst)) }
else { $notes.Add('no *.jar under build\libs roots') | Out-Null }

$classRoots = @('build\classes', 'app\build\classes')
$classRoots += @(Get-ChildItem (Join-Path $script:RagRoot 'build') -Directory -Filter 'dispatch-*' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 2 | ForEach-Object { 'build\' + $_.Name + '\classes' })
$classRoots += @(Get-ChildItem (Join-Path $script:RagRoot 'app\build') -Directory -Filter 'dispatch-*' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 2 | ForEach-Object { 'app\build\' + $_.Name + '\classes' })
$newestCls = $null; $newestClsRoot = $null; $scanned = 0
foreach ($r in $classRoots) {
    $p = Join-Path $script:RagRoot $r
    if (-not (Test-Path -LiteralPath $p -PathType Container)) { continue }
    foreach ($c in @(Get-ChildItem $p -Recurse -Filter '*.class' -File -ErrorAction SilentlyContinue)) {
        $scanned++
        if ($null -eq $newestCls -or $c.LastWriteTime -gt $newestCls) { $newestCls = $c.LastWriteTime; $newestClsRoot = $r }
    }
}
$build.classes_scanned = $scanned
if ($newestCls) { $build.classes_root = $newestClsRoot; $build.newest_class_mtime = IsoOf (New-Object DateTimeOffset($newestCls, $Kst)) }
else { $notes.Add('no *.class under build classes roots') | Out-Null }

# --- 4) one live GET (skipped on -DryRun) ---------------------------------------
$http = [ordered]@{ url = "http://127.0.0.1:$Port/chat"; status = $null; elapsed_ms = $null; observed_at = $null; error = $null }
if ($DryRun) {
    $http.status = 'skipped_dry_run'
} else {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    try {
        $resp = Invoke-WebRequest -Uri $http.url -UseBasicParsing -TimeoutSec 8 -Method Get -ErrorAction Stop
        $sw.Stop(); $http.status = [int]$resp.StatusCode; $http.elapsed_ms = [math]::Round($sw.Elapsed.TotalMilliseconds, 1)
    } catch {
        $sw.Stop(); $http.elapsed_ms = [math]::Round($sw.Elapsed.TotalMilliseconds, 1)
        if ($_.Exception.Response) { try { $http.status = [int]$_.Exception.Response.StatusCode } catch { $http.status = 'response_error' } }
        else { $http.status = 'connect_failed' }
        $http.error = ($_.Exception.GetType().Name)
    }
    $http.observed_at = KstNow
}

# --- 5) derived deltas (seconds; anchors correlated to the SAME restart) -------
# Anchor = run dir's own [PREFLIGHT] START (run.started_at): the newest run dir is
# the restart being measured. A bat-ledger begin is only correlated when it sits
# within 120 s of that launcher start; otherwise the two are different events.
$startDto = Parse-Dto $run.started_at; $readyDto = Parse-Dto $run.first_200_log_at
$beginDto = Parse-Dto $bat.begin_at
$clsDto = Parse-Dto $build.newest_class_mtime; $jarDto = Parse-Dto $build.jar_mtime
$batMatch = $false
if ($startDto -and $beginDto -and [math]::Abs(($beginDto - $startDto).TotalSeconds) -le 120) { $batMatch = $true }
if ($beginDto -and $startDto -and -not $batMatch) { $notes.Add('bat ledger begin is a different event than newest run dir; bat deltas suppressed') | Out-Null }
$derived = [ordered]@{
    launcher_start_to_first200_s = $(if ($startDto -and $readyDto) { [math]::Round(($readyDto - $startDto).TotalSeconds, 1) } else { $null })
    classes_mtime_to_launcher_start_s = $(if ($clsDto -and $startDto) { [math]::Round(($startDto - $clsDto).TotalSeconds, 1) } else { $null })
    jar_mtime_to_launcher_start_s = $(if ($jarDto -and $startDto) { [math]::Round(($startDto - $jarDto).TotalSeconds, 1) } else { $null })
    bat_begin_matches_run_dir = $batMatch
    bat_begin_to_first200_s = $(if ($batMatch -and $readyDto) { [math]::Round(($readyDto - $beginDto).TotalSeconds, 1) } else { $null })
    first200_basis = $(if ($readyDto) { 'launcher_ready_log' } else { 'unobserved' })
}

# --- 6) emit --------------------------------------------------------------------
$record = [ordered]@{
    schemaVersion = 'awx.restart_apply_timing_probe.v1'
    probe_at      = KstNow
    dry_run       = [bool]$DryRun
    measurement_only = $true
    bat           = $bat
    run           = $run
    build         = $build
    http          = $http
    derived       = $derived
    notes         = @($notes)
}
$json = ($record | ConvertTo-Json -Compress -Depth 6)
Write-Output $json
if (-not $DryRun) {
    $outDir = [IO.Path]::GetFullPath((Join-Path $script:RagRoot $LedgerDir))
    Write-Verbose ('probe_out_dir=' + $outDir)
    [IO.Directory]::CreateDirectory($outDir) | Out-Null
    $outFile = Join-Path $outDir 'probe.jsonl'
    [IO.File]::AppendAllText($outFile, $json + "`r`n", (New-Object System.Text.UTF8Encoding($false)))
}
