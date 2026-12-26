# Start-TestServer.ps1 - launch the demo-1 Spring app inside an agent worktree on leased ports.
# Default mode bootRun (gradlew --offline bootRun). Mode 'classes' compiles then runs java -cp
# (Gradle-resolved runtime classpath via an ad-hoc init task) as a faster fallback.
# Exit codes: 0 ok | 2 usage/validation | 3 port/state refused | 4 start failed/timeout
[CmdletBinding()]
param(
    [string]$Agent,
    [string]$Task,
    [ValidateSet('bootRun','classes')][string]$Mode = 'bootRun',
    [int]$TimeoutSec = 600,
    [switch]$SeedDbFromMain
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:DbgIsoUtf8 = [Text.UTF8Encoding]::new($false)

# ---------- shared helpers (identical copies live in every debug_isolation script) ----------
function Get-DbgIsoWorktreesRoot { 'C:\AbandonWare\worktrees' }
function Get-DbgIsoMainRoot { 'C:\AbandonWare\demo-1\demo-1\src' }
function ConvertTo-DbgIsoName([string]$Value, [string]$Kind) {
    if ($null -eq $Value) { throw "dbgiso-$Kind-name-invalid" }
    $v = ($Value.Trim().ToLowerInvariant() -replace '[^a-z0-9]+', '-').Trim('-')
    if ($v.Length -eq 0 -or $v.Length -gt 40) { throw "dbgiso-$Kind-name-invalid" }
    return $v
}
function Get-DbgIsoWorktreePath([string]$Agent, [string]$Task) {
    return Join-Path (Get-DbgIsoWorktreesRoot) ('wt-' + $Agent + '-' + $Task)
}
function Assert-DbgIsoWorktreePath([string]$Path) {
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    $root = [IO.Path]::GetFullPath((Get-DbgIsoWorktreesRoot)).TrimEnd('\')
    if (-not $full.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'dbgiso-worktree-path-outside-root' }
    $leaf = Split-Path $full -Leaf
    if ($leaf -notmatch '^wt-[a-z0-9-]+$') { throw 'dbgiso-worktree-name-refused' }
    return $full
}
function Get-DbgIsoPorts([int]$Slot) {
    if ($Slot -lt 0 -or $Slot -gt 79) { throw 'dbgiso-slot-out-of-range' }
    $base = 19100 + (10 * $Slot)
    return @{ slot = $Slot; server = $base; management = $base + 1; netty = $base + 2 }
}
function Assert-DbgIsoPortsNotReserved([int[]]$Ports) {
    foreach ($p in $Ports) {
        if ($p -ge 18180 -and $p -le 18199) { throw "dbgiso-reserved-port-$p" }
        if ($p -lt 1024 -or $p -gt 19999) { throw "dbgiso-port-range-refused-$p" }
    }
}
function Test-DbgIsoPortFree([int]$Port) {
    return $Port -notin [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
}
function Test-DbgIsoHealthy($Health) {
    if ($Health.code -ne 200) { return $false }
    try {
        $body = $Health.body
        if ($body -is [byte[]]) { $body = [Text.Encoding]::UTF8.GetString($body) }
        return (($body | ConvertFrom-Json -ErrorAction Stop).status -ceq 'UP')
    } catch { return $false }
}
function Test-DbgIsoOwners([int[]]$Owners, [int[]]$Allowed) {
    return ($Owners.Count -eq 3 -and $Owners[0] -gt 0 -and $Owners[0] -in $Allowed -and
        $Owners[0] -eq $Owners[1] -and $Owners[1] -eq $Owners[2])
}
function ConvertTo-DbgIsoClasspathArg([string]$Classpath) {
    if ([string]::IsNullOrWhiteSpace($Classpath) -or $Classpath -match '["\r\n]') { throw 'invalid-runtime-classpath' }
    # Quoted Java @file arguments interpret backslash escapes, including \t and \r.
    return '"' + $Classpath.Replace('\', '/') + '"'
}
function Test-DbgIsoListeners($Receipt) {
    . (Join-Path $PSScriptRoot 'Stop-TestServer.ps1')
    try {
        $bound = @(Get-NetTCPConnection -State Listen -ErrorAction Stop)
        $owners = foreach ($port in @($Receipt.ports.server,$Receipt.ports.management,$Receipt.ports.netty)) {
            $ids = @($bound | Where-Object LocalPort -eq $port | Select-Object -ExpandProperty OwningProcess -Unique)
            if ($ids.Count -ne 1) { return $false }
            $ids[0]
        }
        $jvm = Get-CimInstance Win32_Process -Filter "ProcessId=$($owners[0])" -ErrorAction Stop
        if (-not (Test-DbgIsoServerJvm $jvm $Receipt)) { return $false }
        return (Test-DbgIsoOwners $owners @([int]$jvm.ProcessId))
    } catch { return $false }
}
function Get-DbgIsoLeasePath { Join-Path (Join-Path (Get-DbgIsoMainRoot) 'var\debug-isolation') 'port-leases.json' }
function Get-DbgIsoOwnedPorts($Meta, [object[]]$Leases, $Owner, $TaskName, $Worktree) {
    if ($Meta.agent -ne $Owner -or $Meta.task -ne $TaskName -or $Meta.path -ne $Worktree) {
        throw 'worktree-owner-mismatch'
    }
    $ports = Get-DbgIsoPorts $Meta.portSlot
    $matchesForSlot = @($Leases | Where-Object {
        $_.slot -eq $ports.slot -or ($_.agent -eq $Owner -and $_.task -eq $TaskName)
    })
    if ($matchesForSlot.Count -ne 1) { throw 'lease-missing-or-ambiguous' }
    $l = $matchesForSlot[0]
    if ($l.agent -ne $Owner -or $l.task -ne $TaskName -or $l.worktree -ne $Worktree -or
        $l.slot -ne $ports.slot -or $l.serverPort -ne $ports.server -or
        $l.managementPort -ne $ports.management -or $l.nettyPort -ne $ports.netty) {
        throw 'port-lease-mismatch'
    }
    return $ports
}
function Read-DbgIsoLeaseFile {
    $p = Get-DbgIsoLeasePath
    if (-not (Test-Path -LiteralPath $p)) { return @() }
    $raw = Get-Content -LiteralPath $p -Raw -Encoding UTF8
    if ([string]::IsNullOrWhiteSpace($raw)) { return @() }
    $o = $raw | ConvertFrom-Json
    if ($null -eq $o -or ($o.PSObject.Properties.Name -notcontains 'leases') -or $null -eq $o.leases) { return @() }
    return @($o.leases)
}
function Write-DbgIsoJsonFile([string]$Path, $Value) {
    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Value | ConvertTo-Json -Depth 8), $script:DbgIsoUtf8)
}
function Get-DbgIsoServerStateDir([string]$Worktree) { Join-Path $Worktree 'var\test-server' }
function Get-DbgIsoServerStatePath([string]$Worktree) { Join-Path (Get-DbgIsoServerStateDir $Worktree) 'server.json' }
function Get-DbgIsoHealth([int]$MgmtPort, [int]$TimeoutSec) {
    # Windows PowerShell can return actuator JSON as byte[].
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$MgmtPort/actuator/health" -TimeoutSec $TimeoutSec
        return @{ code = [int]$r.StatusCode; body = $r.Content }
    } catch [System.Net.WebException] {
        $resp = $_.Exception.Response
        if ($null -ne $resp) {
            $code = [int]$resp.StatusCode
            $body = ''
            try { $body = (New-Object IO.StreamReader($resp.GetResponseStream())).ReadToEnd() } catch { }
            return @{ code = $code; body = $body }
        }
        return @{ code = -1; body = $_.Exception.Message }
    } catch { return @{ code = -1; body = $_.Exception.Message } }
}

# ---------- main ----------
if ($MyInvocation.InvocationName -eq '.') { return }

function Fail([int]$Code, [string]$Msg) {
    @{ status = 'FAILED'; error = $Msg; script = 'Start-TestServer.ps1' } | ConvertTo-Json -Compress | Write-Host
    exit $Code
}

$A = $null; $T = $null
try {
    $A = ConvertTo-DbgIsoName $Agent 'agent'
    $T = ConvertTo-DbgIsoName $Task 'task'
} catch { Fail 2 $_.Exception.Message }

$wt = Get-DbgIsoWorktreePath $A $T
try { $wt = Assert-DbgIsoWorktreePath $wt } catch { Fail 2 $_.Exception.Message }
if (-not (Test-Path -LiteralPath (Join-Path $wt '.awx-worktree.json'))) { Fail 2 "worktree-or-receipt-missing: $wt" }
$meta = Get-Content -LiteralPath (Join-Path $wt '.awx-worktree.json') -Raw -Encoding UTF8 | ConvertFrom-Json

$stateDir = Get-DbgIsoServerStateDir $wt
New-Item -ItemType Directory -Force $stateDir | Out-Null
# Lock only this worktree until the launcher publishes its receipt or fails.
try {
    $launchLock = [IO.File]::Open((Join-Path $stateDir 'start.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
} catch [IO.IOException] { Fail 3 'dbgiso-start-in-progress-or-unavailable' }
try {
try { $ports = Get-DbgIsoOwnedPorts $meta @(Read-DbgIsoLeaseFile) $A $T $wt }
catch { Fail 3 'dbgiso-worktree-or-lease-mismatch' }
try { Assert-DbgIsoPortsNotReserved @($ports.server, $ports.management, $ports.netty) } catch { Fail 3 $_.Exception.Message }
foreach ($p in @($ports.server, $ports.management, $ports.netty)) {
    if (-not (Test-DbgIsoPortFree $p)) { Fail 3 "dbgiso-port-busy-$p" }
}

$serverJsonPath = Get-DbgIsoServerStatePath $wt
if (Test-Path -LiteralPath $serverJsonPath) {
    $prev = Get-Content -LiteralPath $serverJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($prev.pid -and (Get-Process -Id ([int]$prev.pid) -ErrorAction SilentlyContinue)) { Fail 3 "test-server-already-running pid=$($prev.pid)" }
    Remove-Item -LiteralPath $serverJsonPath -Force
}
New-Item -ItemType Directory -Force (Join-Path $stateDir 'gradle-project-cache') | Out-Null

# The app cannot bootstrap on an empty H2 file DB (manual ALTERs assume an existing schema),
# so a fresh worktree DB fails like a cold install. -SeedDbFromMain snapshots the main tree's
# meta-display-db into the worktree (same pattern as start_second_instance.ps1): copy only
# *.mv.db data files, never .lock.db/lock files. File contents are never read or printed.
if ($SeedDbFromMain) {
    $srcDbDir = Join-Path (Get-DbgIsoMainRoot) 'var\meta-display-db'
    $dstDbDir = Join-Path $wt 'var\meta-display-db'
    if (Test-Path -LiteralPath $srcDbDir) {
        New-Item -ItemType Directory -Force $dstDbDir | Out-Null
        Get-ChildItem -LiteralPath $dstDbDir -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -like '*.lock.db' } | Remove-Item -Force -ErrorAction SilentlyContinue
        $seeded = 0
        foreach ($f in (Get-ChildItem -LiteralPath $srcDbDir -File -ErrorAction SilentlyContinue)) {
            if ($f.Name -like '*.lock.db' -or $f.Name -like '*.trace.db*' -or $f.Extension -eq '.lock') { continue }
            if ($f.Name -notlike '*.mv.db') { continue }
            Copy-Item -LiteralPath $f.FullName -Destination (Join-Path $dstDbDir $f.Name) -Force -ErrorAction SilentlyContinue
            $seeded++
        }
        Write-Host "db-seeded=$seeded -> $dstDbDir"
    }
}

$runId = "dbgiso-$A-$T-" + [guid]::NewGuid().ToString('N')
$hostId = "wt-$A-$T"
$outLog = Join-Path $stateDir 'server.out.log'
$errLog = Join-Path $stateDir 'server.err.log'
$appArgs = "--spring.profiles.active=local,meta-display --local-llm.enabled=false --local-llm.autostart=false --awx.runtime.no-gpu=true --awx.runtime.role=dev --awx.runtime.run-id=$runId --server.port=$($ports.server) --server.address=127.0.0.1 --management.server.port=$($ports.management) --management.server.address=127.0.0.1 --netty.port=$($ports.netty)"

# env for the child process tree (inherited; no secret values are read or printed).
[Environment]::SetEnvironmentVariable('AWX_WORKTREE', $hostId, 'Process')
[Environment]::SetEnvironmentVariable('AWX_AGENT', $A, 'Process')
[Environment]::SetEnvironmentVariable('AWX_SPLIT_BUILD_OUTPUTS', '1', 'Process')
[Environment]::SetEnvironmentVariable('AWX_BUILD_HOST_ID', $hostId, 'Process')
[Environment]::SetEnvironmentVariable('GRADLE_USER_HOME', 'C:\Users\nninn\.gradle-awx-rag-launcher', 'Process')

$cmdPath = Join-Path $stateDir 'run-server.cmd'
if ($Mode -eq 'bootRun') {
    $cmd = "@echo off`r`ncd /d `"$wt`"`r`ncall gradlew.bat --offline -Pawx.splitBuildOutputs=true -Pawx.buildHostId=$hostId --project-cache-dir `"$stateDir\gradle-project-cache`" bootRun `"--args=$appArgs`"`r`nexit /b %ERRORLEVEL%`r`n"
} else {
    # classes mode: compile + emit runtime classpath, then java @argfile (keeps cmd line short).
    $initPath = Join-Path $stateDir 'print-runtime-cp.init.gradle'
    $init = "gradle.projectsEvaluated {`r`n    def p = gradle.rootProject`r`n    p.tasks.register('awxWriteRuntimeCp') {`r`n        doLast {`r`n            def f = new File(p.projectDir, 'var/test-server/runtime-cp.txt')`r`n            f.parentFile.mkdirs()`r`n            f.text = p.sourceSets.main.runtimeClasspath.asPath`r`n        }`r`n    }`r`n}`r`n"
    [IO.File]::WriteAllText($initPath, $init, $script:DbgIsoUtf8)
    $cpOut = Join-Path $stateDir 'runtime-cp.txt'
    $argsFile = Join-Path $stateDir "$runId.args"
    $cmd = "@echo off`r`ncd /d `"$wt`"`r`ncall gradlew.bat --offline -Pawx.splitBuildOutputs=true -Pawx.buildHostId=$hostId --project-cache-dir `"$stateDir\gradle-project-cache`" classes`r`nif errorlevel 1 exit /b %ERRORLEVEL%`r`ncall gradlew.bat --offline -Pawx.splitBuildOutputs=true -Pawx.buildHostId=$hostId --project-cache-dir `"$stateDir\gradle-project-cache`" -I `"$initPath`" -q awxWriteRuntimeCp`r`nif errorlevel 1 exit /b %ERRORLEVEL%`r`n"
    [IO.File]::WriteAllText($cmdPath, $cmd, $script:DbgIsoUtf8)
    # run the two-step build synchronously so we can compose the java @argfile afterwards.
    $buildProc = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', "`"$cmdPath`"" -WorkingDirectory $wt -RedirectStandardOutput $outLog -RedirectStandardError $errLog -WindowStyle Hidden -PassThru
    # Pin the handle before polling or Windows PowerShell 5.1 can lose ExitCode.
    $null = $buildProc.Handle
    $deadline = [datetime]::UtcNow.AddSeconds($TimeoutSec)
    while (-not $buildProc.HasExited -and [datetime]::UtcNow -lt $deadline) { Start-Sleep -Seconds 2 }
    if (-not $buildProc.HasExited) { try { $buildProc.Kill() } catch { }; Fail 4 'classes-build-timeout' }
    $buildProc.WaitForExit()
    if ($buildProc.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $cpOut)) { Fail 4 "classes-build-exit-$($buildProc.ExitCode)" }
    $cp = (Get-Content -LiteralPath $cpOut -Raw -Encoding UTF8).Trim()
    # Use only Gradle's resolved outputs. A stale default build can shadow a custom root.
    $argLines = @('-cp', (ConvertTo-DbgIsoClasspathArg $cp), 'com.example.lms.LmsApplication') + ($appArgs -split ' ')
    [IO.File]::WriteAllText($argsFile, ($argLines -join "`r`n"), $script:DbgIsoUtf8)
    $cmd = "@echo off`r`ncd /d `"$wt`"`r`njava @`"$argsFile`"`r`nexit /b %ERRORLEVEL%`r`n"
}
[IO.File]::WriteAllText($cmdPath, $cmd, $script:DbgIsoUtf8)

$proc = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', "`"$cmdPath`"" -WorkingDirectory $wt -RedirectStandardOutput $outLog -RedirectStandardError $errLog -WindowStyle Hidden -PassThru
$proc2 = Get-CimInstance Win32_Process -Filter "ProcessId=$($proc.Id)"
$receipt = [ordered]@{ schemaVersion = 'awx.testserver.v1'; agent = $A; task = $T; worktree = $wt;
    pid = $proc.Id; startedUtc = $proc2.CreationDate.ToUniversalTime().ToString('o'); runId = $runId; mode = $Mode;
    ports = [ordered]@{ server = $ports.server; management = $ports.management; netty = $ports.netty };
    healthUrl = "http://127.0.0.1:$($ports.management)/actuator/health"; stdout = $outLog; stderr = $errLog; status = 'starting' }
Write-DbgIsoJsonFile $serverJsonPath $receipt

# Require the leased listeners to belong to this launch before polling health.
$deadline = [datetime]::UtcNow.AddSeconds($TimeoutSec)
$alive = $false; $lastBody = ''
while ([datetime]::UtcNow -lt $deadline) {
    if ($proc.HasExited) { break }
    if (Test-DbgIsoListeners $receipt) {
        $h = Get-DbgIsoHealth $ports.management 5
        if ($h.code -in 401,403,429) { break }
        if ((Test-DbgIsoHealthy $h) -and (Test-DbgIsoListeners $receipt)) { $alive = $true; $lastBody = $h.body; break }
    }
    Start-Sleep -Seconds 3
}

if (-not $alive) {
    $tail = ''
    foreach ($lf in @($errLog, $outLog)) {
        if (Test-Path -LiteralPath $lf) { $tail += ((Get-Content -LiteralPath $lf -Tail 40 -ErrorAction SilentlyContinue) -join "`n") + "`n" }
    }
    $firstErr = ($tail -split "`n" | Where-Object { $_ -match 'ERROR|Exception|FAILED|error' } | Select-Object -First 5) -join ' | '
    & (Join-Path $PSScriptRoot 'Stop-TestServer.ps1') -Agent $A -Task $T 2>$null | Out-Null
    Fail 4 "health-timeout-or-exit: $firstErr"
}

$receipt.status = 'up'
Write-DbgIsoJsonFile $serverJsonPath $receipt
$info = ''
try { $info = (Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$($ports.management)/actuator/info" -TimeoutSec 10).Content } catch { $info = 'info-unavailable: ' + $_.Exception.Message }
@{ status = 'UP'; pid = $proc.Id; worktree = $wt; mode = $Mode; runId = $runId;
    serverPort = $ports.server; managementPort = $ports.management; nettyPort = $ports.netty;
    health = $lastBody; info = $info; logs = @($outLog, $errLog) } | ConvertTo-Json -Compress | Write-Host
exit 0
} finally { $launchLock.Dispose() }
