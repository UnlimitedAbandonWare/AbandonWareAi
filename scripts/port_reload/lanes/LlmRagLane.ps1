# scripts/port_reload/lanes/LlmRagLane.ps1
# prl-08 D08 lane: LLM/RAG observation lane (dot-source only, PS5.1).
# ollama-llm (11434) is an external ollama.exe process -> restartPolicy
# NEVER_KILL_FOREIGN: this lane never restarts or kills anything, it only runs
# a read-only HTTP health probe. RAG runs inside the Spring app, so Spring
# (java/config) restarts are delegated to the meta-display lane -> DEFERRED.
# Contract: docs/agents-rules/PORT-AWARE-RELOAD-CONTRACT.md sec.1/3/4. ASCII only.

function script:Get-LlmProp($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    if ($obj -is [System.Collections.IDictionary]) {
        if ($obj.Contains($name)) { return $obj[$name] }
        return $null
    }
    $p = $obj.PSObject.Properties[$name]
    if ($null -ne $p) { return $p.Value }
    return $null
}

function script:Get-LlmList($obj, [string]$name) {
    $v = Get-LlmProp $obj $name
    if ($null -eq $v) { return @() }
    return @($v)
}

function script:Get-LlmIdSet($Impact) {
    # union of serviceIds + restartServiceIds, lowercase for stable matching
    $set = @{}
    foreach ($s in (@(Get-LlmList $Impact 'serviceIds') + @(Get-LlmList $Impact 'restartServiceIds'))) {
        if ($null -ne $s) { $set[([string]$s).ToLowerInvariant()] = $true }
    }
    return $set
}

function script:Invoke-LlmHttpFallback {
    # Minimal Test-HttpHealth-compatible probe, used only when neither an injected
    # dep nor the dot-sourced Test-HttpHealth function is available. Same contract:
    # StatusCode only, never reads Content; transport failures -> status=$null+error.
    param(
        [Parameter(Mandatory=$true)][string]$Url,
        [int]$ExpectStatus = 200,
        [int]$TimeoutSec = 5
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $status = $null; $err = $null
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Method = 'GET'
        $req.Timeout = ($TimeoutSec * 1000)
        $req.ReadWriteTimeout = ($TimeoutSec * 1000)
        $req.AllowAutoRedirect = $false
        $req.Proxy = $null
        $resp = $req.GetResponse()
        try { $status = [int]$resp.StatusCode } finally { $resp.Close() }
    } catch [System.Net.WebException] {
        $we = $_.Exception
        if ($null -ne $we.Response) {
            try { $status = [int]$we.Response.StatusCode } catch { $status = $null }
            try { $we.Response.Close() } catch {}
        } else { $err = [string]$we.Status }
    } catch { $err = $_.Exception.GetType().Name }
    [pscustomobject]@{
        ok = ($null -ne $status -and $status -eq $ExpectStatus)
        status = $status; ms = [int64]$sw.ElapsedMilliseconds; error = $err
    }
}

function script:Resolve-LlmOllamaService($Deps) {
    # Resolution order: injected dep -> dot-sourced Get-PortService -> contract constants.
    if ($null -ne $Deps) {
        $g = Get-LlmProp $Deps 'GetOllamaService'
        if ($null -ne $g) {
            try { $s = & $g; if ($null -ne $s) { return $s } } catch {}
        }
    }
    if (Get-Command Get-PortService -ErrorAction SilentlyContinue) {
        try {
            $r = Get-PortService -Id 'ollama-llm'
            if ((Get-LlmProp $r 'ok') -and ($null -ne (Get-LlmProp $r 'service'))) { return (Get-LlmProp $r 'service') }
        } catch {}
    }
    return [pscustomobject]@{
        id = 'ollama-llm'
        ports = [pscustomobject]@{ server = 11434 }
        health = @([pscustomobject]@{ url = 'http://127.0.0.1:11434/api/tags'; expect = 200 })
        restartPolicy = 'NEVER_KILL_FOREIGN'
    }
}

function Invoke-LlmRagLane {
    # contract: -Impact <obj> [-DryRun] ->
    #   @{lane;action='RESTARTED|NOOP|BLOCKED|DEFERRED';reason;ports=@();health=@{ok;status};evidence=@()}
    # -Deps is a test seam (mock scriptblocks), not a contract parameter.
    param(
        [Parameter(Mandatory=$true)]$Impact,
        [switch]$DryRun,
        $Deps
    )
    $lane = 'llm-rag'
    $evidence = @()
    $evidence += 'contract:PORT-AWARE-RELOAD-CONTRACT.md:11 (ollama-llm 11434, NEVER_KILL_FOREIGN)'
    if ($DryRun) { $evidence += 'mode:dry-run (this lane has no mutating calls)' }
    try {
        $svc = Resolve-LlmOllamaService $Deps
        $healthUrl = 'http://127.0.0.1:11434/api/tags'
        $expect = 200
        $hl = @(Get-LlmList $svc 'health')
        if ($hl.Count -gt 0) {
            $u = Get-LlmProp $hl[0] 'url';    if ($u) { $healthUrl = [string]$u }
            $e = Get-LlmProp $hl[0] 'expect'; if ($null -ne $e) { $expect = [int]$e }
        }
        $ports = @()
        $pobj = Get-LlmProp $svc 'ports'
        if ($null -ne $pobj) {
            if ($pobj -is [System.Collections.IDictionary]) { foreach ($v in $pobj.Values) { $ports += [int]$v } }
            else { foreach ($pr in $pobj.PSObject.Properties) { $ports += [int]$pr.Value } }
        }
        if ($ports.Count -eq 0) { $ports = @(11434) }

        # ---- impact classification ------------------------------------------
        $tier = [string](Get-LlmProp $Impact 'tier')
        $ids = Get-LlmIdSet $Impact
        $hasSpring = ($tier -eq 'SPRING') -or $ids.ContainsKey('meta-display-spring')
        $hasOllama = $ids.ContainsKey('ollama-llm')
        $evidence += ("impact:tier={0} serviceIds=[{1}] restartServiceIds=[{2}]" -f $tier,
            ((@(Get-LlmList $Impact 'serviceIds')) -join ','),
            ((@(Get-LlmList $Impact 'restartServiceIds')) -join ','))

        # ---- health probe (read-only; the lane's only external call) --------
        $h = $null
        try {
            $test = $null
            if ($null -ne $Deps) { $test = Get-LlmProp $Deps 'TestHttpHealth' }
            if ($null -ne $test) { $h = & $test $healthUrl $expect 5 }
            elseif (Get-Command Test-HttpHealth -ErrorAction SilentlyContinue) {
                $h = Test-HttpHealth -Url $healthUrl -ExpectStatus $expect -TimeoutSec 5
            }
            else { $h = Invoke-LlmHttpFallback -Url $healthUrl -ExpectStatus $expect -TimeoutSec 5 }
        } catch {
            $h = [pscustomobject]@{ ok=$false; status=$null; ms=0; error=('probe-exception:' + $_.Exception.Message) }
        }
        $health = [pscustomobject]@{ ok = [bool](Get-LlmProp $h 'ok'); status = (Get-LlmProp $h 'status') }
        $evidence += ("probe:GET {0} expect={1} status={2} ms={3} error={4}" -f $healthUrl, $expect,
            $health.status, (Get-LlmProp $h 'ms'), (Get-LlmProp $h 'error'))

        # ---- port owner observation (best-effort, read-only) -----------------
        try {
            $go = $null
            if ($null -ne $Deps) { $go = Get-LlmProp $Deps 'GetPortOwner' }
            foreach ($p in $ports) {
                $owner = $null
                if ($null -ne $go) { $owner = & $go $p }
                elseif (Get-Command Get-PortOwner -ErrorAction SilentlyContinue) { $owner = Get-PortOwner -Port $p }
                if ($null -ne $owner) {
                    $evidence += ("owner:port {0} pid={1} name={2}" -f $p, (Get-LlmProp $owner 'pid'), (Get-LlmProp $owner 'name'))
                }
            }
        } catch {}

        # ---- verdict ----------------------------------------------------------
        # Precedence: ollama down needs user action regardless of who owns any
        # restart, so BLOCKED beats DEFERRED. Ollama itself is never restarted.
        $action = 'NOOP'; $reason = 'restart-not-requested'
        if (-not $health.ok) {
            $action = 'BLOCKED'; $reason = 'ollama-unreachable'
            $evidence += 'user-action: check that the Ollama app is running; auto-start is forbidden'
        } elseif ($hasSpring) {
            $action = 'DEFERRED'; $reason = 'delegated-to-meta-display-lane'
            $evidence += 'spring restart/config changes owned by lanes/MetaDisplayLane.ps1 (contract sec.2 D06)'
        } elseif (-not $hasOllama) {
            $action = 'NOOP'; $reason = 'restart-not-requested'
        } else {
            $action = 'NOOP'; $reason = 'ollama-llm-healthy-noop'
            $evidence += 'restart skipped: ollama-llm restartPolicy=NEVER_KILL_FOREIGN (external ollama.exe serve)'
        }
        return [pscustomobject]@{
            lane=$lane; action=$action; reason=$reason
            ports=$ports; health=$health; evidence=$evidence
        }
    } catch {
        return [pscustomobject]@{
            lane=$lane; action='BLOCKED'; reason=('lane-exception:' + $_.Exception.Message)
            ports=@(11434); health=[pscustomobject]@{ok=$false;status=$null}
            evidence=($evidence + @('unhandled lane exception'))
        }
    }
}
