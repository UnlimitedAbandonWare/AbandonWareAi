#requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$MetaDisplay,
    [ValidateSet('','dev','main')][string]$Target = '',
    [ValidateRange(0,65535)][int]$Port = 0,
    [ValidateRange(500,60000)][int]$DebounceMs = 2500,
    [ValidateRange(10,600)][int]$RestartCooldownSeconds = 45,
    [ValidateRange(1,3600)][int]$MaxCoalesceDelaySec = 120,
    [switch]$AllowMainWatch,
    [Alias('DryRun')][switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'
$script:WatchMetaDisplay = [bool]$MetaDisplay
$script:WatchAllowMain = [bool]$AllowMainWatch
$script:WatchTarget = if (-not [string]::IsNullOrWhiteSpace($Target)) { $Target.ToLowerInvariant() } elseif ($script:WatchMetaDisplay) { 'main' } else { 'dev' }
$script:WatchPort = if ($Port -gt 0) { [int]$Port } elseif ($script:WatchTarget -eq 'main' -or $script:WatchMetaDisplay) { 18180 } else { 18190 }
if ($script:WatchPort -in @(18180, 18181, 18182) -and $script:WatchTarget -eq 'dev') {
    $script:WatchTarget = 'main'
}
# Shared runtime detection (role/port/manifest) lives in the launcher; dot-source
# it so the watcher classifies a protected wear runtime exactly like the restart
# path does. Its own param() block resets same-named variables, so re-assert ours.
if (-not $CheckOnly) { . (Join-Path $PSScriptRoot 'start_rag_stack.ps1') }
$Port = $script:WatchPort
$MetaDisplay = $script:WatchMetaDisplay
$Target = $script:WatchTarget

$script:RagRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$script:LogDir = Join-Path $script:RagRoot 'var\dev-reload'
$script:LogFile = Join-Path $script:LogDir 'dev-reload.log'
$script:StateFile = Join-Path $script:LogDir ($(if ($script:WatchTarget -eq 'dev' -and -not $script:WatchMetaDisplay) { 'watch.dev.state.json' } else { 'watch.state.json' }))

function Write-DevReload([string]$Message) {
    $line = '{0} [DEV-RELOAD] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Write-Host $line
    Add-Content -LiteralPath $script:LogFile -Value $line -Encoding UTF8
}

function Save-DevReloadState([hashtable]$Data) {
    $Data['updatedAt'] = (Get-Date).ToString('o')
    $Data['pid'] = $PID
    $Data['target'] = $script:WatchTarget
    $Data['port'] = $script:WatchPort
    $Data['meta'] = $script:WatchMetaDisplay
    $Data['root'] = $script:RagRoot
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
$script:DeferredRestartReasons = @(
    'meta-display-wear-runtime-protected',
    'launcher-already-running',
    'live-test-window-active',
    'managed-main-18180-protected',
    'restart-in-progress',
    'lock-busy',
    'manual-stop-active'
)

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
    if (-not [string]::IsNullOrWhiteSpace($script:RagRoot)) {
        $rootPrefix = $script:RagRoot.Replace('/','\').ToLowerInvariant().TrimEnd('\') + '\'
        if ($n.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
            $n = $n.Substring($rootPrefix.Length)
        }
    }
    if ($n -match '(^|\\)(\.git|node_modules|\.gradle|project-cache)\\') { return $true }
    if ($n -match '^(build|var|out)\\') { return $true }
    # Treat root/external var|out|build folders as ignored unless inside active Java/resource source trees.
    if (($n -notmatch '(^|\\)(main\\(java|resources)|app\\src\\main|src\\test)\\') -and ($n -match '\\(build|var|out)\\')) { return $true }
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

function Get-DevManualStopReason([string]$Root, [string]$Target = $script:WatchTarget) {
    $effectiveTarget = if ([string]::IsNullOrWhiteSpace($Target)) { $script:WatchTarget } else { $Target.ToLowerInvariant() }
    $isMainTarget = ($effectiveTarget -eq 'main')
    $marker = Join-Path $Root ($(if ($isMainTarget) { 'var\rag-launcher\manual-stop.json' } else { 'var\rag-launcher\dev-manual-stop.json' }))
    $guard = Join-Path $Root 'var\post-boot-restart-guard\state.json'
    $svcKey = if ($isMainTarget) { 'rag-backend-18180' } else { 'rag-backend-18190' }
    try {
        if (Test-Path -LiteralPath $marker -PathType Leaf) {
            $state = Get-Content -LiteralPath $marker -Raw -Encoding UTF8 | ConvertFrom-Json
            $active = Get-DevReloadStateProperty $state 'active'
            if ($active -is [bool] -and $active) { return 'MANUAL_STOP_ACTIVE' }
        }
        if (Test-Path -LiteralPath $guard -PathType Leaf) {
            $state = Get-Content -LiteralPath $guard -Raw -Encoding UTF8 | ConvertFrom-Json
            $services = Get-DevReloadStateProperty $state 'services'
            $service = Get-DevReloadStateProperty $services $svcKey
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
        [int]$MaxCoalesceDelaySec = 120,
        [ValidateSet('','dev','main')][string]$Target = ''
    )
    $effectiveTarget = if ([string]::IsNullOrWhiteSpace($Target)) { $script:WatchTarget } else { $Target.ToLowerInvariant() }
    $reason = Get-DevManualStopReason $Root $effectiveTarget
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

function Test-DevManagedMainProtected {
    if ($script:WatchAllowMain) { return $false }
    if ($script:WatchTarget -ne 'main' -and $script:WatchPort -notin @(18180, 18181, 18182)) { return $false }
    $rtBase = Join-Path $script:RagRoot 'run\g2-runtime'
    return ((Test-Path -LiteralPath (Join-Path $rtBase 'current.json') -PathType Leaf) -or
            (Test-Path -LiteralPath (Join-Path $rtBase 'main.json') -PathType Leaf))
}

function Test-DevManagedRuntimeAvailable {
    if ($script:WatchTarget -ne 'dev' -or $script:WatchPort -in @(18180, 18181, 18182)) { return $false }
    return (Test-Path -LiteralPath (Join-Path $script:RagRoot 'run\g2-runtime\manage.py') -PathType Leaf)
}

function Test-DevHasReparsePoint([string]$Path, [string]$StopAtRoot = $script:RagRoot) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    $rootNorm = [IO.Path]::GetFullPath($StopAtRoot).TrimEnd('\', '/')
    $cur = [IO.Path]::GetFullPath($Path)
    while (-not [string]::IsNullOrWhiteSpace($cur)) {
        if (Test-Path -LiteralPath $cur) {
            try {
                $item = Get-Item -LiteralPath $cur -Force -ErrorAction Stop
                if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { return $true }
            } catch { return $true }
        }
        if ($cur.TrimEnd('\', '/').Equals($rootNorm, [StringComparison]::OrdinalIgnoreCase)) { break }
        $parent = Split-Path -Parent $cur
        if ([string]::IsNullOrWhiteSpace($parent) -or $parent -eq $cur) { break }
        $cur = $parent
    }
    return $false
}

function Resolve-DevServedStaticDir {
    # Served lane = the same rule the launcher applies for a mutable exploded-classpath runtime.
    # Never mutate run\g2-runtime\releases\* or source.json's captured main fallback classpath
    # (build\desktop-meta-display) when managed main owns 18180, when source.json exists, or via junctions.
    if (Test-DevManagedMainProtected) {
        Write-DevReload 'static sync skipped - managed main 18180 release is immutable'
        return $null
    }
    if ($script:WatchTarget -eq 'dev') {
        $devRecPath = Join-Path $script:RagRoot 'run\g2-runtime\dev.json'
        if (Test-Path -LiteralPath $devRecPath -PathType Leaf) {
            try {
                $devRec = Get-Content -LiteralPath $devRecPath -Raw -Encoding UTF8 | ConvertFrom-Json
                $devRel = [string](Get-DevReloadStateProperty $devRec 'release')
                if ($devRel -match '(?i)boot-[0-9a-f]+$') {
                    Write-DevReload 'static sync skipped - dev 18190 uses packaged boot-jar release'
                    return $null
                }
            } catch { }
        }
        $lane = 'desktop-rag-launcher'
    } else {
        $lane = 'desktop-rag-launcher'
        if ($script:WatchMetaDisplay) {
            $rtBase = Join-Path $script:RagRoot 'run\g2-runtime'
            if (Test-Path -LiteralPath (Join-Path $rtBase 'source.json') -PathType Leaf) {
                Write-DevReload 'static sync skipped - desktop-meta-display lane is referenced by source.json'
                return $null
            }
            $lane = 'desktop-meta-display'
            if (Test-DevWearRuntime) { $lane = 'desktop-meta-display-wear' }
        }
    }
    $dir = Join-Path $script:RagRoot ('build\{0}\resources\main\static' -f $lane)
    $releasesPrefix = [IO.Path]::GetFullPath((Join-Path $script:RagRoot 'run\g2-runtime')) + [IO.Path]::DirectorySeparatorChar
    if ([IO.Path]::GetFullPath($dir).StartsWith($releasesPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        Write-DevReload 'static sync refused - release archive directory is write-protected'
        return $null
    }
    if (Test-DevHasReparsePoint -Path $dir -StopAtRoot $script:RagRoot) {
        Write-DevReload ("static sync refused - reparse point detected under served lane ({0})" -f $dir)
        return $null
    }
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
            if (Test-DevHasReparsePoint -Path $dest -StopAtRoot $script:RagRoot) {
                Write-DevReload ("static sync item refused - reparse point detected ({0})" -f $dest)
                continue
            }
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
    $restartCaller = 'devwatch-' + [guid]::NewGuid().ToString('N')
    $restartStartedAtUtc = [datetime]::UtcNow
    if (Test-DevManagedRuntimeAvailable) {
        Write-DevReload ("Spring dev restart → rag_bat_controller_bridge.py restart --target dev (port={0})" -f $script:WatchPort)
        $py = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -eq $py) { throw 'spring-restart-failed exit=127 reason=python-unavailable stage=DEV_BRIDGE' }
        $bridgeScript = Join-Path $PSScriptRoot 'rag_bat_controller_bridge.py'
        $p = Start-Process -FilePath $py.Source `
            -ArgumentList @('-B', $bridgeScript, 'restart', '--target', 'dev', '--caller', 'orchestrator', '--reason', ("dev-reload-watch:" + $restartCaller), '--json') `
            -WorkingDirectory $script:RagRoot -PassThru -NoNewWindow `
            -RedirectStandardOutput (Join-Path $script:LogDir 'last-restart.out.log') `
            -RedirectStandardError (Join-Path $script:LogDir 'last-restart.err.log')
        if ($p -is [System.Diagnostics.Process]) { $p | Wait-Process }
        if ($p.ExitCode -ne 0) {
            $decision = ''
            $outPath = Join-Path $script:LogDir 'last-restart.out.log'
            if (Test-Path -LiteralPath $outPath -PathType Leaf) {
                try {
                    $receipt = Get-Content -LiteralPath $outPath -Raw -Encoding UTF8 | ConvertFrom-Json
                    $d = [string](Get-DevReloadStateProperty $receipt 'decision')
                    if (-not [string]::IsNullOrWhiteSpace($d)) { $decision = $d.ToLowerInvariant().Replace('_','-') }
                } catch { }
            }
            $detail = if ($decision) { " reason=$decision stage=DEV_BRIDGE" } else { ' stage=DEV_BRIDGE' }
            $fault = [InvalidOperationException]::new("spring-restart-failed exit=$($p.ExitCode)$detail")
            $fault.Data['restartAttempted'] = ($decision -in @('start-failed','start-failed-rollback','rollback-failed','stop-timeout','port-not-released'))
            throw $fault
        }
        return
    }
    if ($script:WatchTarget -eq 'dev' -and -not $script:WatchMetaDisplay -and $script:WatchPort -notin @(18180, 18181, 18182)) {
        throw 'spring-restart-failed exit=2 reason=dev-runtime-manager-unavailable stage=DEV_BRIDGE'
    }
    if (Test-DevManagedMainProtected) {
        throw 'spring-restart-failed exit=2 reason=managed-main-18180-protected stage=PREFLIGHT'
    }
    Write-DevReload 'Spring restart → start_rag_stack -MetaDisplay -ForceRestart'
    $env:AWX_RAG_NO_PAUSE = '1'
    $stack = Join-Path $PSScriptRoot 'start_rag_stack.ps1'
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
        $readyPath = if ($script:WatchTarget -eq 'dev' -and -not $script:WatchMetaDisplay) { '/chat' } else { '/assets/display/index.html' }
        $req = [Net.HttpWebRequest]::Create("http://127.0.0.1:$($script:WatchPort)$readyPath")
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
    if (Test-DevManagedMainProtected) {
        Write-DevReload 'managed main holds 18180 → DevWatch mutation skipped (managed-main-18180-protected)'
        Save-DevReloadState @{ lastTier = $tier; status = 'deferred'; reason = 'managed-main-18180-protected'; sample = $sample }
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
    $mutexName = if ($script:WatchMetaDisplay -or $script:WatchPort -eq 18180) {
        'Global\AWX-DevReload-MetaDisplay'
    } elseif ($script:WatchTarget -eq 'dev') {
        "Global\AWX-DevReload-Dev-$($script:WatchPort)"
    } else {
        'Global\AWX-DevReload-RAG'
    }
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
