#requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$MetaDisplay,
    [ValidateRange(1,65535)][int]$Port = 18180,
    [ValidateRange(500,60000)][int]$DebounceMs = 2500,
    [ValidateRange(10,600)][int]$RestartCooldownSeconds = 45,
    [ValidateRange(1,3600)][int]$MaxCoalesceDelaySec = 120,
    [Alias('DryRun')][switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'
$script:WatchMetaDisplay = [bool]$MetaDisplay
$script:WatchPort = if ($Port -lt 1) { 18180 } else { [int]$Port }
# Shared runtime detection (role/port/manifest) lives in the launcher; dot-source
# it so the watcher classifies a protected wear runtime exactly like the restart
# path does. Its own param() block resets same-named variables, so re-assert ours.
if (-not $CheckOnly) { . (Join-Path $PSScriptRoot 'start_rag_stack.ps1') }
$Port = $script:WatchPort
$MetaDisplay = $script:WatchMetaDisplay

$script:RagRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$script:LogDir = Join-Path $script:RagRoot 'var\dev-reload'
$script:LogFile = Join-Path $script:LogDir 'dev-reload.log'
$script:StateFile = Join-Path $script:LogDir 'watch.state.json'

function Write-DevReload([string]$Message) {
    $line = '{0} [DEV-RELOAD] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Write-Host $line
    Add-Content -LiteralPath $script:LogFile -Value $line -Encoding UTF8
}

function Save-DevReloadState([hashtable]$Data) {
    $Data['updatedAt'] = (Get-Date).ToString('o')
    $Data['pid'] = $PID
    $Data['restartEpisodeId'] = $script:RestartEpisodeId
    $Data['restartFailures'] = $script:RestartFailures
    $Data['restartExhausted'] = $script:RestartExhausted
    [IO.File]::WriteAllText($script:StateFile, ($Data | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding $false))
}

$script:Pending = New-Object 'System.Collections.Generic.HashSet[string]'
$script:LastRestartUtc = [datetime]::MinValue
$script:FailStreak = 0
$script:RestartEpisodeId = 'watch-' + [guid]::NewGuid().ToString('N')
$script:RestartFailures = 0
$script:RestartExhausted = $false
$script:LastEventUtc = [datetime]::MinValue
$script:FirstPendingChangeUtc = [datetime]::MinValue
# Launcher refusal reasons that mean another runtime owns the lifecycle. These
# defer the restart instead of burning the fail streak on a doomed retry loop.
$script:DeferredRestartReasons = @('meta-display-wear-runtime-protected', 'launcher-already-running', 'live-test-window-active')

# Only an explicit request or a verified new cause can replenish the budget.
# A repeated file event never calls this function or changes the episode ID.
function Reset-DevRestartEpisode {
    param(
        [Parameter(Mandatory)][ValidatePattern('^[a-zA-Z0-9_.:-]{1,80}$')][string]$EpisodeId,
        [Parameter(Mandatory)][ValidateSet('explicit-request', 'verified-new-cause')][string]$Reason
    )
    if ($EpisodeId -ceq $script:RestartEpisodeId) { return $false }
    $script:RestartEpisodeId = $EpisodeId
    $script:RestartFailures = 0
    $script:RestartExhausted = $false
    Write-DevReload ("restart episode opened ({0}) reason={1}" -f $EpisodeId, $Reason)
    return $true
}

function Test-IgnoredPath([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return $true }
    $n = $Path.Replace('/','\').ToLowerInvariant()
    if ($n -match '\\(build|\.git|var\\|out\\|node_modules|\.gradle|project-cache)\\') { return $true }
    if ($n -match '\.(bak|tmp|swp|class|jar)$') { return $true }
    if ($n -match '\.bak-') { return $true }
    return $false
}

function Get-DevReloadStateProperty($Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -ne $property) { return $property.Value }
    return $null
}

function Get-DevManualStopReason([string]$Root) {
    $marker = Join-Path $Root 'var\rag-launcher\manual-stop.json'
    $guard = Join-Path $Root 'var\post-boot-restart-guard\state.json'
    try {
        if (Test-Path -LiteralPath $marker -PathType Leaf) {
            $state = Get-Content -LiteralPath $marker -Raw -Encoding UTF8 | ConvertFrom-Json
            $active = Get-DevReloadStateProperty $state 'active'
            if ($active -is [bool] -and $active) { return 'MANUAL_STOP_ACTIVE' }
        }
        if (Test-Path -LiteralPath $guard -PathType Leaf) {
            $state = Get-Content -LiteralPath $guard -Raw -Encoding UTF8 | ConvertFrom-Json
            $services = Get-DevReloadStateProperty $state 'services'
            $service = Get-DevReloadStateProperty $services 'rag-backend-18180'
            if ((Get-DevReloadStateProperty $service 'status') -eq 'HOLD_MANUAL_STOP') {
                return 'MANUAL_STOP_ACTIVE'
            }
        }
    } catch { return 'MANUAL_STOP_STATE_UNREADABLE' }
    return $null
}

function Get-DevReloadDecision {
    param(
        [string]$Root = $script:RagRoot,
        [datetime]$FirstPendingChangeUtc = [datetime]::MinValue,
        [datetime]$LastEventUtc = [datetime]::MinValue,
        [datetime]$NowUtc = [datetime]::UtcNow,
        [int]$DebounceMs = 2500,
        [int]$MaxCoalesceDelaySec = 120
    )
    $reason = Get-DevManualStopReason $Root
    if ($reason) { return @{ reloadAllowed = $false; reason = $reason } }
    if ($FirstPendingChangeUtc -eq [datetime]::MinValue -or $LastEventUtc -eq [datetime]::MinValue) {
        return @{ reloadAllowed = $false; reason = 'NO_PENDING_CHANGE' }
    }
    if (($NowUtc - $FirstPendingChangeUtc).TotalSeconds -ge $MaxCoalesceDelaySec) {
        return @{ reloadAllowed = $true; reason = 'MAX_COALESCE_DELAY_REACHED' }
    }
    if (($NowUtc - $LastEventUtc).TotalMilliseconds -ge $DebounceMs) {
        return @{ reloadAllowed = $true; reason = 'DEBOUNCE_ELAPSED' }
    }
    return @{ reloadAllowed = $false; reason = 'DEBOUNCING' }
}

function Add-DevPendingChanges([string[]]$Paths, [datetime]$EventUtc = [datetime]::UtcNow) {
    if ($script:Pending.Count -eq 0) { $script:FirstPendingChangeUtc = $EventUtc }
    foreach ($path in $Paths) { [void]$script:Pending.Add($path) }
    $script:LastEventUtc = $EventUtc
}

function Get-ReloadTier([string[]]$Paths) {
    $hasJava = $false; $hasConfig = $false; $hasStatic = $false; $hasOther = $false
    foreach ($p in $Paths) {
        if (Test-IgnoredPath $p) { continue }
        $ext = [IO.Path]::GetExtension($p).ToLowerInvariant()
        $norm = $p.Replace('/','\').ToLowerInvariant()
        if ($ext -eq '.java') { $hasJava = $true; continue }
        if ($ext -in '.yml','.yaml','.properties') { $hasConfig = $true; continue }
        if (($norm -match '\\static\\') -and ($ext -in '.js','.css','.html','.htm','.svg','.png','.jpg','.jpeg','.webp','.woff','.woff2','.map')) {
            $hasStatic = $true; continue
        }
        if ($ext) { $hasOther = $true }
    }
    if ($hasJava -or $hasConfig -or $hasOther) { return 'SPRING' }
    if ($hasStatic) { return 'STATIC' }
    return 'NONE'
}

function Get-DevFileSha12([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.Substring(0,12)
}

function Resolve-DevServedStaticDir {
    # Served lane = the same rule the launcher applies for the running runtime
    # (scripts\start_rag_stack.ps1 Start-RagSpring: MetaDisplay dev ->
    # build\desktop-meta-display, wear -> build\desktop-meta-display-wear,
    # otherwise desktop-rag-launcher). The lane dir must exist on disk; if it
    # cannot be resolved we log and let the caller skip - never guess a lane.
    $lane = 'desktop-rag-launcher'
    if ($script:WatchMetaDisplay) {
        $lane = 'desktop-meta-display'
        if (Test-DevWearRuntime) { $lane = 'desktop-meta-display-wear' }
    }
    $dir = Join-Path $script:RagRoot ('build\{0}\resources\main\static' -f $lane)
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
        Write-DevReload ("static sync skipped - served lane unresolved ({0})" -f $dir)
        return $null
    }
    return $dir
}

function Sync-DevStaticToServedLane([string[]]$Paths) {
    $laneStatic = Resolve-DevServedStaticDir
    if ($null -eq $laneStatic) { return }
    $srcStatic = [IO.Path]::GetFullPath((Join-Path $script:RagRoot 'main\resources\static'))
    $laneFull = [IO.Path]::GetFullPath($laneStatic)
    $sep = [IO.Path]::DirectorySeparatorChar
    foreach ($p in $Paths) {
        try {
            $full = [IO.Path]::GetFullPath($p)
            if (-not $full.StartsWith($srcStatic + $sep, [StringComparison]::OrdinalIgnoreCase)) { continue }
            if (-not (Test-Path -LiteralPath $full -PathType Leaf)) { continue }
            $dest = [IO.Path]::GetFullPath((Join-Path $laneFull $full.Substring($srcStatic.Length + 1)))
            if (-not $dest.StartsWith($laneFull + $sep, [StringComparison]::OrdinalIgnoreCase)) { continue }
            $before = if (Test-Path -LiteralPath $dest -PathType Leaf) { Get-DevFileSha12 $dest } else { 'absent' }
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
            Copy-Item -LiteralPath $full -Destination $dest -Force
            Write-DevReload ("static -> served lane {0} sha12 {1} -> {2}" -f $full.Substring($srcStatic.Length + 1), $before, (Get-DevFileSha12 $dest))
        } catch {
            Write-DevReload ("static sync item failed ({0}): {1}" -f $p, $_.Exception.Message)
        }
    }
}

function Invoke-DevCompile {
    Write-DevReload 'rebuild → gradle :compileJava :processResources'
    $gradlew = Join-Path $script:RagRoot 'gradlew.bat'
    $cache = Join-Path $env:LOCALAPPDATA 'AWX\meta-display\project-cache'
    $gradleHome = Join-Path $env:USERPROFILE '.gradle-awx-rag-launcher'
    $argList = @(
        ':compileJava',':processResources','--no-daemon','-x','test',
        '-Pawx.splitBuildOutputs=true','-Pawx.buildHostId=desktop-devwatch-verify',
        "--project-cache-dir=$cache","-g=$gradleHome"
    )
    $p = Start-Process -FilePath $gradlew -ArgumentList $argList -WorkingDirectory $script:RagRoot -Wait -PassThru -NoNewWindow `
        -RedirectStandardOutput (Join-Path $script:LogDir 'last-compile.out.log') `
        -RedirectStandardError (Join-Path $script:LogDir 'last-compile.err.log')
    if ($p.ExitCode -ne 0) { throw "compile-failed exit=$($p.ExitCode)" }
}

function Test-DevWearRuntime {
    # The restart target is always the Meta Display runtime on the fixed ports.
    # Reuse the launcher's own evidence: meta-display candidates under this root
    # (role from the live command line) plus fixed-port owners with the runtime
    # manifest as fallback — a wear start-up window or a quoted command line must
    # not slip past and burn the fail streak on a ForceRestart the launcher will
    # refuse anyway.
    try {
        foreach ($candidate in @(Get-RagSpringCandidates)) {
            if (-not [bool](Get-AwxObjectProperty $candidate 'metaDisplay')) { continue }
            if ([string](Get-AwxObjectProperty $candidate 'role') -eq 'wear') { return $true }
        }
        foreach ($fixedPort in @(18180, 18181, 18182)) {
            $owner = $null
            try { $owner = Get-RagPortOwner -Port $fixedPort } catch { $owner = $null }
            if ($null -eq $owner) { continue }
            $ownerCommand = ''
            $ownerProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$owner.processId)" -ErrorAction SilentlyContinue
            if ($null -ne $ownerProcess) { $ownerCommand = [string]$ownerProcess.CommandLine }
            if ((Get-RagProcessRole -ProcessId ([int]$owner.processId) -CommandLine $ownerCommand) -eq 'wear') { return $true }
        }
        return $false
    } catch { return $false }
}

function Get-DevLatestLauncherReason {
    param([string]$Caller = '', [datetime]$StartedAtUtc = [datetime]::MinValue)
    # The launcher writes var/rag-launcher/<run>/result.json with stage/reason on
    # every attempt. Attach the freshest reason (a restart just ran) so a refused
    # exit code carries its real cause instead of an opaque exit number.
    try {
        $base = Join-Path $script:RagRoot 'var\rag-launcher'
        if (-not (Test-Path -LiteralPath $base -PathType Container)) { return $null }
        $latest = @(Get-ChildItem -LiteralPath $base -Filter 'result.json' -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-2) -and $_.LastWriteTimeUtc -ge $StartedAtUtc } |
            Sort-Object LastWriteTime -Descending)
        foreach ($file in $latest) {
            try { $info = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json }
            catch { continue }
            if ($Caller -and [string](Get-AwxObjectProperty $info 'caller') -cne $Caller) { continue }
            return $info
        }
        return $null
    } catch { return $null }
}

function Invoke-DevSpringRestart {
    Write-DevReload 'Spring restart → start_rag_stack -MetaDisplay -ForceRestart'
    $env:AWX_RAG_NO_PAUSE = '1'
    $stack = Join-Path $PSScriptRoot 'start_rag_stack.ps1'
    $restartCaller = 'devwatch-' + [guid]::NewGuid().ToString('N')
    $restartStartedAtUtc = [datetime]::UtcNow
    $priorCaller = $env:AWX_CALLER
    try {
        $env:AWX_CALLER = $restartCaller
        $p = Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') `
        -ArgumentList @('-NoLogo','-NoProfile','-ExecutionPolicy','Bypass','-File',$stack,'-MetaDisplay','-ForceRestart') `
        -WorkingDirectory $script:RagRoot -PassThru -NoNewWindow `
        -RedirectStandardOutput (Join-Path $script:LogDir 'last-restart.out.log') `
        -RedirectStandardError (Join-Path $script:LogDir 'last-restart.err.log')
    } finally { $env:AWX_CALLER = $priorCaller }
    if ($p -is [System.Diagnostics.Process]) { $p | Wait-Process }
    if ($p.ExitCode -ne 0) {
        $info = Get-DevLatestLauncherReason -Caller $restartCaller -StartedAtUtc $restartStartedAtUtc
        $detail = ''
        if ($null -ne $info -and -not [string]::IsNullOrWhiteSpace([string](Get-AwxObjectProperty $info 'reason'))) {
            $detail = " reason=$($info.reason) stage=$($info.stage)"
        }
        $fault = [InvalidOperationException]::new("spring-restart-failed exit=$($p.ExitCode)$detail")
        # Count only this invocation's receipt after the owned stop boundary.
        # A build, refusal, missing receipt or another caller is not a restart.
        $stopObserved = $false
        if ($null -ne $info -and [string](Get-AwxObjectProperty $info 'caller') -ceq $restartCaller) {
            $stopObserved = @((Get-AwxObjectProperty $info 'phaseTimings') | Where-Object {
                (Get-AwxObjectProperty $_ 'phase') -eq 'owned-runtime-stop' -and
                (Get-AwxObjectProperty $_ 'status') -eq 'PASS'
            }).Count -gt 0
        }
        $fault.Data['restartAttempted'] = $stopObserved
        throw $fault
    }
}

function Test-DevSocketReady {
    try {
        $req = [Net.HttpWebRequest]::Create("http://127.0.0.1:$($script:WatchPort)/assets/display/index.html")
        $req.Proxy = $null; $req.Timeout = 3000; $req.AllowAutoRedirect = $false
        $resp = $req.GetResponse(); $code = [int]$resp.StatusCode; $resp.Close(); return ($code -eq 200)
    } catch { return $false }
}

function Invoke-DevReloadCycle([string[]]$Paths, [datetime]$FirstPendingUtc = [datetime]::UtcNow) {
    $manualHold = Get-DevManualStopReason $script:RagRoot
    if ($manualHold) {
        Add-DevPendingChanges $Paths $FirstPendingUtc
        Write-DevReload $manualHold
        return
    }
    $tier = Get-ReloadTier $Paths
    $sample = (@($Paths | Select-Object -First 5) -join '; ')
    if ($tier -eq 'NONE') {
        Write-DevReload "ignored noise ($($Paths.Count) paths)"
        return
    }
    if ($tier -eq 'STATIC') {
        Write-DevReload "source changed (static) → no Spring restart → client refresh/reconnect on next poll :: $sample"
        Sync-DevStaticToServedLane $Paths
        Save-DevReloadState @{ lastTier = 'STATIC'; status = 'static-only'; sample = $sample }
        return
    }
    if ($script:RestartExhausted) {
        Write-DevReload ("RESTART_EXHAUSTED episode={0}; awaiting explicit request or verified new cause" -f $script:RestartEpisodeId)
        Save-DevReloadState @{ lastTier = 'SPRING'; status = 'restart-exhausted'; reason = 'RESTART_EXHAUSTED'; sample = $sample }
        return
    }
    $since = ([datetime]::UtcNow - $script:LastRestartUtc).TotalSeconds
    if ($script:LastRestartUtc -ne [datetime]::MinValue -and $since -lt $RestartCooldownSeconds) {
        Add-DevPendingChanges $Paths $FirstPendingUtc
        Write-DevReload ("cooldown deferred ({0:N0}s < {1}s) :: {2}" -f $since, $RestartCooldownSeconds, $sample)
        Save-DevReloadState @{ lastTier = 'SPRING'; status = 'cooldown-deferred'; sample = $sample }
        return
    }
    Write-DevReload "source changed → rebuild → Spring restart :: $sample"
    Save-DevReloadState @{ lastTier = 'SPRING'; status = 'running'; sample = $sample }
    $restartCompleted = $false
    try {
        if (Test-RagLiveTestWindow) {
            Write-DevReload 'live test window active → rebuild+restart deferred (live-test-window-active)'
            Save-DevReloadState @{ lastTier = 'SPRING'; status = 'deferred'; reason = 'live-test-window-active'; sample = $sample }
            return
        }
        if (Test-DevWearRuntime) {
            Write-DevReload 'wear runtime holds 18180 → Spring restart skipped (runtime role protection)'
            Save-DevReloadState @{ lastTier = 'SPRING'; status = 'wear-protected-skip'; sample = $sample }
            return
        }
        # Preflight builds must never mutate a live JVM's classpath. Compile in
        # the verification output above; the launcher owns stop/build/start.
        Invoke-DevCompile
        $manualHold = Get-DevManualStopReason $script:RagRoot
        if ($manualHold) {
            Add-DevPendingChanges $Paths $FirstPendingUtc
            Write-DevReload $manualHold
            Save-DevReloadState @{ lastTier = 'SPRING'; status = 'deferred'; reason = $manualHold }
            return
        }
        Invoke-DevSpringRestart
        $restartCompleted = $true
        $ready = $false
        for ($i = 0; $i -lt 90; $i++) {
            Start-Sleep -Seconds 2
            if (Test-DevSocketReady) { $ready = $true; break }
        }
        if (-not $ready) { throw 'socket-not-ready-after-restart' }
        $script:LastRestartUtc = [datetime]::UtcNow
        $script:FailStreak = 0
        $script:RestartFailures = 0
        Write-DevReload 'socket ready → client reconnected (display-conversate auto RECONNECTING)'
        Save-DevReloadState @{ lastTier = 'SPRING'; status = 'ready'; sample = $sample }
    } catch {
        $message = [string]$_.Exception.Message
        $deferred = ''
        if ($message -match 'reason=([a-z0-9-]+)' -and $script:DeferredRestartReasons -contains $Matches[1]) {
            $deferred = $Matches[1]
        }
        if ($deferred) {
            Write-DevReload ("restart deferred ({0}) — will retry on next change" -f $deferred)
            Save-DevReloadState @{ lastTier = 'SPRING'; status = 'deferred'; reason = $deferred; sample = $sample }
            return
        }
        $script:FailStreak++
        if ($restartCompleted -or $_.Exception.Data['restartAttempted'] -eq $true) {
            $script:RestartFailures++
            if ($script:RestartFailures -ge 3) { $script:RestartExhausted = $true }
        }
        Write-DevReload ("FAILED: {0} (failStreak={1})" -f $message, $script:FailStreak)
        if ($script:RestartExhausted) {
            Write-DevReload ("RESTART_EXHAUSTED episode={0} restartFailures={1}" -f $script:RestartEpisodeId, $script:RestartFailures)
            Save-DevReloadState @{ lastTier = 'SPRING'; status = 'restart-exhausted'; reason = 'RESTART_EXHAUSTED'; error = $message }
        } else {
            Save-DevReloadState @{ lastTier = 'SPRING'; status = 'failed'; error = $message }
        }
    }
}

function Invoke-DevReloadWatch {
    $mutexName = if ($MetaDisplay) { 'Global\AWX-DevReload-MetaDisplay' } else { 'Global\AWX-DevReload-RAG' }
    $mutex = New-Object System.Threading.Mutex($false, $mutexName)
    if (-not $mutex.WaitOne(0)) {
        Write-DevReload 'watcher already running — exit (single-instance)'
        $mutex.Dispose()
        return 0
    }

    $watchRoots = @(
        (Join-Path $script:RagRoot 'main\java'),
        (Join-Path $script:RagRoot 'main\resources'),
        (Join-Path $script:RagRoot 'app\src\main\java_clean'),
        (Join-Path $script:RagRoot 'app\src\main\resources')
    ) | Where-Object { Test-Path -LiteralPath $_ }

    if ($watchRoots.Count -eq 0) {
        Write-DevReload 'no watch roots found — exit'
        $mutex.ReleaseMutex(); $mutex.Dispose()
        return 1
    }

    $watchers = @()
    $subscribers = @()
    foreach ($root in $watchRoots) {
        $w = New-Object System.IO.FileSystemWatcher $root, '*.*'
        $w.IncludeSubdirectories = $true
        $w.NotifyFilter = [IO.NotifyFilters]::FileName -bor [IO.NotifyFilters]::LastWrite -bor [IO.NotifyFilters]::CreationTime -bor [IO.NotifyFilters]::DirectoryName
        $w.EnableRaisingEvents = $true
        foreach ($ev in @('Changed','Created','Deleted','Renamed')) {
            $subscribers += Register-ObjectEvent -InputObject $w -EventName $ev -SourceIdentifier ("AWX.DevReload.$ev.$([guid]::NewGuid().ToString('N'))")
        }
        $watchers += $w
        Write-DevReload ("watching {0}" -f $root)
    }

    Write-DevReload ("armed MetaDisplay={0} port={1} debounceMs={2} cooldownSec={3}" -f $script:WatchMetaDisplay, $script:WatchPort, $DebounceMs, $RestartCooldownSeconds)
    Save-DevReloadState @{ status = 'armed'; roots = @($watchRoots); port = $script:WatchPort; meta = $script:WatchMetaDisplay }

    $loggedHold = $null
    try {
        while ($true) {
            $evt = Wait-Event -Timeout 1
            $drained = 0
            while ($null -ne $evt) {
                try {
                    $argsObj = $evt.SourceEventArgs
                    if ($null -ne $argsObj) {
                        $paths = @([string]$argsObj.FullPath)
                        if ($argsObj -is [IO.RenamedEventArgs]) { $paths += [string]$argsObj.OldFullPath }
                        Add-DevPendingChanges $paths
                    }
                } finally {
                    Remove-Event -EventIdentifier $evt.EventIdentifier -ErrorAction SilentlyContinue
                }
                # Evaluate the timer even when the event queue never becomes empty.
                if ((++$drained) -ge 256) { break }
                $evt = Wait-Event -Timeout 0
            }
            if ($script:Pending.Count -gt 0 -and $script:LastEventUtc -ne [datetime]::MinValue) {
                $firstPending = $script:FirstPendingChangeUtc
                if ($firstPending -eq [datetime]::MinValue) { $firstPending = $script:LastEventUtc }
                $decision = Get-DevReloadDecision -FirstPendingChangeUtc $firstPending `
                    -LastEventUtc $script:LastEventUtc -DebounceMs $DebounceMs -MaxCoalesceDelaySec $MaxCoalesceDelaySec
                if ($decision.reason -in @('MANUAL_STOP_ACTIVE', 'MANUAL_STOP_STATE_UNREADABLE')) {
                    if ($loggedHold -ne $decision.reason) {
                        Write-DevReload $decision.reason
                        Save-DevReloadState @{ status = 'deferred'; reason = $decision.reason }
                        $loggedHold = $decision.reason
                    }
                    continue
                }
                $loggedHold = $null
                # Leave Spring changes queued until both debounce and cooldown
                # expire; the last edit must not depend on a future file event.
                $coolingDown = $script:LastRestartUtc -ne [datetime]::MinValue -and
                    ([datetime]::UtcNow - $script:LastRestartUtc).TotalSeconds -lt $RestartCooldownSeconds
                if ($decision.reloadAllowed -and
                    (-not $coolingDown -or (Get-ReloadTier @($script:Pending)) -ne 'SPRING')) {
                    $batch = @($script:Pending)
                    $script:Pending.Clear()
                    $script:FirstPendingChangeUtc = [datetime]::MinValue
                    $script:LastEventUtc = [datetime]::MinValue
                    Invoke-DevReloadCycle $batch $firstPending
                }
            }
        }
    } finally {
        foreach ($s in $subscribers) { Unregister-Event -SubscriptionId $s.Id -Force -ErrorAction SilentlyContinue }
        foreach ($w in $watchers) { try { $w.EnableRaisingEvents = $false; $w.Dispose() } catch {} }
        try { $mutex.ReleaseMutex() } catch {}
        $mutex.Dispose()
        Write-DevReload 'watcher stopped'
    }
    return 0
}

if ($MyInvocation.InvocationName -ne '.') {
    if ($CheckOnly) {
        Get-DevReloadDecision -MaxCoalesceDelaySec $MaxCoalesceDelaySec | ConvertTo-Json -Compress
        exit 0
    }
    New-Item -ItemType Directory -Force -Path $script:LogDir | Out-Null
    exit (Invoke-DevReloadWatch)
}
