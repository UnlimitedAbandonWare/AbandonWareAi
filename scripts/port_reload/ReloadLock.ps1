# ReloadLock.ps1 - reload guard + mutex lock + debounced pending queue (prl-05 lane,
# PORT-AWARE-RELOAD-CONTRACT section 3). PowerShell 5.1, dot-source.
# All functions return pscustomobject; ok/allowed + reason fields instead of exceptions.
#
# Guards (Test-ReloadAllowed) mirror existing launcher/DevWatch semantics, read-only:
#   live-test-window-active    var\live-test\active.json (untilKst; fail-closed 24h, start_rag_stack.ps1:1058)
#   wear-runtime-protected     wear runtime cmdline (meta-display-wear / -Wear, start_rag_stack.ps1 role=wear)
#   launcher-already-running   var\rag-launcher\mutex-owner.json live launcherPid, else cmdline start_rag_stack
#   devwatch-active            process cmdline dev_reload_watch, else watch.state.json live pid
#   elevated-cap-30min         grokbot-tools\reload\state\last-reload.json startedAtIso <30min (Elevated only)
#   lock-busy                  var\port-reload\reload.lock.json held by live other owner
# Lock: atomic CreateNew on var\port-reload\reload.lock.json (pid + StartTime + lease; dead/reused/expired -> stale reclaim).
# Queue: var\port-reload\pending\*.json merged by Get-DebouncedBatch only after DebounceSec quiet; consumed -> consumed\<batchId>\.

$script:RLDefaultVarRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..')) + '\var'
$script:RLElevatedLastReload = 'C:\Users\nninn\grokbot-tools\reload\state\last-reload.json'

function script:Get-RLProp($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    if ($obj -is [System.Collections.IDictionary]) {
        if ($obj.Contains($name)) { return $obj[$name] }
        return $null
    }
    $p = $obj.PSObject.Properties[$name]
    if ($null -ne $p) { return $p.Value }
    return $null
}

function script:Resolve-RLStateDir([string]$StateDir) {
    if ($StateDir) { return $StateDir }
    return $script:RLDefaultVarRoot
}
function script:Get-RLLockPath([string]$StateDir)    { Join-Path (Resolve-RLStateDir $StateDir) 'port-reload\reload.lock.json' }
function script:Get-RLPendingDir([string]$StateDir) { Join-Path (Resolve-RLStateDir $StateDir) 'port-reload\pending' }
function script:Get-RLConsumedDir([string]$StateDir){ Join-Path (Resolve-RLStateDir $StateDir) 'port-reload\consumed' }

function script:Read-RLJson([string]$Path) {
    try { return (Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { return $null }
}
function script:Write-RLJson([string]$Path, $Obj) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Obj | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding($false)))
}
function script:Get-RLProcessList($Scan) {
    if ($Scan) { return @(& $Scan) }
    return @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
             ForEach-Object { [pscustomobject]@{ ProcessId=[int]$_.ProcessId; CommandLine=[string]$_.CommandLine } })
}
function script:Test-RLProcAlive($Procs, [int]$ProcId) {
    return (@($Procs | Where-Object { $_.ProcessId -eq $ProcId }).Count -gt 0)
}
function script:Test-RLCmdMatch($Procs, [string]$Pattern) {
    return (@($Procs | Where-Object { [string]$_.CommandLine -match $Pattern }).Count -gt 0)
}

# live-test marker: same semantics as Test-RagLiveTestWindow (start_rag_stack.ps1:1058-1076)
function script:Test-RLLiveTestActive([string]$MarkerPath) {
    if (-not (Test-Path -LiteralPath $MarkerPath -PathType Leaf)) { return $false }
    try {
        $data = Read-RLJson $MarkerPath
        $untilText = [string](Get-RLProp $data 'untilKst')
        if ([string]::IsNullOrWhiteSpace($untilText)) { throw 'no-until' }
        $until = [datetimeoffset]::Parse($untilText)
        return ([datetimeoffset]::Now -lt $until)
    } catch {
        try { return ((Get-Item -LiteralPath $MarkerPath).LastWriteTime -gt (Get-Date).AddHours(-24)) } catch { return $false }
    }
}

# lock record: live = pid running AND pidStartTime matches AND lease not expired
function script:Get-RLLockState([string]$LockPath) {
    if (-not (Test-Path -LiteralPath $LockPath -PathType Leaf)) {
        return [pscustomobject]@{ present=$false; live=$false; stale=$false; record=$null; retryAfterSec=0 }
    }
    $lk = Read-RLJson $LockPath
    if ($null -eq $lk) {
        # corrupt lock file: treat as stale only if old enough to not be a concurrent write
        $fresh = ((Get-Item -LiteralPath $LockPath).LastWriteTime -gt (Get-Date).AddSeconds(-10))
        return [pscustomobject]@{ present=$true; live=$fresh; stale=(-not $fresh); record=$null; retryAfterSec=10 }
    }
    $procId = 0; try { $procId = [int](Get-RLProp $lk 'pid') } catch { $procId = 0 }
    $live = $false
    if ($procId -gt 0) {
        $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
        if ($null -ne $proc) {
            $recorded = [string](Get-RLProp $lk 'pidStartTime')
            if ([string]::IsNullOrWhiteSpace($recorded)) { $live = $true }
            else {
                try { $live = [Math]::Abs(($proc.StartTime - [datetime]::Parse($recorded)).TotalSeconds) -lt 5 }
                catch { $live = $true }   # unparseable recorded time: fail toward 'live' (safe)
            }
        }
    }
    $retryAfterSec = 30
    if ($live) {
        $expText = [string](Get-RLProp $lk 'expiresAtIso')
        if (-not [string]::IsNullOrWhiteSpace($expText)) {
            try {
                $exp = [datetime]::Parse($expText)
                if ((Get-Date) -gt $exp) { $live = $false }
                else { $retryAfterSec = [Math]::Max(1, [int]($exp - (Get-Date)).TotalSeconds) }
            } catch { }
        }
    }
    return [pscustomobject]@{ present=$true; live=$live; stale=(-not $live); record=$lk; retryAfterSec=$retryAfterSec }
}

function Test-ReloadAllowed {
    param(
        [Parameter(Mandatory=$true)][string]$ServiceId,
        [bool]$Elevated = $false,
        [string]$StateDir,
        [string]$LiveTestPath,
        [string]$LastReloadPath,
        [string]$LauncherOwnerPath,
        [scriptblock]$ProcessScan,
        [int]$ElevatedCapMinutes = 30
    )
    $sd = Resolve-RLStateDir $StateDir
    if (-not $LiveTestPath)       { $LiveTestPath = Join-Path $sd 'live-test\active.json' }
    if (-not $LastReloadPath)     { $LastReloadPath = $script:RLElevatedLastReload }
    if (-not $LauncherOwnerPath)  { $LauncherOwnerPath = Join-Path $sd 'rag-launcher\mutex-owner.json' }

    $deny = { param([string]$r, [int]$retry)
        return [pscustomobject]@{ allowed=$false; reason=$r; retryAfterSec=$retry; serviceId=$ServiceId }
    }

    if (Test-RLLiveTestActive $LiveTestPath) { return (& $deny 'live-test-window-active' 60) }

    $procs = Get-RLProcessList $ProcessScan

    if (Test-RLCmdMatch $procs '(?i)meta-display-wear|start_rag_stack[^\r\n]*\s-wear(\s|$)') {
        return (& $deny 'wear-runtime-protected' 300)
    }

    $launcherBusy = $false
    if (Test-Path -LiteralPath $LauncherOwnerPath -PathType Leaf) {
        $mo = Read-RLJson $LauncherOwnerPath
        $lpid = 0; try { $lpid = [int](Get-RLProp $mo 'launcherPid') } catch { $lpid = 0 }
        if ($lpid -gt 0 -and (Test-RLProcAlive $procs $lpid)) { $launcherBusy = $true }
    }
    if (-not $launcherBusy -and (Test-RLCmdMatch $procs '(?i)start_rag_stack\.ps1')) { $launcherBusy = $true }
    if ($launcherBusy) { return (& $deny 'launcher-already-running' 60) }

    $watchBusy = $false
    $wantDevWatch  = ($ServiceId -eq 'spring-dev')
    $wantMainWatch = ($ServiceId -eq 'meta-display-spring')
    $mainStatePid = 0
    $mainStateFile = Join-Path $sd 'dev-reload\watch.state.json'
    if (Test-Path -LiteralPath $mainStateFile -PathType Leaf) {
        $mws = Read-RLJson $mainStateFile
        if ([string](Get-RLProp $mws 'status') -ne 'stopped' -and
            ([string](Get-RLProp $mws 'target') -eq 'main' -or [int](Get-RLProp $mws 'port') -eq 18180)) {
            try { $mainStatePid = [int](Get-RLProp $mws 'pid') } catch { $mainStatePid = 0 }
        }
    }
    foreach ($wp in @($procs | Where-Object { [string]$_.CommandLine -match '(?i)\b(powershell|pwsh)(\.exe)?\b[^\r\n]*\bdev_reload_watch(\.ps1)?(?![A-Za-z0-9_-])' })) {
        $wcmd = [string]$wp.CommandLine
        $isMainCmd = ($wcmd -match '(?i)(-MetaDisplay\b|-Target\s+[''"]?main\b|-Port\s+1818[012]\b)') -or ([int]$wp.ProcessId -eq $mainStatePid -and $mainStatePid -gt 0)
        if ($isMainCmd) {
            if (-not $wantDevWatch) { $watchBusy = $true; break }
            continue
        }
        # Default unflagged dev_reload_watch.ps1 (or explicit -Target dev / -Port 18190) owns dev 18190 only.
        if (-not $wantMainWatch) { $watchBusy = $true; break }
    }
    if (-not $watchBusy) {
        $stateFiles = @(
            (Join-Path $sd 'dev-reload\watch.dev.state.json'),
            (Join-Path $sd 'dev-reload\watch.state.json')
        )
        foreach ($wsPath in $stateFiles) {
            if (-not (Test-Path -LiteralPath $wsPath -PathType Leaf)) { continue }
            $ws = Read-RLJson $wsPath
            $wpid = 0; try { $wpid = [int](Get-RLProp $ws 'pid') } catch { $wpid = 0 }
            $wst = [string](Get-RLProp $ws 'status')
            if ($wpid -le 0 -or $wst -eq 'stopped' -or -not (Test-RLProcAlive $procs $wpid)) { continue }
            $wTarget = [string](Get-RLProp $ws 'target')
            $wPort   = 0; try { $wPort = [int](Get-RLProp $ws 'port') } catch { $wPort = 0 }
            if ($wTarget -eq 'dev' -or $wPort -eq 18190) {
                if (-not $wantMainWatch) { $watchBusy = $true; break }
                continue
            }
            if ($wTarget -eq 'main' -or $wPort -eq 18180) {
                if (-not $wantDevWatch) { $watchBusy = $true; break }
                continue
            }
            $watchBusy = $true; break
        }
    }
    if ($watchBusy) { return (& $deny 'devwatch-active' 60) }

    if ($Elevated -and (Test-Path -LiteralPath $LastReloadPath -PathType Leaf)) {
        $last = Read-RLJson $LastReloadPath
        $iso = [string](Get-RLProp $last 'startedAtIso')
        if (-not [string]::IsNullOrWhiteSpace($iso)) {
            try {
                $started = [datetime]::Parse($iso)
                $age = (Get-Date) - $started
                if ($age.TotalMinutes -lt $ElevatedCapMinutes) {
                    $remain = ($started.AddMinutes($ElevatedCapMinutes) - (Get-Date)).TotalSeconds
                    return (& $deny 'elevated-cap-30min' ([int][Math]::Max(1, [Math]::Ceiling($remain))))
                }
            } catch { }
        }
    }

    $ls = Get-RLLockState (Get-RLLockPath $sd)
    if ($ls.live) { return (& $deny 'lock-busy' $ls.retryAfterSec) }

    return [pscustomobject]@{ allowed=$true; reason='ok'; retryAfterSec=0; serviceId=$ServiceId }
}

function Enter-ReloadLock {
    param(
        [Parameter(Mandatory=$true)][string]$Owner,
        [string]$Reason = '',
        [int]$TimeoutSec = 120,
        [int]$LeaseSec = 600,
        [int]$PollMs = 250,
        [int]$MaxPollMs = 4000,
        [double]$BackoffFactor = 1.6,
        [double]$JitterFrac = 0.25,
        [string]$StateDir
    )
    $lockPath = Get-RLLockPath (Resolve-RLStateDir $StateDir)
    $dir = Split-Path -Parent $lockPath
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $waitMs = [double]$PollMs

    while ($true) {
        $ls = Get-RLLockState $lockPath
        if ($ls.present -and $ls.stale) {
            try { Remove-Item -LiteralPath $lockPath -Force -ErrorAction Stop } catch { }
            $ls = Get-RLLockState $lockPath
        }
        if (-not $ls.present) {
            $now = Get-Date
            $startText = ''
            try { $startText = (Get-Process -Id $PID).StartTime.ToString('o') } catch { }
            $record = [ordered]@{
                schema='awx.reload-lock.v1'; owner=$Owner; reason=$Reason; pid=$PID
                pidStartTime=$startText; acquiredAtIso=$now.ToString('o')
                expiresAtIso=$now.AddSeconds($LeaseSec).ToString('o')
            }
            $json = $record | ConvertTo-Json -Depth 8
            $fs = $null
            try {
                $fs = [System.IO.File]::Open($lockPath, [System.IO.FileMode]::CreateNew,
                                             [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
                $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($json)
                $fs.Write($bytes, 0, $bytes.Length)
                $fs.Flush()
                $fs.Dispose(); $fs = $null
                return [pscustomobject]@{ ok=$true; reason='ok'; lockPath=$lockPath; owner=$Owner; retryAfterSec=0 }
            } catch [System.IO.IOException] {
                # lost the CreateNew race -> another holder appeared; fall through to wait loop
            } catch {
                return [pscustomobject]@{ ok=$false; reason="lock-write-error:$($_.Exception.Message)"; lockPath=$lockPath; owner=$Owner; retryAfterSec=1 }
            } finally {
                if ($null -ne $fs) { try { $fs.Dispose() } catch { } }
            }
        }
        $remainMs = ($deadline - (Get-Date)).TotalMilliseconds
        if ($remainMs -le 0) {
            $ra = 30; if ($null -ne $ls -and $ls.retryAfterSec -gt 0) { $ra = $ls.retryAfterSec }
            return [pscustomobject]@{ ok=$false; reason='lock-busy'; lockPath=$lockPath; owner=$Owner; retryAfterSec=$ra }
        }
        # 경합 시 지수 백오프+지터로 재시도 간격을 점증(상한 MaxPollMs, 마감시간 초과 금지)
        $jitter = 1.0 + ((Get-Random -Minimum -1000 -Maximum 1001) / 1000.0) * $JitterFrac
        $sleepMs = [int][Math]::Min($MaxPollMs, [Math]::Max(25.0, $waitMs * $jitter))
        $sleepMs = [int][Math]::Min($sleepMs, [Math]::Max(0.0, $remainMs))
        Start-Sleep -Milliseconds $sleepMs
        $waitMs = [Math]::Min($MaxPollMs, $waitMs * $BackoffFactor)
    }
}

function Exit-ReloadLock {
    param(
        [Parameter(Mandatory=$true)][string]$Owner,
        [string]$StateDir
    )
    $lockPath = Get-RLLockPath (Resolve-RLStateDir $StateDir)
    if (-not (Test-Path -LiteralPath $lockPath -PathType Leaf)) {
        return [pscustomobject]@{ ok=$true; reason='no-lock'; lockPath=$lockPath }
    }
    $lk = Read-RLJson $lockPath
    $lockOwner = [string](Get-RLProp $lk 'owner')
    if ($lockOwner -ne $Owner) {
        return [pscustomobject]@{ ok=$false; reason='owner-mismatch'; lockPath=$lockPath; heldBy=$lockOwner }
    }
    try { Remove-Item -LiteralPath $lockPath -Force -ErrorAction Stop } catch { }
    if (Test-Path -LiteralPath $lockPath -PathType Leaf) {
        # removal failed: reporting 'released' here would hide a lock that keeps blocking peers
        return [pscustomobject]@{ ok=$false; reason='release-failed'; lockPath=$lockPath }
    }
    return [pscustomobject]@{ ok=$true; reason='released'; lockPath=$lockPath }
}

function Test-ReloadActive {
    # 릴로드 활성 감지 인터페이스(읽기 전용): 재기동 과도기에 디스패처/코덱스가
    # 헬스 프로브 404 노이즈를 억제할 수 있도록 락+대기열 상태를 한 번에 보고한다.
    # -> @{active;state('idle'|'locked'|'pending'|'locked+pending');pending;lockOwner;lockPath;retryAfterSec}
    param([string]$StateDir)
    $sd = Resolve-RLStateDir $StateDir
    $lockPath = Get-RLLockPath $sd
    $ls = Get-RLLockState $lockPath
    $pending = 0
    $pdir = Get-RLPendingDir $sd
    if (Test-Path -LiteralPath $pdir) {
        $pending = @(Get-ChildItem -LiteralPath $pdir -File -Filter '*.json' -ErrorAction SilentlyContinue).Count
    }
    $state = 'idle'
    if ($ls.live -and $pending -gt 0) { $state = 'locked+pending' }
    elseif ($ls.live) { $state = 'locked' }
    elseif ($pending -gt 0) { $state = 'pending' }
    $owner = $null
    if ($ls.present -and $null -ne $ls.record) { $owner = [string](Get-RLProp $ls.record 'owner') }
    return [pscustomobject]@{
        active = ($state -ne 'idle')
        state = $state
        pending = $pending
        lockOwner = $owner
        lockPath = $lockPath
        retryAfterSec = $ls.retryAfterSec
    }
}

function Add-ReloadRequest {
    param(
        [Parameter(Mandatory=$true)][string]$Owner,
        [string[]]$Paths = @(),
        [string]$Note = '',
        [string]$StateDir
    )
    $pdir = Get-RLPendingDir (Resolve-RLStateDir $StateDir)
    if (-not (Test-Path $pdir)) { New-Item -ItemType Directory -Force -Path $pdir | Out-Null }
    $safe = ($Owner -replace '[^\w-]', '_')
    $path = Join-Path $pdir ((Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '-' + $safe + '.json')
    $req = [ordered]@{
        schema='awx.port-reload-request.v1'; owner=$Owner; paths=@($Paths)
        at=(Get-Date).ToString('o'); note=$Note
    }
    try {
        Write-RLJson $path $req
        return [pscustomobject]@{ ok=$true; reason='ok'; path=$path }
    } catch {
        return [pscustomobject]@{ ok=$false; reason="write-error:$($_.Exception.Message)"; path=$path }
    }
}

function Get-DebouncedBatch {
    param(
        [int]$DebounceSec = 20,
        [string]$StateDir,
        [datetime]$Now = (Get-Date)
    )
    $pdir = Get-RLPendingDir (Resolve-RLStateDir $StateDir)
    $files = @()
    if (Test-Path -LiteralPath $pdir) { $files = @(Get-ChildItem -LiteralPath $pdir -File -Filter '*.json' -ErrorAction SilentlyContinue) }
    if ($files.Count -eq 0) {
        return [pscustomobject]@{ ok=$true; quiescent=$true; pending=0; batch=$null; retryAfterSec=0; movedTo=$null }
    }
    $newest = ($files | Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
    $quietSec = ($Now - $newest).TotalSeconds
    if ($quietSec -lt $DebounceSec) {
        return [pscustomobject]@{
            ok=$true; quiescent=$false; pending=$files.Count; batch=$null
            retryAfterSec=[int][Math]::Ceiling($DebounceSec - $quietSec); movedTo=$null
        }
    }
    # Claim-then-read: a file is only in the batch if THIS consumer moved it. A peer
    # process draining the same queue loses the same Move-Item race, and batchId is
    # made per-process unique so two winners never merge into one consumed dir.
    $batchId = 'batch-' + $Now.ToString('yyyyMMdd-HHmmss') + '-p' + $PID
    $cdir = Join-Path (Get-RLConsumedDir $StateDir) $batchId
    New-Item -ItemType Directory -Force -Path $cdir | Out-Null
    $owners = @(); $paths = @(); $notes = @(); $names = @(); $parseErrors = @()
    $oldest = $null; $newest = $null
    foreach ($f in ($files | Sort-Object LastWriteTime)) {
        $dest = Join-Path $cdir $f.Name
        try { Move-Item -LiteralPath $f.FullName -Destination $dest -Force -ErrorAction Stop } catch { continue }
        $names += $f.Name
        if ($null -eq $oldest -or $f.LastWriteTime -lt $oldest) { $oldest = $f.LastWriteTime }
        if ($null -eq $newest -or $f.LastWriteTime -gt $newest) { $newest = $f.LastWriteTime }
        $j = Read-RLJson $dest
        if ($null -eq $j) { $parseErrors += $f.Name; continue }
        $o = [string](Get-RLProp $j 'owner'); if ($o -and $owners -notcontains $o) { $owners += $o }
        foreach ($p in @((Get-RLProp $j 'paths'))) { if ($p -and $paths -notcontains $p) { $paths += [string]$p } }
        $n = [string](Get-RLProp $j 'note');  if ($n) { $notes += $n }
    }
    $left = @(Get-ChildItem -LiteralPath $pdir -File -Filter '*.json' -ErrorAction SilentlyContinue)
    if ($names.Count -eq 0) {
        return [pscustomobject]@{
            ok=$true; quiescent=($left.Count -eq 0); pending=$left.Count; batch=$null
            retryAfterSec=0; movedTo=$null
        }
    }
    $batch = [pscustomobject]@{
        batchId=$batchId; owners=$owners; paths=$paths; notes=$notes; files=$names
        parseErrors=$parseErrors
        oldestAtIso=$oldest.ToString('o'); newestAtIso=$newest.ToString('o')
    }
    return [pscustomobject]@{
        ok=$true; quiescent=$true; pending=$left.Count; batch=$batch; retryAfterSec=0; movedTo=$cdir
    }
}
