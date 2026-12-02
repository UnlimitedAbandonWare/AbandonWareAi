# scripts/port_reload/PortWait.ps1
# prl-02 D02 lane: 포트 free/LISTEN 대기 + HTTP health 동기화 프리미티브 (dot-source 전용, PS5.1).
# 계약: docs/agents-rules/PORT-AWARE-RELOAD-CONTRACT.md 3절 시그니처.
# 공통 규칙: 모든 함수는 pscustomobject 반환, 예외를 밖으로 던지지 않고 ok/reason 필드로 보고.
# health 는 StatusCode 만 기록한다(Content 읽기 금지 — PS5.1 Invoke-WebRequest byte[] 함정 회피).

function Test-PortListening {
    # 내부 헬퍼(계약 외): 로컬 TCP LISTEN 존재 여부. IPGlobalProperties 우선, 실패 시 Get-NetTCPConnection 폴백.
    param([Parameter(Mandatory = $true)][int]$Port)
    try {
        $eps = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
        foreach ($ep in $eps) { if ($ep.Port -eq $Port) { return $true } }
        return $false
    } catch {
        try { return ($null -ne (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop)) }
        catch { return $false }
    }
}

function Get-PortOwner {
    # 계약: -Port -> $null | @{port;pid;name;commandLine}
    # 리스너 미존재 시 $null. pid/name/commandLine 은 Win32_Process 에서 조회하며
    # commandLine 접근 거부 시 $null 로 표기(예외 밖으로 던지지 않음).
    param([Parameter(Mandatory = $true)][int]$Port)
    $conn = $null
    try {
        $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -First 1
    } catch { $conn = $null }
    $procId = 0
    if ($null -ne $conn) {
        $procId = [int]$conn.OwningProcess
    } elseif (Test-PortListening -Port $Port) {
        # The TCP CIM provider may be denied in restricted Windows sessions.
        try {
            foreach ($line in (& netstat.exe -ano -p tcp 2>$null)) {
                if ($line -match ('^\s*TCP\s+\S+:' + $Port + '\s+\S+\s+LISTENING\s+(\d+)\s*$')) {
                    $procId = [int]$Matches[1]
                    break
                }
            }
        } catch {}
    }
    if ($procId -le 0) { return $null }
    $name = $null
    $cmd = $null
    try {
        $wp = Get-CimInstance -ClassName Win32_Process -Filter ("ProcessId=" + $procId) -ErrorAction Stop
        if ($wp) {
            $name = $wp.Name
            $cmd = $wp.CommandLine   # 접근 거부/권한 부족 시 CIM 은 $null 반환(예외 아님)
        }
    } catch {
        # CIM 실패 시 이름만이라도 확보, commandLine 은 $null 유지
        try { $name = (Get-Process -Id $procId -ErrorAction Stop).ProcessName } catch { $name = $null }
        if ($procId -eq $PID) { $cmd = [Environment]::CommandLine }
    }
    return [pscustomobject]@{ port = $Port; pid = $procId; name = $name; commandLine = $cmd }
}

function Get-PortLeaseOwnerFromFiles {
    # LeaseDir may be either the lease-file directory or the store root used by
    # agent_port_lease.py --store-dir (whose lease files live under leases/).
    param([Parameter(Mandatory = $true)][int]$Port, [Parameter(Mandatory = $true)][string]$LeaseDir)
    $dirs = @($LeaseDir, (Join-Path $LeaseDir 'leases')) | Select-Object -Unique
    foreach ($dir in $dirs) {
        try {
            $files = @(Get-ChildItem -LiteralPath $dir -Filter 'apl-*.json' -File -ErrorAction Stop | Sort-Object FullName)
        } catch { continue }
        foreach ($file in $files) {
            if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
            try {
                $lease = [IO.File]::ReadAllText($file.FullName) | ConvertFrom-Json -ErrorAction Stop
                if ($lease.port -ne $Port -or [string]::IsNullOrWhiteSpace($lease.owner)) { continue }
                if ($lease.state -ceq 'cleanup_pending') { return [string]$lease.owner }
                if ($lease.state -cnotin @('reserved', 'starting', 'running', 'unhealthy')) { continue }
                $expires = [DateTimeOffset]::MinValue
                # Match the lease manager's reservation semantics for active/unknown expiry.
                if (-not [DateTimeOffset]::TryParse([string]$lease.expiresAt, [ref]$expires) -or
                    $expires -gt [DateTimeOffset]::UtcNow) { return [string]$lease.owner }
            } catch {}
        }
    }
    return $null
}

function Get-PortLeaseOwnerFromCli {
    # Best-effort authoritative lookup through agent_port_lease.py. Every failure
    # mode (missing Python/script, nonzero exit, malformed JSON) collapses to null.
    param([Parameter(Mandatory = $true)][int]$Port)
    try {
        $leaseScript = Join-Path $PSScriptRoot '..\agent_port_lease.py'
        if (-not (Test-Path -LiteralPath $leaseScript -PathType Leaf)) { return $null }
        $pythonCmd = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -eq $pythonCmd -or [string]::IsNullOrWhiteSpace($pythonCmd.Path)) { return $null }
        $root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
        $out = & $pythonCmd.Path -B $leaseScript owner-of --root $root --port $Port --json 2>$null
        if ($LASTEXITCODE -ne 0 -or $null -eq $out) { return $null }
        $payload = ($out -join "`n") | ConvertFrom-Json -ErrorAction Stop
        if (-not $payload.ok) { return $null }
        $owner = $payload.owner
        if ($null -eq $owner) { return $null }
        if ($owner -is [pscustomobject]) {
            if ($owner.PSObject.Properties['owner']) { $owner = $owner.owner }
        } elseif ($owner -is [System.Collections.IDictionary]) {
            if ($owner.Contains('owner')) { $owner = $owner['owner'] }
        }
        if ([string]::IsNullOrWhiteSpace([string]$owner)) { return $null }
        return [string]$owner
    } catch { return $null }
}

function Get-PortLeaseOwner {
    param([Parameter(Mandatory = $true)][int]$Port, [string]$LeaseDir)
    if (-not [string]::IsNullOrWhiteSpace($LeaseDir)) {
        return Get-PortLeaseOwnerFromFiles -Port $Port -LeaseDir $LeaseDir
    }
    $owner = Get-PortLeaseOwnerFromCli -Port $Port
    if ($null -ne $owner) { return $owner }
    $defaultLeaseDir = Join-Path $PSScriptRoot '..\..\var\agent-port-lease\leases'
    return Get-PortLeaseOwnerFromFiles -Port $Port -LeaseDir $defaultLeaseDir
}

function Test-PortForeignLease {
    param(
        [Parameter(Mandatory = $true)][int]$Port,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Owner,
        [string]$LeaseDir
    )
    $leaseOwner = Get-PortLeaseOwner -Port $Port -LeaseDir $LeaseDir
    return ($null -ne $leaseOwner -and $leaseOwner -cne $Owner)
}

function Wait-PortFree {
    # 계약: -> @{ok;waitedMs;owner}. owner = 대기 중 마지막으로 관측된 리스너 소유자(한 번도 못 보면 $null).
    param(
        [Parameter(Mandatory = $true)][int]$Port,
        [Parameter(Mandatory = $true)][double]$TimeoutSec,
        [int]$PollMs = 200
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $lastOwner = $null
    while ($true) {
        if (-not (Test-PortListening -Port $Port)) {
            return [pscustomobject]@{ ok = $true; waitedMs = [int64]$sw.ElapsedMilliseconds; owner = $lastOwner; reason = $null }
        }
        $o = Get-PortOwner -Port $Port
        if ($null -ne $o) { $lastOwner = $o }
        if ($sw.ElapsedMilliseconds -ge ($TimeoutSec * 1000)) {
            return [pscustomobject]@{ ok = $false; waitedMs = [int64]$sw.ElapsedMilliseconds; owner = $lastOwner; reason = 'timeout' }
        }
        Start-Sleep -Milliseconds $PollMs
    }
}

function Wait-PortListen {
    # 계약: -> @{ok;waitedMs;owner}. LISTEN 감지 즉시 owner 채움, 타임아웃 시 owner=$null.
    param(
        [Parameter(Mandatory = $true)][int]$Port,
        [Parameter(Mandatory = $true)][double]$TimeoutSec,
        [int]$PollMs = 200
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        if (Test-PortListening -Port $Port) {
            $o = Get-PortOwner -Port $Port
            return [pscustomobject]@{ ok = $true; waitedMs = [int64]$sw.ElapsedMilliseconds; owner = $o; reason = $null }
        }
        if ($sw.ElapsedMilliseconds -ge ($TimeoutSec * 1000)) {
            return [pscustomobject]@{ ok = $false; waitedMs = [int64]$sw.ElapsedMilliseconds; owner = $null; reason = 'timeout' }
        }
        Start-Sleep -Milliseconds $PollMs
    }
}

function Test-HttpHealth {
    # 계약: -> @{ok;status;ms;error}. StatusCode 만 기록, Content 본문은 읽지 않는다.
    # HTTP 오류 응답(404 등)은 WebException.Response.StatusCode 에서 회수.
    # 전송 계층 실패(연결 거부/타임아웃)는 status=$null + error=WebExceptionStatus 문자열.
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [int]$ExpectStatus = 200,
        [int]$TimeoutSec = 5
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $status = $null
    $err = $null
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Method = 'GET'
        $req.Timeout = ($TimeoutSec * 1000)
        $req.ReadWriteTimeout = ($TimeoutSec * 1000)
        $req.AllowAutoRedirect = $false
        $req.Proxy = $null   # 로컬 루프백 헬스체크에 프록시 개입 차단
        $resp = $req.GetResponse()
        try { $status = [int]$resp.StatusCode } finally { $resp.Close() }
    } catch [System.Net.WebException] {
        $we = $_.Exception
        if ($null -ne $we.Response) {
            try { $status = [int]$we.Response.StatusCode } catch { $status = $null }
            try { $we.Response.Close() } catch {}
        } else {
            $err = [string]$we.Status   # ConnectFailure / Timeout / NameResolutionFailure 등
        }
    } catch {
        $err = $_.Exception.GetType().Name
    }
    $ok = ($null -ne $status -and $status -eq $ExpectStatus)
    return [pscustomobject]@{ ok = $ok; status = $status; ms = [int64]$sw.ElapsedMilliseconds; error = $err }
}

function Get-AwxActuatorBuildId {
    param($Info)
    if ($Info.awx.build.id) { return [string]$Info.awx.build.id }
    if ($Info.awx.'build.id') { return [string]$Info.awx.'build.id' }
    if ($Info.'awx.build.id') { return [string]$Info.'awx.build.id' }
    return [string]$Info.awx.buildId
}

function Get-PortActuatorInfoUrls {
    param([int[]]$Ports, [string[]]$HealthUrls)
    $origins = @(foreach ($url in $HealthUrls) {
        $uri = $null
        if ([Uri]::TryCreate($url, [UriKind]::Absolute, [ref]$uri) -and
            $uri.IsLoopback -and $uri.Scheme -in @('http', 'https') -and -not $uri.UserInfo) {
            $uri.GetLeftPart([UriPartial]::Authority)
        }
    })
    if ($origins.Count -eq 0) {
        $origins = @(foreach ($port in $Ports) { "http://127.0.0.1:$port" })
    }
    foreach ($origin in ($origins | Select-Object -Unique)) { "$origin/actuator/info" }
}

function Get-PortActuatorBuildId {
    param([string]$Url, [int]$TimeoutMs)
    $response = $null
    try {
        $request = [Net.HttpWebRequest]::Create($Url)
        $request.Timeout = $TimeoutMs
        $request.ReadWriteTimeout = $TimeoutMs
        $request.AllowAutoRedirect = $false
        $request.Proxy = $null
        $response = $request.GetResponse()
        if ([int]$response.StatusCode -ne 200) { return $null }
        $reader = [IO.StreamReader]::new($response.GetResponseStream(), [Text.Encoding]::UTF8)
        try {
            $info = $reader.ReadToEnd() | ConvertFrom-Json -ErrorAction Stop
            return Get-AwxActuatorBuildId -Info $info
        } finally { $reader.Dispose() }
    } catch [Net.WebException] {
        $response = $_.Exception.Response
        if ($response -and [int]$response.StatusCode -in @(401, 403, 429)) { return $response.StatusCode }
        return $null
    } catch { return $null }
    finally { if ($response) { $response.Close() } }
}

function Wait-ServiceReady {
    # 계약: -> @{ok;ports=@();health=@();waitedMs}
    # 전체 마감시간 안에 모든 Ports LISTEN + 모든 HealthUrls 기대 상태 도달 시 ok.
    # ports[] = @{port;ok;owner}, health[] = @{url;ok;status;error}
    # -StableMs > 0: ok entries are re-verified every poll and ok is returned only
    # after the all-ready state persists for StableMs (rejects bind-then-die flaps).
    # -MinConsecOk > 0: all-ready 상태가 연속 MinConsecOk 회 폴링 동안 유지되어야 ok
    # (재기동 과도기의 단발 200->404 플랩을 걸러낸다; 0 = 기존 first-ready 동작).
    param(
        [int[]]$Ports = @(),
        [string[]]$HealthUrls = @(),
        [Parameter(Mandatory = $true)][double]$TimeoutSec,
        [int]$PollMs = 200,
        [int]$ExpectStatus = 200,
        [int]$StableMs = 0,
        [int]$MinConsecOk = 0,
        [string]$ExpectedBuildId = ''
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $portMap = @{}
    foreach ($p in $Ports) { $portMap[[int]$p] = [pscustomobject]@{ port = [int]$p; ok = $false; owner = $null } }
    $healthMap = @{}
    foreach ($u in $HealthUrls) { $healthMap[$u] = [pscustomobject]@{ url = $u; ok = $false; status = $null; error = $null } }
    $met = $false
    $stableSince = $null
    $consec = 0
    $readySinceMs = $null
    $reverify = ($StableMs -gt 0) -or ($MinConsecOk -gt 0)
    $stopForAuth = $false
    $infoUrls = @()
    if ($ExpectedBuildId) { $infoUrls = @(Get-PortActuatorInfoUrls -Ports $Ports -HealthUrls $HealthUrls) }
    while ($true) {
        $all = $true
        foreach ($p in $Ports) {
            $e = $portMap[[int]$p]
            if ((-not $e.ok) -or $reverify) {
                if (Test-PortListening -Port ([int]$p)) {
                    if (-not $e.ok) { $e.owner = (Get-PortOwner -Port ([int]$p)) }
                    $e.ok = $true
                } else { $e.ok = $false; $all = $false }
            }
        }
        foreach ($u in $HealthUrls) {
            $h = $healthMap[$u]
            if ((-not $h.ok) -or $reverify) {
                $remain = [int](($TimeoutSec * 1000 - $sw.ElapsedMilliseconds) / 1000)
                if ($remain -lt 1) { $remain = 1 }
                $r = Test-HttpHealth -Url $u -ExpectStatus $ExpectStatus -TimeoutSec $remain
                if ($r.ok) {
                    $h.ok = $true; $h.status = $r.status; $h.error = $null
                } else {
                    $h.ok = $false; $all = $false; $h.status = $r.status; $h.error = $r.error
                }
            }
        }
        if ($all -and $ExpectedBuildId) {
            $all = $infoUrls.Count -gt 0
            $observed = $null
            foreach ($url in $infoUrls) {
                $remainMs = [int][Math]::Max(1, $TimeoutSec * 1000 - $sw.ElapsedMilliseconds)
                $observed = Get-PortActuatorBuildId -Url $url -TimeoutMs $remainMs
                if ($observed -is [Net.HttpStatusCode]) { $stopForAuth = $true; break }
                if ($observed -cne $ExpectedBuildId) { $all = $false; break }
            }
            if ($stopForAuth) { break }
        }
        if ($all) {
            if ($null -eq $readySinceMs) { $readySinceMs = [int64]$sw.ElapsedMilliseconds }
            $consec++
            if ($null -eq $stableSince) { $stableSince = $sw.ElapsedMilliseconds }
            $stableMet = ($StableMs -le 0) -or (($sw.ElapsedMilliseconds - $stableSince) -ge $StableMs)
            $consecMet = ($MinConsecOk -le 0) -or ($consec -ge $MinConsecOk)
            if ($stableMet -and $consecMet) { $met = $true; break }
        } else { $stableSince = $null; $consec = 0 }
        if ($sw.ElapsedMilliseconds -ge ($TimeoutSec * 1000)) { break }
        Start-Sleep -Milliseconds $PollMs
    }
    $portsArr = @(); foreach ($p in $Ports) { $portsArr += $portMap[[int]$p] }
    $healthArr = @(); foreach ($u in $HealthUrls) { $healthArr += $healthMap[$u] }
    return [pscustomobject]@{ ok = $met; ports = $portsArr; health = $healthArr; waitedMs = [int64]$sw.ElapsedMilliseconds; consecutiveOk = $consec; readySinceMs = $readySinceMs }
}
