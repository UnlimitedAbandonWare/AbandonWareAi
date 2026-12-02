# scripts/port_reload/tests/port_wait_tests.ps1
# prl-02 D02 lane: PortWait.ps1 단위 테스트.
# 임시 포트 25000-25999 + mock 리스너/HTTP 만 사용. 실서버 무접촉.
# 실행: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\port_reload\tests\port_wait_tests.ps1
# exit 0 = 전부 PASS, exit 1 = 1개 이상 FAIL.
$ErrorActionPreference = 'Stop'
$script:Pass = 0
$script:Fail = 0
$script:FailedIds = @()
$script:L = @{}          # port -> TcpListener (이 프로세스 소유)
$script:HttpWorkers = @()
$job5 = $null

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$impl = Join-Path $here '..\PortWait.ps1'
try { . $impl } catch { Write-Host ("DOT-SOURCE FAIL: {0}" -f $_.Exception.Message) }

function T {
    param([string]$Id, [string]$Name, [scriptblock]$Body)
    try {
        & $Body
        $script:Pass++
        Write-Host ("PASS {0} {1}" -f $Id, $Name)
    } catch {
        $script:Fail++
        $script:FailedIds += $Id
        Write-Host ("FAIL {0} {1} :: {2}" -f $Id, $Name, $_.Exception.Message)
    }
}
function Assert-True { param($Cond, [string]$Msg) if (-not $Cond) { throw $Msg } }
function Assert-Null { param($V, [string]$Msg) if ($null -ne $V) { throw ($Msg + " (value=$V)") } }
function Assert-Eq {
    param($A, $B, [string]$Msg)
    if ($A -ne $B) { throw ("{0} (expected={1} actual={2})" -f $Msg, $B, $A) }
}

# --- 구현과 무관한 원시 헬퍼(설정/부트스트랩 전용): 잘못된 impl 이 준비 단계를 오염시키지 않도록 분리 ---
function Assert-RawFree {
    param([int]$Port)
    $listeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    if ($Port -in $listeners.Port) { throw "port $Port unexpectedly LISTEN" }
}
function Start-HttpJob {
    param([int]$Port, [int]$Code)
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
    $listener.Start()
    $script:L[$Port] = $listener
    $worker = [PowerShell]::Create()
    [void]$worker.AddScript({
        param($listener, $code)
        $reason = 'OK'
        if ($code -eq 404) { $reason = 'Not Found' }
        while ($true) {
            $client = $null
            try {
                # Stop() in the owning process interrupts this accept.
                $client = $listener.AcceptTcpClient()
                $stream = $client.GetStream()
                $stream.ReadTimeout = 500
                $stream.WriteTimeout = 500
                $reader = [IO.StreamReader]::new($stream)
                $request = $reader.ReadLine()
                while ($reader.ReadLine()) {}
                $body = if ($request -match '^GET /actuator/info ') { '{"awx":{"build":{"id":"test-build"},"buildId":"test-build"}}' } else { 'x' }
                $response = "HTTP/1.1 $code $reason`r`nContent-Length: $($body.Length)`r`nConnection: close`r`n`r`n$body"
                $bytes = [Text.Encoding]::ASCII.GetBytes($response)
                $stream.Write($bytes, 0, $bytes.Length)
            } catch {
                if ($null -eq $client) { break }
            } finally {
                if ($client) { $client.Dispose() }
            }
        }
    }).AddArgument($listener).AddArgument($Code)
    $script:HttpWorkers += [pscustomobject]@{ worker = $worker; async = $worker.BeginInvoke() }
}

try {
    # ---------- 준비: 이 프로세스 소유 리스너 25002 ----------
    Assert-RawFree -Port 25001
    Assert-RawFree -Port 25002
    Assert-RawFree -Port 25005
    Assert-RawFree -Port 25020
    $l2 = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 25002)
    $l2.Start()
    $script:L[25002] = $l2

    # ---------- 준비: HTTP mock 25010(200), 25011(404) ----------
    Start-HttpJob -Port 25010 -Code 200
    Start-HttpJob -Port 25011 -Code 404

    # ---------- D1: Get-PortOwner ----------
    T 'T01' 'Get-PortOwner on free port returns null' {
        Assert-Null (Get-PortOwner -Port 25001) 'expected null'
    }
    T 'T02' 'Get-PortOwner own listener: pid/name/commandLine' {
        $o = Get-PortOwner -Port 25002
        Assert-True ($null -ne $o) 'owner null'
        Assert-Eq $o.pid $PID 'pid mismatch'
        Assert-True (-not [string]::IsNullOrEmpty($o.name)) 'name empty'
        Assert-True ($null -ne $o.commandLine) 'commandLine should be readable for own process'
    }

    # ---------- D2: Wait-PortListen free->listen 전이 ----------
    $job5 = Start-Job -Name 'pwtest-l25005' -ScriptBlock {
        $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 25005)
        try {
            $listener.Start()
            Start-Sleep -Milliseconds 3500
        } finally { $listener.Stop() }
    }
    T 'T03' 'Wait-PortListen detects free->listen transition (job binds late)' {
        $r = Wait-PortListen -Port 25005 -TimeoutSec 5
        Assert-True $r.ok 'not listening within timeout'
        Assert-True ($null -ne $r.owner) 'owner should be captured when listening'
    }
    T 'T04' 'Get-PortOwner foreign process: pid differs, name populated' {
        $o = Get-PortOwner -Port 25005
        Assert-True ($null -ne $o) 'owner null'
        Assert-True ($o.pid -ne $PID) 'pid should differ from test process'
        Assert-True (-not [string]::IsNullOrEmpty($o.name)) 'name empty'
    }
    # ---------- D2: Wait-PortFree listen->free 전이 ----------
    T 'T05' 'Wait-PortFree detects listen->free transition (job exits)' {
        $r = Wait-PortFree -Port 25005 -TimeoutSec 5
        Assert-True $r.ok 'still listening'
        Assert-True ($null -ne $r.owner) 'last owner should be recorded'
    }

    T 'T06' 'Wait-PortFree immediate ok on free port' {
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $r = Wait-PortFree -Port 25001 -TimeoutSec 3
        Assert-True $r.ok 'not ok'
        Assert-True ($r.waitedMs -lt 3000) 'waitedMs too large'
    }
    T 'T07' 'Wait-PortFree timeout on persistent listener' {
        $r = Wait-PortFree -Port 25002 -TimeoutSec 1
        Assert-True (-not $r.ok) 'should time out'
        Assert-True ($r.waitedMs -ge 900) 'returned before deadline'
        Assert-True ($null -ne $r.owner -and $r.owner.pid -eq $PID) 'owner should be our listener'
    }
    T 'T08' 'Wait-PortListen immediate ok on own listener' {
        $r = Wait-PortListen -Port 25002 -TimeoutSec 3
        Assert-True $r.ok 'not ok'
        Assert-True ($null -ne $r.owner -and $r.owner.pid -eq $PID) 'owner pid mismatch'
    }
    T 'T09' 'Wait-PortListen timeout on never-listening port' {
        $r = Wait-PortListen -Port 25001 -TimeoutSec 1
        Assert-True (-not $r.ok) 'should time out'
        Assert-True ($r.waitedMs -ge 900) 'returned before deadline'
        Assert-Null $r.owner 'owner should be null on timeout'
    }

    # ---------- D2: Test-HttpHealth ----------
    T 'T10' 'Test-HttpHealth 200 -> ok, status=200' {
        $r = Test-HttpHealth -Url 'http://127.0.0.1:25010/' -ExpectStatus 200
        Assert-True $r.ok 'not ok'
        Assert-Eq $r.status 200 'status'
    }
    T 'T11' 'Test-HttpHealth 404 -> ok=false, status=404' {
        $r = Test-HttpHealth -Url 'http://127.0.0.1:25011/' -ExpectStatus 200
        Assert-True (-not $r.ok) 'should not be ok'
        Assert-Eq $r.status 404 'status should be recovered from error response'
    }
    T 'T12' 'Test-HttpHealth connection refused -> status null, error set' {
        $r = Test-HttpHealth -Url 'http://127.0.0.1:25001/' -ExpectStatus 200 -TimeoutSec 5
        Assert-True (-not $r.ok) 'should not be ok'
        Assert-Null $r.status 'status should be null on transport failure'
        Assert-True (-not [string]::IsNullOrEmpty($r.error)) 'error should be set'
    }

    # ---------- D2: Wait-ServiceReady ----------
    T 'T13' 'Wait-ServiceReady all satisfied (port + health)' {
        $r = Wait-ServiceReady -Ports @(25002) -HealthUrls @('http://127.0.0.1:25010/') -TimeoutSec 10
        Assert-True $r.ok 'not ok'
        Assert-True ($r.ports[0].ok) 'port entry not ok'
        Assert-True ($r.health[0].ok -and $r.health[0].status -eq 200) 'health entry not ok'
    }
    T 'T14' 'Wait-ServiceReady timeout when nothing ready' {
        $r = Wait-ServiceReady -Ports @(25020) -HealthUrls @('http://127.0.0.1:25021/') -TimeoutSec 2
        Assert-True (-not $r.ok) 'should not be ok'
        Assert-True (-not $r.ports[0].ok) 'port entry should be not ok'
        Assert-True (-not $r.health[0].ok) 'health entry should be not ok'
        Assert-True ($r.waitedMs -ge 1500) 'returned before deadline'
    }
    T 'T15' 'active lease resolves owner and distinguishes foreign owner' {
        $leaseDir = Join-Path ([IO.Path]::GetTempPath()) ('port-wait-' + [Guid]::NewGuid().ToString('N'))
        [void][IO.Directory]::CreateDirectory($leaseDir)
        $leaseFile = Join-Path $leaseDir 'apl-test.json'
        try {
            $lease = @{port=25002; owner='lane-a'; state='running'; expiresAt=[DateTimeOffset]::UtcNow.AddMinutes(5).ToString('o')}
            [IO.File]::WriteAllText($leaseFile, ($lease | ConvertTo-Json -Compress))
            Assert-Eq (Get-PortLeaseOwner -Port 25002 -LeaseDir $leaseDir) 'lane-a' 'lease owner'
            Assert-True (Test-PortForeignLease -Port 25002 -Owner 'lane-b' -LeaseDir $leaseDir) 'foreign lease not detected'
            Assert-True (-not (Test-PortForeignLease -Port 25002 -Owner 'lane-a' -LeaseDir $leaseDir)) 'own lease treated as foreign'
            $lease.expiresAt = [DateTimeOffset]::UtcNow.AddMinutes(-5).ToString('o')
            [IO.File]::WriteAllText($leaseFile, ($lease | ConvertTo-Json -Compress))
            Assert-Null (Get-PortLeaseOwner -Port 25002 -LeaseDir $leaseDir) 'expired lease counted'
            $lease.state = 'cleanup_pending'
            [IO.File]::WriteAllText($leaseFile, ($lease | ConvertTo-Json -Compress))
            Assert-Eq (Get-PortLeaseOwner -Port 25002 -LeaseDir $leaseDir) 'lane-a' 'unresolved cleanup must retain ownership'
            [IO.File]::WriteAllText($leaseFile, '{')
            Assert-Null (Get-PortLeaseOwner -Port 25002 -LeaseDir $leaseDir) 'malformed lease must fail soft'
            $lease.state = 'RUNNING'
            $lease.expiresAt = [DateTimeOffset]::UtcNow.AddMinutes(5).ToString('o')
            [IO.File]::WriteAllText($leaseFile, ($lease | ConvertTo-Json -Compress))
            Assert-Null (Get-PortLeaseOwner -Port 25002 -LeaseDir $leaseDir) 'case-mismatched state must not count'
            [IO.File]::Delete($leaseFile)
            $nestedDir = Join-Path $leaseDir 'leases'
            [void][IO.Directory]::CreateDirectory($nestedDir)
            $nestedFile = Join-Path $nestedDir 'apl-test.json'
            $lease.owner = 'lane-store-root'
            $lease.state = 'running'
            $lease.expiresAt = [DateTimeOffset]::UtcNow.AddMinutes(5).ToString('o')
            [IO.File]::WriteAllText($nestedFile, ($lease | ConvertTo-Json -Compress))
            Assert-Eq (Get-PortLeaseOwner -Port 25002 -LeaseDir $leaseDir) 'lane-store-root' 'store-root lease layout not read'
            Assert-True (-not (Test-PortForeignLease -Port 25002 -Owner 'lane-store-root' -LeaseDir $leaseDir)) 'store-root owner treated as foreign'
        } finally {
            if ([IO.Directory]::Exists($leaseDir)) { [IO.Directory]::Delete($leaseDir, $true) }
        }
    }
    T 'T16' 'matching loopback build id allows readiness' {
        $r = Wait-ServiceReady -HealthUrls 'http://127.0.0.1:25010/' -TimeoutSec 1 -ExpectedBuildId 'test-build'
        Assert-True $r.ok 'matching build not ready'
    }
    T 'T17' 'mismatching loopback build id blocks readiness' {
        $r = Wait-ServiceReady -HealthUrls 'http://127.0.0.1:25010/' -TimeoutSec 0.4 -ExpectedBuildId 'different'
        Assert-True (-not $r.ok) 'unexpected build accepted'
    }
    T 'T18' 'port-only readiness checks actuator build id' {
        $r = Wait-ServiceReady -Ports 25010 -TimeoutSec 1 -ExpectedBuildId 'test-build'
        Assert-True $r.ok 'matching build on port not ready'
    }
} finally {
    foreach ($k in @($script:L.Keys)) { try { $script:L[$k].Stop() } catch {} }
    foreach ($entry in $script:HttpWorkers) {
        if (-not $entry.async.AsyncWaitHandle.WaitOne(1000)) { throw 'HTTP worker did not exit after listener stop' }
        try { [void]$entry.worker.EndInvoke($entry.async) } finally { $entry.worker.Dispose() }
    }
    if ($job5) {
        if (-not (Wait-Job -Job $job5 -Timeout 5)) { throw 'TCP job did not exit' }
        Remove-Job -Job $job5
    }
}

Write-Host ("RESULT: pass={0} fail={1} ids={2}" -f $script:Pass, $script:Fail, ($script:FailedIds -join ','))
if ($script:Fail -eq 0 -and $script:Pass -eq 18) { exit 0 } else { exit 1 }
