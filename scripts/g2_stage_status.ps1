<#
.SYNOPSIS
  g2_stage_status.ps1 - read-only per-session latest-stage viewer for G2 stage JSONL logs.

.DESCRIPTION
  Reads a JSON-lines stage log (one JSON object per line) and prints, per session:
    1 header line  : sid=.. source=.. version=.. first=<first ts, KST>
    N stage lines  : HH:mm:ss <stage> ok=<true|false|-> req=<reqId|->
                     (latest occurrence of each stage, chronological)
    1 verdict line : verdict: A=server_answer_received <present|absent>
                              B=render_ok <present|absent> C=source <value>
  Sessions are ordered by last event time (desc); -Last limits the count,
  -Sid filters to one session (exact, case-insensitive, or *wildcard*).

.PARAMETER LogPath
  Required. A .jsonl/.ndjson/.log file, or a directory containing them
  (all matching files in the directory are read, sorted by write time).

.PARAMETER Last
  Number of most-recent sessions to print. Default 3. 0 = all.

.PARAMETER Sid
  Optional session-id filter.

.NOTES
  Accepted field aliases (first present wins):
    session : sid, sessionId, session_id, session
    stage   : stage, event, name, step
    time    : ts, time, timestamp, at (ISO-8601 / epoch s / epoch ms / 'yyyy-MM-dd HH:mm:ss[.fff]'; naive = KST)
    ok      : ok (bool) or status|result in ok/success/done/pass|fail/error/err/timeout
    reqId   : reqId, req_id, requestId, rid
    source  : source, src, origin
    version : version, appVersion, app_version, ver, v
  Read-only: this script never writes to the log path.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$LogPath,
    [int]$Last = 3,
    [string]$Sid = ''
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
    if ($v -is [long] -or $v -is [int] -or ($v -is [string] -and $v -match '^\d{10,13}$')) {
        $n = [long]$v
        if ($n -gt 9999999999) { $dto = [DateTimeOffset]::FromUnixTimeMilliseconds($n) }
        else { $dto = [DateTimeOffset]::FromUnixTimeSeconds($n) }
    } else {
        $s = "$v"
        $parsed = [DateTimeOffset]::MinValue
        if ([DateTimeOffset]::TryParse($s, [ref]$parsed)) {
            $dto = $parsed
            if ($dto.Offset -eq [TimeSpan]::Zero -and $s -notmatch '(Z|[+-]\d{2}:?\d{2})\s*$') {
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

# --- parse events ----------------------------------------------------------
$events = New-Object System.Collections.Generic.List[object]
$badLines = 0
foreach ($f in $files) {
    foreach ($line in [IO.File]::ReadLines($f.FullName)) {
        $t = $line.Trim()
        if ($t -eq '' -or $t.StartsWith('#') -or $t.StartsWith('//')) { continue }
        try { $o = $t | ConvertFrom-Json -ErrorAction Stop } catch { $badLines++; continue }
        $sidv = "$(Get-FirstProp $o @('sid','sessionId','session_id','session'))"
        if ($sidv -eq '') { $sidv = 'unknown' }
        $stage = "$(Get-FirstProp $o @('stage','event','name','step'))"
        if ($stage -eq '') { $badLines++; continue }
        $events.Add([pscustomobject]@{
            sid     = $sidv
            stage   = $stage
            ts      = ConvertTo-Kst (Get-FirstProp $o @('ts','time','timestamp','at'))
            ok      = Resolve-Ok $o
            reqId   = "$(Get-FirstProp $o @('reqId','req_id','requestId','rid'))"
            source  = "$(Get-FirstProp $o @('source','src','origin'))"
            version = "$(Get-FirstProp $o @('version','appVersion','app_version','ver','v'))"
            seq     = $events.Count
        })
    }
}
if ($events.Count -eq 0) { Write-Error "no parseable stage events in $LogPath (bad lines: $badLines)"; exit 3 }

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
Write-Output ("# g2_stage_status log={0} sessions={1} skippedLines={2}" -f $LogPath, ($sessions | Measure-Object).Count, $badLines)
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
    $a = if ($ev | Where-Object { $_.stage -ieq 'server_answer_received' }) { 'present' } else { 'absent' }
    $b = if ($ev | Where-Object { $_.stage -ieq 'render_ok' }) { 'present' } else { 'absent' }
    Write-Output ("  verdict: A=server_answer_received {0} B=render_ok {1} C=source {2}" -f $a, $b, ($(if ($src) { $src } else { '-' })))
}