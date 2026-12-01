# llm_rag_lane_tests.ps1 - prl-08 lane (D08), PORT-AWARE-RELOAD-CONTRACT section 3.
# Mock-only by default (TestHttpHealth/GetOllamaService/GetPortOwner injected).
# Three tests bind a real HttpListener on 25000-25999 and exercise the real
# Test-HttpHealth (dot-sourced from PortWait.ps1) against 200 / 404 / refused.
# No live server/port (11434, 18180-18182, 443, 18790) is touched. ASCII only.
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\port_reload\tests\llm_rag_lane_tests.ps1
# exit 0 = all PASS (>=10), exit 1 = any FAIL.
$ErrorActionPreference = 'Stop'
$rootDir = Split-Path $PSScriptRoot -Parent
$modPath = Join-Path $rootDir 'lanes\LlmRagLane.ps1'
. (Join-Path $rootDir 'PortWait.ps1')

$script:pass = 0; $script:fail = 0
function T([string]$name, [scriptblock]$body) {
    try { & $body; $script:pass++; Write-Output "PASS $name" }
    catch { $script:fail++; Write-Output ("FAIL {0} :: {1}" -f $name, $_.Exception.Message) }
}
function Assert($cond, [string]$msg) { if (-not $cond) { throw $msg } }

$dotErr = ''; $dotOk = $false
if (Test-Path -LiteralPath $modPath) {
    try { . $modPath } catch { $dotErr = $_.Exception.Message }
} else { $dotErr = "missing-file:$modPath" }
if ([string]::IsNullOrEmpty($dotErr) -and (Get-Command Invoke-LlmRagLane -ErrorAction SilentlyContinue)) { $dotOk = $true }
$script:dotOk = $dotOk
function Need-Impl { Assert $script:dotOk "impl not dot-sourced: $script:dotErr" }

# ---- mock state + deps factory ---------------------------------------------
$script:M = $null
function Reset-Mock {
    $script:M = @{
        healthOk   = $true
        status     = 200
        error      = $null
        httpCalls  = 0
        lastUrl    = $null
        healthUrl  = 'http://127.0.0.1:11434/api/tags'
        ownerCalls = 0
        owner      = [pscustomobject]@{port=11434; pid=4321; name='ollama'; commandLine='ollama.exe serve'}
    }
}
function New-Deps {
    @{
        GetOllamaService = {
            [pscustomobject]@{
                id='ollama-llm'; restartPolicy='NEVER_KILL_FOREIGN'
                ports=[pscustomobject]@{server=11434}
                health=@([pscustomobject]@{url=$script:M.healthUrl; expect=200})
            }
        }
        TestHttpHealth = { param($Url, $ExpectStatus, $TimeoutSec)
            $script:M.httpCalls++
            $script:M.lastUrl = $Url
            [pscustomobject]@{ ok=[bool]$script:M.healthOk; status=$script:M.status; ms=2; error=$script:M.error }
        }
        GetPortOwner = { param($Port)
            $script:M.ownerCalls++
            return $script:M.owner
        }
    }
}
function New-Impact($over) {
    $h = @{
        tier='NONE'; serviceIds=@('ollama-llm'); restartServiceIds=@()
        staticLanes=@(); ignored=@(); reasons=@('unit-test')
    }
    if ($over) { foreach ($k in $over.Keys) { $h[$k] = $over[$k] } }
    return [pscustomobject]$h
}

# ---- temp HttpListener helpers (25000-25999 only) ---------------------------
# NOTE: a scriptblock used as HttpListener async callback runs on a threadpool
# thread with no runspace and silently kills the host (exit 2). The responder
# therefore runs in Start-Job (separate powershell.exe) instead.
function Get-FreeTempPort {
    foreach ($p in 25000..25998) {
        $tl = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $p)
        try { $tl.Start(); $tl.Stop(); return $p } catch { try { $tl.Stop() } catch {} }
    }
    throw 'no free temp port in 25000-25998'
}
function Start-TempResponderJob([int]$Port, [int]$Code) {
    Start-Job -ScriptBlock {
        param($Port, $Code)
        try {
            $l = New-Object System.Net.HttpListener
            $l.Prefixes.Add("http://127.0.0.1:$Port/")
            $l.Start()
            $ctx = $l.GetContext()
            $ctx.Response.StatusCode = $Code
            $buf = [System.Text.Encoding]::UTF8.GetBytes('{}')
            $ctx.Response.ContentLength64 = $buf.Length
            $ctx.Response.OutputStream.Write($buf, 0, $buf.Length)
            $ctx.Response.Close()
            $l.Stop(); $l.Close()
        } catch { Write-Output ("RESPONDER-ERR " + $_.Exception.Message) }
    } -ArgumentList $Port, $Code
}
function Wait-ListenerUp([int]$Port) {
    for ($i = 0; $i -lt 150; $i++) {
        try {
            $c = New-Object System.Net.Sockets.TcpClient
            $c.Connect('127.0.0.1', $Port); $c.Close()
            return $true
        } catch { Start-Sleep -Milliseconds 100 }
    }
    return $false
}
function New-TempResponder([int]$Code) {
    foreach ($attempt in 1..3) {
        $port = Get-FreeTempPort
        $job = Start-TempResponderJob -Port $port -Code $Code
        if (Wait-ListenerUp -Port $port) { return @{ job = $job; port = $port } }
        Remove-Job $job -Force -ErrorAction SilentlyContinue
    }
    throw 'temp responder failed to bind a free port in 25000-25998'
}

# ---- tests ------------------------------------------------------------------
T 'impl-exports-invoke-llm-rag-lane' {
    Need-Impl
    Assert ((Get-Command Invoke-LlmRagLane).Parameters.ContainsKey('Impact')) 'missing -Impact'
    Assert ((Get-Command Invoke-LlmRagLane).Parameters.ContainsKey('DryRun')) 'missing -DryRun'
}

T 'noop-tier-none-empty-serviceids' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{tier='NONE'; serviceIds=@(); restartServiceIds=@()}
    $r = Invoke-LlmRagLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($r.reason -match 'restart-not-requested') "reason=$($r.reason)"
}

T 'noop-unrelated-service-memhub' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{serviceIds=@('memhub')}
    $r = Invoke-LlmRagLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($r.reason -match 'restart-not-requested') "reason=$($r.reason)"
}

T 'noop-ollama-embed-unknown-service' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{serviceIds=@('ollama-embed')}
    $r = Invoke-LlmRagLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($r.reason -match 'restart-not-requested') "reason=$($r.reason)"
}

T 'noop-ollama-llm-healthy' {
    Need-Impl; Reset-Mock
    $r = Invoke-LlmRagLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action) reason=$($r.reason)"
    Assert ($r.reason -match 'ollama') "reason=$($r.reason)"
    Assert ($r.health.ok) 'health.ok expected'
    Assert (@($r.ports) -contains 11434) 'ports should list 11434'
    Assert ($script:M.lastUrl -eq 'http://127.0.0.1:11434/api/tags') "probe url=$($script:M.lastUrl)"
    Assert (($r.evidence -join ' ') -match 'NEVER_KILL_FOREIGN') 'evidence must note NEVER_KILL_FOREIGN'
    Assert ($script:M.httpCalls -ge 1) 'health probe expected'
}

T 'deferred-spring-tier' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{tier='SPRING'; serviceIds=@('meta-display-spring'); restartServiceIds=@('meta-display-spring')}
    $r = Invoke-LlmRagLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'DEFERRED') "action=$($r.action)"
    Assert ($r.reason -eq 'delegated-to-meta-display-lane') "reason=$($r.reason)"
}

T 'deferred-spring-plus-ollama-mixed' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{tier='SPRING'; serviceIds=@('ollama-llm','meta-display-spring'); restartServiceIds=@('meta-display-spring')}
    $r = Invoke-LlmRagLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'DEFERRED') "action=$($r.action)"
    Assert ($r.reason -eq 'delegated-to-meta-display-lane') "reason=$($r.reason)"
}

T 'blocked-ollama-unreachable' {
    Need-Impl; Reset-Mock
    $script:M.healthOk = $false; $script:M.status = $null; $script:M.error = 'ConnectFailure'
    $r = Invoke-LlmRagLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'ollama-unreachable') "reason=$($r.reason)"
    Assert (($r.evidence -join ' ') -match 'Ollama') 'evidence must carry the user action (Ollama app)'
    Assert (($r.evidence -join ' ') -match 'auto-start') 'evidence must note auto-start forbidden'
}

T 'blocked-status-mismatch-503' {
    Need-Impl; Reset-Mock
    $script:M.healthOk = $false; $script:M.status = 503
    $r = Invoke-LlmRagLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'ollama-unreachable') "reason=$($r.reason)"
    Assert ($r.health.status -eq 503) "health.status=$($r.health.status)"
}

T 'blocked-beats-deferred-when-ollama-down' {
    Need-Impl; Reset-Mock
    $script:M.healthOk = $false; $script:M.status = $null; $script:M.error = 'ConnectFailure'
    $imp = New-Impact @{tier='SPRING'; serviceIds=@('meta-display-spring'); restartServiceIds=@('meta-display-spring')}
    $r = Invoke-LlmRagLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'ollama-unreachable') "reason=$($r.reason)"
}

T 'blocked-probe-exception-contained' {
    Need-Impl; Reset-Mock
    $d = New-Deps
    $d.TestHttpHealth = { throw 'simulated dep failure' }
    $r = Invoke-LlmRagLane -Impact (New-Impact) -Deps $d
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -match 'ollama') "reason=$($r.reason)"
}

T 'dryrun-healthy-noop' {
    Need-Impl; Reset-Mock
    $r = Invoke-LlmRagLane -Impact (New-Impact) -DryRun -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert (($r.evidence -join ' ') -match 'dry-run') 'evidence must mark dry-run'
    Assert ($r.health.ok) 'dry-run still probes health'
}

T 'dryrun-spring-still-deferred' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{tier='SPRING'; serviceIds=@('meta-display-spring'); restartServiceIds=@('meta-display-spring')}
    $r = Invoke-LlmRagLane -Impact $imp -DryRun -Deps (New-Deps)
    Assert ($r.action -eq 'DEFERRED') "action=$($r.action)"
    Assert ($r.reason -eq 'delegated-to-meta-display-lane') "reason=$($r.reason)"
}

T 'live-listener-200-noop' {
    Need-Impl; Reset-Mock
    $resp = New-TempResponder 200
    try {
        $script:M.healthUrl = "http://127.0.0.1:$($resp.port)/api/tags"
        $d = New-Deps; $d.Remove('TestHttpHealth')   # use real Test-HttpHealth
        $r = Invoke-LlmRagLane -Impact (New-Impact) -Deps $d
        Assert ($r.action -eq 'NOOP') "action=$($r.action) reason=$($r.reason)"
        Assert ($r.health.ok) 'health.ok expected for real 200'
        Assert ($r.health.status -eq 200) "status=$($r.health.status)"
    } finally { Remove-Job $resp.job -Force -ErrorAction SilentlyContinue }
}

T 'live-listener-404-blocked' {
    Need-Impl; Reset-Mock
    $resp = New-TempResponder 404
    try {
        $script:M.healthUrl = "http://127.0.0.1:$($resp.port)/api/tags"
        $d = New-Deps; $d.Remove('TestHttpHealth')
        $r = Invoke-LlmRagLane -Impact (New-Impact) -Deps $d
        Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
        Assert ($r.health.status -eq 404) "status=$($r.health.status)"
    } finally { Remove-Job $resp.job -Force -ErrorAction SilentlyContinue }
}

T 'live-conn-refused-blocked' {
    Need-Impl; Reset-Mock
    $port = Get-FreeTempPort
    $script:M.healthUrl = "http://127.0.0.1:$port/api/tags"
    $d = New-Deps; $d.Remove('TestHttpHealth')
    $r = Invoke-LlmRagLane -Impact (New-Impact) -Deps $d
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'ollama-unreachable') "reason=$($r.reason)"
    Assert ($null -eq $r.health.status) 'no status on transport failure'
}

T 'guard-no-restart-verbs-in-lane-source' {
    Need-Impl
    $src = [System.IO.File]::ReadAllText($modPath)
    Assert ($src -notmatch 'Stop-Process') 'lane must not kill processes'
    Assert ($src -notmatch 'ForceRestart-RAG') 'lane must not run ForceRestart-RAG.bat'
    Assert ($src -notmatch 'stop_rag_stack') 'lane must not run stop_rag_stack'
    Assert ($src -notmatch 'Start-Process') 'lane must not spawn processes'
}

T 'result-contract-shape' {
    Need-Impl; Reset-Mock
    $r = Invoke-LlmRagLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.lane -eq 'llm-rag') "lane=$($r.lane)"
    Assert (@('RESTARTED','NOOP','BLOCKED','DEFERRED') -contains $r.action) "action=$($r.action)"
    Assert ($null -ne $r.ports) 'ports missing'
    Assert ($null -ne $r.health -and ($null -ne $r.health.ok)) 'health.ok missing'
    Assert ($null -ne $r.evidence -and @($r.evidence).Count -gt 0) 'evidence empty'
    Assert (-not [string]::IsNullOrEmpty($r.reason)) 'reason empty'
}

Write-Output ("RESULT pass={0} fail={1}" -f $script:pass, $script:fail)
if ($script:fail -gt 0 -or $script:pass -lt 10) { exit 1 }
exit 0
