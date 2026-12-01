<#
.SYNOPSIS
  g2_stage_status_v2.ps1 - read-only per-session stage viewer v2 for G2 stage JSONL logs.

.DESCRIPTION
  Same parser and base output as g2_stage_status.ps1, plus:
    - per-reqId latency (ms): request_sent -> server_answer_received -> render_ok
    - missing-stage list per reqId against -Expect (default request pipeline)
    - -Since filter: keep events at/after a time (absolute or relative like 30s/10m/2h/1d)
    - -Sid filter: unchanged (exact, case-insensitive, or *wildcard*)
  Output per session:
    1 header line  : sid=.. source=.. version=.. first=<first ts, KST>
    N stage lines  : HH:mm:ss <stage> ok=<ok|FAIL|-> req=<reqId|->   (latest per stage, chronological)
    requests:      one line per reqId
                       req=<id> first=HH:mm:ss.fff answer_ms=<n|-> render_ms=<n|->
                       e2e_ms=<n|-> span_ms=<n|-> missing=<csv|->
    1 reqSummary   : reqSummary: total=N renderOk=M open=K
    1 verdict line : verdict: A=server_answer_received <present|absent>
                              B=render_ok <present|absent> C=source <value>

  Latency semantics (all ms, first occurrence of each stage, KST):
    answer_ms = server_answer_received - request_sent
    render_ms = render_ok - nearest predecessor present of (render_called, server_answer_received, request_sent)
    e2e_ms    = render_ok - request_sent
    span_ms   = last event ts - first event ts for that reqId (any stage)

.PARAMETER LogPath
  Required. A .jsonl/.ndjson/.log file, or a directory containing them
  (all matching files in the directory are read, sorted by write time).

.PARAMETER Last
  Number of most-recent sessions to print. Default 3. 0 = all.

.PARAMETER Sid
  Optional session-id filter.

.PARAMETER Since
  Optional lower time bound. Absolute forms accepted by the ts parser
  (ISO-8601 / epoch s / epoch ms / 'yyyy-MM-dd HH:mm:ss[.fff]', naive = KST),
  or relative '<n>s|m|h|d' (e.g. -Since 10m = last 10 minutes).
  Events without a parseable ts are kept (they cannot be bounded).

.PARAMETER Expect
  Stage names expected per reqId for the missing= list.
  Default: request_sent,server_answer_received,render_called,render_ok.

.NOTES
  Field aliases identical to g2_stage_status.ps1. Read-only: never writes to the log path.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$LogPath,
    [int]$Last = 3,
    [string]$Sid = '',
    [string]$Since = '',
    [string[]]$Expect = @('request_sent', 'server_answer_received', 'render_called', 'render_ok')
)

$ErrorActionPreference = 'Stop'
$KstOffset = [TimeSpan]::FromHours(9)

function Get-FirstProp($obj, [string[]]$names) {
    foreach ($n in $names) {
        if ($null -ne $obj.PSObject.Properties[$n] -and $null -ne $obj.$n -and "$($obj.$n)" -ne '') {
            return $obj.$n
        }
    }
    return $null
}

function ConvertTo-Kst($v) {
    if ($null -eq $v) { return $null }
    $dto = $null
    if ($v -is [DateTimeOffset]) {
        $dto = $v
    } elseif ($v -is [DateTime]) {
        # ConvertFrom-Json can return DateTime: stringifying it loses Kind/UTC.
        if ($v.Kind -eq [DateTimeKind]::Unspecified) { $dto = [DateTimeOffset]::new($v, $KstOffset) }
        else { $dto = [DateTimeOffset]::new($v) }
    } elseif ($v -is [long] -or $v -is [int] -or ($v -is [string] -and $v -match '^\d{10,13}$')) {
        $n = [long]$v
        if ($n -gt 9999999999) { $dto = [DateTimeOffset]::FromUnixTimeMilliseconds($n) }
        else { $dto = [DateTimeOffset]::FromUnixTimeSeconds($n) }
    } else {
        $s = "$v"
        $parsed = [DateTimeOffset]::MinValue
        if ([DateTimeOffset]::TryParse($s, [ref]$parsed)) {
            $dto = $parsed
            if ($s -notmatch '(Z|[+-]\d{2}:?\d{2})\s*$') {
                $dto = New-Object DateTimeOffset($dto.DateTime, $KstOffset) # naive -> KST wall clock
            }
        }
    }
    if ($null -eq $dto) { return $null }
    return $dto.ToOffset($KstOffset)
}

function Resolve-Ok($obj) {
    $ok = Get-FirstProp $obj @('ok')
    if ($null -ne $ok) { return [bool]$ok }
    $st = "$(Get-FirstProp $obj @('status','result'))"
    if ($st -match '^(ok|success|done|pass|passed|true)$') { return $true }
    if ($st -match 'fail|error|err|timeout|false') { return $false }
    return $null
}

function Get-StageTs($events, [string]$name) {
    foreach ($e in $events) {
        if ($e.stage -ieq $name -and $null -ne $e.ts) { return $e.ts }
    }
    return $null
}

# --- collect files ---------------------------------------------------------
$files = @()
if (Test-Path -LiteralPath $LogPath -PathType Leaf) {
    $files = @(Get-Item -LiteralPath $LogPath)
} elseif (Test-Path -LiteralPath $LogPath -PathType Container) {
    $files = Get-ChildItem -Path (Join-Path $LogPath '*') -File -Include *.jsonl,*.ndjson,*.log |
             Sort-Object LastWriteTime
} else {
    Write-Error "LogPath not found: $LogPath"; exit 2
}
if ($files.Count -eq 0) { Write-Error "no *.jsonl/*.ndjson/*.log files under $LogPath"; exit 2 }

# --- parse -Since -----------------------------------------------------------
$sinceDto = $null
$sinceLabel = '-'
if ($Since -ne '') {
    $m = [regex]::Match($Since.Trim(), '^(\d+)\s*([smhdSMHD])$')
    if ($m.Success) {
        $n = [int]$m.Groups[1].Value
        switch ($m.Groups[2].Value.ToLowerInvariant()) {
            's' { $delta = [TimeSpan]::FromSeconds($n) }
            'm' { $delta = [TimeSpan]::FromMinutes($n) }
            'h' { $delta = [TimeSpan]::FromHours($n) }
            'd' { $delta = [TimeSpan]::FromDays($n) }
        }
        $sinceDto = [DateTimeOffset]::Now.ToOffset($KstOffset) - $delta
    } else {
        $sinceDto = ConvertTo-Kst $Since
        if ($null -eq $sinceDto) { Write-Error "unparseable -Since: $Since"; exit 2 }
    }
    $sinceLabel = $sinceDto.ToString('yyyy-MM-dd HH:mm:ss') + ' KST'
}

# --- parse events ----------------------------------------------------------
$events = New-Object System.Collections.Generic.List[object]
$badLines = 0
$sinceDropped = 0
foreach ($f in $files) {
    foreach ($line in [IO.File]::ReadLines($f.FullName)) {
        $t = $line.Trim()
        if ($t -eq '' -or $t.StartsWith('#') -or $t.StartsWith('//')) { continue }
        try { $o = $t | ConvertFrom-Json -ErrorAction Stop } catch { $badLines++; continue }
        $sidv = "$(Get-FirstProp $o @('sid','sessionId','session_id','session'))"
        if ($sidv -eq '') { $sidv = 'unknown' }
        $stage = "$(Get-FirstProp $o @('stage','event','name','step'))"
        if ($stage -eq '') { $badLines++; continue }
        $ts = ConvertTo-Kst (Get-FirstProp $o @('ts','time','timestamp','at'))
        if ($null -ne $sinceDto -and $null -ne $ts -and $ts -lt $sinceDto) { $sinceDropped++; continue }
        $events.Add([pscustomobject]@{
            sid     = $sidv
            stage   = $stage
            ts      = $ts
            ok      = Resolve-Ok $o
            reqId   = "$(Get-FirstProp $o @('reqId','req_id','requestId','rid'))"
            source  = "$(Get-FirstProp $o @('source','src','origin'))"
            version = "$(Get-FirstProp $o @('version','appVersion','app_version','ver','v'))"
            seq     = $events.Count
        })
    }
}
if ($events.Count -eq 0) { Write-Error "no parseable stage events in $LogPath (bad lines: $badLines, sinceDropped: $sinceDropped)"; exit 3 }

# --- group sessions --------------------------------------------------------
$sessions = $events | Group-Object sid | ForEach-Object {
    $ev = $_.Group | Sort-Object { $_.seq }
    $lastTs = ($ev | Where-Object { $_.ts } | Select-Object -Last 1).ts
    [pscustomobject]@{ sid = $_.Name; ev = $ev; lastTs = $lastTs }
}
if ($Sid -ne '') {
    $sessions = $sessions | Where-Object { $_.sid -ieq $Sid -or $_.sid -like $Sid }
}
$sessions = $sessions | Sort-Object { if ($_.lastTs) { $_.lastTs.UtcTicks } else { 0 } } -Descending
if ($Last -gt 0) { $sessions = $sessions | Select-Object -First $Last }

# --- emit ------------------------------------------------------------------
Write-Output ("# g2_stage_status_v2 log={0} sessions={1} skippedLines={2} since={3} sinceDropped={4}" -f $LogPath, ($sessions | Measure-Object).Count, $badLines, $sinceLabel, $sinceDropped)
foreach ($s in $sessions) {
    $ev = $s.ev
    $src = ($ev | Where-Object { $_.source } | Select-Object -Last 1).source
    $ver = ($ev | Where-Object { $_.version } | Select-Object -Last 1).version
    $first = ($ev | Where-Object { $_.ts } | Select-Object -First 1).ts
    $firstStr = if ($first) { $first.ToString('yyyy-MM-dd HH:mm:ss') + ' KST' } else { '-' }
    Write-Output ("sid={0} source={1} version={2} first={3}" -f $s.sid, ($(if ($src) { $src } else { '-' })), ($(if ($ver) { $ver } else { '-' })), $firstStr)
    $latest = @{}
    foreach ($e in $ev) { $latest[$e.stage] = $e }   # last occurrence wins
    $ordered = $latest.Values | Sort-Object { if ($_.ts) { $_.ts.UtcTicks } else { $_.seq } }
    foreach ($e in $ordered) {
        $hh = if ($e.ts) { $e.ts.ToString('HH:mm:ss') } else { '--:--:--' }
        $okStr = if ($null -eq $e.ok) { '-' } elseif ($e.ok) { 'ok' } else { 'FAIL' }
        $rid = if ($e.reqId) { $e.reqId } else { '-' }
        Write-Output ("  {0} {1} {2} req={3}" -f $hh, $e.stage, $okStr, $rid)
    }

    # per-reqId latency + missing expected stages
    $reqGroups = $ev | Where-Object { $_.reqId -ne '' } | Group-Object reqId
    $reqRows = foreach ($g in $reqGroups) {
        $re = @($g.Group | Sort-Object { if ($_.ts) { 0 } else { 1 } }, { if ($_.ts) { $_.ts.UtcTicks } else { $_.seq } })
        $t0  = Get-StageTs $re 'request_sent'
        $tA  = Get-StageTs $re 'server_answer_received'
        $tRc = Get-StageTs $re 'render_called'
        $tR  = Get-StageTs $re 'render_ok'
        $renderBase = if ($tRc) { $tRc } elseif ($tA) { $tA } else { $t0 }
        $answerMs = if ($t0 -and $tA) { [int][Math]::Round(($tA - $t0).TotalMilliseconds) } else { $null }
        $renderMs = if ($tR -and $renderBase) { [int][Math]::Round(($tR - $renderBase).TotalMilliseconds) } else { $null }
        $e2eMs    = if ($t0 -and $tR) { [int][Math]::Round(($tR - $t0).TotalMilliseconds) } else { $null }
        $tsAll = @($re | Where-Object { $_.ts } | Sort-Object { $_.ts.UtcTicks })
        $spanMs = if ($tsAll.Count -ge 2) { [int][Math]::Round(($tsAll[-1].ts - $tsAll[0].ts).TotalMilliseconds) } elseif ($tsAll.Count -eq 1) { 0 } else { $null }
        $firstReq = if ($tsAll.Count -ge 1) { $tsAll[0].ts.ToString('HH:mm:ss.fff') } else { '-' }
        $seen = @{}
        foreach ($e in $re) { $seen[$e.stage.ToLowerInvariant()] = $true }
        $missing = @($Expect | Where-Object { -not $seen.ContainsKey($_.ToLowerInvariant()) })
        [pscustomobject]@{
            reqId = $g.Name; first = $firstReq; answerMs = $answerMs; renderMs = $renderMs
            e2eMs = $e2eMs; spanMs = $spanMs; missing = $missing; renderOk = ($null -ne $tR)
            sortTs = if ($tsAll.Count -ge 1) { $tsAll[0].ts.UtcTicks } else { [long]::MaxValue }
        }
    }
    if ($reqRows) {
        Write-Output '  requests:'
        foreach ($r in ($reqRows | Sort-Object { $_.sortTs })) {
            $am = if ($null -ne $r.answerMs) { $r.answerMs } else { '-' }
            $rm = if ($null -ne $r.renderMs) { $r.renderMs } else { '-' }
            $em = if ($null -ne $r.e2eMs) { $r.e2eMs } else { '-' }
            $sm = if ($null -ne $r.spanMs) { $r.spanMs } else { '-' }
            $miss = if ($r.missing.Count -gt 0) { $r.missing -join ',' } else { '-' }
            Write-Output ("    req={0} first={1} answer_ms={2} render_ms={3} e2e_ms={4} span_ms={5} missing={6}" -f $r.reqId, $r.first, $am, $rm, $em, $sm, $miss)
        }
        $okCount = @($reqRows | Where-Object { $_.renderOk }).Count
        Write-Output ("  reqSummary: total={0} renderOk={1} open={2}" -f ($reqRows | Measure-Object).Count, $okCount, (($reqRows | Measure-Object).Count - $okCount))
    }

    $a = if ($ev | Where-Object { $_.stage -ieq 'server_answer_received' }) { 'present' } else { 'absent' }
    $b = if ($ev | Where-Object { $_.stage -ieq 'render_ok' }) { 'present' } else { 'absent' }
    Write-Output ("  verdict: A=server_answer_received {0} B=render_ok {1} C=source {2}" -f $a, $b, ($(if ($src) { $src } else { '-' })))
}
