# MetaDisplayLane.ps1 - prl-06 lane (D06), PORT-AWARE-RELOAD-CONTRACT section 3.
# Delegates the meta-display-spring restart (ports 18180/18181, netty 18182) to the
# existing restart paths only: ForceRestart-RAG.bat (non-elevated) or
# grokbot-tools\reload\Request-Reload.ps1 (elevated 18180 JVM, task Demo1-ElevatedReload).
# PowerShell 5.1, dot-source. Returns pscustomobject; ok/reason fields, no exceptions.

# Optional D02 helper: use PortWait.ps1 when the file exists, else local minimal polling.
$script:MLPortWaitPath = Join-Path $PSScriptRoot '..\PortWait.ps1'
if (Test-Path -LiteralPath $script:MLPortWaitPath) { try { . $script:MLPortWaitPath } catch { } }
$script:MLRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$script:MLReloadScript = 'C:\Users\nninn\grokbot-tools\reload\Request-Reload.ps1'
$script:MLPorts = @(18180, 18181, 18182)
$script:MLHealthUrls = @('http://127.0.0.1:18180/chat-ui', 'http://127.0.0.1:18181/actuator/health')

function script:Get-MLProp($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    if ($obj -is [System.Collections.IDictionary]) {
        if ($obj.Contains($name)) { return $obj[$name] }
        return $null
    }
    $p = $obj.PSObject.Properties[$name]
    if ($null -ne $p) { return $p.Value }
    return $null
}
function script:Test-MLProp($obj, [string]$name) {
    if ($null -eq $obj) { return $false }
    if ($obj -is [System.Collections.IDictionary]) { return $obj.Contains($name) }
    return ($null -ne $obj.PSObject.Properties[$name])
}

# --- local minimal fallbacks (used only when D02 PortWait is absent) ---------
function script:ML-GetPortOwnerRaw([int]$Port) {
    $c = $null
    try { $c = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1 } catch { $c = $null }
    if ($null -eq $c) { return $null }
    $procId = [int]$c.OwningProcess
    $name = ''
    try { $name = [string](Get-Process -Id $procId -ErrorAction Stop).ProcessName } catch { }
    [pscustomobject]@{port=$Port; pid=$procId; name=$name; commandLine=$null}
}
function script:ML-WaitPortFreeRaw([int]$Port, [int]$TimeoutSec, [int]$PollMs) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.ElapsedMilliseconds -lt ($TimeoutSec * 1000)) {
        if ($null -eq (script:ML-GetPortOwnerRaw $Port)) {
            return [pscustomobject]@{ok=$true; waitedMs=[int]$sw.ElapsedMilliseconds; owner=$null}
        }
        Start-Sleep -Milliseconds $PollMs
    }
    [pscustomobject]@{ok=$false; waitedMs=[int]$sw.ElapsedMilliseconds; owner=(script:ML-GetPortOwnerRaw $Port)}
}
function script:ML-WaitPortListenRaw([int]$Port, [int]$TimeoutSec, [int]$PollMs) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.ElapsedMilliseconds -lt ($TimeoutSec * 1000)) {
        $o = script:ML-GetPortOwnerRaw $Port
        if ($null -ne $o) { return [pscustomobject]@{ok=$true; waitedMs=[int]$sw.ElapsedMilliseconds; owner=$o} }
        Start-Sleep -Milliseconds $PollMs
    }
    [pscustomobject]@{ok=$false; waitedMs=[int]$sw.ElapsedMilliseconds; owner=$null}
}
function script:ML-TestHttpHealthRaw([string]$Url, [int]$ExpectStatus, [int]$TimeoutSec) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Method = 'GET'; $req.Timeout = ($TimeoutSec * 1000); $req.ReadWriteTimeout = ($TimeoutSec * 1000)
        $resp = $req.GetResponse()
        $code = [int]$resp.StatusCode
        $resp.Close()
        return [pscustomobject]@{ok=($code -eq $ExpectStatus); status=$code; ms=[int]$sw.ElapsedMilliseconds; error=''}
    } catch [System.Net.WebException] {
        $we = $_.Exception
        if ($null -ne $we.Response) {
            $code = [int]$we.Response.StatusCode
            $we.Response.Close()
            return [pscustomobject]@{ok=($code -eq $ExpectStatus); status=$code; ms=[int]$sw.ElapsedMilliseconds; error=''}
        }
        return [pscustomobject]@{ok=$false; status=$null; ms=[int]$sw.ElapsedMilliseconds; error=$we.Message}
    } catch {
        return [pscustomobject]@{ok=$false; status=$null; ms=[int]$sw.ElapsedMilliseconds; error=$_.Exception.Message}
    }
}
function script:ML-GetProcessCommandLineRaw([int]$ProcId) {
    # Empty string = unreadable (elevated/foreign-security process is the main cause).
    try {
        $p = Get-CimInstance Win32_Process -Filter ("ProcessId={0}" -f $ProcId) -ErrorAction Stop
        if ($null -eq $p) { return '' }
        return [string]$p.CommandLine
    } catch { return '' }
}
function script:ML-FindDevWatchRaw {
    try {
        $hits = @(Get-CimInstance Win32_Process -ErrorAction Stop |
            Where-Object { [string]$_.CommandLine -match '(?i)\b(powershell|pwsh)(\.exe)?\b[^\r\n]*\bdev_reload_watch(\.ps1)?(?![A-Za-z0-9_-])' })
        $mainStatePid = 0
        $mainStatePath = Join-Path $script:MLRoot 'var\dev-reload\watch.state.json'
        if (Test-Path -LiteralPath $mainStatePath -PathType Leaf) {
            try {
                $ws = Get-Content -LiteralPath $mainStatePath -Raw -Encoding UTF8 | ConvertFrom-Json
                if ([string](Get-MLProp $ws 'status') -ne 'stopped' -and
                    ([string](Get-MLProp $ws 'target') -eq 'main' -or [int](Get-MLProp $ws 'port') -eq 18180)) {
                    $mainStatePid = [int](Get-MLProp $ws 'pid')
                }
            } catch { $mainStatePid = 0 }
        }
        foreach ($proc in $hits) {
            $cmd = [string]$proc.CommandLine
            if (($cmd -match '(?i)(-MetaDisplay\b|-Target\s+[''"]?main\b|-Port\s+1818[012]\b)') -or
                ([int]$proc.ProcessId -eq $mainStatePid -and $mainStatePid -gt 0)) {
                return $true
            }
        }
        return $false
    } catch { return $false }
}
function script:ML-GetManagedMainStateRaw([string]$Root) {
    $base = Join-Path $Root 'run\g2-runtime'
    $mainRec = $null
    $reconcileRequired = $false
    $reconcileReason = ''
    try {
        if (Test-Path -LiteralPath (Join-Path $base 'pending-main-launch.json') -PathType Leaf) {
            $reconcileRequired = $true; $reconcileReason = 'pending-main-launch'
        } elseif (Test-Path -LiteralPath (Join-Path $base 'access-boundary.json') -PathType Leaf) {
            $reconcileRequired = $true; $reconcileReason = 'access-boundary-active'
        } elseif (Test-Path -LiteralPath (Join-Path $base 'transaction.json') -PathType Leaf) {
            $tx = Get-Content -LiteralPath (Join-Path $base 'transaction.json') -Raw -Encoding UTF8 | ConvertFrom-Json
            $phase = [string](Get-MLProp $tx 'phase')
            if ($phase -in @('shutdown-pending','verified-candidate','restoring-previous','rollback-stopping','rollback-draining')) {
                $reconcileRequired = $true; $reconcileReason = ("transaction-phase:" + $phase)
            }
        }
        $mainFile = Join-Path $base 'main.json'
        if (Test-Path -LiteralPath $mainFile -PathType Leaf) {
            $mainRec = Get-Content -LiteralPath $mainFile -Raw -Encoding UTF8 | ConvertFrom-Json
        }
    } catch { }
    return [pscustomobject]@{
        mainRecord = $mainRec
        reconcileRequired = $reconcileRequired
        reconcileReason = $reconcileReason
    }
}
function script:ML-GetWearManifestRoleRaw([int]$ProcId) {
    # Runtime-role fallback when the command line is unreadable: owned-runtime manifests.
    $base = Join-Path $script:MLRoot 'var\rag-launcher'
    if (-not (Test-Path -LiteralPath $base -PathType Container)) { return '' }
    foreach ($f in @(Get-ChildItem -LiteralPath $base -Filter 'spring-owned.json' -Recurse -ErrorAction SilentlyContinue)) {
        try { $m = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json } catch { continue }
        $lp = [int](Get-MLProp (Get-MLProp $m 'listener') 'processId')
        if ($lp -eq $ProcId) {
            $role = [string](Get-MLProp $m 'runtimeRole')
            if (-not [string]::IsNullOrWhiteSpace($role)) { return $role.ToLowerInvariant() }
        }
    }
    return ''
}
function script:ML-RunForceRestartBatRaw([string]$Root, [string]$Reason) {
    $bat = Join-Path $Root 'ForceRestart-RAG.bat'
    if (-not (Test-Path -LiteralPath $bat)) { return [pscustomobject]@{exit=99; tail="missing:$bat"} }
    $env:AWX_RAG_NO_PAUSE = '1'
    $out = & cmd.exe /c "call `"$bat`"" 2>&1 | Out-String
    $code = $LASTEXITCODE
    $tail = (($out -split "`r?`n") | Select-Object -Last 15) -join ' | '
    [pscustomobject]@{exit=[int]$code; tail=$tail}
}
function script:ML-RunRequestReloadRaw([string]$By, [string]$Reason, [string]$ReloadScript) {
    if (-not (Test-Path -LiteralPath $ReloadScript)) {
        return [pscustomobject]@{exit=20; out="missing:$ReloadScript"}
    }
    $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $ReloadScript -By $By -Reason $Reason 2>&1 | Out-String
    $code = $LASTEXITCODE
    $tail = (($out -split "`r?`n") | Select-Object -Last 15) -join ' | '
    [pscustomobject]@{exit=[int]$code; out=$tail}
}
function script:ML-WaitServiceReadyRaw([int[]]$Ports, [string[]]$HealthUrls, [int]$TimeoutSec) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $portRes = @(); $healthRes = @()
    while ($true) {
        $portRes = @(); $allPorts = $true
        foreach ($p in $Ports) {
            $o = script:ML-GetPortOwnerRaw $p
            if ($null -eq $o) { $allPorts = $false }
            $portRes += [pscustomobject]@{port=$p; ok=($null -ne $o)}
        }
        $healthRes = @(); $allHealth = $true
        if ($allPorts) {
            foreach ($u in $HealthUrls) {
                $h = script:ML-TestHttpHealthRaw $u 200 5
                if (-not $h.ok) { $allHealth = $false }
                $healthRes += [pscustomobject]@{url=$u; ok=$h.ok; status=$h.status}
            }
        } else { $allHealth = $false }
        if ($allPorts -and $allHealth) {
            return [pscustomobject]@{ok=$true; ports=$portRes; health=$healthRes; waitedMs=[int]$sw.ElapsedMilliseconds}
        }
        if ($sw.ElapsedMilliseconds -ge ($TimeoutSec * 1000)) {
            return [pscustomobject]@{ok=$false; ports=$portRes; health=$healthRes; waitedMs=[int]$sw.ElapsedMilliseconds}
        }
        Start-Sleep -Milliseconds 500
    }
}

function script:New-MLDeps {
    $deps = @{}
    if (Get-Command Get-PortOwner -ErrorAction SilentlyContinue) {
        $deps.GetPortOwner = { param($Port) Get-PortOwner -Port $Port }
    } else {
        $deps.GetPortOwner = { param($Port) ML-GetPortOwnerRaw $Port }
    }
    $deps.GetProcessCommandLine = { param($ProcId) ML-GetProcessCommandLineRaw $ProcId }
    $deps.GetWearManifestRole = { param($ProcId) ML-GetWearManifestRoleRaw $ProcId }
    $deps.GetManagedMainState = { param($Root) ML-GetManagedMainStateRaw $Root }
    $deps.FindDevWatch = { ML-FindDevWatchRaw }
    if (Get-Command Wait-PortFree -ErrorAction SilentlyContinue) {
        $deps.WaitPortFree = { param($Port, $TimeoutSec, $PollMs) Wait-PortFree -Port $Port -TimeoutSec $TimeoutSec -PollMs $PollMs }
    } else {
        $deps.WaitPortFree = { param($Port, $TimeoutSec, $PollMs) ML-WaitPortFreeRaw $Port $TimeoutSec $PollMs }
    }
    if (Get-Command Wait-ServiceReady -ErrorAction SilentlyContinue) {
        $deps.WaitServiceReady = { param($Ports, $HealthUrls, $TimeoutSec) Wait-ServiceReady -Ports $Ports -HealthUrls $HealthUrls -TimeoutSec $TimeoutSec }
    } else {
        $deps.WaitServiceReady = { param($Ports, $HealthUrls, $TimeoutSec) ML-WaitServiceReadyRaw $Ports $HealthUrls $TimeoutSec }
    }
    $deps.RunForceRestartBat = { param($Root, $Reason) ML-RunForceRestartBatRaw $Root $Reason }
    $deps.RunRequestReload = { param($By, $Reason, $ReloadScript) ML-RunRequestReloadRaw $By $Reason $ReloadScript }
    return $deps
}

function script:New-MLResult([string]$Action, [string]$Reason, $Ports, $Health, $Evidence) {
    [pscustomobject]@{
        lane='meta-display'; action=$Action; reason=$Reason
        ports=@($Ports); health=$Health; evidence=@($Evidence)
    }
}

function Invoke-MetaDisplayLane {
    param(
        [Parameter(Mandatory=$true)]$Impact,
        [switch]$DryRun,
        [hashtable]$Deps,
        [string]$Root,
        [int]$ReadyTimeoutSec = 120,
        [string]$Owner = 'port-aware-reload',
        [string]$Reason = '',
        [string]$RequestReloadScript
    )
    if (-not $Root) { $Root = $script:MLRoot }
    if (-not $RequestReloadScript) { $RequestReloadScript = $script:MLReloadScript }
    $D = New-MLDeps
    if ($null -ne $Deps) { foreach ($k in $Deps.Keys) { $D[$k] = $Deps[$k] } }
    $ev = New-Object System.Collections.ArrayList
    $health = @{ok=$false; status=$null; results=@()}

    # Gate 1: impact must actually request this service and must not carry dev-target or hold flags.
    if (Test-MLProp $Impact 'target') {
        $impTarget = [string](Get-MLProp $Impact 'target')
        if ($impTarget -eq 'dev') {
            [void]$ev.Add('gate: impact target=dev blocks meta-display-spring 18180 restart')
            return (New-MLResult 'BLOCKED' 'main-restart-blocked-for-dev-target' @() $health $ev)
        }
    }
    if (Test-MLProp $Impact 'holdReasons') {
        $holds = @([string[]](Get-MLProp $Impact 'holdReasons') | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        if ($holds.Count -gt 0) {
            [void]$ev.Add(('gate: holdReasons block 18180 restart :: ' + ($holds -join ';')))
            return (New-MLResult 'BLOCKED' 'main-restart-blocked-by-hold-reasons' @() $health $ev)
        }
    }
    if (Test-MLProp $Impact 'restartServiceIds') {
        $want = @([string[]](Get-MLProp $Impact 'restartServiceIds'))
        if ($want -notcontains 'meta-display-spring') {
            $tier = [string](Get-MLProp $Impact 'tier')
            [void]$ev.Add("gate: restartServiceIds does not contain meta-display-spring (tier=$tier)")
            return (New-MLResult 'NOOP' 'restart-not-requested' @() $health $ev)
        }
    }
    $ev.Add(("impact: tier={0} restartServiceIds={1}" -f [string](Get-MLProp $Impact 'tier'), ((@([string[]](Get-MLProp $Impact 'restartServiceIds'))) -join ','))) | Out-Null

    # Gate 2: DevWatch already owns restarts -> never double-restart (contract section 4).
    if ([bool](& $D.FindDevWatch)) {
        [void]$ev.Add('dev_reload_watch process detected -> no double restart')
        return (New-MLResult 'NOOP' 'devwatch-active' @() $health $ev)
    }

    # Gate 3: fixed-port owners -> wear protection / foreign owner / elevated guess.
    $owners = @{}
    foreach ($p in $script:MLPorts) {
        $o = & $D.GetPortOwner -Port $p
        if ($null -ne $o) {
            $owners[$p] = $o
            [void]$ev.Add(("port {0} listen pid={1} name={2}" -f $p, [int](Get-MLProp $o 'pid'), [string](Get-MLProp $o 'name')))
        } else {
            [void]$ev.Add(("port {0} not listening" -f $p))
        }
    }
    foreach ($p in $script:MLPorts) {
        if (-not $owners.ContainsKey($p)) { continue }
        $o = $owners[$p]
        $procId = [int](Get-MLProp $o 'pid')
        $cmd = [string](& $D.GetProcessCommandLine -ProcId $procId)
        $role = ''
        if ($cmd -match '--awx\.runtime\.role=([^\s"]+)') { $role = $Matches[1].ToLowerInvariant() }
        if ([string]::IsNullOrEmpty($role)) { $role = [string](& $D.GetWearManifestRole -ProcId $procId) }
        if ($role -eq 'wear') {
            [void]$ev.Add(("port {0} pid={1} role=wear -> protected" -f $p, $procId))
            return (New-MLResult 'DEFERRED' 'meta-display-wear-runtime-protected' @() $health $ev)
        }
    }

    $managedState = $null
    if ($D.ContainsKey('GetManagedMainState')) {
        try { $managedState = & $D.GetManagedMainState -Root $Root } catch { $managedState = $null }
    }
    if ($null -ne $managedState -and [bool](Get-MLProp $managedState 'reconcileRequired')) {
        $rReason = [string](Get-MLProp $managedState 'reconcileReason')
        [void]$ev.Add("managed main reconciliation required ($rReason) -> blocked")
        return (New-MLResult 'BLOCKED' ("runtime-requires-reconciliation:{0}" -f $rReason) @() $health $ev)
    }

    $elevated = $false; $foreign = $false
    $owner180 = $owners[18180]
    if ($null -ne $owner180) {
        $procId = [int](Get-MLProp $owner180 'pid')
        $cmd = [string](& $D.GetProcessCommandLine -ProcId $procId)
        $rootPrefix = $Root.TrimEnd('\').Replace('/', '\') + '\'
        $mainRec = if ($null -ne $managedState) { Get-MLProp $managedState 'mainRecord' } else { $null }
        $recordedMainPid = if ($null -ne $mainRec -and (Test-MLProp $mainRec 'pid')) { [int](Get-MLProp $mainRec 'pid') } else { 0 }
        $isManagedMainArgfile = ($recordedMainPid -eq $procId -and $recordedMainPid -gt 0 -and
            $cmd.Replace('/', '\') -match '(?i)@.*run\\g2-runtime\\runs\\main-[^\\\s"]+\\java\.args')
        if ([string]::IsNullOrEmpty($cmd)) {
            $elevated = $true
            [void]$ev.Add("port 18180 pid=$procId command line unreadable -> elevated reload path")
        } elseif ($isManagedMainArgfile) {
            [void]$ev.Add("port 18180 pid=$procId verified as managed main (@run/g2-runtime/runs/main-*/java.args)")
        } elseif ($cmd.Replace('/', '\').IndexOf($rootPrefix, [StringComparison]::OrdinalIgnoreCase) -lt 0 -and $cmd -notmatch 'com\.example\.lms\.LmsApplication') {
            $foreign = $true
            [void]$ev.Add("port 18180 pid=$procId owned by foreign process (not under root, not LmsApplication)")
        }
    } else {
        [void]$ev.Add('port 18180 free -> restart delegated to ForceRestart-RAG.bat (stop step no-ops)')
    }
    if ($foreign) {
        return (New-MLResult 'BLOCKED' ("foreign-port-owner:pid={0}" -f [int](Get-MLProp $owner180 'pid')) @() $health $ev)
    }

    # Branch plan (command order only; execution is below).
    if ($elevated) {
        $plan = @(
            ("powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"{0}`" -By {1} -Reason `"{2}`" -> schtasks /run /tn Demo1-ElevatedReload" -f $RequestReloadScript, $Owner, $Reason)
        )
    } else {
        $plan = @(
            "ForceRestart-RAG.bat (env AWX_RAG_NO_PAUSE=1) -> scripts\stop_rag_stack.ps1 -MetaDisplay",
            "wait 18180 free (bat internal 5s check)",
            "scripts\start_rag_stack.ps1 -MetaDisplay -ForceRestart -DevWatch",
            ("ready: ports 18180,18181 + health " + ($script:MLHealthUrls -join ' , '))
        )
    }
    for ($i = 0; $i -lt $plan.Count; $i++) { [void]$ev.Add(("plan[{0}]={1}" -f $i, $plan[$i])) }

    if ($DryRun) {
        [void]$ev.Add('dry-run: 0 mutating calls (read-only probes only)')
        $branch = if ($elevated) { 'request-reload' } else { 'force-restart' }
        return (New-MLResult 'NOOP' ("dry-run:{0}" -f $branch) @() $health $ev)
    }

    if ($elevated) {
        $rr = & $D.RunRequestReload -By $Owner -Reason $Reason -ReloadScript $RequestReloadScript
        $rcode = [int](Get-MLProp $rr 'exit')
        [void]$ev.Add(("Request-Reload.ps1 exit={0} {1}" -f $rcode, [string](Get-MLProp $rr 'out')))
        if ($rcode -eq 20) {
            [void]$ev.Add('BLOCKED_ELEVATION: task Demo1-ElevatedReload not installed; one-time user action: powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\nninn\grokbot-tools\reload\Install-ReloadTask.ps1 (admin)')
            return (New-MLResult 'BLOCKED' 'BLOCKED_ELEVATION' @() $health $ev)
        }
        if ($rcode -ne 0) {
            return (New-MLResult 'BLOCKED' ("request-reload-exit-{0}" -f $rcode) @() $health $ev)
        }
    } else {
        $bat = & $D.RunForceRestartBat -Root $Root -Reason $Reason
        $bcode = [int](Get-MLProp $bat 'exit')
        [void]$ev.Add(("ForceRestart-RAG.bat exit={0} tail={1}" -f $bcode, [string](Get-MLProp $bat 'tail')))
        if ($bcode -ne 0) {
            return (New-MLResult 'BLOCKED' ("force-restart-exit-{0}" -f $bcode) @() $health $ev)
        }
    }

    # Ready: 18180+18181 listen and health 200; 18182 is observation-only.
    $ready = & $D.WaitServiceReady -Ports @(18180, 18181) -HealthUrls $script:MLHealthUrls -TimeoutSec $ReadyTimeoutSec
    $readyOk = [bool](Get-MLProp $ready 'ok')
    $healthRes = @(Get-MLProp $ready 'health')
    $bad = @($healthRes | Where-Object { -not [bool](Get-MLProp $_ 'ok') } | Select-Object -First 1)
    $healthStatus = $null
    if ($bad.Count -gt 0) { $healthStatus = Get-MLProp $bad[0] 'status' }
    elseif (@($healthRes).Count -gt 0) { $healthStatus = Get-MLProp $healthRes[-1] 'status' }
    $health = @{ ok=$readyOk; status=$healthStatus; results=$healthRes }
    [void]$ev.Add(("ready ok={0} waitedMs={1}" -f $readyOk, [int](Get-MLProp $ready 'waitedMs')))

    $o82 = & $D.GetPortOwner -Port 18182
    [void]$ev.Add(("netty 18182 listen={0} (observation only, not a failure condition)" -f ($null -ne $o82)))

    if (-not $readyOk) {
        return (New-MLResult 'BLOCKED' 'not-ready:ports-or-health' @(18180, 18181) $health $ev)
    }
    $okPorts = @(@(Get-MLProp $ready 'ports') | Where-Object { [bool](Get-MLProp $_ 'ok') } | ForEach-Object { [int](Get-MLProp $_ 'port') })
    if ($null -ne $o82) { $okPorts += 18182 }
    return (New-MLResult 'RESTARTED' 'ok' $okPorts $health $ev)
}
