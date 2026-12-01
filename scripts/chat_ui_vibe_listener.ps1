param(
    [int]$Port = 18166,
    [ValidateSet('chat-ui', 'meta-display', 'rag-studio')]
    [string]$UiSurface = 'chat-ui',
    [ValidatePattern('^(?:[A-Za-z0-9][A-Za-z0-9._-]*(?:,[A-Za-z0-9][A-Za-z0-9._-]*)*)?$')]
    [string]$SpringProfile = '',
    [ValidatePattern('^[a-z][a-z0-9-]{0,31}$')]
    [string]$RuntimeRole = 'dev',
    [int]$ManagementPort = 0,
    [int]$NettyPort = 0,
    [int[]]$ProtectedPorts = @(),
    [switch]$CloseConflictingListener,
    [switch]$FixedPorts,
    [switch]$PlanOnly,
    [switch]$SkipVerification,
    [string[]]$VerificationTasks = @("checkLangchain4jVersionPurity", "checkSourceSetHygiene", "compileJava"),
    [string]$StatePath = "var\codex-runtime\chat-ui-current.json",
    [string]$BuildHostId = "desktop-vibe",
    [string]$ProjectCacheDir = "",
    [string]$GradleUserHome = "",
    [string]$OutDir = "build\codex-smoke",
    [int]$ReadyTimeoutSeconds = 90,
    [switch]$NoGpu
)

$ErrorActionPreference = "Stop"
$script:ListenerPhases = [Collections.Generic.List[object]]::new()
$script:ListenerPhaseCoverage = [ordered]@{verification='NOT_REACHED';'verified-cleanup'='NOT_REACHED';
    'boot-and-http-probe'='NOT_REACHED';'fresh-runtime-provenance'='NOT_REACHED'}
$script:ListenerCleanupOutcomes = [ordered]@{priorRuntime='NOT_REACHED';newRuntime='NOT_REACHED'}
$script:ListenerNoGpu = [bool]$NoGpu
$lifecyclePath = Join-Path $PSScriptRoot "chat_ui_vibe_lifecycle.ps1"
if (-not (Test-Path -LiteralPath $lifecyclePath -PathType Leaf)) {
    throw "lifecycle-library-missing"
}
. $lifecyclePath

$cnfHelperPath = Join-Path $PSScriptRoot "ask_jvm_classpath_receipt.ps1"
if (Test-Path -LiteralPath $cnfHelperPath -PathType Leaf) {
    . $cnfHelperPath
}

$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$currentRoot = (Resolve-Path -LiteralPath (Get-Location).Path).Path
if (-not $currentRoot.Equals($root, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "canonical-root-mismatch"
}
# Public main is started by the runtime manager. Preserve the explicit wear
# launcher while preventing development bootRun from taking over these ports.
if ($RuntimeRole -ne 'wear') {
    $ProtectedPorts += @(18180, 18181, 18182)
}
$listenerWatchTargets = @()
if ($script:ListenerNoGpu) {
    try { $listenerWatchTargets = @(Get-StopWatchTargets -RequireEvidence -Root $root) }
    catch {
        if ($_.Exception.Message -eq 'no-gpu-watchers-unproven' -and
            $_.Exception.Data['RagNoGpuWatcherReason'] -eq 'scan-unavailable' -and
            -not (Test-Path -LiteralPath (Join-Path $root 'var\meta-display.local.properties') -PathType Leaf)) {
            Write-Warning 'gpu watcher scan unproven and local ASR config absent; continuing (a proven dev_reload_watch.ps1 still refuses NoGpu)'
        } else { throw }
    }
}
if ($script:ListenerNoGpu -and $listenerWatchTargets.Count -gt 0) { throw 'no-gpu-existing-devwatch' }

function Resolve-AwxRootedPath {
    param([string]$Path)

    if ([System.IO.Path]::IsPathRooted($Path)) {
        return [System.IO.Path]::GetFullPath($Path)
    }
    return [System.IO.Path]::GetFullPath((Join-Path $root $Path))
}

$resolvedOutDir = Resolve-AwxRootedPath -Path $OutDir
$resolvedStatePath = Resolve-AwxRootedPath -Path $StatePath
$pagePath = if ($UiSurface -eq 'meta-display') { '/assets/display/index.html' } elseif ($UiSurface -eq 'rag-studio') { '/assets/interview/studio.html' } else { '/chat-ui' }
$sourceAssetPath = if ($UiSurface -eq 'meta-display') { 'main\resources\static\assets\display\app.js' } elseif ($UiSurface -eq 'rag-studio') { 'main\resources\static\assets\interview\studio.js' } else { 'main\resources\static\js\chat.js' }

function Write-Json {
    param([System.Collections.IDictionary]$Data)

    $Data['uiSurface'] = $UiSurface
    $Data['springProfile'] = $SpringProfile
    $Data['selectedExecutionPath'] = 'bootRun'
    $Data['sourceClassResourceBinding'] = 'NOT_VERIFIED_BY_LAUNCHER'
    $Data['phaseTimings'] = @($script:ListenerPhases.ToArray())
    $Data['phaseCoverage'] = $script:ListenerPhaseCoverage
    $Data['cleanupOutcomes'] = $script:ListenerCleanupOutcomes
    $Data['readiness'] = [ordered]@{httpProbe=$(if ($Data['status'] -eq 'listener-ready') { 'PASS' } else { 'NOT_PROVEN' });
        changedAssetBundle='NOT_RUN';browserFirstFrame='NOT_RUN';lens600x600='NOT_RUN';modelGeneration='NOT_RUN'}
    $json = $Data | ConvertTo-Json -Depth 8 -Compress
    $resultPort = 0
    if ($Data.Contains("selectedPorts")) {
        $selectedPortsValue = $Data["selectedPorts"]
        $serverValue = Get-AwxObjectProperty -Object $selectedPortsValue -Name "server"
        if ($null -ne $serverValue) {
            $resultPort = [int]$serverValue
        }
    }
    if ($resultPort -le 0 -and $Data.Contains("port")) {
        $resultPort = [int]$Data["port"]
    }
    if ($resultPort -le 0) {
        $resultPort = [int]$Port
    }
    if (-not [string]::IsNullOrWhiteSpace($resolvedOutDir)) {
        New-Item -ItemType Directory -Force -Path $resolvedOutDir | Out-Null
        $resultFileName = if ($resultPort -gt 0) {
            "chat-ui-vibe-listener-$resultPort.result.json"
        } else {
            "chat-ui-vibe-listener.result.json"
        }
        Write-AwxJsonAtomic `
            -Path (Join-Path $resolvedOutDir $resultFileName) `
            -Data $Data
    }
    [Console]::Out.WriteLine($json)
}

function Start-ChatUiListener {
    param(
        [int]$ServerPort,
        [int]$ManagementPort,
        [int]$NettyPort,
        [string]$RunId,
        [string]$RuntimeRole,
        [string]$CacheDir,
        [string]$LogDir,
        [int]$TimeoutSeconds
    )

    $listenerWatchTargets = @()
    if ($script:ListenerNoGpu) {
        try { $listenerWatchTargets = @(Get-StopWatchTargets -RequireEvidence -Root $root) }
        catch {
            if ($_.Exception.Message -eq 'no-gpu-watchers-unproven' -and
                $_.Exception.Data['RagNoGpuWatcherReason'] -eq 'scan-unavailable' -and
                -not (Test-Path -LiteralPath (Join-Path $root 'var\meta-display.local.properties') -PathType Leaf)) {
                Write-Warning 'gpu watcher scan unproven and local ASR config absent; continuing (a proven dev_reload_watch.ps1 still refuses NoGpu)'
            } else { throw }
        }
    }
    if ($script:ListenerNoGpu -and $listenerWatchTargets.Count -gt 0) { throw 'no-gpu-existing-devwatch' }
    # Refresh at the actual launch boundary; recovery from a long-lived shell
    # must use current Windows settings instead of its inherited credentials.
    . (Join-Path $PSScriptRoot 'use_project_keys.ps1') -Root $root -Runtime | Out-Null
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $outLog = Join-Path $LogDir "chat-ui-vibe-listener-$ServerPort.out.log"
    $errLog = Join-Path $LogDir "chat-ui-vibe-listener-$ServerPort.err.log"
    $pidFile = Join-Path $LogDir "chat-ui-vibe-listener-$ServerPort.pid"
    $applicationArgs = "--server.port=$ServerPort --management.server.port=$ManagementPort --netty.port=$NettyPort --awx.runtime.run-id=$RunId --awx.runtime.role=$RuntimeRole"
    if ($SpringProfile) {
        $applicationArgs += " --spring.profiles.active=$SpringProfile"
    }
    if ($script:ListenerNoGpu) {
        $applicationArgs += ' --local-llm.enabled=false --local-llm.autostart=false --awx.runtime.no-gpu=true'
    }
    # Per-launch debug loggers only (process-env, set by debug_rag_stack.ps1 /
    # Debug-*.bat, never persisted). Entries become visible --logging.level.*
    # JVM args so diagnostics can prove whether verbose logging was applied.
    foreach ($entry in @($env:AWX_RAG_DEBUG_LOGGERS -split '[;,]' | Select-Object -First 8)) {
        if ([string]::IsNullOrWhiteSpace($entry)) { continue }
        if ($entry.Trim() -match '^([A-Za-z0-9][A-Za-z0-9._-]{0,119})=(TRACE|DEBUG|INFO|WARN|ERROR)$') {
            $applicationArgs += " --logging.level.$($Matches[1])=$($Matches[2])"
        }
    }
    $args = @(
        "bootRun",
        "--no-daemon",
        "-x",
        "test",
        "--project-cache-dir",
        $CacheDir,
        "--args=`"$applicationArgs`""
    )
    $launchBoundaryUtc = (Get-Date).ToUniversalTime()
    $priorAsrDevice = [Environment]::GetEnvironmentVariable('CONVERSATE_ASR_DEVICE','Process')
    $priorCudaDevices = [Environment]::GetEnvironmentVariable('CUDA_VISIBLE_DEVICES','Process')
    try {
        if ($script:ListenerNoGpu) {
            [Environment]::SetEnvironmentVariable('CONVERSATE_ASR_DEVICE','cpu','Process')
            [Environment]::SetEnvironmentVariable('CUDA_VISIBLE_DEVICES','-1','Process')
        }
        $proc = Start-Process -FilePath (Join-Path $root "gradlew.bat") `
        -ArgumentList $args `
        -WorkingDirectory $root `
        -PassThru `
        -RedirectStandardOutput $outLog `
        -RedirectStandardError $errLog `
        -WindowStyle Hidden
    } finally {
        if ($script:ListenerNoGpu) {
            [Environment]::SetEnvironmentVariable('CONVERSATE_ASR_DEVICE',$priorAsrDevice,'Process')
            [Environment]::SetEnvironmentVariable('CUDA_VISIBLE_DEVICES',$priorCudaDevices,'Process')
        }
    }
    $launcherIdentity = $null
    $identityDeadline = (Get-Date).AddSeconds(3)
    while ((Get-Date) -lt $identityDeadline -and $null -eq $launcherIdentity) {
        $launcherIdentity = Get-AwxProcessIdentity -ProcessId $proc.Id
        if ($null -eq $launcherIdentity) {
            Start-Sleep -Milliseconds 50
        }
    }
    if ($null -eq $launcherIdentity) {
        if (-not $proc.HasExited) {
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        }
        throw "launcher-identity-missing"
    }
    Set-Content -LiteralPath $pidFile -Value ([string]$proc.Id) -Encoding ASCII
    try {
        $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
        $probeUrl = "http://127.0.0.1:$ServerPort${pagePath}?codexSmoke=vibe-listener"
        while ((Get-Date) -lt $deadline) {
            $proc.Refresh()
            if ($proc.HasExited) {
                throw "bootRun-exited-before-ready"
            }
            try {
                $response = Invoke-WebRequest -Uri $probeUrl -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
                if ([int]$response.StatusCode -ge 200 -and [int]$response.StatusCode -lt 500) {
                    return [pscustomobject][ordered]@{
                        processId = [int]$proc.Id
                        launcherIdentity = $launcherIdentity
                        launchBoundaryUtc = $launchBoundaryUtc.ToString("o")
                        url = $probeUrl
                        outLog = ConvertTo-AwxRelativePath -Root $root -Path $outLog
                        errLog = ConvertTo-AwxRelativePath -Root $root -Path $errLog
                        pidFile = ConvertTo-AwxRelativePath -Root $root -Path $pidFile
                        statusCode = [int]$response.StatusCode
                    }
                }
            } catch {
                Start-Sleep -Milliseconds 750
            }
        }
        throw "chat-ui-listener-readiness-timeout"
    } catch {
        Stop-AwxStartedProcessTree -LauncherIdentity $launcherIdentity -TimeoutSeconds 15 | Out-Null
        throw
    }
}

function Get-AwxManifestFingerprint {
    param([object]$Manifest)

    if ($null -eq $Manifest) {
        return "absent"
    }
    $json = $Manifest | ConvertTo-Json -Depth 12 -Compress
    return Get-AwxSha256Hex -Bytes ([System.Text.Encoding]::UTF8.GetBytes([string]$json))
}

$protected = @(Get-AwxProtectedPorts -AdditionalPorts $ProtectedPorts)
$prior = Read-AwxRuntimeManifest -Path $resolvedStatePath
$priorFingerprint = Get-AwxManifestFingerprint -Manifest $prior
$ownedIdentity = if ($null -ne $prior) {
    Test-AwxOwnedRuntimeIdentity -Manifest $prior -Root $root
} else {
    $null
}
if ($null -ne $prior -and -not $ownedIdentity.ok) {
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = $false
        status = "owned-runtime-attribution-failed"
        mutationAllowed = $false
        reason = [string]$ownedIdentity.reason
        port = [int]$Port
        priorManifestPresent = $true
        nextAction = "remove_or_repair_owned_manifest_after_manual_owner_verification"
    }
    exit 3
}

$reusable = if ($null -ne $ownedIdentity -and $ownedIdentity.ok) {
    @(
        [int](Get-AwxObjectProperty -Object $prior.ports -Name "server"),
        [int](Get-AwxObjectProperty -Object $prior.ports -Name "management"),
        [int](Get-AwxObjectProperty -Object $prior.ports -Name "netty")
    ) | Where-Object { $_ -gt 0 }
} else {
    @()
}
if ($RuntimeRole -ne 'wear' -and ($reusable | Where-Object { $_ -in @(18180, 18181, 18182) })) {
    throw 'managed-main-runtime-requires-owner-handoff'
}
$portPlan = Resolve-AwxRuntimePorts `
    -ServerPort $Port `
    -ManagementPort $ManagementPort `
    -NettyPort $NettyPort `
    -ProtectedPorts $protected `
    -ReusableOwnedPorts $reusable `
    -FixedPorts:$FixedPorts

if (-not $portPlan.ok -or $PlanOnly) {
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = [bool]$portPlan.ok
        status = [string]$portPlan.status
        mutationAllowed = $false
        compatibilityCloseRequested = [bool]$CloseConflictingListener
        selectedPorts = [ordered]@{
            server = [int]$portPlan.serverPort
            management = [int]$portPlan.managementPort
            netty = [int]$portPlan.nettyPort
        }
        protectedPorts = @($protected)
        replacementCount = [int]$portPlan.replacementCount
        replacementReasons = @($portPlan.replacementReasons)
        priorManifestPresent = $null -ne $prior
        statePath = ConvertTo-AwxRelativePath -Root $root -Path $resolvedStatePath
        nextAction = if ($portPlan.ok) { "run_verified_restart" } else { "resolve_port_or_owner_conflict" }
    }
    if ($portPlan.ok) { exit 0 } else { exit 2 }
}

if (-not $GradleUserHome) {
    $GradleUserHome = Join-Path $env:USERPROFILE ".gradle-awx-desktop"
}
if (-not $ProjectCacheDir) {
    $ProjectCacheDir = Join-Path $env:USERPROFILE ".awx-gradle-project-cache\$BuildHostId"
}
New-Item -ItemType Directory -Force -Path $GradleUserHome, $ProjectCacheDir, $resolvedOutDir | Out-Null
$env:AWX_AGENT_HOST = "desktop"
$env:AWX_SPLIT_BUILD_OUTPUTS = "1"
$env:AWX_BUILD_HOST_ID = $BuildHostId
$env:GRADLE_USER_HOME = $GradleUserHome

# Even an exception before Write-Json must leave the entered/not-reached phases
# and cleanup uncertainty. This outer finally never retries a failed action.
try {
$verifyOut = Join-Path $resolvedOutDir "chat-ui-vibe-verification.out.log"
$verifyErr = Join-Path $resolvedOutDir "chat-ui-vibe-verification.err.log"
$verificationStartedUtc = (Get-Date).ToUniversalTime().ToString('o')
$verificationClock = [Diagnostics.Stopwatch]::StartNew()
$verification = $null
$verificationReturned = $false
try {
$verification = if ($SkipVerification) {
    [pscustomobject][ordered]@{
        exitCode = 0
        status = "skipped-explicitly"
        taskCount = 0
        outLog = ""
        errLog = ""
    }
} else {
    Invoke-AwxGradleVerification `
        -Root $root `
        -GradlePath (Join-Path $root "gradlew.bat") `
        -Tasks $VerificationTasks `
        -ProjectCacheDir $ProjectCacheDir `
        -OutLog $verifyOut `
        -ErrLog $verifyErr
}
$verificationReturned = $true
} finally {
$verificationClock.Stop()
$verificationExitValue = $verification.exitCode
# Admission and diagnostics use the same uncoerced value. In particular, null,
# Boolean false, string "0" and floating zero must never become successful 0.
$verificationExitIsInteger = $null -ne $verificationExitValue -and (@([sbyte], [byte], [int16], [uint16], [int32], [uint32], [int64], [uint64]) -contains $verificationExitValue.GetType())
$verificationExitAccepted = $verificationReturned -and $verificationExitIsInteger -and $verificationExitValue -eq 0
$verificationExitEvidence = if ($verificationExitIsInteger) { 'integer' } elseif ($null -eq $verificationExitValue) { 'missing-or-null' } elseif ($verificationExitValue -is [bool]) { 'boolean' } else { 'non-integer' }
$verificationStatus = if (-not $verificationReturned) { 'FAIL' } elseif (-not $verificationExitIsInteger) { 'UNKNOWN' } elseif (-not $verificationExitAccepted) { 'FAIL' } elseif ($SkipVerification) { 'SKIPPED' } else { 'PASS' }
$script:ListenerPhaseCoverage['verification'] = $verificationStatus
$script:ListenerPhases.Add([ordered]@{phase='verification';startedAtUtc=$verificationStartedUtc;
    endedAtUtc=(Get-Date).ToUniversalTime().ToString('o');elapsedMs=$verificationClock.Elapsed.TotalMilliseconds;
    status=$verificationStatus;executionOutcome=$(if ($verificationReturned) { 'RETURNED' } else { 'THREW' });
    actualExitCode=$(if ($verificationExitIsInteger) { $verificationExitValue } else { $null });verificationExitEvidence=$verificationExitEvidence})
}
if (-not $verificationExitAccepted) {
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = $false
        status = "verification-failed"
        mutationAllowed = $false
        verificationStatus = [string]$verification.status
        verificationExitStatus = $verificationStatus
        verificationExitEvidence = $verificationExitEvidence
        verificationTaskCount = [int]$verification.taskCount
        selectedPorts = [ordered]@{
            server = [int]$portPlan.serverPort
            management = [int]$portPlan.managementPort
            netty = [int]$portPlan.nettyPort
        }
        protectedPorts = @($protected)
        nextAction = "fix_verification_before_runtime_cleanup"
    }
    exit 3
}

$priorAfterVerification = Read-AwxRuntimeManifest -Path $resolvedStatePath
if ((Get-AwxManifestFingerprint -Manifest $priorAfterVerification) -cne $priorFingerprint) {
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = $false
        status = "owned-runtime-attribution-failed"
        mutationAllowed = $false
        reason = "manifest-changed-after-verification"
        selectedPorts = [ordered]@{
            server = [int]$portPlan.serverPort
            management = [int]$portPlan.managementPort
            netty = [int]$portPlan.nettyPort
        }
        protectedPorts = @($protected)
        nextAction = "re-run_after_manifest_owner_is_stable"
    }
    exit 3
}
$priorStateSha256 = if (Test-Path -LiteralPath $resolvedStatePath -PathType Leaf) {
    Get-AwxFileSha256Hex -Path $resolvedStatePath
} else {
    ""
}

$protected = @(Get-AwxProtectedPorts -AdditionalPorts $ProtectedPorts)
$ownedIdentityAfterVerification = if ($null -ne $priorAfterVerification) {
    Test-AwxOwnedRuntimeIdentity -Manifest $priorAfterVerification -Root $root
} else {
    $null
}
if ($null -ne $priorAfterVerification -and -not $ownedIdentityAfterVerification.ok) {
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = $false
        status = "owned-runtime-attribution-failed"
        mutationAllowed = $false
        reason = [string]$ownedIdentityAfterVerification.reason
        selectedPorts = [ordered]@{
            server = [int]$portPlan.serverPort
            management = [int]$portPlan.managementPort
            netty = [int]$portPlan.nettyPort
        }
        protectedPorts = @($protected)
        nextAction = "re-run_after_manifest_owner_is_stable"
    }
    exit 3
}
$reusableAfterVerification = if ($null -ne $ownedIdentityAfterVerification -and $ownedIdentityAfterVerification.ok) {
    @($ownedIdentityAfterVerification.ports)
} else {
    @()
}
$portPlan = Resolve-AwxRuntimePorts `
    -ServerPort $Port `
    -ManagementPort $ManagementPort `
    -NettyPort $NettyPort `
    -ProtectedPorts $protected `
    -ReusableOwnedPorts $reusableAfterVerification `
    -FixedPorts:$FixedPorts
if (-not $portPlan.ok) {
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = $false
        status = [string]$portPlan.status
        mutationAllowed = $false
        selectedPorts = [ordered]@{
            server = [int]$portPlan.serverPort
            management = [int]$portPlan.managementPort
            netty = [int]$portPlan.nettyPort
        }
        protectedPorts = @($protected)
        nextAction = "resolve_port_conflict_after_verification"
    }
    exit 2
}

$cleanupClock = [Diagnostics.Stopwatch]::StartNew()
$cleanupStartedUtc = (Get-Date).ToUniversalTime().ToString('o')
$cleanup = $null
$cleanupCompleted = $false
$script:ListenerCleanupOutcomes['priorRuntime'] = 'UNKNOWN'
try {
$cleanup = Invoke-AwxVerifiedCleanup `
    -VerificationExitCode ([int]$verificationExitValue) `
    -Manifest $priorAfterVerification `
    -Root $root
$cleanupObservedStatus = [string]$cleanup.status
if (-not [string]::IsNullOrWhiteSpace($cleanupObservedStatus)) { $script:ListenerCleanupOutcomes['priorRuntime'] = $cleanupObservedStatus }
$priorCleanup = ConvertTo-AwxCleanupEvidence -Cleanup $cleanup
$cleanupCompleted = $true
} finally {
$cleanupClock.Stop()
$cleanupStatus = if ($cleanupCompleted -and $cleanup.ok) { 'PASS' } else { 'FAIL' }
$script:ListenerPhaseCoverage['verified-cleanup'] = $cleanupStatus
$script:ListenerPhases.Add([ordered]@{phase='verified-cleanup';status=$cleanupStatus;startedAtUtc=$cleanupStartedUtc;
    endedAtUtc=(Get-Date).ToUniversalTime().ToString('o');elapsedMs=$cleanupClock.Elapsed.TotalMilliseconds;
    executionOutcome=$(if ($cleanupCompleted) { 'RETURNED' } else { 'THREW' });cleanupOutcome=$script:ListenerCleanupOutcomes['priorRuntime']})
}
if (-not $cleanup.ok) {
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = $false
        status = [string]$cleanup.status
        mutationAllowed = $false
        priorCleanup = $priorCleanup
        selectedPorts = [ordered]@{
            server = [int]$portPlan.serverPort
            management = [int]$portPlan.managementPort
            netty = [int]$portPlan.nettyPort
        }
        protectedPorts = @($protected)
        nextAction = "inspect_owned_runtime_cleanup_evidence"
    }
    exit 3
}

$manifestConsumption = Move-AwxConsumedRuntimeManifest `
    -Path $resolvedStatePath `
    -ExpectedSha256 $priorStateSha256
if (-not $manifestConsumption.ok) {
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = $false
        status = [string]$manifestConsumption.status
        mutationAllowed = [string]$cleanup.status -eq "owned-runtime-stopped"
        priorRuntimeStatus = [string]$cleanup.status
        priorCleanup = $priorCleanup
        selectedPorts = [ordered]@{
            server = [int]$portPlan.serverPort
            management = [int]$portPlan.managementPort
            netty = [int]$portPlan.nettyPort
        }
        protectedPorts = @($protected)
        nextAction = "verify_runtime_manifest_owner_before_retry"
    }
    exit 3
}

$runId = "awx-chat-runtime-" + [guid]::NewGuid().ToString("N")
$started = $null
$bootClock = [Diagnostics.Stopwatch]::StartNew()
try {
    $started = Start-ChatUiListener `
        -ServerPort ([int]$portPlan.serverPort) `
        -ManagementPort ([int]$portPlan.managementPort) `
        -NettyPort ([int]$portPlan.nettyPort) `
        -RunId $runId `
        -RuntimeRole $RuntimeRole `
        -CacheDir $ProjectCacheDir `
        -LogDir $resolvedOutDir `
        -TimeoutSeconds $ReadyTimeoutSeconds
    $script:ListenerCleanupOutcomes['newRuntime'] = 'NOT_REQUESTED'
    $bootClock.Stop()
    $script:ListenerPhaseCoverage['boot-and-http-probe'] = 'PASS'
    $script:ListenerPhases.Add([ordered]@{phase='boot-and-http-probe';status='PASS';elapsedMs=$bootClock.Elapsed.TotalMilliseconds})
} catch {
    $script:ListenerCleanupOutcomes['newRuntime'] = 'UNKNOWN'
    $bootClock.Stop()
    $script:ListenerPhaseCoverage['boot-and-http-probe'] = 'FAIL'
    $script:ListenerPhases.Add([ordered]@{phase='boot-and-http-probe';status='FAIL';elapsedMs=$bootClock.Elapsed.TotalMilliseconds})
    $startError = [string]$_.Exception.Message
    $listenerOutLog = Join-Path $resolvedOutDir ("chat-ui-vibe-listener-{0}.out.log" -f [int]$portPlan.serverPort)
    $listenerErrLog = Join-Path $resolvedOutDir ("chat-ui-vibe-listener-{0}.err.log" -f [int]$portPlan.serverPort)
    $listenerPidFile = Join-Path $resolvedOutDir ("chat-ui-vibe-listener-{0}.pid" -f [int]$portPlan.serverPort)
    # A compiler diagnostic inside bootRun is a verification defect surfacing
    # late; keep it distinct from a pure boot/readiness failure.
    $compileAtBoot = $false
    $jvmClassFailure = $null
    $jvmClassFailurePath = Join-Path $resolvedOutDir ("chat-ui-vibe-listener-{0}.class-failure.json" -f [int]$portPlan.serverPort)
    if (Test-Path -LiteralPath $listenerErrLog -PathType Leaf) {
        $compileAtBoot = [bool](Select-String -LiteralPath $listenerErrLog -Pattern '\.(java|kt|groovy|scala):\d+(:\d+)?:\s*error\b' -CaseSensitive -Quiet -ErrorAction SilentlyContinue) -or
            [bool](Select-String -LiteralPath $listenerErrLog -Pattern '^\s*\d+\s+errors?\s*$' -Quiet -ErrorAction SilentlyContinue)
        if (Get-Command New-AwxJvmClassFailureReceipt -ErrorAction SilentlyContinue) {
            $failedPid = 0
            if (Test-Path -LiteralPath $listenerPidFile -PathType Leaf) {
                [void][int]::TryParse((Get-Content -LiteralPath $listenerPidFile -Raw).Trim(), [ref]$failedPid)
            }
            $jvmClassFailure = New-AwxJvmClassFailureReceipt -ErrLogPath $listenerErrLog -RunId $runId -ListenerPid $failedPid -Root $root
            if ([string]$jvmClassFailure.verdict -ne "UNKNOWN") {
                $failureJson = $jvmClassFailure | ConvertTo-Json -Depth 8 -Compress
                [IO.File]::WriteAllText($jvmClassFailurePath, $failureJson, (New-Object System.Text.UTF8Encoding($false)))
            }
        }
    }
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = $false
        status = if ($compileAtBoot) { "verification-failed" } else { "runtime-start-failed" }
        mutationAllowed = $true
        reason = if ($compileAtBoot) { "compile-failed-at-boot" } elseif ($null -ne $jvmClassFailure -and [string]$jvmClassFailure.verdict -ne "UNKNOWN") { "jvm-class-failure-detected" } elseif ($startError -match '^[a-z0-9-]{1,100}$') { $startError } else { "runtime-start-or-readiness-failed" }
        jvmClassFailure = if ($null -ne $jvmClassFailure) {
            [ordered]@{
                verdict = [string]$jvmClassFailure.verdict
                className = [string]$jvmClassFailure.className
                exceptionKind = [string]$jvmClassFailure.exceptionKind
                listenerPid = if ($null -ne $jvmClassFailure.listenerPid) { [int]$jvmClassFailure.listenerPid } else { $null }
                sourceHint = [string]$jvmClassFailure.sourceHint
                receiptPath = if ([string]$jvmClassFailure.verdict -ne "UNKNOWN") { ConvertTo-AwxRelativePath -Root $root -Path $jvmClassFailurePath } else { "" }
            }
        } else { $null }
        priorCleanup = $priorCleanup
        selectedPorts = [ordered]@{
            server = [int]$portPlan.serverPort
            management = [int]$portPlan.managementPort
            netty = [int]$portPlan.nettyPort
        }
        protectedPorts = @($protected)
        evidencePaths = @(
            foreach ($p in @($listenerErrLog, $listenerOutLog, $listenerPidFile, $jvmClassFailurePath, $verifyErr, $verifyOut)) {
                if (Test-Path -LiteralPath $p -PathType Leaf) { ConvertTo-AwxRelativePath -Root $root -Path $p }
            }
        )
        nextAction = if ($compileAtBoot) { "fix_compile_errors_then_rerun" } else { "inspect_redacted_runtime_logs" }
    }
    exit 4
}

$provenanceClock = [Diagnostics.Stopwatch]::StartNew()
$provenanceStartedUtc = (Get-Date).ToUniversalTime().ToString('o')
$provenance = $null
$provenanceReturned = $false
try {
$provenance = Test-AwxFreshRuntimeProvenance `
    -Root $root `
    -LauncherPid ([int]$started.processId) `
    -LaunchBoundaryUtc ([datetime]$started.launchBoundaryUtc) `
    -RunId $runId `
    -ServerPort ([int]$portPlan.serverPort) `
    -SourceAssetPath $sourceAssetPath `
    -UiSurface $UiSurface
$provenanceReturned = $true
} finally {
$provenanceClock.Stop()
$provenanceStatus = if ($provenanceReturned -and $provenance.ok) { 'PASS' } else { 'FAIL' }
if (-not $provenanceReturned) { $script:ListenerCleanupOutcomes['newRuntime'] = 'UNKNOWN' }
$script:ListenerPhaseCoverage['fresh-runtime-provenance'] = $provenanceStatus
$script:ListenerPhases.Add([ordered]@{phase='fresh-runtime-provenance';status=$provenanceStatus;startedAtUtc=$provenanceStartedUtc;
    endedAtUtc=(Get-Date).ToUniversalTime().ToString('o');elapsedMs=$provenanceClock.Elapsed.TotalMilliseconds;
    executionOutcome=$(if ($provenanceReturned) { 'RETURNED' } else { 'THREW' });cleanupOutcome=$script:ListenerCleanupOutcomes['newRuntime']})
}
if (-not $provenance.ok) {
    $script:ListenerCleanupOutcomes['newRuntime'] = 'UNKNOWN'
    $newRuntimeCleanup = Stop-AwxStartedProcessTree -LauncherIdentity $started.launcherIdentity -TimeoutSeconds 15
    $newCleanupObservedStatus = [string]$newRuntimeCleanup.status
    if (-not [string]::IsNullOrWhiteSpace($newCleanupObservedStatus)) { $script:ListenerCleanupOutcomes['newRuntime'] = $newCleanupObservedStatus }
    Write-Json @{
        schemaVersion = "awx.chat_ui_vibe_listener.v1"
        ok = $false
        status = "fresh-runtime-provenance-failed"
        mutationAllowed = $true
        reason = [string]$provenance.reason
        newRuntimeCleanupStatus = [string]$newRuntimeCleanup.status
        priorCleanup = $priorCleanup
        selectedPorts = [ordered]@{
            server = [int]$portPlan.serverPort
            management = [int]$portPlan.managementPort
            netty = [int]$portPlan.nettyPort
        }
        protectedPorts = @($protected)
        nextAction = "inspect_fresh_runtime_provenance"
    }
    exit 4
}

$listenerIdentity = Get-AwxProcessIdentity -ProcessId ([int]$provenance.listenerPid)
$lineage = Get-AwxProcessLineage `
    -ProcessId ([int]$provenance.listenerPid) `
    -StopProcessId ([int]$started.processId)
$runIdHash = Get-AwxSha256Hex -Bytes ([System.Text.Encoding]::UTF8.GetBytes($runId))
$state = [ordered]@{
    schemaVersion = "awx.chat_ui_owned_runtime.v1"
    selectedExecutionPath = 'bootRun'
    sourceClassResourceBinding = 'NOT_VERIFIED_BY_LAUNCHER'
    rootHash = Get-AwxCanonicalRootHash -Root $root
    runId = $runId
    runIdHash = $runIdHash
    launcher = $started.launcherIdentity
    listener = $listenerIdentity
    parentLineageHash = [string]$lineage.hash
    springProfile = $SpringProfile
    runtimeRole = $RuntimeRole
    ports = [ordered]@{
        server = [int]$portPlan.serverPort
        management = [int]$portPlan.managementPort
        netty = [int]$portPlan.nettyPort
    }
    sourceAssetHash = [string]$provenance.sourceAssetHash
    servedAssetHash = [string]$provenance.servedAssetHash
    startedAt = [string]$provenance.startedAt
    readyAt = (Get-Date).ToUniversalTime().ToString("o")
    logs = [ordered]@{
        out = [string]$started.outLog
        err = [string]$started.errLog
        pid = [string]$started.pidFile
    }
}
Write-AwxJsonAtomic -Path $resolvedStatePath -Data $state

$browserTargetUrl = "http://127.0.0.1:$([int]$portPlan.serverPort)${pagePath}?awxRuntime=$runId"
Write-Json @{
    schemaVersion = "awx.chat_ui_vibe_listener.v1"
    ok = $true
    status = "listener-ready"
    mutationAllowed = $true
    compatibilityCloseRequested = [bool]$CloseConflictingListener
    priorRuntimeStatus = [string]$cleanup.status
    priorCleanup = $priorCleanup
    verificationStatus = [string]$verification.status
    verificationTaskCount = [int]$verification.taskCount
    selectedPorts = [ordered]@{
        server = [int]$portPlan.serverPort
        management = [int]$portPlan.managementPort
        netty = [int]$portPlan.nettyPort
    }
    protectedPorts = @($protected)
    runIdHash = $runIdHash
    browserTargetUrl = $browserTargetUrl
    sourceAssetHash = [string]$provenance.sourceAssetHash
    servedAssetHash = [string]$provenance.servedAssetHash
    statePath = ConvertTo-AwxRelativePath -Root $root -Path $resolvedStatePath
    port = [int]$portPlan.serverPort
    listener = $started
    nextAction = "open_browser_target_url"
}
} finally {
    # Evidence persistence is independent of the result path. Preserve the
    # original failure if the evidence write itself fails; never claim it saved.
    try {
        Write-AwxJsonAtomic -Path (Join-Path $resolvedOutDir "chat-ui-vibe-listener-$Port.phases.json") -Data ([ordered]@{
            schemaVersion='awx.listener_phase_observation.v1';observedAtUtc=(Get-Date).ToUniversalTime().ToString('o');
            phaseTimings=@($script:ListenerPhases.ToArray());phaseCoverage=$script:ListenerPhaseCoverage;
            cleanupOutcomes=$script:ListenerCleanupOutcomes;browserFirstFrame='NOT_RUN';modelGeneration='NOT_RUN'})
    } catch { [Console]::Error.WriteLine('listener-phase-evidence-write-failed') }
}
