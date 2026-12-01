# G2Lane.ps1 - prl-07 lane (D07), PORT-AWARE-RELOAD-CONTRACT section 3.
# Two G2 surfaces, one lane:
#  * g2-display-static  - Spring-served assets main\resources\static\assets\g2-display
#    -> build\<lane>\resources\main\static. Verify = served-vs-source sha12 compare
#    (same semantics as scripts\dev_reload_watch.ps1 Sync-DevStaticToServedLane /
#    Get-DevFileSha12). Never a restart; the sync itself stays DevWatch's job.
#  * g2-preview-18790   - scripts\g2\Start-G2Display-18790.ps1 (exit 3=port-busy,
#    2=source-missing, 1=probe-fail). Owner is classified free|memhub|g2-preview|
#    unknown; memhub/unknown => BLOCKED_PORT_CONFLICT. Never pick a new port,
#    never kill the owner (contract section 1/4).
# PowerShell 5.1, dot-source. Returns pscustomobject; ok/reason fields, no exceptions.

# Optional D02 helper: use PortWait.ps1 when the file exists, else local minimal probe.
$script:G2PortWaitPath = Join-Path $PSScriptRoot '..\PortWait.ps1'
if (Test-Path -LiteralPath $script:G2PortWaitPath) { try { . $script:G2PortWaitPath } catch { } }
$script:G2Root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
$script:G2SrcStaticDefault = Join-Path $script:G2Root 'main\resources\static\assets\g2-display'
# Served-lane candidates in resolution order (meta-display-spring is the verified
# server of g2-display per port_registry.json; wear/rag-launcher kept for parity
# with Resolve-DevServedStaticDir in dev_reload_watch.ps1).
$script:G2ServedLaneNames = @('desktop-meta-display', 'desktop-meta-display-wear', 'desktop-rag-launcher')
$script:G2PreviewPort = 18790
$script:G2PreviewHealthUrl = 'http://127.0.0.1:18790/health'
$script:G2StartScript = Join-Path $script:G2Root 'scripts\g2\Start-G2Display-18790.ps1'

function script:Get-G2Prop($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    if ($obj -is [System.Collections.IDictionary]) {
        if ($obj.Contains($name)) { return $obj[$name] }
        return $null
    }
    $p = $obj.PSObject.Properties[$name]
    if ($null -ne $p) { return $p.Value }
    return $null
}

# --- local minimal fallbacks (used only when D02 PortWait is absent) ----------
function script:G2-GetPortOwnerRaw([int]$Port) {
    $c = $null
    try { $c = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1 } catch { $c = $null }
    if ($null -eq $c) { return $null }
    $procId = [int]$c.OwningProcess
    $name = ''
    try { $name = [string](Get-Process -Id $procId -ErrorAction Stop).ProcessName } catch { }
    [pscustomobject]@{port=$Port; pid=$procId; name=$name; commandLine=$null}
}
function script:G2-GetProcessCommandLineRaw([int]$ProcId) {
    # Empty string = unreadable (elevated/foreign-security process is the main cause).
    try {
        $p = Get-CimInstance Win32_Process -Filter ("ProcessId={0}" -f $ProcId) -ErrorAction Stop
        if ($null -eq $p) { return '' }
        return [string]$p.CommandLine
    } catch { return '' }
}
function script:G2-GetHttpBodyRaw([string]$Url, [int]$TimeoutSec) {
    # Body-read probe used ONLY for owner classification (the /health name= check
    # the contract cites for memhub). Errors -> ''.
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Method = 'GET'; $req.Timeout = ($TimeoutSec * 1000); $req.ReadWriteTimeout = ($TimeoutSec * 1000)
        $req.AllowAutoRedirect = $false; $req.Proxy = $null
        $resp = $req.GetResponse()
        try {
            $sr = New-Object IO.StreamReader($resp.GetResponseStream())
            try { return $sr.ReadToEnd() } finally { $sr.Close() }
        } finally { $resp.Close() }
    } catch [System.Net.WebException] {
        $we = $_.Exception
        if ($null -ne $we.Response) {
            try {
                $sr = New-Object IO.StreamReader($we.Response.GetResponseStream())
                try { return $sr.ReadToEnd() } finally { $sr.Close() }
            } catch { return '' } finally { try { $we.Response.Close() } catch { } }
        }
        return ''
    } catch { return '' }
}
function script:G2-Sha12Raw([string]$Path) {
    # Same hash shape as dev_reload_watch.ps1 Get-DevFileSha12.
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.Substring(0, 12)
}
function script:G2-FindDevWatchRaw {
    try {
        $own = [int]$PID
        $rows = Get-CimInstance Win32_Process -Filter "Name='powershell.exe' OR Name='pwsh.exe'" -ErrorAction SilentlyContinue
        foreach ($r in @($rows)) {
            if ([int]$r.ProcessId -eq $own) { continue }
            $c = [string]$r.CommandLine
            if ($c -match 'dev_reload_watch\.ps1') { return $true }
        }
    } catch { }
    return $false
}
function script:G2-RunG2StartRaw([string]$Root) {
    # Synchronous run: the launcher itself detaches the python server and probes
    # /index.html before exiting (exit 3=port-busy, 2=source-missing, 1=probe-fail).
    $out = ''
    $code = 1
    try {
        $out = (& powershell -NoProfile -ExecutionPolicy Bypass -File $script:G2StartScript 2>&1 | Out-String)
        $code = $LASTEXITCODE
    } catch { $out = $_.Exception.Message; $code = 1 }
    $tail = ($out -split "`n" | Where-Object { $_.Trim() -ne '' } | Select-Object -Last 4) -join ' | '
    [pscustomobject]@{exit=[int]$code; tail=$tail}
}

# --- deps resolution ----------------------------------------------------------
function script:Resolve-G2Deps($Deps) {
    $d = [ordered]@{
        GetPortOwner = { param($p)
            if (Get-Command Get-PortOwner -ErrorAction SilentlyContinue) { return Get-PortOwner -Port $p }
            return (script:G2-GetPortOwnerRaw $p)
        }
        GetProcessCommandLine = { param($procId) return (script:G2-GetProcessCommandLineRaw $procId) }
        GetHttpBody = { param($url, $timeoutSec) return (script:G2-GetHttpBodyRaw $url $timeoutSec) }
        FindDevWatch = { return (script:G2-FindDevWatchRaw) }
        RunG2Start = { param($root) return (script:G2-RunG2StartRaw $root) }
        SourceDir = $null   # default: <root>\main\resources\static\assets\g2-display
        ServedDir = $null   # default: first existing build\<lane>\...\g2-display
    }
    if ($null -ne $Deps) {
        foreach ($k in $Deps.Keys) { $d[$k] = $Deps[$k] }
    }
    return $d
}

function script:Resolve-G2ServedDir($Deps) {
    # Explicit override wins; else first existing build\<lane> copy of the assets.
    $explicit = [string](Get-G2Prop $Deps 'ServedDir')
    if (-not [string]::IsNullOrWhiteSpace($explicit)) { return $explicit }
    foreach ($lane in $script:G2ServedLaneNames) {
        $cand = Join-Path $script:G2Root ("build\{0}\resources\main\static\assets\g2-display" -f $lane)
        if (Test-Path -LiteralPath $cand -PathType Container) { return $cand }
    }
    return $null
}

function script:Compare-G2StaticSha {
    # served-vs-source sha12 compare, same semantics as DevWatch's static lane.
    # ok = every source file is served with identical sha12. Extra served files
    # are reported but do not flip ok (residue, not staleness of a live asset).
    param([string]$SourceDir, [string]$ServedDir)
    $res = [pscustomobject]@{ ok=$false; reason=''; status=''; files=@(); drift=@(); missing=@(); extra=@(); served=$ServedDir }
    if ([string]::IsNullOrWhiteSpace($SourceDir) -or -not (Test-Path -LiteralPath $SourceDir -PathType Container)) {
        $res.reason = 'static-source-dir-missing'; $res.status = 'source-missing'; return $res
    }
    if ([string]::IsNullOrWhiteSpace($ServedDir)) {
        $res.reason = 'static-served-dir-missing'; $res.status = 'served-unresolved'; return $res
    }
    if (-not (Test-Path -LiteralPath $ServedDir -PathType Container)) {
        $res.reason = 'static-served-dir-missing'; $res.status = 'served-missing'; return $res
    }
    $srcFull = [IO.Path]::GetFullPath($SourceDir).TrimEnd('\')
    $srvFull = [IO.Path]::GetFullPath($ServedDir).TrimEnd('\')
    $files = @(); $drift = @(); $missing = @()
    foreach ($f in @(Get-ChildItem -LiteralPath $srcFull -File -Recurse -ErrorAction SilentlyContinue)) {
        $rel = $f.FullName.Substring($srcFull.Length + 1)
        $dst = Join-Path $srvFull $rel
        $srcSha = script:G2-Sha12Raw $f.FullName
        if (-not (Test-Path -LiteralPath $dst -PathType Leaf)) {
            $missing += $rel; $files += [pscustomobject]@{rel=$rel; src=$srcSha; served='absent'; match=$false}
            continue
        }
        $srvSha = script:G2-Sha12Raw $dst
        $m = ($srcSha -eq $srvSha)
        if (-not $m) { $drift += $rel }
        $files += [pscustomobject]@{rel=$rel; src=$srcSha; served=$srvSha; match=$m}
    }
    $extra = @()
    foreach ($f in @(Get-ChildItem -LiteralPath $srvFull -File -Recurse -ErrorAction SilentlyContinue)) {
        $rel = $f.FullName.Substring($srvFull.Length + 1)
        if (-not (Test-Path -LiteralPath (Join-Path $srcFull $rel) -PathType Leaf)) { $extra += $rel }
    }
    $res.files = $files; $res.drift = $drift; $res.missing = $missing; $res.extra = $extra
    $res.ok = ($drift.Count -eq 0 -and $missing.Count -eq 0)
    $res.reason = $(if ($res.ok) { 'static-sha-match' } else { 'static-sha-drift' })
    $res.status = ("match={0} drift={1} missing={2} extra={3}" -f (@($files | Where-Object {$_.match}).Count), $drift.Count, $missing.Count, $extra.Count)
    return $res
}

function script:Get-G2PreviewOwnerClass($Owner, $Deps) {
    # Three-way owner verdict demanded by the brief: memhub | g2-preview | unknown
    # ('free' when nothing listens). Process name/cmdline first, /health body as
    # the fallback the contract cites ("GET /health name=memhub").
    if ($null -eq $Owner) { return 'free' }
    $cmd = [string](Get-G2Prop $Owner 'commandLine')
    if ([string]::IsNullOrWhiteSpace($cmd)) {
        $procId = [int](Get-G2Prop $Owner 'pid')
        if ($procId -gt 0) { $cmd = [string](& $Deps.GetProcessCommandLine $procId) }
    }
    $hay = (([string](Get-G2Prop $Owner 'name')) + ' ' + $cmd).ToLowerInvariant()
    if ($hay -match 'memhub') { return 'memhub' }
    if ($hay -match 'http\.server|start-g2display|g2-display|serve-root|g2preview') { return 'g2-preview' }
    $body = ''
    try { $body = [string](& $Deps.GetHttpBody $script:G2PreviewHealthUrl 3) } catch { $body = '' }
    $b = $body.ToLowerInvariant()
    if ($b -match 'memhub') { return 'memhub' }
    if ($b -match 'g2') { return 'g2-preview' }
    return 'unknown'
}

# --- lane entry ---------------------------------------------------------------
function Invoke-G2Lane {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory=$false)]$Impact,
        [switch]$DryRun,
        $Deps
    )
    $d = Resolve-G2Deps $Deps
    $evidence = New-Object System.Collections.ArrayList
    $verdicts = @()   # @{action;reason}
    $ports = @()
    $health = [pscustomobject]@{ok=$true; status='not-checked'}

    $staticLanes = @(); $serviceIds = @(); $restartIds = @()
    $v = Get-G2Prop $Impact 'staticLanes';       if ($v) { $staticLanes = @($v) }
    $v = Get-G2Prop $Impact 'serviceIds';        if ($v) { $serviceIds  = @($v) }
    $v = Get-G2Prop $Impact 'restartServiceIds'; if ($v) { $restartIds  = @($v) }
    $staticHit  = ($staticLanes -contains 'g2-display-static') -or ($serviceIds -contains 'g2-display-static')
    $previewHit = ($serviceIds -contains 'g2-preview-18790') -or ($restartIds -contains 'g2-preview-18790')

    if (-not $staticHit -and -not $previewHit) {
        return [pscustomobject]@{
            lane='g2'; action='NOOP'; reason='no-g2-impact'; ports=@()
            health=$health; evidence=@('impact has no g2-display-static / g2-preview-18790 entry')
        }
    }

    $dw = $false
    try { $dw = [bool](& $d.FindDevWatch) } catch { $dw = $false }
    [void]$evidence.Add("devwatch-active=$dw (static sync stays DevWatch-owned; this lane verifies only)")

    # ---- static g2-display: served sha12 verify, restart-free -----------------
    if ($staticHit) {
        $src = [string]$d.SourceDir
        if ([string]::IsNullOrWhiteSpace($src)) { $src = $script:G2SrcStaticDefault }
        $srv = Resolve-G2ServedDir $d
        $cmp = Compare-G2StaticSha -SourceDir $src -ServedDir $srv
        $srvLabel = $(if ($srv) { $srv } else { '<unresolved>' })
        [void]$evidence.Add(("g2-display-static sha12-compare reason={0} src={1} served={2} {3}" -f $cmp.reason, $src, $srvLabel, $cmp.status))
        foreach ($f in @($cmp.files)) {
            if (-not $f.match) { [void]$evidence.Add(("drift {0} src-sha12={1} served-sha12={2}" -f $f.rel, $f.src, $f.served)) }
        }
        foreach ($m in @($cmp.missing)) { [void]$evidence.Add("missing $m served=absent") }
        foreach ($x in @($cmp.extra))   { [void]$evidence.Add("extra $x present-only-in-served") }
        $health = [pscustomobject]@{ok=$cmp.ok; status=("static:{0}" -f $cmp.status)}
        $verdicts += [pscustomobject]@{action='NOOP'; reason=$cmp.reason}
    }

    # ---- g2-preview-18790: 3-way owner verdict, conflict-safe ------------------
    if ($previewHit) {
        $ports += $script:G2PreviewPort
        $owner = $null
        try { $owner = & $d.GetPortOwner $script:G2PreviewPort } catch { $owner = $null }
        $class = Get-G2PreviewOwnerClass -Owner $owner -Deps $d
        $ownerDesc = $(if ($owner) { "pid={0} name={1}" -f $owner.pid, $owner.name } else { 'none' })
        [void]$evidence.Add("g2-preview-18790 owner-class=$class ($ownerDesc)")
        switch ($class) {
            'memhub' {
                [void]$evidence.Add('owner=memhub -> no ad-hoc port pick, never kill foreign (contract 1/4)')
                $health = [pscustomobject]@{ok=$false; status='port-conflict-18790'}
                $verdicts += [pscustomobject]@{action='BLOCKED'; reason='BLOCKED_PORT_CONFLICT'}
            }
            'unknown' {
                [void]$evidence.Add('owner=unknown -> cannot prove g2-preview, kill forbidden')
                $health = [pscustomobject]@{ok=$false; status='port-conflict-18790'}
                $verdicts += [pscustomobject]@{action='BLOCKED'; reason='BLOCKED_PORT_CONFLICT'}
            }
            'g2-preview' {
                $health = [pscustomobject]@{ok=$true; status='already-running'}
                $verdicts += [pscustomobject]@{action='NOOP'; reason='g2-preview-already-running'}
            }
            default {  # free
                $indexPath = Join-Path $script:G2SrcStaticDefault 'index.html'
                if ($DryRun) {
                    [void]$evidence.Add('plan: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\g2\Start-G2Display-18790.ps1 (exit3=port-busy,2=source-missing,1=probe-fail)')
                    $verdicts += [pscustomobject]@{action='NOOP'; reason='dry-run-plan'}
                } elseif (-not (Test-Path -LiteralPath $indexPath -PathType Leaf)) {
                    [void]$evidence.Add("g2 source statics missing: $script:G2SrcStaticDefault")
                    $health = [pscustomobject]@{ok=$false; status='source-missing'}
                    $verdicts += [pscustomobject]@{action='BLOCKED'; reason='g2-source-missing'}
                } else {
                    $run = & $d.RunG2Start $script:G2Root
                    [void]$evidence.Add(("Start-G2Display-18790.ps1 exit={0} tail={1}" -f $run.exit, $run.tail))
                    if ([int]$run.exit -eq 0) {
                        $health = [pscustomobject]@{ok=$true; status='started'}
                        $verdicts += [pscustomobject]@{action='RESTARTED'; reason='g2-preview-started'}
                    } else {
                        $health = [pscustomobject]@{ok=$false; status=("start-exit-{0}" -f $run.exit)}
                        $verdicts += [pscustomobject]@{action='BLOCKED'; reason=("g2-start-exit-{0}" -f $run.exit)}
                    }
                }
            }
        }
    }

    # precedence: BLOCKED > DEFERRED > RESTARTED > NOOP
    $action = 'NOOP'
    foreach ($x in @($verdicts)) { if ($x.action -eq 'BLOCKED') { $action = 'BLOCKED' } }
    if ($action -eq 'NOOP') { foreach ($x in @($verdicts)) { if ($x.action -eq 'DEFERRED') { $action = 'DEFERRED' } } }
    if ($action -eq 'NOOP') { foreach ($x in @($verdicts)) { if ($x.action -eq 'RESTARTED') { $action = 'RESTARTED' } } }
    $reason = (@($verdicts | ForEach-Object { $_.reason } | Select-Object -Unique) -join ';')

    return [pscustomobject]@{
        lane='g2'; action=$action; reason=$reason
        ports=@($ports); health=$health; evidence=@($evidence.ToArray())
    }
}
