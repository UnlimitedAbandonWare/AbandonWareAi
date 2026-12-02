# Start-InstanceFromJar.ps1 - start an instance from its staged jar.
# Production ports (no -PortOverride) require Release-Lock acquire first (auto here,
# released in finally after the health check). Test runs use -PortOverride <base>:
# server=<base>, mgmt=<base+1>, netty=<base+2>, all bound 127.0.0.1, cwd isolated
# under run\<instance>\work-<base>\ so the H2 file DB is per-run.
# Actions: start (default), stop, status. PowerShell 5.1. Never prints env values.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Instance,
    [ValidateSet('start','stop','status')][string]$Action = 'start',
    [string]$Jar = '',
    [switch]$Current,
    [int]$PortOverride = 0,
    [string]$Holder = 'debug-isolation',
    [int]$HealthTimeoutSec = 180,
    [int]$StopAfterSec = 0
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$runDir = Join-Path $root "run\$Instance"
$instancesFile = Join-Path $PSScriptRoot 'instances.json'
$utf8 = [Text.UTF8Encoding]::new($false)

function Write-DIJsonFile([string]$Path, $Obj) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Obj | ConvertTo-Json -Depth 8), $utf8)
}
function Read-DIJsonFile([string]$Path) {
    try { return (Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { return $null }
}
function Test-DIListening([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}
function Get-DIInstanceMeta([string]$Id) {
    $j = Read-DIJsonFile $instancesFile
    if ($null -eq $j -or -not $j.instances.$Id) { throw "unknown-instance:$Id" }
    return $j.instances.$Id
}
function Resolve-DIJava {
    foreach ($cand in @("$env:JAVA_HOME\bin\java.exe", 'C:\jdk\jdk-17.0.13\bin\java.exe')) {
        if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf)) { return $cand }
    }
    $j = (Get-Command java.exe -ErrorAction SilentlyContinue)
    if ($j) { return $j.Source }
    throw 'java-not-found'
}
function Stop-DIInstanceProc($Receipt, [string]$JarPath) {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($Receipt.pid)" -ErrorAction SilentlyContinue
    if ($null -eq $proc) { return 'already-gone' }
    # Ownership guard: only kill a PID whose cmdline still contains OUR staged jar path.
    $jarName = [IO.Path]::GetFileName($JarPath)
    if ($proc.CommandLine -notmatch [regex]::Escape($JarPath) -and $proc.CommandLine -notmatch [regex]::Escape($jarName)) {
        throw "stop-refused-cmdline-mismatch:pid-$($Receipt.pid)"
    }
    Stop-Process -Id $Receipt.pid -Force
    for ($i = 0; $i -lt 40 -and (Get-Process -Id $Receipt.pid -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Milliseconds 250 }
    if (Get-Process -Id $Receipt.pid -ErrorAction SilentlyContinue) { throw "stop-unconfirmed:pid-$($Receipt.pid)" }
    return 'stopped'
}

$meta = Get-DIInstanceMeta $Instance
$base = if ($PortOverride -gt 0) { $PortOverride } else { [int]$meta.ports.server }
$serverPort = $base; $mgmtPort = $base + 1; $nettyPort = $base + 2
$prodPorts = ($PortOverride -eq 0)
$workDir = Join-Path $runDir ("work-" + $serverPort)
$receiptPath = Join-Path $workDir 'instance.receipt.json'

$out = [ordered]@{ ok=$false; action=$Action; instance=$Instance; ports=@($serverPort,$mgmtPort,$nettyPort); reason='' }
try {
    if ($Action -eq 'status') {
        $rc = Read-DIJsonFile $receiptPath
        $out.ok = $true; $out.receipt = $rc; $out.listening = (Test-DIListening $serverPort); $out.reason = 'ok'
        ($out | ConvertTo-Json -Depth 8 -Compress); exit 0
    }
    if ($Action -eq 'stop') {
        $rc = Read-DIJsonFile $receiptPath
        if ($null -eq $rc) { $out.ok = $true; $out.reason = 'no-receipt'; ($out | ConvertTo-Json -Compress); exit 0 }
        $out.reason = Stop-DIInstanceProc $rc $rc.jar
        Remove-Item -LiteralPath $receiptPath -Force -ErrorAction SilentlyContinue
        $out.ok = $true
        ($out | ConvertTo-Json -Depth 8 -Compress); exit 0
    }

    # --- start ---
    $releaseHeld = $false
    if ($prodPorts -and $meta.status -eq 'live') {
        $lr = & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'Release-Lock.ps1') `
                -Action acquire -Instance $Instance -Holder $Holder -TtlMin 30
        $lrj = $lr | ConvertFrom-Json -ErrorAction SilentlyContinue
        if (-not $lrj -or -not $lrj.ok) {
            $out.reason = "release-lock-refused:" + $(if ($lrj) { $lrj.reason } else { 'unknown' })
            ($out | ConvertTo-Json -Compress); exit 3
        }
        $releaseHeld = $true
    }
    try {
        $jarPath = $Jar
        if (-not $jarPath) {
            $cur = Read-DIJsonFile (Join-Path $runDir 'current.json')
            if ($null -eq $cur -or -not $cur.jar) { throw 'no-current-jar (stage one with Stage-InstanceJar.ps1)' }
            $jarPath = [string]$cur.jar
        }
        $jarPath = [IO.Path]::GetFullPath($jarPath)
        if (-not (Test-Path -LiteralPath $jarPath -PathType Leaf)) { throw "jar-missing:$jarPath" }
        if (Test-DIListening $serverPort) { throw "port-$serverPort-already-listening" }
        New-Item -ItemType Directory -Force -Path $workDir | Out-Null

        $java = Resolve-DIJava
        $runId = "dbgiso-$Instance-" + [guid]::NewGuid().ToString('N')
        $profiles = ($meta.profiles -join ',')
        $arguments = @(
            '-XX:ReservedCodeCacheSize=128m', '-XX:TieredStopAtLevel=1',
            '-Dfile.encoding=UTF-8', '-Duser.country=KR', '-Duser.language=ko',
            '-jar', "`"$jarPath`"",
            "--server.port=$serverPort", "--management.server.port=$mgmtPort", "--netty.port=$nettyPort",
            '--server.address=127.0.0.1', '--management.server.address=127.0.0.1',
            "--spring.profiles.active=$profiles",
            '--local-llm.enabled=false', '--local-llm.autostart=false', '--dev.reload.watch.enabled=false',
            "--awx.runtime.role=test", "--awx.runtime.run-id=$runId", '--awx.runtime.no-gpu=true'
        ) -join ' '
        $outLog = Join-Path $workDir 'instance.out.log'
        $errLog = Join-Path $workDir 'instance.err.log'
        $child = Start-Process -FilePath $java -ArgumentList $arguments -WorkingDirectory $workDir `
                 -RedirectStandardOutput $outLog -RedirectStandardError $errLog -WindowStyle Hidden -PassThru

        $receipt = [ordered]@{
            schema='awx.dbgiso-instance.v1'; instance=$Instance; pid=$child.Id; jar=$jarPath; runId=$runId
            ports=[ordered]@{server=$serverPort; mgmt=$mgmtPort; netty=$nettyPort}
            workDir=$workDir; startedUtc=(Get-Date).ToUniversalTime().ToString('o'); healthy=$false
            healthUrl="http://127.0.0.1:$mgmtPort/actuator/health"
        }
        Write-DIJsonFile $receiptPath $receipt

        $deadline = [datetime]::UtcNow.AddSeconds($HealthTimeoutSec)
        $healthCode = 0; $healthy = $false
        while ([datetime]::UtcNow -lt $deadline) {
            if ($child.HasExited) { throw "instance-exited-early (see $errLog)" }
            try {
                $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$mgmtPort/actuator/health" -TimeoutSec 3 -UseBasicParsing
                $healthCode = [int]$resp.StatusCode
                if ($healthCode -in @(200, 503)) { $healthy = $true; break }
            } catch [System.Net.WebException] {
                if ($_.Exception.Response) { $healthCode = [int]$_.Exception.Response.StatusCode }
            }
            Start-Sleep -Seconds 2
        }
        if (-not $healthy) { throw "health-timeout last-http=$healthCode" }
        $receipt.healthy = $true
        Write-DIJsonFile $receiptPath $receipt

        $infoBody = ''
        try {
            $info = Invoke-WebRequest -Uri "http://127.0.0.1:$mgmtPort/actuator/info" -TimeoutSec 5 -UseBasicParsing
            $infoBody = $info.Content
        } catch { $infoBody = "info-unavailable:$($_.Exception.Message)" }

        $out.ok = $true; $out.reason = 'started'; $out.pid = $child.Id; $out.jar = $jarPath
        $out.runId = $runId; $out.healthHttp = $healthCode; $out.info = $infoBody
        $out.receipt = $receiptPath; $out.logs = @($outLog, $errLog)
        if ($StopAfterSec -gt 0) {
            Start-Sleep -Seconds $StopAfterSec
            $out.stopResult = Stop-DIInstanceProc $receipt $jarPath
        }
    } finally {
        if ($releaseHeld) {
            & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'Release-Lock.ps1') `
                -Action release -Instance $Instance -Holder $Holder | Out-Null
        }
    }
    ($out | ConvertTo-Json -Depth 8 -Compress); exit 0
} catch {
    $out.reason = $_.Exception.Message
    ($out | ConvertTo-Json -Depth 8 -Compress)
    exit 2
}
