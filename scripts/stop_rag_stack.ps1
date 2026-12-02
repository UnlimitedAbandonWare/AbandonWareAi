#requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$MetaDisplay,
    [switch]$Wear,
    [switch]$DryRun,
    [ValidateRange(5,600)][int]$TimeoutSeconds = 60,
    [ValidateRange(0,60)][int]$GraceSeconds = 8
)

$ErrorActionPreference = 'Stop'
$script:RagRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
# Bound params must be captured before dot-sourcing: the sourced script's own
# param() block would otherwise reset the same-named switches in this scope.
$script:StopMetaDisplay = [bool]$MetaDisplay
$script:StopWear = [bool]$Wear
$script:StopDryRun = [bool]$DryRun
$script:StopTimeout = [int]$TimeoutSeconds
$script:StopGrace = [int]$GraceSeconds
# Dot-sourcing start_rag_stack.ps1 is safe: its final guard only invokes the
# launcher when the script is executed directly (InvocationName -ne '.').
. (Join-Path $PSScriptRoot 'start_rag_stack.ps1')
$script:StopStage = 'PREFLIGHT'

function Test-StopProcessAlive {
    param([int]$ProcessId, [string]$CreationDate, [string]$CommandHash = '', [string]$ProcessName = '')
    $live = Get-AwxProcessIdentity -ProcessId $ProcessId
    return ($null -ne $live -and (Test-AwxSameCreationDate -Left $CreationDate -Right ([string]$live.creationDate)) -and
        (-not $CommandHash -or $CommandHash -ceq [string]$live.commandHash) -and
        (-not $ProcessName -or $ProcessName -ceq [string]$live.processName))
}

function Invoke-StopGracefulWindow {
    param([int]$ProcessId, [string]$CreationDate, [string]$CommandHash, [string]$ProcessName)
    if (-not $CommandHash -or -not $ProcessName) { return 'identity-unproven' }
    if (-not (Test-StopProcessAlive -ProcessId $ProcessId -CreationDate $CreationDate -CommandHash $CommandHash -ProcessName $ProcessName)) { return 'already-exited' }
    try {
        $proc = Get-Process -Id $ProcessId -ErrorAction Stop
        if ($proc.CloseMainWindow()) { return 'close-requested' }
    } catch { }
    return 'no-window'
}

function Wait-StopProcessExit {
    param([int]$ProcessId, [string]$CreationDate, [int]$Seconds)
    $deadline = (Get-Date).AddSeconds([Math]::Max(0, $Seconds))
    do {
        if (-not (Test-StopProcessAlive -ProcessId $ProcessId -CreationDate $CreationDate)) { return $true }
        Start-Sleep -Milliseconds 150
    } while ((Get-Date) -lt $deadline)
    return (-not (Test-StopProcessAlive -ProcessId $ProcessId -CreationDate $CreationDate))
}

function Stop-VerifiedProcessForce {
    param([int]$ProcessId, [string]$CreationDate, [string]$CommandHash, [string]$ProcessName)
    if (-not $CommandHash -or -not $ProcessName -or $ProcessId -le 4 -or $ProcessId -eq $PID) { return $false }
    if (-not (Test-StopProcessAlive -ProcessId $ProcessId -CreationDate $CreationDate -CommandHash $CommandHash -ProcessName $ProcessName)) { return $false }
    try { Stop-Process -Id $ProcessId -Force -ErrorAction Stop; return $true } catch { return $false }
}

function Stop-StopOrphanTargets {
    # Detached JVMs must prove both this project and this exact run. A port
    # match alone is never authority to stop a process.
    param(
        [int[]]$Ports,
        [string]$RunId,
        [switch]$PortOwnersOnly
    )
    $stopped = 0; $skipped = 0
    $candidates = @{}
    $allowed = @('java.exe', 'java', 'javaw.exe', 'javaw')
    if ([string]::IsNullOrWhiteSpace($RunId)) { return [pscustomobject]@{stopped=0;skipped=1} }
    $prefix = $script:RagRoot.TrimEnd('\').Replace('/', '\') + '\'
    $runPattern = '(?:^|[\s"])--awx\.runtime\.run-id=' + [regex]::Escape($RunId) + '(?=[\s"]|$)'
    if (-not $PortOwnersOnly) {
        foreach ($process in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
            if ($allowed -notcontains ([string]$process.Name).ToLowerInvariant()) { continue }
            $procId = [int]$process.ProcessId
            if ($procId -le 4 -or $procId -eq $PID) { continue }
            $command = [string]$process.CommandLine
            if ([string]::IsNullOrWhiteSpace($command)) { continue }
            if ($command -cmatch $runPattern) {
                $candidates[$procId] = 'runid'
            }
        }
    }
    $positivePorts = @($Ports | Where-Object { $_ -gt 0 } | Select-Object -Unique)
    if ($positivePorts.Count -gt 0) {
        foreach ($conn in @(Get-NetTCPConnection -State Listen -LocalPort $positivePorts -ErrorAction SilentlyContinue)) {
            $ownerPid = [int]$conn.OwningProcess
            if ($ownerPid -le 4 -or $ownerPid -eq $PID -or $candidates.ContainsKey($ownerPid)) { continue }
            $candidates[$ownerPid] = 'port-owner'
        }
    }
    foreach ($procId in @($candidates.Keys)) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
        if ($null -eq $process -or $allowed -notcontains ([string]$process.Name).ToLowerInvariant()) { $skipped++; continue }
        $command = [string]$process.CommandLine
        $normalized = $command.Replace('/', '\')
        if ($command -cnotmatch $runPattern -or $normalized.IndexOf($prefix, [StringComparison]::OrdinalIgnoreCase) -lt 0) { $skipped++; continue }
        $isMeta = $normalized.IndexOf('meta-display', [StringComparison]::OrdinalIgnoreCase) -ge 0
        if ($isMeta -ne [bool]$script:StopMetaDisplay) { $skipped++; continue }
        $identity = Get-AwxProcessIdentity -ProcessId $procId
        if ($null -eq $identity) { continue }
        $commandHash = Get-AwxSha256Hex -Bytes ([Text.Encoding]::UTF8.GetBytes($command))
        if ($commandHash -cne [string]$identity.commandHash -or
            -not (Test-AwxSameCreationDate -Left (ConvertTo-AwxUtcIso8601 -Value $process.CreationDate) -Right $identity.creationDate)) { $skipped++; continue }
        $role = Get-RagProcessRole -ProcessId $procId
        $expectedRole = if ($script:StopWear) { 'wear' } else { 'dev' }
        if ($role -ne $expectedRole) { $skipped++; continue }
        Write-RagStage 'SPRING' 'STOP' "pid=$procId via=$($candidates[$procId]) orphan-reap"
        if (-not (Stop-VerifiedProcessForce -ProcessId $procId -CreationDate $identity.creationDate -CommandHash $identity.commandHash -ProcessName $identity.processName)) { $skipped++; continue }
        Start-Sleep -Milliseconds 150
        if (Test-StopProcessAlive -ProcessId $procId -CreationDate ([string]$identity.creationDate)) { $skipped++ } else { $stopped++ }
    }
    return [pscustomobject]@{ stopped = $stopped; skipped = $skipped }
}

function Stop-OwnedTreeFallback {
    # A graceful exit may invalidate the full tree proof. Revalidate each
    # surviving manifest identity; detached JVMs still require root + runId.
    param(
        [object]$Manifest,
        [int]$LauncherPid,
        [int]$ListenerPid,
        [int[]]$Ports,
        [int]$TimeoutSeconds
    )
    $runId = [string](Get-AwxObjectProperty $Manifest 'runId')
    $stopped = 0; $skipped = 0
    $expectedRows = @()
    foreach ($roleName in @('launcher','listener')) {
        $expected = Get-AwxObjectProperty $Manifest $roleName
        if ($null -eq $expected) { $skipped++; continue }
        $expectedPid = [int](Get-AwxObjectProperty $expected 'processId')
        $requestedPid = if ($roleName -eq 'launcher') { $LauncherPid } else { $ListenerPid }
        if ($expectedPid -ne $requestedPid -or $expectedPid -le 4) { $skipped++; continue }
        $expectedRows += $expected
        if (Stop-VerifiedProcessForce -ProcessId $expectedPid -CreationDate ([string]$expected.creationDate) -CommandHash ([string]$expected.commandHash) -ProcessName ([string]$expected.processName)) {
            $stopped++
        } else { $skipped++ }
    }
    # No taskkill /T: a child PID alone does not establish run ownership.
    $sweep = Stop-StopOrphanTargets -Ports $Ports -RunId $runId
    $stopped += [int]$sweep.stopped
    $skipped += [int]$sweep.skipped
    $deadline = (Get-Date).AddSeconds([Math]::Max(1, $TimeoutSeconds))
    do {
        $remaining = @($expectedRows | Where-Object {
            Test-StopProcessAlive -ProcessId ([int]$_.processId) -CreationDate ([string]$_.creationDate) -CommandHash ([string]$_.commandHash) -ProcessName ([string]$_.processName)
        }).Count
        if ($remaining -eq 0) { break }
        Start-Sleep -Milliseconds 150
    } while ((Get-Date) -lt $deadline)
    $portsFree = Wait-AwxPortsReleased -Ports $Ports -TimeoutSeconds ([Math]::Min(10, $TimeoutSeconds))
    if (-not $portsFree) {
        $residual = Stop-StopOrphanTargets -Ports $Ports -RunId $runId -PortOwnersOnly
        $stopped += [int]$residual.stopped
        $skipped += [int]$residual.skipped
        $portsFree = Wait-AwxPortsReleased -Ports $Ports -TimeoutSeconds 5
    }
    return [pscustomobject]@{ stopped = $stopped; skipped = $skipped; remaining = $remaining; portsFree = $portsFree }
}

function Invoke-RagRuntimeStop {
    $MetaDisplay = $script:StopMetaDisplay
    $Wear = $script:StopWear
    $DryRun = $script:StopDryRun
    $TimeoutSeconds = $script:StopTimeout
    $GraceSeconds = $script:StopGrace
    if ($Wear -and -not $MetaDisplay) { $MetaDisplay = $true }
    $targetRole = if ($Wear) { 'wear' } else { 'dev' }
    $runDirectory = Join-Path $script:RagRoot ('var\rag-launcher\' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-stop-' + [guid]::NewGuid().ToString('N').Substring(0,8))
    New-Item -ItemType Directory -Path $runDirectory -Force | Out-Null
    $script:RagLog = Join-Path $runDirectory 'stop.log'
    $mutex = [Threading.Mutex]::new($false, ('Local\AWX-RAG-' + (Get-AwxCanonicalRootHash -Root $script:RagRoot).Substring(0,20)))
    $acquired = $false
    $report = [ordered]@{
        role = $targetRole; metaDisplay = [bool]$MetaDisplay; dryRun = [bool]$DryRun
        watchers = @(); stopped = @(); kept = @(); skipped = @(); failed = @()
    }
    try {
        try { $acquired = $mutex.WaitOne(20000) } catch [Threading.AbandonedMutexException] { $acquired = $true }
        if (-not $acquired -and -not $DryRun) {
            # A completed/hung wrapper can still own the mutex; reap it and retry once.
            $null = Clear-StaleRagLauncher
            try { $acquired = $mutex.WaitOne(5000) } catch [Threading.AbandonedMutexException] { $acquired = $true }
        }
        if (-not $acquired) { throw 'launcher-busy' }
        Write-RagStage 'PREFLIGHT' 'START' "role=$targetRole meta=$([bool]$MetaDisplay) dryRun=$([bool]$DryRun) logs=$runDirectory"
        $null = Invoke-RagCoordStopGate -CheckOnly:$CheckOnly -DryRun:$DryRun -UserRequestedRestart:$UserRequestedRestart

        # 1) Restart watchers first: they would relaunch a runtime on the port.
        foreach ($watcher in @(Get-StopWatchTargets)) {
            $watcherPid = [int]$watcher.processId
            # DevWatch's producer restarts dev, never wear; keep other surfaces.
            if ($Wear -or [bool]$watcher.metaDisplay -ne [bool]$MetaDisplay) {
                $report.kept += [pscustomobject]@{processId=$watcherPid;reason='watcher-outside-stop-scope'}
                continue
            }
            $entry = [ordered]@{ processId = $watcherPid; metaDisplay = [bool]$watcher.metaDisplay; result = '' }
            if ($DryRun) {
                $entry.result = 'dry-run'
                $report.watchers += [pscustomobject]$entry
                Write-RagStage 'DEV-RELOAD' 'DRYRUN' "pid=$watcherPid meta=$([bool]$watcher.metaDisplay) would stop restart watcher"
                continue
            }
            $grace = Invoke-StopGracefulWindow -ProcessId $watcherPid -CreationDate $watcher.creationDate -CommandHash $watcher.commandHash -ProcessName $watcher.processName
            if (Wait-StopProcessExit -ProcessId $watcherPid -CreationDate $watcher.creationDate -Seconds $GraceSeconds) {
                $entry.result = 'stopped-graceful'
                Write-RagStage 'DEV-RELOAD' 'STOP' "pid=$watcherPid meta=$([bool]$watcher.metaDisplay) graceful"
            } elseif (Stop-VerifiedProcessForce -ProcessId $watcherPid -CreationDate $watcher.creationDate -CommandHash $watcher.commandHash -ProcessName $watcher.processName) {
                [void](Wait-StopProcessExit -ProcessId $watcherPid -CreationDate $watcher.creationDate -Seconds 10)
                $entry.result = 'stopped-forced'
                Write-RagStage 'DEV-RELOAD' 'STOP' "pid=$watcherPid meta=$([bool]$watcher.metaDisplay) forced"
            } else {
                $entry.result = 'failed'
                Write-RagStage 'DEV-RELOAD' 'FAILED' "pid=$watcherPid could not stop restart watcher"
            }
            $report.watchers += [pscustomobject]$entry
        }
        if (@($report.watchers).Count -eq 0) { Write-RagStage 'DEV-RELOAD' 'INFO' 'no restart watchers running' }

        # 2) Owned runtime targets: manifest + live identity proof, strict role scope.
        $candidates = @(Get-RagSpringCandidates)
        $scope = @($candidates | Where-Object { [bool](Get-AwxObjectProperty $_ 'metaDisplay') -eq [bool]$MetaDisplay })
        $targets = @()
        foreach ($candidate in $scope) {
            $candPid = [int](Get-AwxObjectProperty $candidate 'processId')
            $candRole = [string](Get-AwxObjectProperty $candidate 'role')
            if (($candRole -eq 'wear') -ne [bool]$Wear) {
                $other = if ($candRole -eq 'wear') { 'Close-Meta-Display.bat' } else { 'Close-RAG.bat' }
                $report.kept += [pscustomobject]@{ processId = $candPid; reason = "role=$candRole belongs to $other" }
                Write-RagStage 'SPRING' 'KEEP' "pid=$candPid port=$((Get-AwxObjectProperty $candidate 'port')) role=$candRole (use $other)"
                continue
            }
            $targets += $candidate
        }
        $processedRunIds = @{}
        foreach ($candidate in $targets) {
            $candPid = [int](Get-AwxObjectProperty $candidate 'processId')
            $candPort = [int](Get-AwxObjectProperty $candidate 'port')
            $manifest = Find-RagRuntimeManifest -ProcessId $candPid
            if ($null -eq $manifest) {
                $report.skipped += [pscustomobject]@{ processId = $candPid; reason = 'ownership-unproven (no manifest)' }
                Write-RagStage 'SPRING' 'SKIP' "pid=$candPid port=$candPort ownership-unproven; left running"
                continue
            }
            $runId = [string](Get-AwxObjectProperty $manifest 'runId')
            if ($processedRunIds.ContainsKey($runId)) { continue }
            $processedRunIds[$runId] = $true
            $validation = Test-AwxOwnedRuntimeIdentity -Manifest $manifest -Root $script:RagRoot
            if (-not $validation.ok) {
                $report.skipped += [pscustomobject]@{ processId = $candPid; reason = "ownership-check-$([string]$validation.reason)" }
                Write-RagStage 'SPRING' 'SKIP' "pid=$candPid runId=$runId reason=$([string]$validation.reason); left running"
                continue
            }
            $launcherPid = [int]$validation.launcherPid
            $listenerPid = [int]$validation.listenerPid
            if ($DryRun) {
                Write-RagStage 'SPRING' 'DRYRUN' "pid=$candPid runId=$runId role=$targetRole owned; would stop launcher=$launcherPid listener=$listenerPid ports=$($validation.ports -join ',')"
                $report.stopped += [pscustomobject]@{ runId = $runId; listenerPid = $listenerPid; result = 'dry-run' }
                continue
            }
            $tree = @(Get-AwxDescendantProcessRows -RootProcessId $launcherPid)
            $gracefulExited = 0
            foreach ($row in $tree) {
                if ([int]$row.processId -notin @($launcherPid,$listenerPid)) { continue }
                $expected = if ([int]$row.processId -eq $listenerPid) { $manifest.listener } else { $manifest.launcher }
                if ((Invoke-StopGracefulWindow -ProcessId ([int]$row.processId) -CreationDate ([string]$expected.creationDate) -CommandHash ([string]$expected.commandHash) -ProcessName ([string]$expected.processName)) -eq 'close-requested') {
                    if (Wait-StopProcessExit -ProcessId ([int]$row.processId) -CreationDate ([string]$row.creationDate) -Seconds $GraceSeconds) { $gracefulExited++ }
                }
            }
            $stop = Stop-AwxOwnedRuntime -Manifest $manifest -Root $script:RagRoot -TimeoutSeconds $TimeoutSeconds
            $result = [ordered]@{
                runId = $runId; launcherPid = $launcherPid; listenerPid = $listenerPid
                gracefulExited = $gracefulExited; forced = 0; skippedDescendants = 0; remaining = 0; portsFree = $false; result = ''
            }
            if ($stop.ok) {
                $result.forced = [int]$stop.stoppedProcessCount
                $result.skippedDescendants = [int]$stop.skippedDescendantCount
                $result.portsFree = $true
                $result.result = 'stopped'
                Write-RagStage 'SPRING' 'STOP' "runId=$runId listener=$listenerPid graceful=$gracefulExited forced=$($stop.stoppedProcessCount) skippedDesc=$($stop.skippedDescendantCount)"
            } else {
                $fallback = Stop-OwnedTreeFallback -Manifest $manifest -LauncherPid $launcherPid -ListenerPid $listenerPid -Ports @($validation.ports) -TimeoutSeconds $TimeoutSeconds
                $result.forced = [int]$fallback.stopped
                $result.skippedDescendants = [int]$fallback.skipped
                $result.remaining = [int]$fallback.remaining
                $result.portsFree = [bool]$fallback.portsFree
                if ($fallback.remaining -eq 0 -and $fallback.portsFree) {
                    $result.result = 'stopped-partial-graceful'
                    Write-RagStage 'SPRING' 'STOP' "runId=$runId listener=$listenerPid graceful=$gracefulExited forced=$($fallback.stopped) skippedDesc=$($fallback.skipped) (post-graceful bounded stop)"
                } else {
                    $result.result = 'failed'
                    Write-RagStage 'SPRING' 'FAILED' "runId=$runId listener=$listenerPid remaining=$($fallback.remaining) portsFree=$($fallback.portsFree) reason=$([string]$stop.reason)"
                }
            }
            if ($result.result -eq 'failed') { $report.failed += [pscustomobject]$result } else { $report.stopped += [pscustomobject]$result }
        }
        if ($targets.Count -eq 0) { Write-RagStage 'SPRING' 'INFO' "no $targetRole meta-display runtime running" }

        # 3) Post-verify: target scope must be clean before reporting success.
        $post = @()
        if (-not $DryRun) {
            $post = @(Get-RagSpringCandidates | Where-Object {
                [bool](Get-AwxObjectProperty $_ 'metaDisplay') -eq [bool]$MetaDisplay -and
                (((Get-AwxObjectProperty $_ 'role') -eq 'wear') -eq [bool]$Wear)
            })
            foreach ($leftover in $post) {
                $leftPid = [int](Get-AwxObjectProperty $leftover 'processId')
                if (@($report.failed | Where-Object { $_.listenerPid -eq $leftPid -or $_.launcherPid -eq $leftPid }).Count -gt 0) { continue }
                $report.failed += [pscustomobject]@{ runId = ''; processId = $leftPid; result = 'still-running' }
                Write-RagStage 'SPRING' 'FAILED' "pid=$leftPid still running after stop attempt"
            }
        }

        # 4) Shared/foreign processes: report, never touch.
        $ollamaPorts = @(11434, 11435)
        if ($env:OLLAMA_HOST -match ':(\d{1,5})/?$') { $ollamaPorts = @([int]$Matches[1]) + $ollamaPorts }
        foreach ($ollamaPort in @($ollamaPorts | Select-Object -Unique)) {
            try {
                $owner = Get-RagPortOwner -Port $ollamaPort
                if ($null -ne $owner -and [string]$owner.processName -match '^(?i:ollama)') {
                    $report.kept += [pscustomobject]@{ processId = [int]$owner.processId; reason = "shared Ollama port=$ollamaPort; not launcher-owned" }
                    Write-RagStage 'OLLAMA' 'KEEP' "port=$ollamaPort pid=$($owner.processId) shared; left running"
                }
            } catch { }
        }
        $siblings = @($candidates | Where-Object { [bool](Get-AwxObjectProperty $_ 'metaDisplay') -ne [bool]$MetaDisplay })
        foreach ($sibling in $siblings) {
            $report.kept += [pscustomobject]@{ processId = [int](Get-AwxObjectProperty $sibling 'processId'); reason = 'non-meta-display runtime; not started by these BATs' }
        }

        $watchersLeft = @()
        if (-not $DryRun -and -not $Wear) { $watchersLeft = @(Get-StopWatchTargets | Where-Object { [bool]$_.metaDisplay -eq [bool]$MetaDisplay }) }
        # Success requires: no failures, nothing target-scoped still running
        # (covers skipped-unproven leftovers), and no restart watcher alive.
        $ok = ($report.failed.Count -eq 0 -and $post.Count -eq 0 -and $watchersLeft.Count -eq 0)
        $status = if ($DryRun) { 'dry-run' } elseif ($ok) { if ($report.stopped.Count -eq 0 -and $report.watchers.Count -eq 0) { 'already-stopped' } else { 'stopped' } } else { 'incomplete' }
        Write-AwxJsonAtomic -Path (Join-Path $runDirectory 'result.json') -Data ([ordered]@{
            schemaVersion = 'awx.rag_stop.v1'; ok = $ok; status = $status; role = $targetRole
            watchers = $report.watchers; stopped = $report.stopped; kept = $report.kept
            skipped = $report.skipped; failed = $report.failed; logDirectory = $runDirectory
        })
        Write-RagStage 'RESULT' $(if ($ok) { 'OK' } else { 'FAILED' }) "status=$status stopped=$($report.stopped.Count) kept=$($report.kept.Count) skipped=$($report.skipped.Count) failed=$($report.failed.Count) log=$runDirectory"
        return $(if ($ok) { 0 } else { 1 })
    } catch {
        $reason = $_.Exception.Message
        if ($reason -notmatch '^[a-z0-9-]{1,100}$') { $reason = 'stop-unexpected-error' }
        Write-RagStage $script:RagStage 'FAILED' "reason=$reason log=$script:RagLog"
        return 1
    } finally {
        if ($acquired) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

if ($MyInvocation.InvocationName -ne '.') { exit (Invoke-RagRuntimeStop) }
