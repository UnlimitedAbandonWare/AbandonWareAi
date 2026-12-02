# g2_lane_tests.ps1 - prl-07 lane (D07), PORT-AWARE-RELOAD-CONTRACT section 3.
# Mock-only for process/port/HTTP concerns (injected scriptblocks via -Deps); the
# static sha compare runs against REAL temp dirs (served/source asset sets) so the
# sha12 path is exercised end to end. No live server/port (18180-18182,11434,443,
# 18790) is touched: GetPortOwner/GetHttpBody/RunG2Start are always fakes.
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\port_reload\tests\g2_lane_tests.ps1
# exit 0 = all PASS (>=10), exit 1 = any FAIL.
$ErrorActionPreference = 'Stop'
$rootDir = Split-Path $PSScriptRoot -Parent
$modPath = Join-Path $rootDir 'lanes\G2Lane.ps1'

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
if ([string]::IsNullOrEmpty($dotErr) -and (Get-Command Invoke-G2Lane -ErrorAction SilentlyContinue)) { $dotOk = $true }
function Need-Impl { Assert $script:dotOk "impl not dot-sourced: $script:dotErr" }
$script:dotOk = $dotOk

# ---- temp asset sets ---------------------------------------------------------
$tmpBase = Join-Path $env:TEMP ("g2lane-tests-{0}" -f $PID)
function Reset-Assets([string]$mode) {
    if (Test-Path -LiteralPath $tmpBase) { Remove-Item -LiteralPath $tmpBase -Recurse -Force }
    $src = Join-Path $tmpBase 'src'; $srv = Join-Path $tmpBase 'srv'
    New-Item -ItemType Directory -Force -Path $src | Out-Null
    Set-Content -LiteralPath (Join-Path $src 'a.js') -Value 'AAA-source' -Encoding ascii
    Set-Content -LiteralPath (Join-Path $src 'b.js') -Value 'BBB-source' -Encoding ascii
    if ($mode -ne 'no-served-dir') {
        New-Item -ItemType Directory -Force -Path $srv | Out-Null
        Set-Content -LiteralPath (Join-Path $srv 'a.js') -Value 'AAA-source' -Encoding ascii
        if ($mode -eq 'match')   { Set-Content -LiteralPath (Join-Path $srv 'b.js') -Value 'BBB-source' -Encoding ascii }
        if ($mode -eq 'drift')   { Set-Content -LiteralPath (Join-Path $srv 'b.js') -Value 'BBB-OLD-SERVED' -Encoding ascii }
        if ($mode -eq 'missing') { <# b.js intentionally absent in served #> }
        if ($mode -eq 'extra')   {
            Set-Content -LiteralPath (Join-Path $srv 'b.js') -Value 'BBB-source' -Encoding ascii
            Set-Content -LiteralPath (Join-Path $srv 'c.js') -Value 'CCC-stale-extra' -Encoding ascii
        }
    }
    return @{ src = $src; srv = $srv }
}

# ---- mock state + deps factory ----------------------------------------------
$script:M = $null
function Reset-Mock {
    $script:M = @{
        owner      = @{}     # port -> @{pid;name}
        cmd        = @{}     # pid -> commandLine ('' = unreadable)
        healthBody = ''      # body returned by the 18790 /health probe
        devwatch   = $false
        startCalls = 0
        startExit  = 0
        srcDir     = $null
        servedDir  = $null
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
        GetHttpBody = { param($Url, $TimeoutSec) return [string]$script:M.healthBody }
        FindDevWatch = { return [bool]$script:M.devwatch }
        RunG2Start = { param($Root)
            $script:M.startCalls++
            return [pscustomobject]@{exit=[int]$script:M.startExit; tail='mock-start-tail'}
        }
        SourceDir = $script:M.srcDir
        ServedDir = $script:M.servedDir
    }
}
function New-Impact([object]$over) {
    $h = @{
        tier='STATIC'; serviceIds=@(); restartServiceIds=@()
        staticLanes=@('g2-display-static'); ignored=@(); reasons=@('unit-test')
    }
    if ($over) { foreach ($k in $over.Keys) { $h[$k] = $over[$k] } }
    return [pscustomobject]$h
}
$memhubCmd = 'node C:\Users\nninn\grokbot-tools\memhub\server.js --port 18790'
$g2prevCmd = 'python -B -m http.server 18790 --bind 127.0.0.1 --directory "C:\AbandonWare\demo-1\demo-1\src\var\g2-display\serve-root"'

T 'impl-exports-invoke-g2-lane' {
    Need-Impl
    Assert ((Get-Command Invoke-G2Lane).Parameters.ContainsKey('Impact')) 'missing -Impact'
    Assert ((Get-Command Invoke-G2Lane).Parameters.ContainsKey('DryRun')) 'missing -DryRun'
}

T 'noop-when-no-g2-impact' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{staticLanes=@(); serviceIds=@('meta-display-spring'); tier='SPRING'}
    $r = Invoke-G2Lane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($script:M.startCalls -eq 0) 'no start call expected'
}

T 'static-sha-match' {
    Need-Impl; Reset-Mock
    $d = Reset-Assets 'match'; $script:M.srcDir = $d.src; $script:M.servedDir = $d.srv
    $r = Invoke-G2Lane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($r.reason -match 'static-sha-match') "reason=$($r.reason)"
    Assert ($r.health.ok) 'health.ok expected on match'
    Assert (($r.evidence -join ' ') -match 'sha12') 'evidence must carry sha12'
}

T 'static-sha-drift' {
    Need-Impl; Reset-Mock
    $d = Reset-Assets 'drift'; $script:M.srcDir = $d.src; $script:M.servedDir = $d.srv
    $r = Invoke-G2Lane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($r.reason -match 'static-sha-drift') "reason=$($r.reason)"
    Assert (-not $r.health.ok) 'health.ok must be false on drift'
    Assert (($r.evidence -join ' ') -match 'b\.js') 'drifted file must be named'
}

T 'static-sha-missing-in-served' {
    Need-Impl; Reset-Mock
    $d = Reset-Assets 'missing'; $script:M.srcDir = $d.src; $script:M.servedDir = $d.srv
    $r = Invoke-G2Lane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.reason -match 'static-sha-drift') "reason=$($r.reason)"
    Assert (($r.evidence -join ' ') -match 'absent|missing') 'missing served file must be reported'
}

T 'static-extra-served-reported' {
    Need-Impl; Reset-Mock
    $d = Reset-Assets 'extra'; $script:M.srcDir = $d.src; $script:M.servedDir = $d.srv
    $r = Invoke-G2Lane -Impact (New-Impact) -Deps (New-Deps)
    Assert (($r.evidence -join ' ') -match 'c\.js') 'extra served file must be reported'
    Assert (($r.evidence -join ' ') -match 'extra') 'evidence must flag extra'
}

T 'static-served-dir-missing' {
    Need-Impl; Reset-Mock
    $d = Reset-Assets 'no-served-dir'; $script:M.srcDir = $d.src; $script:M.servedDir = $d.srv
    $r = Invoke-G2Lane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert (($r.evidence -join ' ') -match 'served-dir-missing') "evidence=$($r.evidence -join '|')"
    Assert (-not $r.health.ok) 'health.ok must be false without served dir'
}

T 'preview-owner-memhub-blocked' {
    Need-Impl; Reset-Mock
    $script:M.owner[18790] = @{pid=6001; name='node'}
    $script:M.cmd[6001] = $memhubCmd
    $imp = New-Impact @{serviceIds=@('g2-preview-18790'); staticLanes=@()}
    $r = Invoke-G2Lane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'BLOCKED_PORT_CONFLICT') "reason=$($r.reason)"
    Assert (($r.evidence -join ' ') -match 'memhub') 'owner=memhub must be evidenced'
    Assert ($script:M.startCalls -eq 0) 'start must not run on conflict'
}

T 'preview-owner-memhub-by-health-body' {
    Need-Impl; Reset-Mock
    $script:M.owner[18790] = @{pid=6002; name='weird-proc'}   # cmdline unreadable
    $script:M.healthBody = '{"name":"memhub","ok":true}'
    $imp = New-Impact @{serviceIds=@('g2-preview-18790'); staticLanes=@()}
    $r = Invoke-G2Lane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'BLOCKED_PORT_CONFLICT') "reason=$($r.reason)"
    Assert (($r.evidence -join ' ') -match 'memhub') 'health-body classification must find memhub'
}

T 'preview-owner-g2-preview-noop' {
    Need-Impl; Reset-Mock
    $script:M.owner[18790] = @{pid=6003; name='python'}
    $script:M.cmd[6003] = $g2prevCmd
    $imp = New-Impact @{serviceIds=@('g2-preview-18790'); staticLanes=@()}
    $r = Invoke-G2Lane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert ($r.reason -match 'g2-preview-already-running') "reason=$($r.reason)"
    Assert ($script:M.startCalls -eq 0) 'already running -> no start'
}

T 'preview-owner-unknown-blocked' {
    Need-Impl; Reset-Mock
    $script:M.owner[18790] = @{pid=6004; name='ruby'}
    $script:M.cmd[6004] = 'ruby odd_server.rb -p 18790'
    $script:M.healthBody = '<html>totally other service</html>'
    $imp = New-Impact @{serviceIds=@('g2-preview-18790'); staticLanes=@()}
    $r = Invoke-G2Lane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'BLOCKED_PORT_CONFLICT') "reason=$($r.reason)"
    Assert (($r.evidence -join ' ') -match 'unknown') 'unknown owner must be reported'
    Assert ($script:M.startCalls -eq 0) 'foreign owner must never be killed'
}

T 'preview-free-dryrun-plans-start' {
    Need-Impl; Reset-Mock   # 18790 has no owner
    $imp = New-Impact @{serviceIds=@('g2-preview-18790'); staticLanes=@()}
    $r = Invoke-G2Lane -Impact $imp -DryRun -Deps (New-Deps)
    Assert ($r.action -eq 'NOOP') "action=$($r.action)"
    Assert (($r.evidence -join ' ') -match 'Start-G2Display-18790\.ps1') 'dry-run plan must name the start script'
    Assert ($script:M.startCalls -eq 0) 'dry-run must not call the launcher'
}

T 'preview-free-runs-start' {
    Need-Impl; Reset-Mock
    $imp = New-Impact @{serviceIds=@('g2-preview-18790'); staticLanes=@()}
    $r = Invoke-G2Lane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'RESTARTED') "action=$($r.action) reason=$($r.reason)"
    Assert ($script:M.startCalls -eq 1) "startCalls=$($script:M.startCalls)"
    Assert (@($r.ports) -contains 18790) 'ports must list 18790'
    Assert ($r.health.ok) 'health.ok expected after start exit 0'
}

T 'preview-free-start-exit3-blocked' {
    Need-Impl; Reset-Mock
    $script:M.startExit = 3   # race: someone grabbed 18790 between check and start
    $imp = New-Impact @{serviceIds=@('g2-preview-18790'); staticLanes=@()}
    $r = Invoke-G2Lane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert ($r.reason -eq 'g2-start-exit-3') "reason=$($r.reason)"
    Assert ($script:M.startCalls -eq 1) 'launcher attempted once'
}

T 'combined-static-and-preview' {
    Need-Impl; Reset-Mock
    $d = Reset-Assets 'match'; $script:M.srcDir = $d.src; $script:M.servedDir = $d.srv
    $script:M.owner[18790] = @{pid=6001; name='node'}
    $script:M.cmd[6001] = $memhubCmd
    $imp = New-Impact @{serviceIds=@('g2-preview-18790'); staticLanes=@('g2-display-static')}
    $r = Invoke-G2Lane -Impact $imp -Deps (New-Deps)
    Assert ($r.action -eq 'BLOCKED') "action=$($r.action)"
    Assert (($r.evidence -join ' ') -match 'memhub') 'preview evidence missing'
    Assert (($r.evidence -join ' ') -match 'sha12') 'static evidence must survive a preview BLOCKED'
}

T 'result-contract-shape' {
    Need-Impl; Reset-Mock
    $d = Reset-Assets 'match'; $script:M.srcDir = $d.src; $script:M.servedDir = $d.srv
    $r = Invoke-G2Lane -Impact (New-Impact) -Deps (New-Deps)
    Assert ($r.lane -eq 'g2') "lane=$($r.lane)"
    Assert (@('RESTARTED','NOOP','BLOCKED','DEFERRED') -contains $r.action) "action=$($r.action)"
    Assert ($null -ne $r.ports) 'ports missing'
    Assert ($null -ne $r.health -and ($null -ne $r.health.ok)) 'health.ok missing'
    Assert ($null -ne $r.evidence -and @($r.evidence).Count -gt 0) 'evidence empty'
    Assert (-not [string]::IsNullOrEmpty($r.reason)) 'reason empty'
}

if (Test-Path -LiteralPath $tmpBase) { Remove-Item -LiteralPath $tmpBase -Recurse -Force -ErrorAction SilentlyContinue }
Write-Output ("RESULT pass={0} fail={1}" -f $script:pass, $script:fail)
if ($script:fail -gt 0 -or $script:pass -lt 10) { exit 1 }
exit 0
