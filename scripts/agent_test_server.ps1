#requires -Version 5.1
<#
.SYNOPSIS
  Start, inspect or stop one agent's loopback Spring test server.
.DESCRIPTION
  Consumes an explicitly supplied jar or the existing split-build bootJar output.
  Port allocation and expiry belong to agent_port_lease.py. Reaper registration
  belongs to stale_proc_reaper.ps1. No builds, worktree creation or secret loading.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true, Position=0)]
    [ValidateSet('start','status','stop')][string]$Action,
    [Parameter(Mandatory=$true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$')][string]$Agent,
    [string]$Worktree = '',
    [string]$Jar = '',
    [ValidateRange(1,1800)][int]$HealthTimeoutSec = 180,
    [ValidateRange(30,86400)][int]$LeaseTtlSeconds = 1800
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# All managed paths refuse reparse traversal, including an existing ancestor.
function Assert-AtsPath([string]$Path) {
    $next = [IO.Path]::GetFullPath($Path)
    while ($next) {
        $item = Get-Item -LiteralPath $next -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'reparse-path' }
        $next = Split-Path -Parent $next
    }
}

# Bind supplied worktrees to the same repository without creating or copying one.
function New-AtsContext([string]$Id, [string]$Tree, [string]$Root) {
    if ($Id -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$') { throw 'invalid-agent' }
    $idLower = $Id.ToLowerInvariant()
    $rootPath = [IO.Path]::GetFullPath($Root).TrimEnd('\')
    $treePath = if ($Tree) { [IO.Path]::GetFullPath($Tree).TrimEnd('\') } else { $rootPath }
    Assert-AtsPath $rootPath; Assert-AtsPath $treePath
    if ($treePath -ne $rootPath) {
        $common = & git -C $rootPath rev-parse --path-format=absolute --git-common-dir 2>$null
        if ($LASTEXITCODE -ne 0) { throw 'control-repository-unverified' }
        $other = & git -C $treePath rev-parse --path-format=absolute --git-common-dir 2>$null
        if ($LASTEXITCODE -ne 0 -or "$other" -ne "$common") { throw 'foreign-worktree' }
    }
    $dir = Join-Path $rootPath "var\agent-test-server\$idLower"
    Assert-AtsPath $dir
    return @{ Agent=$idLower; Root=$rootPath; ToolsRoot=$rootPath; Worktree=$treePath; WorktreeExplicit=[bool]$Tree;
        Dir=$dir; Receipt=(Join-Path $dir 'server.json'); HostId="agent-test-$idLower";
        Owner="test-server:$idLower"; Ttl=$LeaseTtlSeconds; Timeout=$HealthTimeoutSec }
}

# The exclusive handle serializes start/status/stop for this agent across callers.
function Enter-AtsLock($Context) {
    Assert-AtsPath $Context.Dir
    [void][IO.Directory]::CreateDirectory($Context.Dir)
    $path = Join-Path $Context.Dir 'operation.lock'
    Assert-AtsPath $path
    $deadline = [datetime]::UtcNow.AddSeconds(15)
    do {
        try { return [IO.File]::Open($path, 'OpenOrCreate', 'ReadWrite', 'None') }
        catch [IO.IOException] { Start-Sleep -Milliseconds 100 }
    } while ([datetime]::UtcNow -lt $deadline)
    throw 'agent-operation-busy'
}

function Read-AtsReceipt($Context) {
    Assert-AtsPath $Context.Receipt
    if (-not (Test-Path -LiteralPath $Context.Receipt)) { return $null }
    $r = [IO.File]::ReadAllText($Context.Receipt) | ConvertFrom-Json
    # Receipts from the initial single-port launcher remain stoppable.
    if (-not $r.PSObject.Properties['managementPort']) {
        $r | Add-Member NoteProperty managementPort 0
        $r | Add-Member NoteProperty managementLeaseId ''
    }
    if ($r.schema -ne 'awx.agent-test-server.v1' -or $r.agent -cne $Context.Agent -or
        $r.controlRoot -ne $Context.Root -or $r.owner -cne $Context.Owner -or
        $r.session -notmatch '^ats-[a-f0-9]{32}$' -or $r.leaseId -notmatch '^apl-[a-f0-9]{12}$' -or
        [int]$r.port -lt 18190 -or [int]$r.port -gt 18199) { throw 'receipt-ownership-mismatch' }
    if ($r.managementLeaseId -and ($r.managementLeaseId -notmatch '^apl-[a-f0-9]{12}$' -or
        [int]$r.managementPort -lt 18190 -or [int]$r.managementPort -gt 18199 -or
        $r.managementPort -eq $r.port -or $r.managementLeaseId -eq $r.leaseId)) { throw 'receipt-ownership-mismatch' }
    if ($Context.WorktreeExplicit -and $r.worktree -ne $Context.Worktree) { throw 'receipt-worktree-mismatch' }
    return $r
}

function Write-AtsReceipt($Context, $Receipt) {
    Assert-AtsPath $Context.Receipt
    $temp = $Context.Receipt + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [IO.File]::WriteAllText($temp, ($Receipt | ConvertTo-Json -Depth 8), [Text.UTF8Encoding]::new($false))
        if (Test-Path -LiteralPath $Context.Receipt) { [IO.File]::Replace($temp, $Context.Receipt, [NullString]::Value) }
        else { [IO.File]::Move($temp, $Context.Receipt) }
    } finally { if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force } }
}

# Reuse the allocation engine; never create an independent port registry.
function Invoke-AtsLease($Context, [string]$Operation, [string]$Session, [string]$LeaseId='', [switch]$ExpiredOnly) {
    $engine = Join-Path $Context.ToolsRoot 'scripts\agent_port_lease.py'
    $argv = @('-B', $engine, $Operation, '--root', $Context.Root, '--owner', $Context.Owner, '--session', $Session)
    if ($Operation -eq 'acquire') {
        $argv += @('--range','18190-18199','--service','agent-test-server','--ttl-seconds',"$($Context.Ttl)")
    } elseif ($Operation -eq 'heartbeat') { $argv += @('--lease',$LeaseId,'--ttl-seconds',"$($Context.Ttl)") }
    elseif ($LeaseId) { $argv += @('--lease',$LeaseId) }
    if ($Operation -eq 'release' -and $ExpiredOnly) { $argv += '--expired-only' }
    $raw = & python @argv 2>> (Join-Path $Context.Dir 'lease-errors.log')
    $code = $LASTEXITCODE
    try { $body = ($raw -join "`n") | ConvertFrom-Json } catch { throw 'lease-engine-invalid-response' }
    if ($null -eq $body -or $code -ne 0 -or -not $body.ok) {
        $reason = if ($body -and $body.PSObject.Properties['cause']) { $body.cause } else { 'unavailable' }
        throw "lease-$Operation-$reason"
    }
    return $body
}

function Assert-AtsLeaseOwner($Context, $Receipt) {
    $s = Invoke-AtsLease $Context 'status' $Receipt.session
    $ids = @($Receipt.leaseId)
    if ($Receipt.managementLeaseId) { $ids += $Receipt.managementLeaseId }
    $owned = @($s.leases | Where-Object { $ids -ccontains $_.leaseId })
    if ($owned.Count -ne $ids.Count) { throw 'lease-ownership-mismatch' }
    return $owned
}

# Pin the Windows process handle before sampling identity or requesting termination.
function Get-AtsIdentity([int]$ProcessId) {
    if ($ProcessId -le 0) { return $null }
    $p = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if (-not $p) { return $null }
    try {
        $null = $p.Handle
        return @{ Process=$p; StartTicks=$p.StartTime.ToUniversalTime().Ticks }
    } catch { $p.Dispose(); throw 'process-identity-unverified' }
}

function Stop-AtsJvm($Receipt) {
    $identity = Get-AtsIdentity ([int]$Receipt.pid)
    if (-not $identity) { return }
    try {
        if ([long]$Receipt.processStartTicks -le 0 -or $identity.StartTicks -ne [long]$Receipt.processStartTicks) {
            throw 'pid-start-mismatch'
        }
        if (-not $identity.Process.HasExited) { $identity.Process.Kill() }
        if (-not $identity.Process.WaitForExit(10000)) { throw 'process-exit-unconfirmed' }
    } finally { $identity.Process.Dispose() }
}

function Test-AtsPortFree([int]$Port) {
    $socket = [Net.Sockets.Socket]::new([Net.Sockets.AddressFamily]::InterNetwork, [Net.Sockets.SocketType]::Stream, [Net.Sockets.ProtocolType]::Tcp)
    try {
        $socket.ExclusiveAddressUse = $true
        $socket.Bind([Net.IPEndPoint]::new([Net.IPAddress]::Loopback,$Port))
        return $true
    } catch [Net.Sockets.SocketException] { return $false } finally { $socket.Dispose() }
}

function Stop-AtsServer($Context, $Receipt, [switch]$ExitedOnly) {
    if (-not $Receipt) { return @{ok=$true;state='stopped';reason='no-receipt';agent=$Context.Agent} }
    $leases = @(Assert-AtsLeaseOwner $Context $Receipt)
    # A completed stop has no remaining authority over its old numeric PID/port.
    if ($Receipt.state -eq 'stopped' -and @($leases|Where-Object {$_.state -ne 'released'}).Count -eq 0) {
        return @{ok=$true;state='stopped';agent=$Context.Agent;reason='already-stopped';leaseReleased=$true}
    }
    if ($ExitedOnly) {
        # A background sweep can release allocations only after natural JVM exit.
        $identity = Get-AtsIdentity ([int]$Receipt.pid)
        if ($identity) {
            try { if (-not $identity.Process.HasExited) { throw 'process-still-live' } }
            finally { $identity.Process.Dispose() }
        }
        foreach ($lease in $leases) {
            $expectedPort = if ($lease.leaseId -ceq $Receipt.leaseId) { $Receipt.port } else { $Receipt.managementPort }
            if ([int]$lease.port -ne [int]$expectedPort -or ($lease.pid -and [int]$lease.pid -ne [int]$Receipt.pid)) {
                throw 'lease-ownership-mismatch'
            }
            if ($lease.state -in @('released','stopped','expired')) { continue }
            [datetimeoffset]$expires = [datetimeoffset]::MinValue
            if (-not [datetimeoffset]::TryParse([string]$lease.expiresAt, [ref]$expires) -or $expires -ge [datetimeoffset]::UtcNow) {
                throw 'lease-heartbeat-live-or-unverified'
            }
        }
    } else { Stop-AtsJvm $Receipt }
    foreach ($lease in $leases) {
        if (-not (Test-AtsPortFree ([int]$lease.port))) { throw 'port-release-unconfirmed' }
    }
    foreach ($lease in $leases) { $null = Invoke-AtsLease $Context 'release' $Receipt.session $lease.leaseId -ExpiredOnly:$ExitedOnly }
    $Receipt.state = 'stopped'; $Receipt.stoppedUtc = [datetime]::UtcNow.ToString('o')
    Write-AtsReceipt $Context $Receipt
    return @{ok=$true;state='stopped';agent=$Context.Agent;pid=$Receipt.pid;port=$Receipt.port;
        managementPort=$Receipt.managementPort;portFree=$true;leaseReleased=$true}
}

# A new cwd and staged immutable jar also isolate H2, logs and other relative files.
function Get-AtsLaunch($Context, [string]$JarPath, [string]$Session, [int]$Port, [int]$ManagementPort) {
    if ($Port -lt 18190 -or $Port -gt 18199 -or $ManagementPort -lt 18190 -or
        $ManagementPort -gt 18199 -or $Port -eq $ManagementPort) { throw 'launch-port-range' }
    $buildDir = Join-Path $Context.Worktree "build\$($Context.HostId)"
    Assert-AtsPath $buildDir
    if (-not $JarPath) {
        $jars = @(Get-ChildItem -LiteralPath (Join-Path $buildDir 'libs') -Filter '*.jar' -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notlike '*-plain.jar' })
        if ($jars.Count -ne 1) { throw 'jar-required-build-with-split-output-arguments' }
        $JarPath = $jars[0].FullName
    }
    $source = [IO.Path]::GetFullPath($JarPath)
    Assert-AtsPath $source
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw 'jar-not-found' }
    $java = (Get-Command java.exe -ErrorAction Stop).Source
    $work = Join-Path $buildDir "agent-test-server\$Session"
    Assert-AtsPath $work
    [void][IO.Directory]::CreateDirectory($work)
    $staged = Join-Path $work 'app.jar'
    Copy-Item -LiteralPath $source -Destination $staged
    $hash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
    if ((Get-FileHash -LiteralPath $staged -Algorithm SHA256).Hash -ne $hash) { throw 'jar-changed-during-stage' }
    $argsFile = Join-Path $work 'java.args'
    $jvmArgs = @('-Xmx768m','-XX:ReservedCodeCacheSize=128m','-XX:TieredStopAtLevel=1','-Dfile.encoding=UTF-8',
        '-jar', ('"'+$staged.Replace('\','/')+'"'), "--server.port=$Port", "--management.server.port=$ManagementPort",
        '--server.address=127.0.0.1','--management.server.address=127.0.0.1','--netty.port=0',
        '--spring.profiles.active=local,meta-display',
        '--spring.datasource.url=jdbc:h2:mem:agent_test;MODE=MariaDB;DATABASE_TO_UPPER=false;DB_CLOSE_DELAY=-1',
        '--spring.datasource.username=sa','--spring.datasource.password=', '--spring.jpa.hibernate.ddl-auto=create-drop',
        '--local-llm.enabled=false','--local-llm.autostart=false',
        '--awx.runtime.no-gpu=true','--dev.reload.watch.enabled=false', '--awx.runtime.role=dev',"--awx.runtime.run-id=$Session")
    [IO.File]::WriteAllText($argsFile, ($jvmArgs -join "`n"), [Text.UTF8Encoding]::new($false))
    return @{Java=$java;ArgsFile=$argsFile;WorkDir=$work;Jar=$staged;JarSha256=$hash;
        BuildOutput=$buildDir;BuildArguments=@('-Pawx.splitBuildOutputs=true',"-Pawx.buildHostId=$($Context.HostId)")}
}

function Start-AtsJvm($Context, $Launch) {
    # Set only the existing public split-build variables; never import env files.
    $names = @('AWX_SPLIT_BUILD_OUTPUTS','AWX_BUILD_HOST_ID','AWX_AGENT')
    $values = @('1',$Context.HostId,$Context.Agent); $saved = @{}
    try {
        for ($i=0; $i -lt $names.Count; $i++) {
            $saved[$names[$i]] = [Environment]::GetEnvironmentVariable($names[$i],'Process')
            [Environment]::SetEnvironmentVariable($names[$i],$values[$i],'Process')
        }
        return Start-Process -FilePath $Launch.Java -ArgumentList ('@"'+$Launch.ArgsFile+'"') -WorkingDirectory $Launch.WorkDir `
            -RedirectStandardOutput (Join-Path $Launch.WorkDir 'server.out.log') `
            -RedirectStandardError (Join-Path $Launch.WorkDir 'server.err.log') -WindowStyle Hidden -PassThru
    } finally { foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name,$saved[$name],'Process') } }
}

function Register-AtsJvm($Context, [int]$ChildPid) {
    . (Join-Path $Context.ToolsRoot 'scripts\stale_proc_reaper.ps1')
    $cfg = Read-ReaperConfig (Join-Path $Context.ToolsRoot 'configs\stale-proc-reaper.yaml')
    return Register-ReaperChild -ChildPid $ChildPid -StateDir (Join-Path $Context.Root $cfg.log_dir)
}

function Get-AtsHealth([string]$Url) {
    $request = [Net.HttpWebRequest]::Create($Url)
    $request.AllowAutoRedirect = $false; $request.Timeout = 1000; $request.Proxy = $null
    $response = $null
    try { $response = $request.GetResponse(); return [int]$response.StatusCode }
    catch [Net.WebException] {
        $response = $_.Exception.Response
        if ($response) { return [int]$response.StatusCode }
        return 0
    } finally { if ($response) { $response.Close() } }
}

function Get-AtsStatus($Context, $Receipt) {
    if (-not $Receipt) { return @{ok=$true;agent=$Context.Agent;state='stopped';reason='no-receipt'} }
    $identity = Get-AtsIdentity ([int]$Receipt.pid)
    $matches = $false
    if ($identity) {
        try { $matches = $identity.StartTicks -eq [long]$Receipt.processStartTicks }
        finally { $identity.Process.Dispose() }
    }
    $lease = Invoke-AtsLease $Context 'status' $Receipt.session
    $owned = @($lease.leases | Where-Object { $_.leaseId -ceq $Receipt.leaseId -or $_.leaseId -ceq $Receipt.managementLeaseId })
    $state = if ($matches) { $Receipt.state } elseif ($identity) { 'pid-start-mismatch' } else { 'stopped' }
    return @{ok=$true;agent=$Context.Agent;state=$state;pid=$Receipt.pid;identityMatch=$matches;
        port=$Receipt.port;managementPort=$Receipt.managementPort;healthUrl=$Receipt.healthUrl;
        buildOutput=$Receipt.buildOutput;lease=$owned;receipt=$Context.Receipt}
}

function Start-AtsServer($Context, [string]$JarPath) {
    $previous = Read-AtsReceipt $Context
    if ($previous) {
        $status = Get-AtsStatus $Context $previous
        if ($status.identityMatch) { return $status }
        $null = Stop-AtsServer $Context $previous
    }
    $session = 'ats-' + [guid]::NewGuid().ToString('N')
    $allocated = Invoke-AtsLease $Context 'acquire' $session
    $lease = $allocated.lease
    $r = [pscustomobject][ordered]@{schema='awx.agent-test-server.v1';agent=$Context.Agent;controlRoot=$Context.Root;
        owner=$Context.Owner;session=$session;leaseId=$lease.leaseId;port=[int]$lease.port;pid=0;processStartTicks=0L;
        managementPort=0;managementLeaseId='';
        state='starting';stoppedUtc=$null;worktree=$Context.Worktree;buildOutput='';jarSha256='';reaper=$null;
        healthUrl="http://127.0.0.1:$($lease.port)/actuator/health";healthHttp=0}
    try {
        Write-AtsReceipt $Context $r
        $management = (Invoke-AtsLease $Context 'acquire' $session).lease
        $r.managementPort=[int]$management.port; $r.managementLeaseId=$management.leaseId
        $r.healthUrl="http://127.0.0.1:$($r.managementPort)/actuator/health"
        Write-AtsReceipt $Context $r
        $launch = Get-AtsLaunch $Context $JarPath $session ([int]$lease.port) $r.managementPort
        $r.buildOutput=$launch.BuildOutput; $r.jarSha256=$launch.JarSha256
        $child = Start-AtsJvm $Context $launch
        try {
            $null = $child.Handle
            $r.pid=$child.Id; $r.processStartTicks=$child.StartTime.ToUniversalTime().Ticks
            Write-AtsReceipt $Context $r
            $r.reaper = Register-AtsJvm $Context $child.Id
            Write-AtsReceipt $Context $r
            $deadline = [datetime]::UtcNow.AddSeconds($Context.Timeout)
            $renewAt = [datetime]::UtcNow.AddSeconds([math]::Max(5,$Context.Ttl/3))
            do {
                if ($child.HasExited) { throw 'jvm-exited-before-health' }
                $http = Get-AtsHealth $r.healthUrl
                if ($http -in @(401,403,429)) { throw "blocked-auth-$http" }
                if ($http -eq 200) { break }
                if ([datetime]::UtcNow -ge $renewAt) {
                    $null = Invoke-AtsLease $Context 'heartbeat' $session $r.leaseId
                    $null = Invoke-AtsLease $Context 'heartbeat' $session $r.managementLeaseId
                    $renewAt = [datetime]::UtcNow.AddSeconds([math]::Max(5,$Context.Ttl/3))
                }
                Start-Sleep -Milliseconds 500
            } while ([datetime]::UtcNow -lt $deadline)
            if ($http -ne 200) { throw 'health-200-not-observed' }
            $r.state='running'; $r.healthHttp=200
            Write-AtsReceipt $Context $r
            return @{ok=$true;agent=$Context.Agent;state='running';pid=$r.pid;processStartTicks=$r.processStartTicks;
                port=$r.port;managementPort=$r.managementPort;healthHttp=200;healthUrl=$r.healthUrl;
                leaseId=$r.leaseId;managementLeaseId=$r.managementLeaseId;reaper=$r.reaper;
                buildOutput=$launch.BuildOutput;buildArguments=$launch.BuildArguments;receipt=$Context.Receipt}
        } finally { $child.Dispose() }
    } catch {
        $cause = $_.Exception.Message
        try { $null = Stop-AtsServer $Context $r }
        catch { throw "$cause;cleanup-pending:$($_.Exception.Message)" }
        throw $cause
    }
}

function Invoke-AtsAction($Context, [string]$Operation, [string]$JarPath='') {
    $lock = Enter-AtsLock $Context
    try {
        switch ($Operation) {
            'start' { return Start-AtsServer $Context $JarPath }
            'status' { return Get-AtsStatus $Context (Read-AtsReceipt $Context) }
            'stop' { return Stop-AtsServer $Context (Read-AtsReceipt $Context) }
            default { throw 'invalid-action' }
        }
    } finally { $lock.Dispose() }
}

# Dot sourcing exposes the seams for deterministic offline tests only.
if ($MyInvocation.InvocationName -ne '.') {
    try {
        $context = New-AtsContext $Agent $Worktree (Split-Path -Parent $PSScriptRoot)
        Invoke-AtsAction $context $Action $Jar | ConvertTo-Json -Depth 8 -Compress
        exit 0
    } catch {
        # Diagnostics are stable reasons; raw exception text can contain private paths.
        $reason = $_.Exception.Message
        if ($reason -notmatch '^[a-z0-9;:_-]+$') { $reason='operation-failed-see-private-logs' }
        @{ok=$false;action=$Action;agent=$Agent;reason=$reason} | ConvertTo-Json -Compress
        exit 1
    }
}
