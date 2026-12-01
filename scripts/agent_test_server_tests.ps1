#requires -Version 5.1
# Offline launcher tests. The existing lease engine owns all port allocation.
[CmdletBinding()]
param([string]$ResultPath = '')
$ErrorActionPreference = 'Stop'
$subject = Join-Path $PSScriptRoot 'agent_test_server.ps1'
if (-not (Test-Path -LiteralPath $subject -PathType Leaf)) {
    Write-Output 'FAIL launcher-entrypoint-missing'
    exit 1
}

function Assert-AtsTest([bool]$Value, [string]$Message) {
    if (-not $Value) { throw $Message }
}

function Assert-AtsThrows([scriptblock]$Body, [string]$Expected) {
    try { & $Body | Out-Null } catch {
        if ($_.Exception.Message -like "*$Expected*") { return }
        throw "wrong-reason:$($_.Exception.Message)"
    }
    throw "expected-refusal:$Expected"
}

# Fake processes live only in fixture JSON files. The real allocation engine runs
# in separate Python processes with only its socket-availability probe replaced.
function New-AtsFakeProcess([int]$Id, [long]$Ticks, [string]$Path) {
    $p = [pscustomobject]@{Id=$Id;StartTime=[datetime]::new($Ticks,[DateTimeKind]::Utc);Handle=1;
        HasExited=$false;FixturePath=$Path}
    $p | Add-Member ScriptMethod Kill { [IO.File]::Delete($this.FixturePath); $this.HasExited=$true }
    $p | Add-Member ScriptMethod WaitForExit { param($Timeout); return $this.HasExited }
    $p | Add-Member ScriptMethod Dispose { }
    return $p
}

function Install-AtsMocks([string]$Fixture) {
    $script:AtsFixture = $Fixture
    $script:AtsHealthCode = 200; $script:AtsHealthCalls = 0
    $script:AtsRegisterFailure = $false; $script:AtsLaunchFailure = $false; $script:AtsPortOccupied = $false
    function script:Get-AtsLaunch($Context, [string]$JarPath, [string]$Session, [int]$Port, [int]$ManagementPort) {
        if ($script:AtsLaunchFailure) { throw 'jar-not-found' }
        return @{BuildOutput=(Join-Path $Context.Worktree "build\$($Context.HostId)");JarSha256=('a'*64);
            Ports=@($Port,$ManagementPort);
            BuildArguments=@('-Pawx.splitBuildOutputs=true',"-Pawx.buildHostId=$($Context.HostId)")}
    }
    function script:Start-AtsJvm($Context, $Launch) {
        $id = Get-Random -Minimum 700000 -Maximum 999999
        $ticks = [datetime]::UtcNow.Ticks
        $path = Join-Path $script:AtsFixture "process-$id.json"
        [IO.File]::WriteAllText($path, (@{id=$id;ticks=$ticks;ports=$Launch.Ports}|ConvertTo-Json))
        return New-AtsFakeProcess $id $ticks $path
    }
    function script:Get-AtsIdentity([int]$ProcessId) {
        $path = Join-Path $script:AtsFixture "process-$ProcessId.json"
        if (-not (Test-Path -LiteralPath $path)) { return $null }
        $r = [IO.File]::ReadAllText($path)|ConvertFrom-Json
        return @{StartTicks=[long]$r.ticks;Process=(New-AtsFakeProcess $ProcessId ([long]$r.ticks) $path)}
    }
    function script:Register-AtsJvm($Context, [int]$ChildPid) {
        if ($script:AtsRegisterFailure) { throw 'registration-rejected' }
        return @{schema='demo1.reaper-child.v1';pid=$ChildPid;launcherPid=$PID;
            creationUtc=(Get-AtsIdentity $ChildPid).StartTicks}
    }
    function script:Get-AtsHealth([string]$Url) { $script:AtsHealthCalls++; return $script:AtsHealthCode }
    function script:Test-AtsPortFree([int]$Port) { return -not $script:AtsPortOccupied }
}

function New-AtsTestContext([string]$Id, [string]$Fixture) {
    $c = New-AtsContext $Id '' $Fixture
    $c.Timeout=1; $c.ToolsRoot=$Fixture
    return $c
}

function New-AtsFixture {
    $path = Join-Path $script:AtsTestRoot ([guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory((Join-Path $path 'scripts'))
    $sourceScripts = (Join-Path (Split-Path -Parent $subject) '') | ConvertTo-Json -Compress
    $adapter = @"
import json, pathlib, sys
sys.path.insert(0, $sourceScripts)
import agent_port_lease as engine
fixture = pathlib.Path(__file__).resolve().parent.parent
blocked_file = fixture / 'blocked.json'
blocked = set(json.loads(blocked_file.read_text()) if blocked_file.exists() else [])
active = {int(p) for f in fixture.glob('process-*.json')
          for p in json.loads(f.read_text()).get('ports', [])}
engine.AgentPortLease.port_bindable = staticmethod(lambda port: port not in blocked and port not in active)
engine.AgentPortLease.listen_owner = staticmethod(lambda port: None)
raise SystemExit(engine.main())
"@
    [IO.File]::WriteAllText((Join-Path $path 'scripts\agent_port_lease.py'),$adapter,[Text.UTF8Encoding]::new($false))
    return $path
}

function Invoke-AtsConcurrent([string]$Fixture, [string[]]$Ids) {
    $jobs = @()
    try {
        foreach ($id in $Ids) {
            $jobs += Start-Job -ArgumentList $subject,$PSCommandPath,$Fixture,$id -ScriptBlock {
                param($Source,$Tests,$Fixture,$Id)
                $ErrorActionPreference='Stop'
                . $Source status -Agent fixture
                . $Tests
                Install-AtsMocks $Fixture
                Invoke-AtsAction (New-AtsTestContext $Id $Fixture) start
            }
        }
        $null = $jobs | Wait-Job -Timeout 45
        foreach ($job in $jobs) {
            if ($job.State -ne 'Completed') { throw "concurrent-job-$($job.State)" }
            Receive-Job $job -ErrorAction Stop
        }
    } finally {
        foreach ($job in $jobs) { if ($job.State -eq 'Running') { Stop-Job $job }; Remove-Job $job -Force }
    }
}

if ($MyInvocation.InvocationName -eq '.') { return }
. $subject status -Agent fixture
$script:AtsTestRoot = Join-Path (Split-Path -Parent $PSScriptRoot) ('var\agent-test-server-tests\'+[guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($script:AtsTestRoot)
$results = [Collections.Generic.List[object]]::new()
function Check([string]$Name, [scriptblock]$Body) {
    try { & $Body; $results.Add(@{name=$Name;pass=$true}); Write-Output "PASS $Name" }
    catch { $results.Add(@{name=$Name;pass=$false;reason=$_.Exception.Message;stack=$_.ScriptStackTrace}); Write-Output "FAIL $Name : $($_.Exception.Message)" }
}

try {
    Check 'entrypoint-parses' {
        $tokens=$null; $errors=$null
        [void][Management.Automation.Language.Parser]::ParseFile($subject,[ref]$tokens,[ref]$errors)
        Assert-AtsTest ($errors.Count -eq 0) 'parser-errors'
    }
    Check 'agent-path-and-build-id-separated' {
        $a=New-AtsContext 'AgentA' '' $script:AtsTestRoot; $b=New-AtsContext 'agentb' '' $script:AtsTestRoot
        Assert-AtsTest ($a.Dir -ne $b.Dir -and $a.HostId -ne $b.HostId -and $a.Agent -ceq 'agenta') 'identity-alias'
        Assert-AtsThrows { New-AtsContext '../bad' '' $script:AtsTestRoot } 'invalid-agent'
    }
    Check 'jar-stage-and-split-build-contract' {
        $f=New-AtsFixture; $c=New-AtsTestContext 'stage' $f
        $jar=Join-Path $f 'input.jar'; [IO.File]::WriteAllText($jar,'synthetic')
        $launch=Get-AtsLaunch $c $jar ('ats-'+('a'*32)) 18195 18196
        $args=[IO.File]::ReadAllText($launch.ArgsFile)
        Assert-AtsTest ((Get-FileHash $launch.Jar).Hash -eq (Get-FileHash $jar).Hash) 'stage-bytes-differ'
        Assert-AtsTest ($launch.BuildOutput -eq (Join-Path $f 'build\agent-test-stage')) 'shared-build-output'
        Assert-AtsTest ($launch.BuildArguments -contains '-Pawx.splitBuildOutputs=true' -and
            $launch.BuildArguments -contains '-Pawx.buildHostId=agent-test-stage') 'split-flags-missing'
        Assert-AtsTest ($args -match '--server.port=18195' -and $args -match '--management.server.port=18196' -and
            $args -match '--netty.port=0' -and $args -notmatch '18180') 'port-arguments'
        Assert-AtsTest ($args -match '--management.server.address=127.0.0.1') 'management-address-not-loopback'
        Assert-AtsTest ($args -match '--spring.datasource.url=jdbc:h2:mem:agent_test;' -and
            $args -match '--spring.jpa.hibernate.ddl-auto=create-drop') 'database-isolation-missing'
        $libs=Join-Path $launch.BuildOutput 'libs'; [void][IO.Directory]::CreateDirectory($libs)
        Copy-Item $jar (Join-Path $libs 'app.jar')
        $selected=Get-AtsLaunch $c '' ('ats-'+('c'*32)) 18195 18196
        Assert-AtsTest ($selected.JarSha256 -eq $launch.JarSha256) 'split-jar-not-selected'
        Copy-Item $jar (Join-Path $libs 'ambiguous.jar')
        Assert-AtsThrows {Get-AtsLaunch $c '' ('ats-'+('d'*32)) 18195 18196} 'jar-required'
    }
    Check 'start-status-stop-and-reentry' {
        $f=New-AtsFixture; Install-AtsMocks $f; $c=New-AtsTestContext 'basic' $f
        $start=Invoke-AtsAction $c start; $status=Invoke-AtsAction $c status
        Assert-AtsTest ($start.healthHttp -eq 200 -and $status.identityMatch) 'not-running'
        Assert-AtsTest (@($status.lease).Count -eq 2) 'management-lease-hidden'
        $again=Invoke-AtsAction $c start
        Assert-AtsTest ($again.pid -eq $start.pid) 'duplicate-jvm'
        $stop=Invoke-AtsAction $c stop; $repeat=Invoke-AtsAction $c stop
        Assert-AtsTest ($stop.portFree -and $repeat.leaseReleased) 'stop-not-idempotent'
    }
    Check 'stopped-receipt-reentry-preserves-reused-pid-and-port' {
        $f=New-AtsFixture; Install-AtsMocks $f; $c=New-AtsTestContext 'terminal' $f
        $s=Invoke-AtsAction $c start; $null=Invoke-AtsAction $c stop
        $foreign=Join-Path $f "process-$($s.pid).json"
        [IO.File]::WriteAllText($foreign,(@{id=$s.pid;ticks=([datetime]::UtcNow.Ticks+1000)}|ConvertTo-Json))
        $script:AtsPortOccupied=$true
        $repeat=Invoke-AtsAction $c stop
        Assert-AtsTest ($repeat.ok -and $repeat.reason -eq 'already-stopped' -and (Test-Path $foreign)) 'terminal-stop-touched-new-owner'
    }
    Check 'foreign-port-conflict-skips-port' {
        $f=New-AtsFixture; Install-AtsMocks $f; [IO.File]::WriteAllText((Join-Path $f 'blocked.json'),'[18190]')
        $c=New-AtsTestContext 'collision' $f; $s=Invoke-AtsAction $c start
        Assert-AtsTest ($s.port -eq 18191) 'occupied-port-selected'
        $null=Invoke-AtsAction $c stop
    }
    Check 'exhausted-range-never-spawns' {
        $f=New-AtsFixture; Install-AtsMocks $f
        [IO.File]::WriteAllText((Join-Path $f 'blocked.json'),((18190..18199)|ConvertTo-Json -Compress))
        Assert-AtsThrows { Invoke-AtsAction (New-AtsTestContext 'full' $f) start } 'no-free-port'
        Assert-AtsTest (@(Get-ChildItem $f -Filter 'process-*.json').Count -eq 0) 'jvm-spawned'
    }
    Check 'second-port-acquire-failure-rolls-back-first' {
        $f=New-AtsFixture; Install-AtsMocks $f
        [IO.File]::WriteAllText((Join-Path $f 'blocked.json'),((18191..18199)|ConvertTo-Json -Compress))
        $c=New-AtsTestContext 'one-port-only' $f
        Assert-AtsThrows {Invoke-AtsAction $c start} 'no-free-port'
        $r=Read-AtsReceipt $c; $leases=Invoke-AtsLease $c status $r.session
        Assert-AtsTest ($leases.count -eq 1 -and $leases.leases[0].state -eq 'released' -and
            @(Get-ChildItem $f -Filter 'process-*.json').Count -eq 0) 'partial-acquire-leaked'
    }
    Check 'live-foreign-lease-preserved' {
        $f=New-AtsFixture; Install-AtsMocks $f
        $a=New-AtsTestContext 'owner-a' $f; $b=New-AtsTestContext 'owner-b' $f
        $first=Invoke-AtsAction $a start
        $leasePath=Join-Path $f "var\agent-port-lease\leases\$($first.leaseId).json"
        $before=(Get-FileHash $leasePath).Hash
        $second=Invoke-AtsAction $b start; $null=Invoke-AtsAction $b stop
        Assert-AtsTest ($first.port -ne $second.port -and (Get-FileHash $leasePath).Hash -eq $before) 'foreign-lease-mutated'
        $null=Invoke-AtsAction $a stop
    }
    Check 'expired-reservation-is-reusable' {
        $f=New-AtsFixture; Install-AtsMocks $f; $a=New-AtsTestContext 'expired' $f
        $null=Enter-AtsLock $a | ForEach-Object {$_.Dispose()}
        $reserved=Invoke-AtsLease $a acquire ('ats-'+('b'*32))
        $p=Join-Path $f "var\agent-port-lease\leases\$($reserved.lease.leaseId).json"
        $r=[IO.File]::ReadAllText($p)|ConvertFrom-Json; $r.expiresAt='2000-01-01T00:00:00+00:00'
        [IO.File]::WriteAllText($p,($r|ConvertTo-Json)); $before=(Get-FileHash $p).Hash
        $b=New-AtsTestContext 'new-owner' $f; $s=Invoke-AtsAction $b start
        Assert-AtsTest ($s.port -eq $reserved.lease.port -and (Get-FileHash $p).Hash -eq $before) 'expiry-not-reused-safely'
        $null=Invoke-AtsAction $b stop
    }
    Check 'expired-lease-never-displaces-listening-owner' {
        $f=New-AtsFixture; Install-AtsMocks $f; $a=New-AtsTestContext 'live-expired' $f
        $first=Invoke-AtsAction $a start
        foreach($id in @($first.leaseId,$first.managementLeaseId)) {
            $p=Join-Path $f "var\agent-port-lease\leases\$id.json"
            $r=[IO.File]::ReadAllText($p)|ConvertFrom-Json; $r.expiresAt='2000-01-01T00:00:00+00:00'
            [IO.File]::WriteAllText($p,($r|ConvertTo-Json))
        }
        $b=New-AtsTestContext 'after-expiry' $f; $second=Invoke-AtsAction $b start
        Assert-AtsTest ($second.port -eq 18192 -and $second.managementPort -eq 18193 -and
            (Test-Path (Join-Path $f "process-$($first.pid).json"))) 'live-expired-owner-displaced'
        $null=Invoke-AtsAction $a stop; $null=Invoke-AtsAction $b stop
    }
    Check 'two-agents-concurrent-start' {
        $f=New-AtsFixture; Install-AtsMocks $f
        $servers=@(Invoke-AtsConcurrent $f @('parallel-a','parallel-b'))
        $ports=@($servers[0].port,$servers[0].managementPort,$servers[1].port,$servers[1].managementPort)
        Assert-AtsTest ($servers.Count -eq 2 -and $servers[0].port -ne $servers[1].port -and
            @($ports|Select-Object -Unique).Count -eq 4 -and
            $servers[0].buildOutput -ne $servers[1].buildOutput) 'concurrent-collision'
        foreach($id in @('parallel-a','parallel-b')) { $null=Invoke-AtsAction (New-AtsTestContext $id $f) stop }
    }
    Check 'same-agent-concurrent-start-is-singleton' {
        $f=New-AtsFixture; Install-AtsMocks $f
        $servers=@(Invoke-AtsConcurrent $f @('singleton','singleton'))
        Assert-AtsTest ($servers.Count -eq 2 -and $servers[0].pid -eq $servers[1].pid) 'same-agent-duplicated'
        $null=Invoke-AtsAction (New-AtsTestContext 'singleton' $f) stop
    }
    Check 'pid-start-mismatch-refuses-kill' {
        $f=New-AtsFixture; Install-AtsMocks $f; $c=New-AtsTestContext 'pid-reuse' $f
        $s=Invoke-AtsAction $c start; $r=Read-AtsReceipt $c; $r.processStartTicks++
        Write-AtsReceipt $c $r
        Assert-AtsThrows { Invoke-AtsAction $c stop } 'pid-start-mismatch'
        Assert-AtsTest (Test-Path (Join-Path $f "process-$($s.pid).json")) 'foreign-pid-killed'
        $r.processStartTicks--; Write-AtsReceipt $c $r; $null=Invoke-AtsAction $c stop
    }
    Check 'foreign-lease-refuses-kill' {
        $f=New-AtsFixture; Install-AtsMocks $f; $c=New-AtsTestContext 'lease-owner' $f
        $s=Invoke-AtsAction $c start; $r=Read-AtsReceipt $c; $original=$r.leaseId; $r.leaseId='apl-000000000000'
        Write-AtsReceipt $c $r
        Assert-AtsThrows { Invoke-AtsAction $c stop } 'lease-ownership-mismatch'
        Assert-AtsTest (Test-Path (Join-Path $f "process-$($s.pid).json")) 'process-killed-before-lease-check'
        $r.leaseId=$original; Write-AtsReceipt $c $r; $null=Invoke-AtsAction $c stop
    }
    Check 'receipt-port-18180-is-refused' {
        $f=New-AtsFixture; Install-AtsMocks $f; $c=New-AtsTestContext 'protected' $f
        $null=Invoke-AtsAction $c start; $r=Read-AtsReceipt $c; $original=$r.port; $r.port=18180
        Write-AtsReceipt $c $r
        Assert-AtsThrows { Invoke-AtsAction $c stop } 'receipt-ownership-mismatch'
        $r.port=$original; Write-AtsReceipt $c $r; $null=Invoke-AtsAction $c stop
    }
    Check 'registration-failure-cleans-own-process-and-lease' {
        $f=New-AtsFixture; Install-AtsMocks $f; $script:AtsRegisterFailure=$true
        $c=New-AtsTestContext 'registration' $f
        Assert-AtsThrows { Invoke-AtsAction $c start } 'registration-rejected'
        Assert-AtsTest (@(Get-ChildItem $f -Filter 'process-*.json').Count -eq 0) 'registration-left-process'
        $r=Read-AtsReceipt $c; $lease=Invoke-AtsLease $c status $r.session
        Assert-AtsTest ($lease.leases[0].state -eq 'released') 'registration-left-lease'
    }
    Check 'health-failure-cleans-own-process-and-lease' {
        $f=New-AtsFixture; Install-AtsMocks $f; $script:AtsHealthCode=503
        $c=New-AtsTestContext 'unhealthy' $f
        Assert-AtsThrows { Invoke-AtsAction $c start } 'health-200-not-observed'
        Assert-AtsTest (@(Get-ChildItem $f -Filter 'process-*.json').Count -eq 0) 'health-left-process'
        $r=Read-AtsReceipt $c; $lease=Invoke-AtsLease $c status $r.session
        Assert-AtsTest ($lease.leases[0].state -eq 'released') 'health-left-lease'
    }
    Check '401-stops-without-retry' {
        $f=New-AtsFixture; Install-AtsMocks $f; $script:AtsHealthCode=401
        Assert-AtsThrows { Invoke-AtsAction (New-AtsTestContext 'auth' $f) start } 'blocked-auth-401'
        Assert-AtsTest ($script:AtsHealthCalls -eq 1 -and @(Get-ChildItem $f -Filter 'process-*.json').Count -eq 0) 'auth-retried'
    }
    foreach($code in @(403,429)) {
        Check "$code-stops-without-retry" {
            $f=New-AtsFixture; Install-AtsMocks $f; $script:AtsHealthCode=$code
            Assert-AtsThrows { Invoke-AtsAction (New-AtsTestContext "auth-$code" $f) start } "blocked-auth-$code"
            Assert-AtsTest ($script:AtsHealthCalls -eq 1 -and @(Get-ChildItem $f -Filter 'process-*.json').Count -eq 0) 'auth-retried'
        }
    }
    Check 'missing-jar-releases-reservation' {
        $f=New-AtsFixture; Install-AtsMocks $f; $script:AtsLaunchFailure=$true
        $c=New-AtsTestContext 'missing-jar' $f
        Assert-AtsThrows { Invoke-AtsAction $c start } 'jar-not-found'
        $r=Read-AtsReceipt $c; $lease=Invoke-AtsLease $c status $r.session
        Assert-AtsTest ($lease.leases[0].state -eq 'released') 'reservation-leak'
    }
    Check 'busy-port-after-exit-keeps-reservation' {
        $f=New-AtsFixture; Install-AtsMocks $f; $c=New-AtsTestContext 'busy-after-stop' $f
        $s=Invoke-AtsAction $c start; $script:AtsPortOccupied=$true
        Assert-AtsThrows { Invoke-AtsAction $c stop } 'port-release-unconfirmed'
        $r=Read-AtsReceipt $c; $lease=Invoke-AtsLease $c status $r.session
        Assert-AtsTest ($lease.leases[0].state -eq 'reserved') 'unconfirmed-port-released'
        $script:AtsPortOccupied=$false; $null=Invoke-AtsAction $c stop
    }
    Check 'stop-without-state-is-noop' {
        $f=New-AtsFixture; Install-AtsMocks $f
        $r=Invoke-AtsAction (New-AtsTestContext 'never-started' $f) stop
        Assert-AtsTest ($r.ok -and $r.reason -eq 'no-receipt') 'absent-stop-failed'
    }
} finally {
    $failed=@($results|Where-Object {-not $_.pass}).Count
    $summary=@{passed=$results.Count-$failed;total=$results.Count;failed=$failed;checks=@($results)}
    if ($ResultPath) { [IO.File]::WriteAllText([IO.Path]::GetFullPath($ResultPath),($summary|ConvertTo-Json -Depth 6)) }
    # Test fixtures contain no OS processes; delete only this verified task directory.
    $full=[IO.Path]::GetFullPath($script:AtsTestRoot)
    $allowed=[IO.Path]::GetFullPath((Join-Path (Split-Path -Parent $PSScriptRoot) 'var\agent-test-server-tests'))+'\'
    if ($full.StartsWith($allowed,[StringComparison]::OrdinalIgnoreCase)) {
        Assert-AtsPath $full
        Remove-Item -LiteralPath $full -Recurse -Force
    }
}
Write-Output "TOTAL pass=$($summary.passed) fail=$failed total=$($summary.total)"
if ($failed) { exit 1 }
exit 0
