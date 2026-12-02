# port_aware_reload.ps1 - prl-04 lane: thin orchestrator (PORT-AWARE-RELOAD-CONTRACT section 3)
# PowerShell 5.1. Params: -Paths, -FromPending, -Owner, -Reason, -DryRun, -NoSmoke, -Json.
# Flow: collect paths -> Get-ChangeImpact -> NONE/STATIC: verify-only -> SPRING: allowed -> lock -> compile -> lane -> verify -> result -> unlock (finally).
# Exit: 0 ok | 2 refused/deferred | 3 compile fail | 4 lane fail | 5 verify fail | 10 dependency-missing.
#requires -Version 5.1
[CmdletBinding()]
param(
    [string[]]$Paths,
    [switch]$FromPending,
    [string]$Owner = 'port-aware-reload',
    [string]$Reason = '',
    [switch]$DryRun,
    [switch]$NoSmoke,
    [switch]$Json,
    [switch]$SkipBuildIfFresh,
    [switch]$ManualStopGuard,
    [switch]$UseBridge,
    [switch]$Force,
    [ValidateSet('user','agent','bat','orchestrator')][string]$Caller
)

$script:PrlRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$script:PrlHelperDir = Join-Path $PSScriptRoot 'port_reload'
$script:PrlVarDir = Join-Path $script:PrlRoot 'var\port-reload'
$script:PrlPendingDir = Join-Path $script:PrlVarDir 'pending'

# Helper files owned by other prl lanes (dot-source targets). A helper counts as
# satisfied when all of its contract functions resolve - file absent but mocked
# is satisfied (tests), file present but functions missing is not.
$script:PrlRequiredHelpers = @(
    [pscustomobject]@{ file='PortRegistry.ps1';          functions=@('Get-PortRegistry','Get-PortService','Test-PortRegistry') }
    [pscustomobject]@{ file='PortWait.ps1';              functions=@('Get-PortOwner','Wait-PortFree','Wait-PortListen','Test-HttpHealth','Wait-ServiceReady') }
    [pscustomobject]@{ file='ChangeClassifier.ps1';      functions=@('Get-ChangeImpact') }
    [pscustomobject]@{ file='ReloadLock.ps1';            functions=@('Test-ReloadAllowed','Enter-ReloadLock','Exit-ReloadLock','Add-ReloadRequest','Get-DebouncedBatch') }
    [pscustomobject]@{ file='lanes\MetaDisplayLane.ps1'; functions=@('Invoke-MetaDisplayLane') }
    [pscustomobject]@{ file='lanes\G2Lane.ps1';          functions=@('Invoke-G2Lane') }
    [pscustomobject]@{ file='lanes\LlmRagLane.ps1';      functions=@('Invoke-LlmRagLane') }
    [pscustomobject]@{ file='PostReloadVerify.ps1';      functions=@('Invoke-PostReloadVerify','Write-ReloadResult') }
)

# service id -> lane function (contract section 3 lanes/*.ps1)
$script:PrlLaneMap = @{
    'meta-display-spring'='Invoke-MetaDisplayLane'
    'g2-preview-18790'='Invoke-G2Lane'
    'g2-display-static'='Invoke-G2Lane'
    'ollama-llm'='Invoke-LlmRagLane'
    'ollama-embed'='Invoke-LlmRagLane'
    'rationale-hub'='Invoke-LlmRagLane'
    'node-dist-main'='Invoke-LlmRagLane'
}

function Get-PrlProp($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    if ($obj -is [System.Collections.IDictionary]) {
        if ($obj.Contains($name)) { return $obj[$name] }
        return $null
    }
    $p = $obj.PSObject.Properties[$name]
    if ($null -ne $p) { return $p.Value }
    return $null
}

function Get-PrlMissingDependencies {
    param($Spec)
    if ($null -eq $Spec) { $Spec = $script:PrlRequiredHelpers }
    $missing = @()
    foreach ($h in @($Spec)) {
        foreach ($fn in @($h.functions)) {
            if (-not (Get-Command $fn -ErrorAction SilentlyContinue)) { $missing += [string]$h.file; break }
        }
    }
    return $missing
}

function Get-PrlLaneFunction {
    param([string]$ServiceId)
    if ($script:PrlLaneMap.ContainsKey($ServiceId)) { return $script:PrlLaneMap[$ServiceId] }
    return $null
}

function Read-PrlPendingPaths {
    param([string]$PendingDir)
    $out = @()
    if (-not (Test-Path -LiteralPath $PendingDir -PathType Container)) { return $out }
    foreach ($f in @(Get-ChildItem -LiteralPath $PendingDir -Filter '*.json' -File -ErrorAction SilentlyContinue)) {
        try {
            $o = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
            if ((Get-PrlProp $o 'schema') -eq 'awx.port-reload-request.v1') {
                $out += @((Get-PrlProp $o 'paths') | ForEach-Object { [string]$_ })
            }
        } catch { }
    }
    return $out
}

function Test-PrlDevWatchActive {
    # Contract section 4: a live dev_reload_watch process owns restarts -> NOOP.
    try {
        $hit = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            $_.ProcessId -ne $PID -and ([string]$_.CommandLine) -match 'dev_reload_watch'
        } | Select-Object -First 1)
        return ($hit.Count -gt 0)
    } catch { return $false }
}

function Test-PrlGradleBusy {
    param([string]$Root)
    # Gradle slot held by another process for this root -> gradle-busy deferred.
    try {
        $hit = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            $_.ProcessId -ne $PID -and
            ([string]$_.CommandLine) -match 'gradlew|GradleDaemon|org\.gradle' -and
            ([string]$_.CommandLine) -match [regex]::Escape($Root)
        } | Select-Object -First 1)
        return ($hit.Count -gt 0)
    } catch { return $false }
}

function Invoke-PrlCompileGate {
    param([string]$Root, [string]$LogDir)
    $gradlew = Join-Path $Root 'gradlew.bat'
    if (-not (Test-Path -LiteralPath $gradlew)) {
        return [pscustomobject]@{ ok=$false; exit=127; reason='gradlew-missing'; ms=0 }
    }
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $outLog = Join-Path $LogDir 'last-compile.out.log'
    $errLog = Join-Path $LogDir 'last-compile.err.log'
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $p = Start-Process -FilePath $gradlew -ArgumentList @('compileJava','--offline','-q') `
        -WorkingDirectory $Root -Wait -PassThru -NoNewWindow `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog
    $sw.Stop()
    [pscustomobject]@{
        ok=($p.ExitCode -eq 0); exit=$p.ExitCode
        reason=($(if ($p.ExitCode -eq 0) { 'ok' } else { 'compile-failed' }))
        ms=$sw.ElapsedMilliseconds
    }
}

function Invoke-PrlArtifactProbe {
    param([string]$Root, [int]$Port)
    try {
        $probe = Join-Path $Root 'scripts/build_freshness_probe.py'
        $output = & python -B $probe --root $Root --port $Port --json --warn-only 2>$null
        if ($LASTEXITCODE -eq 0 -and $output) { return (($output -join "`n") | ConvertFrom-Json -ErrorAction Stop) }
    } catch {}
    return $null
}

function Get-PrlTargetPorts {
    param([string[]]$ServiceIds, $Registry)
    $ports = foreach ($id in $ServiceIds) {
        try {
            $entry = Get-PortService -Id $id -Registry $Registry
            $servicePorts = Get-PrlProp (Get-PrlProp $entry 'service') 'ports'
            if ($null -eq $servicePorts) { continue }
            $values = if ($servicePorts -is [Collections.IDictionary]) { $servicePorts.Values }
                      else { $servicePorts.PSObject.Properties.Value }
            foreach ($value in $values) {
                if ($value -is [ValueType] -and $value -ge 1 -and $value -le 65535) { [int]$value }
            }
        } catch {}
    }
    $ports | Sort-Object -Unique
}

function Get-PrlForeignLeasePort {
    param([int[]]$Ports, [string]$Owner)
    foreach ($port in $Ports) {
        try {
            if (Test-PortForeignLease -Port $port -Owner $Owner) { return $port }
        } catch {}
    }
    return $null
}

function Set-PrlForeignLeaseResult {
    param($Result, [int]$Port)
    $Result.action = 'DEFERRED'
    $Result.reason = 'foreign_port_lease_owner'
    $Result.exitCode = 2
    $Result.steps += [pscustomobject]@{ name='port-lease'; status='refused'; reason="port=$Port" }
}

function Save-PrlResult {
    param($Result)
    if (Get-PrlProp $Result 'dryRun') { return }
    try {
        if (Get-Command Write-ReloadResult -ErrorAction SilentlyContinue) {
            Write-ReloadResult -Result $Result | Out-Null
        }
    } catch { }
}

function Test-PrlManualStop {
    $paths = @('var\rag-launcher\manual-stop.json', 'var\post-boot-restart-guard\state.json')
    foreach ($relative in $paths) {
        $path = Join-Path $script:PrlRoot $relative
        if (-not (Test-Path -LiteralPath $path)) { continue }
        try {
            $state = Get-Content -LiteralPath $path -Raw -Encoding UTF8 -ErrorAction Stop |
                ConvertFrom-Json -ErrorAction Stop
            if ($null -eq $state) { return $true }
            if ($relative -eq $paths[0] -and $state.active -is [bool] -and $state.active) { return $true }
            if ($relative -eq $paths[1]) {
                $service = $state.services.'rag-backend-18180'
                if ($service.status -eq 'HOLD_MANUAL_STOP' -or $service.manualStop) { return $true }
            }
        } catch { return $true }
    }
    return $false
}

function Set-PrlManualStopResult($Result) {
    $Result.action = 'NOOP'
    $Result.ok = $true
    $Result.reason = 'MANUAL_STOP_ACTIVE'
    $Result.exitCode = 0
    $Result.steps += [pscustomobject]@{ name='manual-stop'; status='skipped'; reason=$Result.reason }
}

function Invoke-PrlBridge([string]$Caller, [switch]$Force) {
    $command = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $command) { return @{action='BLOCKED'; reason='bridge-python-unavailable'} }
    $arguments = @('-B', (Join-Path $PSScriptRoot 'rag_bat_controller_bridge.py'), 'restart',
        '--target', 'main', '--caller', $Caller, '--reason', 'port-aware-reload', '--json')
    if ($Force) { $arguments += '--force-override-manual-stop' }
    $output = & $command.Source @arguments 2>$null
    $code = $LASTEXITCODE
    $receipt = ($output -join [Environment]::NewLine) | ConvertFrom-Json -ErrorAction Stop
    if ($receipt.schema -ne 'awx.rag_bat_bridge.v1') {
        return @{action='BLOCKED'; reason='bridge-invalid-receipt'}
    }
    $action = if ($code -eq 0 -and $receipt.ok) { 'RESTARTED' }
              elseif ($receipt.decision -eq 'MANUAL_STOP_ACTIVE') { 'MANUAL_STOP_ACTIVE' }
              elseif ($receipt.decision -in @('RESTART_IN_PROGRESS','LOCK_BUSY')) { 'DEFERRED' }
              else { 'BLOCKED' }
    return @{action=$action; reason=$receipt.decision; buildFingerprint=$receipt.buildFingerprint
             rollbackApplied=$receipt.rollbackApplied; manualStopActive=$receipt.manualStopActive}
}

function Write-PrlLifecycleAudit($Result) {
    if ($Result.dryRun) { return }
    try {
        $command = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -eq $command) { return }
        $reasonCode = if ($Result.reason -match '^[\w-]{1,80}$') { $Result.reason } else { $Result.action }
        $argsList = @('-B', (Join-Path $PSScriptRoot 'bat_run_ledger.py'), 'append', '--bat',
            'port_aware_reload.ps1', '--lifecycle-mode', 'port-aware-reload', '--reason-code',
            $reasonCode, '--exit', [string]$Result.exitCode,
            '--manual-stop-active', [string][int][bool](Test-PrlManualStop))
        $bridge = $Result.laneResults | Where-Object { $null -ne $_.rollbackApplied } | Select-Object -First 1
        if ($null -ne $bridge) {
            $argsList += @('--rollback-applied', [string][int][bool]$bridge.rollbackApplied)
            if ($bridge.buildFingerprint) { $argsList += @('--build-fingerprint', $bridge.buildFingerprint) }
        }
        & $command.Source @argsList 2>$null | Out-Null
    } catch { }
}

function Invoke-PortAwareReload {
    [CmdletBinding()]
    param(
        [string[]]$Paths,
        [switch]$FromPending,
        [string]$Owner = 'port-aware-reload',
        [string]$Reason = '',
        [switch]$DryRun,
        [switch]$NoSmoke,
        $HelperSpec,
        [string]$PendingDir,
        [switch]$SkipBuildIfFresh,
        [switch]$ManualStopGuard,
        [switch]$UseBridge,
        [switch]$Force,
        [ValidateSet('user','agent','bat','orchestrator')][string]$Caller
    )
    $result = [pscustomobject]@{
        schema='awx.port-reload-result.v1'
        ok=$false; action='NOOP'; reason=''
        owner=$Owner; requestReason=$Reason
        paths=@(); tier='NONE'
        serviceIds=@(); restartServiceIds=@(); staticLanes=@()
        steps=@(); missing=@(); laneResults=@()
        noSmoke=[bool]$NoSmoke; dryRun=[bool]$DryRun
        exitCode=0; at=(Get-Date).ToString('o')
    }

    # step 1: collect paths (param + pending queue)
    $collected = @()
    foreach ($p in @($Paths)) { if (-not [string]::IsNullOrWhiteSpace([string]$p)) { $collected += [string]$p } }
    if ($FromPending) {
        $pd = if ($PendingDir) { $PendingDir } else { $script:PrlPendingDir }
        $collected += @(Read-PrlPendingPaths -PendingDir $pd)
    }
    $result.paths = @($collected | Select-Object -Unique)
    $result.steps += [pscustomobject]@{ name='collect'; status='ok'; reason=("paths=" + $result.paths.Count) }

    # step 2: dependency check (missing helper -> exit 10 + file names, no partial run)
    $missing = @(Get-PrlMissingDependencies -Spec $HelperSpec)
    if ($missing.Count -gt 0) {
        $result.reason = 'dependency-missing'
        $result.action = 'BLOCKED'
        $result.missing = $missing
        $result.exitCode = 10
        $result.steps += [pscustomobject]@{ name='dependencies'; status='failed'; reason=("missing=" + ($missing -join ',')) }
        Save-PrlResult $result
        return $result
    }
    $result.steps += [pscustomobject]@{ name='dependencies'; status='ok'; reason='all-resolved' }

    # registry is optional context for the classifier
    $reg = $null
    try { $g = Get-PortRegistry; if (Get-PrlProp $g 'ok') { $reg = $g } } catch { $reg = $null }

    # step 3: classify
    $impact = $null
    try { $impact = Get-ChangeImpact -Paths $result.paths -Registry $reg } catch {
        $result.steps += [pscustomobject]@{ name='classify'; status='error'; reason=$_.Exception.Message }
    }
    if ($null -eq $impact) {
        $impact = [pscustomobject]@{ tier='NONE'; serviceIds=@(); restartServiceIds=@(); staticLanes=@(); ignored=@(); reasons=@('classifier-returned-null') }
    }
    $tier = [string](Get-PrlProp $impact 'tier'); if (-not $tier) { $tier = 'NONE' }
    $result.tier = $tier
    $result.serviceIds = @((Get-PrlProp $impact 'serviceIds'))
    $result.restartServiceIds = @((Get-PrlProp $impact 'restartServiceIds'))
    $result.staticLanes = @((Get-PrlProp $impact 'staticLanes'))
    $result.steps += [pscustomobject]@{ name='classify'; status='ok'; reason=("tier=" + $tier) }

    # step 4: DryRun -> plan only, nothing executed or recorded
    if ($DryRun) {
        $result.action = 'DRY_RUN'
        $result.ok = $true
        $result.reason = 'dry-run'
        if ($tier -eq 'SPRING') {
            foreach ($n in @('allowed','port-lease','lock','compile','lane','verify','write-result','unlock')) {
                $result.steps += [pscustomobject]@{ name=$n; status='planned'; reason='' }
            }
        } elseif ($tier -eq 'STATIC') {
            $result.steps += [pscustomobject]@{ name='verify'; status='planned'; reason='served-asset' }
        } else {
            $result.steps += [pscustomobject]@{ name='noop'; status='planned'; reason=("tier=" + $tier) }
        }
        return $result
    }

    # step 5: NONE / UNKNOWN -> NOOP
    if ($tier -ne 'SPRING' -and $tier -ne 'STATIC') {
        $result.action = 'NOOP'
        $result.ok = $true
        $result.reason = ('tier-' + $tier.ToLowerInvariant())
        $result.exitCode = 0
        $result.steps += [pscustomobject]@{ name='noop'; status='ok'; reason=$result.reason }
        Save-PrlResult $result
        return $result
    }

    # step 6: STATIC -> verify only (served-asset), no restart, no lock
    if ($tier -eq 'STATIC') {
        $svcIds = @($result.staticLanes); if ($svcIds.Count -eq 0) { $svcIds = $result.serviceIds }
        $verify = $null
        try { $verify = Invoke-PostReloadVerify -Tier 'STATIC' -ServiceIds $svcIds -DryRun:$false } catch {
            $verify = [pscustomobject]@{ ok=$false; verifyExit=-1; smoke=@(); freshness=@(); evidence=@($_.Exception.Message) }
        }
        $result.action = 'VERIFY_ONLY'
        $result.steps += [pscustomobject]@{ name='verify'; status=($(if ((Get-PrlProp $verify 'ok')) {'ok'} else {'failed'})); reason=("svc=" + ($svcIds -join ',')) }
        if (Get-PrlProp $verify 'ok') { $result.ok=$true; $result.reason='ok'; $result.exitCode=0 }
        else { $result.ok=$false; $result.reason='verify-failed'; $result.exitCode=5 }
        Save-PrlResult $result
        return $result
    }

    # step 7: SPRING
    if (-not $Caller) {
        $Caller = switch ($env:AWX_CALLER) {
            'user' { 'user' }
            'bat' { 'user' }
            'orchestrator' { 'orchestrator' }
            default { 'agent' }
        }
    } elseif ($Caller -eq 'bat') { $Caller = 'user' }
    $protectMain = $result.restartServiceIds -contains 'meta-display-spring'
    $guardMain = $protectMain -and -not $Force -and ($ManualStopGuard -or $Caller -ne 'user')
    if ($guardMain -and (Test-PrlManualStop)) {
        Set-PrlManualStopResult $result
        Save-PrlResult $result
        return $result
    }
    if (Test-PrlDevWatchActive) {
        $result.action = 'NOOP'; $result.ok = $true; $result.reason = 'devwatch-active'; $result.exitCode = 0
        $result.steps += [pscustomobject]@{ name='devwatch'; status='ok'; reason='devwatch-active' }
        Save-PrlResult $result
        return $result
    }
    if ($result.restartServiceIds.Count -eq 0) {
        $result.action = 'NOOP'; $result.ok = $true; $result.reason = 'spring-without-services'; $result.exitCode = 0
        Save-PrlResult $result
        return $result
    }
    foreach ($svc in $result.restartServiceIds) {
        $al = $null
        try { $al = Test-ReloadAllowed -ServiceId $svc } catch {
            $al = [pscustomobject]@{ allowed=$false; reason=('allowed-check-error:' + $_.Exception.Message); retryAfterSec=0 }
        }
        if (-not (Get-PrlProp $al 'allowed')) {
            $result.action = 'DEFERRED'; $result.ok = $false
            $result.reason = [string](Get-PrlProp $al 'reason'); if (-not $result.reason) { $result.reason = 'not-allowed' }
            $result.exitCode = 2
            $result.steps += [pscustomobject]@{ name='allowed'; status='refused'; reason=($svc + ':' + $result.reason) }
            Save-PrlResult $result
            return $result
        }
    }
    $result.steps += [pscustomobject]@{ name='allowed'; status='ok'; reason='' }
    $targetPorts = @(Get-PrlTargetPorts -ServiceIds $result.restartServiceIds -Registry $reg)
    $foreignPort = Get-PrlForeignLeasePort -Ports $targetPorts -Owner $Owner
    if ($null -ne $foreignPort) {
        Set-PrlForeignLeaseResult -Result $result -Port $foreignPort
        Save-PrlResult $result
        return $result
    }

    $lock = $null
    try { $lock = Enter-ReloadLock -Owner $Owner -Reason $Reason } catch { $lock = $null }
    if ($null -eq $lock -or -not (Get-PrlProp $lock 'ok')) {
        $result.action = 'DEFERRED'; $result.ok = $false; $result.reason = 'lock-busy'; $result.exitCode = 2
        $result.steps += [pscustomobject]@{ name='lock'; status='failed'; reason='lock-busy' }
        Save-PrlResult $result
        return $result
    }
    $result.steps += [pscustomobject]@{ name='lock'; status='ok'; reason=[string](Get-PrlProp $lock 'lockPath') }

    $written = $false
    try {
        if (Test-PrlGradleBusy -Root $script:PrlRoot) {
            $result.action = 'DEFERRED'; $result.reason = 'gradle-busy'; $result.exitCode = 2
            $result.steps += [pscustomobject]@{ name='compile'; status='deferred'; reason='gradle-busy' }
        } else {
            $artifact = $null
            if ($SkipBuildIfFresh) {
                $probePort = if ($targetPorts.Count) { $targetPorts[0] } else { 0 }
                $artifact = Invoke-PrlArtifactProbe -Root $script:PrlRoot -Port $probePort
            }
            if ((Get-PrlProp $artifact 'artifactVerdict') -ceq 'FRESH') {
                $comp = @{ok=$true}
                $result.steps += [pscustomobject]@{ name='compile'; status='skipped'; reason='artifact-fresh' }
            } else {
                $comp = Invoke-PrlCompileGate -Root $script:PrlRoot -LogDir $script:PrlVarDir
                $result.steps += [pscustomobject]@{ name='compile'; status=($(if ((Get-PrlProp $comp 'ok')) {'ok'} else {'failed'})); reason=("exit=" + (Get-PrlProp $comp 'exit')) }
            }
            if (-not (Get-PrlProp $comp 'ok')) {
                $result.action = 'FAILED'; $result.reason = 'compile-failed'; $result.exitCode = 3
            } elseif ($null -ne ($foreignPort = Get-PrlForeignLeasePort -Ports $targetPorts -Owner $Owner)) {
                Set-PrlForeignLeaseResult -Result $result -Port $foreignPort
            } else {
                $laneFns = @()
                $noLane = @()
                foreach ($svc in $result.restartServiceIds) {
                    $fn = Get-PrlLaneFunction -ServiceId $svc
                    if ($null -eq $fn) { $noLane += $svc } elseif ($laneFns -notcontains $fn) { $laneFns += $fn }
                }
                if ($noLane.Count -gt 0) {
                    $result.action = 'FAILED'; $result.reason = ('no-lane-for-service:' + ($noLane -join ',')); $result.exitCode = 4
                    $result.steps += [pscustomobject]@{ name='lane'; status='failed'; reason=$result.reason }
                } else {
                    $laneFail = $null; $laneDefer = $null; $manualStopSkipped = $false
                    foreach ($fn in $laneFns) {
                        $lr = $null
                        $isMain = $fn -eq 'Invoke-MetaDisplayLane'
                        if ($isMain -and $guardMain -and (Test-PrlManualStop)) {
                            $manualStopSkipped = $true
                            continue
                        }
                        $savedCaller = $env:AWX_CALLER
                        $savedOverride = $env:AWX_RAG_FORCE_OVERRIDE_MANUAL_STOP
                        try {
                            if ($isMain -and $UseBridge) {
                                $lr = Invoke-PrlBridge -Caller $Caller -Force:$Force
                            } else {
                                if ($isMain) {
                                    $env:AWX_CALLER = $Caller
                                    $env:AWX_RAG_FORCE_OVERRIDE_MANUAL_STOP = if ($Force) { '1' } else { $null }
                                }
                                $lr = & $fn -Impact $impact -DryRun:$false
                            }
                        } catch {
                            $lr = [pscustomobject]@{ lane=$fn; action='BLOCKED'; reason=('lane-exception:' + $_.Exception.Message); ports=@(); health=$null; evidence=@() }
                        } finally {
                            if ($isMain -and -not $UseBridge) {
                                $env:AWX_CALLER = $savedCaller
                                $env:AWX_RAG_FORCE_OVERRIDE_MANUAL_STOP = $savedOverride
                            }
                        }
                        $result.laneResults += $lr
                        $act = [string](Get-PrlProp $lr 'action')
                        if ($act -eq 'MANUAL_STOP_ACTIVE') { $manualStopSkipped = $true }
                        elseif ($act -eq 'DEFERRED' -and $null -eq $laneDefer) { $laneDefer = $lr }
                        elseif ($act -ne 'RESTARTED' -and $act -ne 'NOOP' -and $act -ne 'DEFERRED' -and $null -eq $laneFail) { $laneFail = $lr }
                        $result.steps += [pscustomobject]@{ name=('lane:' + $fn); status=$act; reason=[string](Get-PrlProp $lr 'reason') }
                    }
                    if ($null -ne $laneDefer) {
                        $result.action = 'DEFERRED'; $result.reason = [string](Get-PrlProp $laneDefer 'reason'); $result.exitCode = 2
                    } elseif ($null -ne $laneFail) {
                        $result.action = 'FAILED'; $result.reason = [string](Get-PrlProp $laneFail 'reason'); $result.exitCode = 4
                    } elseif ($manualStopSkipped) {
                        Set-PrlManualStopResult $result
                    } else {
                        $verify = $null
                        try { $verify = Invoke-PostReloadVerify -Tier 'SPRING' -ServiceIds $result.restartServiceIds -DryRun:$false } catch {
                            $verify = [pscustomobject]@{ ok=$false; verifyExit=-1; smoke=@(); freshness=@(); evidence=@($_.Exception.Message) }
                        }
                        $result.steps += [pscustomobject]@{ name='verify'; status=($(if ((Get-PrlProp $verify 'ok')) {'ok'} else {'failed'})); reason=("verifyExit=" + (Get-PrlProp $verify 'verifyExit')) }
                        if (Get-PrlProp $verify 'ok') {
                            $result.action = 'RESTARTED'; $result.ok = $true; $result.reason = 'ok'; $result.exitCode = 0
                            Save-PrlResult $result; $written = $true
                        } else {
                            $result.action = 'FAILED'; $result.reason = 'verify-failed'; $result.exitCode = 5
                        }
                    }
                }
            }
        }
    } catch {
        $result.action = 'FAILED'; $result.reason = ('exception:' + $_.Exception.Message); $result.exitCode = 4
        $result.steps += [pscustomobject]@{ name='orchestrator'; status='error'; reason=$_.Exception.Message }
    } finally {
        try { Exit-ReloadLock -Owner $Owner | Out-Null } catch { }
        $result.steps += [pscustomobject]@{ name='unlock'; status='ok'; reason='' }
    }
    if (-not $written) { Save-PrlResult $result }
    return $result
}

# Entry point (skipped when dot-sourced for tests/mock injection)
if ($MyInvocation.InvocationName -ne '.') {
    foreach ($h in $script:PrlRequiredHelpers) {
        $hp = Join-Path $script:PrlHelperDir ([string]$h.file)
        if (Test-Path -LiteralPath $hp) { . $hp }
    }
    $request = @{
        Paths=$Paths; FromPending=$FromPending; Owner=$Owner; Reason=$Reason; DryRun=$DryRun
        NoSmoke=$NoSmoke; SkipBuildIfFresh=$SkipBuildIfFresh; ManualStopGuard=$ManualStopGuard
        UseBridge=$UseBridge; Force=$Force
    }
    if ($Caller) { $request.Caller = $Caller }
    $res = Invoke-PortAwareReload @request
    Write-PrlLifecycleAudit $res
    if ($Json) {
        Write-Output ($res | ConvertTo-Json -Depth 10 -Compress)
    } else {
        Write-Output ("[PRL] tier={0} action={1} reason={2} exit={3}" -f $res.tier, $res.action, $res.reason, $res.exitCode)
        foreach ($s in @($res.steps)) { Write-Output ("[PRL]   step {0}: {1} {2}" -f $s.name, $s.status, $s.reason) }
        if (@($res.missing).Count -gt 0) { Write-Output ("[PRL]   missing: {0}" -f ($res.missing -join ', ')) }
    }
    exit $res.exitCode
}
