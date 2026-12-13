# meta_display_lane_tests.ps1 - prl-06 lane (D06), PORT-AWARE-RELOAD-CONTRACT section 3.
# Mock-only: every external call (ForceRestart-RAG.bat, Request-Reload.ps1, Get-NetTCPConnection,
# Win32_Process probes, HTTP health) is an injected scriptblock. No live server/port is touched.
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\port_reload\tests\meta_display_lane_tests.ps1
# exit 0 = all PASS (>=12), exit 1 = any FAIL.
$ErrorActionPreference = 'Stop'
$rootDir = Split-Path $PSScriptRoot -Parent
$modPath = Join-Path $rootDir 'lanes\MetaDisplayLane.ps1'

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
if ([string]::IsNullOrEmpty($dotErr) -and (Get-Command Invoke-MetaDisplayLane -ErrorAction SilentlyContinue)) { $dotOk = $true }
function Need-Impl { Assert $script:dotOk "impl not dot-sourced: $script:dotErr" }
$script:dotOk = $dotOk

# ---- mock state + deps factory ---------------------------------------------
$script:M = $null
function Reset-Mock {
    $script:M = @{
        # port -> @{pid;name} ; absent port = not listening
        owner      = @{}
        # pid -> command line string ('' = unreadable/elevated)
        cmd        = @{}
        devwatch   = $false
        managedMain = [pscustomobject]@{ mainRecord = $null; reconcileRequired = $false; reconcileReason = '' }
        freeOk     = $true
        readyOk    = $true
        batExit    = 0
        reloadExit = 0
        batCalls   = 0
        reloadCalls= 0
        freeCalls  = 0
        readyCalls = 0
    }
}
function New-Deps {
    @{
        GetPortOwner = { param($Port)
            if ($script:M.owner.ContainsKey([int]$Port)) {
                $o = $script:M.owner[[int]$Port]
                return [pscustomobject]@{port=[int]$Port; pid=[int]$o.pid; name=[string]$o.name; commandLine=$null}
            }
            return $null
        }
        GetProcessCommandLine = { param($ProcId)
            if ($script:M.cmd.ContainsKey([int]$ProcId)) { return [string]$script:M.cmd[[int]$ProcId] }
            return ''
        }
        GetWearManifestRole = { param($ProcId)
            if ($script:M.cmd.ContainsKey(-1)) { return [string]$script:M.cmd[-1] }
            return ''
        }
        GetManagedMainState = { param($Root)
            return $script:M.managedMain
        }
        FindDevWatch = { return [bool]$script:M.devwatch }
        WaitPortFree = { param($Port, $TimeoutSec, $PollMs)
            $script:M.freeCalls++
            return [pscustomobject]@{ok=[bool]$script:M.freeOk; waitedMs=5; owner=$null}
        }
        WaitServiceReady = { param($Ports, $HealthUrls, $TimeoutSec)
            $script:M.readyCalls++
            return [pscustomobject]@{
                ok=[bool]$script:M.readyOk; waitedMs=7
                ports=@($Ports | ForEach-Object { [pscustomobject]@{port=$_; ok=[bool]$script:M.readyOk} })
                health=@($HealthUrls | ForEach-Object { [pscustomobject]@{url=$_; ok=[bool]$script:M.readyOk; status=200} })
            }
        }
        RunForceRestartBat = { param($Root, $Reason)
            $script:M.batCalls++
            return [pscustomobject]@{exit=[int]$script:M.batExit; tail='mock-bat-tail'}
        }
        RunRequestReload = { param($By, $Reason, $ReloadScript)
            $script:M.reloadCalls++
            return [pscustomobject]@{exit=[int]$script:M.reloadExit; out='mock-reload-out'}
        }
    }
}
function New-Impact([object]$over) {
    $h = @{
        tier='SPRING'; serviceIds=@('meta-display-spring')
        restartServiceIds=@('meta-display-spring'); staticLanes=@()
        ignored=@(); reasons=@('unit-test')
    }
    if ($over) { foreach ($k in $over.Keys) { $h[$k] = $over[$k] } }
    return [pscustomobject]$h
}
$devCmd  = '"C:\AbandonWare\demo-1\demo-1\src\jre\bin\java.exe" -Dspring.profiles.active=local,meta-display --awx.runtime.role=dev --server.port=18180 com.example.lms.LmsApplication'
$wearCmd = '"C:\AbandonWare\demo-1\demo-1\src\jre\bin\java.exe" -Dspring.profiles.active=local,meta-display --awx.runtime.role=wear --server.port=18180 com.example.lms.LmsApplication'

T 'impl-exports-invoke-meta-display-lane' {
    Need-Impl
    Assert ((Get-Command Invoke-MetaDisplayLane).Parameters.ContainsKey('Impact')) 'missing -Impact'
    Assert ((Get-Command Invoke-MetaDisplayLane).Parameters.ContainsKey('DryRun')) 'missing -DryRun'
}

T 'noop-when-meta-display-not-in-restartServiceIds' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{restartServiceIds=@('other-svc'); tier='STATIC'}
    $r = Invoke-MetaDisplayLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($r.reason -match 'restart-not-requested') "reason=$($r.reason)"
    Assert ($script:M.batCalls -eq 0 -and $script:M.reloadCalls -eq 0) 'no external call expected'
}

T 'noop-tier-none' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{tier='NONE'; restartServiceIds=@(); serviceIds=@()}
    $r = Invoke-MetaDisplayLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($script:M.batCalls -eq 0) 'bat must not run'
}

T 'noop-devwatch-active' {
    Need-Impl; Reset-Mock
    $script:M.devwatch = $true
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($r.reason -eq 'devwatch-active') "reason=$($r.reason)"
    Assert ($script:M.batCalls -eq 0 -and $script:M.reloadCalls -eq 0) 'no external call expected'
}

T 'deferred-wear-owner-on-18180' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5001; name='java'}
    $script:M.cmd[5001] = $wearCmd
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'DEFERRED') "action=$($r.action)"
    Assert ($r.reason -eq 'meta-display-wear-runtime-protected') "reason=$($r.reason)"
    Assert ($script:M.batCalls -eq 0 -and $script:M.reloadCalls -eq 0) 'restart must not run'
}

T 'deferred-wear-owner-on-18181' {
    Need-Impl; Reset-Mock
    $script:M.owner[18181] = @{pid=5002; name='java'}
    $script:M.cmd[5002] = $wearCmd
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'DEFERRED') "action=$($r.action)"
    Assert ($r.reason -eq 'meta-display-wear-runtime-protected') "reason=$($r.reason)"
}

T 'blocked-foreign-owner-on-18180' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5003; name='java'}
    $script:M.cmd[5003] = 'C:\other\place\java.exe -jar app.jar'
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -match 'foreign') "reason=$($r.reason)"
    Assert ($script:M.batCalls -eq 0 -and $script:M.reloadCalls -eq 0) 'must not restart foreign runtime'
}

T 'elevated-path-request-reload-restarted' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5004; name='java'}   # no cmd entry -> unreadable -> elevated
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'RESTARTED') "action=$($r.action) reason=$($r.reason)"
    Assert ($script:M.reloadCalls -eq 1) "reloadCalls=$($script:M.reloadCalls)"
    Assert ($script:M.batCalls -eq 0) 'bat must be skipped on elevated path'
    Assert (@($r.ports) -contains 18180) 'ports should list 18180'
}

T 'blocked-elevation-when-reload-task-missing-exit20' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5004; name='java'}
    $script:M.reloadExit = 20
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'BLOCKED_ELEVATION') "reason=$($r.reason)"
    Assert (($r.evidence -join ' ') -match 'Install-ReloadTask\.ps1') 'evidence must carry the one-time user action'
}

T 'blocked-request-reload-other-exit' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5004; name='java'}
    $script:M.reloadExit = 10   # 30-min cooldown
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -match 'request-reload-exit-10') "reason=$($r.reason)"
    Assert ($r.reason -ne 'BLOCKED_ELEVATION') 'cooldown is not elevation-blocked'
}

T 'force-restart-bat-path-restarted' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5005; name='java'}
    $script:M.cmd[5005] = $devCmd
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'RESTARTED') "action=$($r.action) reason=$($r.reason)"
    Assert ($script:M.batCalls -eq 1) "batCalls=$($script:M.batCalls)"
    Assert ($script:M.reloadCalls -eq 0) 'elevated path must be skipped'
    Assert (@($r.ports) -contains 18180 -and @($r.ports) -contains 18181) 'ports missing'
    Assert ($r.health.ok) 'health.ok expected'
}

T 'blocked-force-restart-exit-propagated' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5005; name='java'}
    $script:M.cmd[5005] = $devCmd
    $script:M.batExit = 3
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'force-restart-exit-3') "reason=$($r.reason)"
    Assert (($r.evidence -join ' ') -match 'exit=3') 'start_rag_stack exit code must be in evidence'
}

T 'blocked-not-ready-after-bat' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5005; name='java'}
    $script:M.cmd[5005] = $devCmd
    $script:M.readyOk = $false
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -match 'not-ready') "reason=$($r.reason)"
    Assert (-not $r.health.ok) 'health.ok should be false'
}

T 'dryrun-emits-command-plan-zero-calls' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5005; name='java'}
    $script:M.cmd[5005] = $devCmd
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -DryRun -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($r.reason -match 'dry-run') "reason=$($r.reason)"
    Assert (($r.evidence -join ' ') -match 'ForceRestart-RAG\.bat') 'plan must name ForceRestart-RAG.bat'
    Assert (($r.evidence -join ' ') -match 'stop_rag_stack\.ps1 -MetaDisplay') 'plan must name stop step'
    Assert (($r.evidence -join ' ') -match 'start_rag_stack\.ps1 -MetaDisplay -ForceRestart -DevWatch') 'plan must name start step'
    Assert ($script:M.batCalls -eq 0 -and $script:M.reloadCalls -eq 0) 'dry-run must make 0 mutating calls'
}

T 'dryrun-elevated-plan-names-request-reload' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5004; name='java'}   # unreadable -> elevated branch
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -DryRun -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert (($r.evidence -join ' ') -match 'Request-Reload\.ps1') 'plan must name Request-Reload.ps1'
    Assert (($r.evidence -join ' ') -match 'Demo1-ElevatedReload') 'plan must name the task'
    Assert ($script:M.reloadCalls -eq 0) 'dry-run must not call Request-Reload'
}

T 'restarts-when-no-owner-on-18180' {
    Need-Impl; Reset-Mock
    # nothing listening -> ForceRestart still delegated (stop is a no-op inside the bat)
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'RESTARTED') "action=$($r.action) reason=$($r.reason)"
    Assert ($script:M.batCalls -eq 1) "batCalls=$($script:M.batCalls)"
}

T 'netty-18182-absent-is-evidence-not-failure' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5005; name='java'}
    $script:M.cmd[5005] = $devCmd   # 18182 has no owner
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'RESTARTED') "action=$($r.action)"
    Assert (($r.evidence -join ' ') -match '18182') '18182 observation must be recorded'
}

T 'result-contract-shape' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=5005; name='java'}
    $script:M.cmd[5005] = $devCmd
    $r = Invoke-MetaDisplayLane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.lane -eq 'meta-display') "lane=$($r.lane)"
    Assert (@('RESTARTED','NOOP','BLOCKED','DEFERRED') -contains $r.action) "action=$($r.action)"
    Assert ($null -ne $r.ports) 'ports missing'
    Assert ($null -ne $r.health -and ($null -ne $r.health.ok)) 'health.ok missing'
    Assert ($null -ne $r.evidence -and @($r.evidence).Count -gt 0) 'evidence empty'
    Assert (-not [string]::IsNullOrEmpty($r.reason)) 'reason empty'
}

T 'blocked-when-impact-target-is-dev' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{target='dev'; restartServiceIds=@('meta-display-spring')}
    $r = Invoke-MetaDisplayLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'main-restart-blocked-for-dev-target') "reason=$($r.reason)"
    Assert ($script:M.batCalls -eq 0 -and $script:M.reloadCalls -eq 0) 'dev target must never trigger 18180 restart'
}

T 'blocked-when-impact-has-hold-reasons' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{holdReasons=@('outside-root:C:\external\Foo.java'); restartServiceIds=@('meta-display-spring')}
    $r = Invoke-MetaDisplayLane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'main-restart-blocked-by-hold-reasons') "reason=$($r.reason)"
    Assert ($script:M.batCalls -eq 0 -and $script:M.reloadCalls -eq 0) 'holdReasons must block 18180 restart'
}

T 'managed-main-argfile-recognized-not-foreign' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=45724; name='java'}
    $script:M.cmd[45724] = '"C:\Program Files\Java\jdk-17\bin\java.exe" @run/g2-runtime/runs/main-20261207/java.args'
    $script:M.managedMain = [pscustomobject]@{
        mainRecord = [pscustomobject]@{ pid = 45724; port = 18180 }
        reconcileRequired = $false
        reconcileReason = ''
    }
    $r = Invoke-MetaDisplayLane -Impact (New-Impact @{target='main'}) -Deps (New-Deps)
    Assert ($r.action -eq 'RESTARTED') "action=$($r.action) reason=$($r.reason)"
    Assert ($r.reason -notmatch 'foreign') "managed main argfile must not be marked foreign: $($r.reason)"
    Assert ($script:M.batCalls -eq 1) "batCalls=$($script:M.batCalls)"
}

T 'blocked-when-managed-main-reconciliation-pending' {
    Need-Impl; Reset-Mock
    $script:M.owner[18180] = @{pid=45724; name='java'}
    $script:M.managedMain = [pscustomobject]@{
        mainRecord = [pscustomobject]@{ pid = 45724; port = 18180 }
        reconcileRequired = $true
        reconcileReason = 'pending-main-launch'
    }
    $r = Invoke-MetaDisplayLane -Impact (New-Impact @{target='main'}) -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'runtime-requires-reconciliation:pending-main-launch') "reason=$($r.reason)"
    Assert ($script:M.batCalls -eq 0 -and $script:M.reloadCalls -eq 0) 'must not bypass pending main reconciliation'
}

Write-Output ("RESULT pass={0} fail={1}" -f $script:pass, $script:fail)
if ($script:fail -gt 0 -or $script:pass -lt 12) { exit 1 }
exit 0
