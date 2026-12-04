#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Apply,
    [switch]$Rollback,
    [switch]$AuditAll,
    [string]$ConfigPath = '',
    [string]$StartupFolder = '',
    [string]$StateRoot = '',
    [string]$BackupRoot = '',
    [string]$ManifestPath = '',
    [string]$SchedulerMockPath = '',
    [string]$SchedulerBackupRoot = '',
    [string]$SchedulerManifestPath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $ConfigPath = Join-Path $root 'configs\post_boot_legacy_tasks.json'
    if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) {
        $ConfigPath = Join-Path $root 'data\agent-handoff\post-boot-20261127\staged_configs\post_boot_legacy_tasks.json'
    }
}
if ([string]::IsNullOrWhiteSpace($StartupFolder)) {
    $StartupFolder = [Environment]::GetFolderPath('Startup')
}
if ([string]::IsNullOrWhiteSpace($StateRoot)) {
    $StateRoot = Join-Path $root 'var\post-boot-cutover'
}

$selectedModes = @()
if ($DryRun) { $selectedModes += 'DryRun' }
if ($Apply) { $selectedModes += 'Apply' }
if ($Rollback) { $selectedModes += 'Rollback' }
if ($selectedModes.Count -gt 1) { throw 'mode-conflict: choose only one of -DryRun, -Apply, or -Rollback' }
$mode = if ($selectedModes.Count -eq 1) { $selectedModes[0] } else { 'DryRun' }

function Get-ObjectProperty([object]$Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function Write-CutoverOutput([object]$Object) {
    Write-Output ($Object | ConvertTo-Json -Compress -Depth 12)
}

function Get-NormalizedPath([string]$Path) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    return [IO.Path]::GetFullPath($expanded).TrimEnd('\', '/')
}

function Assert-PlainPath([string]$Path) {
    for ($at = $Path; $at; $at = Split-Path -Parent $at) {
        if (Test-Path -LiteralPath $at) {
            if ((Get-Item -LiteralPath $at -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "reparse-point-refused: $at"
            }
        }
    }
}

function Get-FileSha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Test-UnderRoot([string]$Path, [string]$ProjectRoot) {
    $full = Get-NormalizedPath $Path
    $base = Get-NormalizedPath $ProjectRoot
    if ($full.Equals($base, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
    $prefix = $base + [IO.Path]::DirectorySeparatorChar
    return $full.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)
}

function Write-FileAtomic([string]$Path, [string]$Text, [System.Text.Encoding]$Encoding) {
    $tmp = $Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [IO.File]::WriteAllText($tmp, $Text, $Encoding)
        if (Test-Path -LiteralPath $Path -PathType Leaf) {
            [IO.File]::Replace($tmp, $Path, [Management.Automation.Language.NullString]::Value)
        } else {
            [IO.File]::Move($tmp, $Path)
        }
    } finally {
        if (Test-Path -LiteralPath $tmp -PathType Leaf) {
            Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
        }
    }
}

function Write-JsonAtomic([string]$Path, [object]$Object) {
    $json = $Object | ConvertTo-Json -Depth 12
    Write-FileAtomic -Path $Path -Text $json -Encoding ([System.Text.UTF8Encoding]::new($false))
}

function Write-XmlAtomic([string]$Path, [string]$Xml) {
    Write-FileAtomic -Path $Path -Text $Xml -Encoding ([System.Text.Encoding]::Unicode)
}

function Test-TcpService([object]$Service) {
    $hostName = [string](Get-ObjectProperty $Service 'host')
    $port = [int](Get-ObjectProperty $Service 'port')
    $timeoutValue = Get-ObjectProperty $Service 'timeoutSeconds'
    $timeoutSeconds = if ($null -eq $timeoutValue) { 3 } else { [int]$timeoutValue }
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $async = $client.BeginConnect($hostName, $port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne($timeoutSeconds * 1000, $false)) {
            return @{ healthy = $false; detail = "tcp timeout ${hostName}:$port" }
        }
        $client.EndConnect($async)
        return @{ healthy = $true; detail = "tcp connect ${hostName}:$port" }
    } catch {
        return @{ healthy = $false; detail = "tcp failed ${hostName}:$port $($_.Exception.Message)" }
    } finally {
        $client.Close()
    }
}

function Test-HttpService([object]$Service) {
    $url = [string](Get-ObjectProperty $Service 'url')
    $expectedValue = Get-ObjectProperty $Service 'expectedStatus'
    $expectedStatus = if ($null -eq $expectedValue) { 200 } else { [int]$expectedValue }
    $timeoutValue = Get-ObjectProperty $Service 'timeoutSeconds'
    $timeoutSeconds = if ($null -eq $timeoutValue) { 3 } else { [int]$timeoutValue }
    try {
        $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec $timeoutSeconds -ErrorAction Stop
        $healthy = ([int]$response.StatusCode -eq $expectedStatus)
        return @{ healthy = $healthy; detail = "http $($response.StatusCode) expected $expectedStatus $url" }
    } catch {
        return @{ healthy = $false; detail = "http failed $url $($_.Exception.Message)" }
    }
}

function Test-CanonicalService([object]$Service) {
    $name = [string](Get-ObjectProperty $Service 'name')
    $kind = [string](Get-ObjectProperty $Service 'kind')
    $requiredValue = Get-ObjectProperty $Service 'required'
    $required = ($null -eq $requiredValue -or [bool]$requiredValue)
    $probe = if ($kind -eq 'tcp') {
        Test-TcpService $Service
    } elseif ($kind -eq 'http') {
        Test-HttpService $Service
    } else {
        @{ healthy = $false; detail = "unsupported health kind $kind" }
    }
    return [pscustomobject]@{
        name = $name
        kind = $kind
        required = $required
        healthy = [bool]$probe.healthy
        detail = [string]$probe.detail
    }
}

function Get-CanonicalHealthReport([array]$Services) {
    $checks = @()
    foreach ($service in $Services) {
        $checks += Test-CanonicalService $service
    }
    $requiredFailed = @($checks | Where-Object { $_.required -and -not $_.healthy }).Count
    return [ordered]@{
        healthy = ($requiredFailed -eq 0)
        requiredFailed = $requiredFailed
        checks = $checks
    }
}

function Get-RequiredHealthFailureNames([object]$Report) {
    return @($Report['checks'] | Where-Object { $_.required -and -not $_.healthy } | ForEach-Object { $_.name })
}

function Add-UniqueCandidatePath([System.Collections.Generic.List[string]]$List, [string]$Candidate) {
    if ([string]::IsNullOrWhiteSpace($Candidate)) { return }
    $expanded = [Environment]::ExpandEnvironmentVariables($Candidate.Trim().Trim('"', "'"))
    if (-not [IO.Path]::IsPathRooted($expanded)) { return }
    try {
        $full = [IO.Path]::GetFullPath($expanded)
    } catch {
        return
    }
    if ($full -notmatch '[.](ps1|cmd|bat|exe|py)$') { return }
    if (-not $List.Contains($full)) { [void]$List.Add($full) }
}

function Get-TaskRelevantPaths([object]$Task) {
    $paths = [System.Collections.Generic.List[string]]::new()
    $pathPattern = '([A-Za-z]:[^"''<>|]+?[.](?:ps1|cmd|bat|exe|py))'
    foreach ($action in @($Task.Actions)) {
        Add-UniqueCandidatePath $paths ([string]$action.Execute)
        $arguments = [string]$action.Arguments
        if (-not [string]::IsNullOrWhiteSpace($arguments)) {
            foreach ($match in [regex]::Matches($arguments, $pathPattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)) {
                Add-UniqueCandidatePath $paths $match.Groups[1].Value
            }
        }
    }
    return $paths.ToArray()
}

function Get-NormalizedTaskResult([object]$RawResult) {
    $value = [int64]$RawResult
    if ($value -lt 0) { $value += 4294967296 }
    return $value
}

function Test-TaskBrokenEvidence([object]$Task, [object]$Info) {
    $paths = @(Get-TaskRelevantPaths $Task)
    $missingCount = 0
    foreach ($path in $paths) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { $missingCount += 1 }
    }
    $resultCode = Get-NormalizedTaskResult $Info.LastTaskResult
    $okCodes = @(0, 267009, 267010, 267011, 267014)
    $failed = ($okCodes -notcontains $resultCode)
    $nextRun = $Info.NextRunTime
    $spent = ($null -eq $nextRun -or $nextRun.Year -lt 2000)
    return [pscustomobject]@{
        broken = ($missingCount -gt 0 -or ($failed -and $spent))
        missingLauncherCount = $missingCount
        resultCode = $resultCode
        failed = $failed
        spentOneShot = $spent
        relevantPathCount = $paths.Count
    }
}

function Test-TaskOutsideProjectRoot([object]$Task, [string]$ProjectRoot) {
    $paths = @(Get-TaskRelevantPaths $Task)
    $insideCount = 0
    foreach ($path in $paths) {
        if (Test-UnderRoot $path $ProjectRoot) { $insideCount += 1 }
    }
    return [pscustomobject]@{
        confirmed = ($paths.Count -gt 0 -and $insideCount -eq 0)
        relevantPathCount = $paths.Count
        insideProjectRootCount = $insideCount
    }
}

function Get-TaskEligibility([object]$Entry, [object]$Task, [object]$Info, [string]$ProjectRoot) {
    $condition = [string](Get-ObjectProperty $Entry 'condition')
    if ([string]::IsNullOrWhiteSpace($condition)) { $condition = 'always' }
    if ($condition -eq 'always') {
        return [pscustomobject]@{ eligible = $true; reason = 'configured unconditional legacy cutover'; evidence = @{} }
    }
    if ($condition -eq 'nonDemo1AndBroken') {
        $outside = Test-TaskOutsideProjectRoot $Task $ProjectRoot
        $broken = Test-TaskBrokenEvidence $Task $Info
        $eligible = ($outside.confirmed -and $broken.broken)
        $reason = if ($eligible) {
            'confirmed non-demo1 action paths and broken/spent scheduler evidence'
        } else {
            'not confirmed as both non-demo1 and broken'
        }
        return [pscustomobject]@{
            eligible = $eligible
            reason = $reason
            evidence = [ordered]@{
                outsideProjectRoot = $outside.confirmed
                relevantPathCount = $outside.relevantPathCount
                insideProjectRootCount = $outside.insideProjectRootCount
                broken = $broken.broken
                missingLauncherCount = $broken.missingLauncherCount
                resultCode = $broken.resultCode
                failed = $broken.failed
                spentOneShot = $broken.spentOneShot
            }
        }
    }
    throw "unsupported task condition: $condition"
}

function Copy-FileVerified([string]$Source, [string]$Destination) {
    if (Test-Path -LiteralPath $Destination) { throw "backup-destination-conflict: $Destination" }
    Copy-Item -LiteralPath $Source -Destination $Destination -ErrorAction Stop
    $sourceHash = Get-FileSha256 $Source
    $destHash = Get-FileSha256 $Destination
    if ($sourceHash -ne $destHash) { throw "backup-hash-mismatch: $Source" }
    return $sourceHash
}

function New-CutoverBackupContext([string]$BaseStateRoot, [string]$RequestedBackupRoot) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedBackupRoot)) {
        $backupDir = Get-NormalizedPath $RequestedBackupRoot
        if ((Test-Path -LiteralPath $backupDir) -and @(Get-ChildItem -LiteralPath $backupDir -Force -ErrorAction SilentlyContinue).Count -gt 0) {
            throw "backup-root-not-empty: $backupDir"
        }
    } else {
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $backupDir = Join-Path $BaseStateRoot "backup-$stamp"
        if (Test-Path -LiteralPath $backupDir) {
            $backupDir = Join-Path $BaseStateRoot ("backup-$stamp-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
        }
    }
    Assert-PlainPath $backupDir
    $tasksDir = Join-Path $backupDir 'tasks'
    $startupBackupDir = Join-Path $backupDir 'startup-backup'
    $quarantineDir = Join-Path $backupDir 'startup-quarantine'
    foreach ($dir in @($backupDir, $tasksDir, $startupBackupDir, $quarantineDir)) {
        [void][IO.Directory]::CreateDirectory($dir)
    }
    return [pscustomobject]@{
        backupDir = $backupDir
        tasksDir = $tasksDir
        startupBackupDir = $startupBackupDir
        quarantineDir = $quarantineDir
        manifestPath = (Join-Path $backupDir 'manifest.json')
    }
}

function Get-ShortcutObservations([array]$Names, [string]$Folder) {
    $rows = @()
    foreach ($name in $Names) {
        $path = Join-Path $Folder $name
        $present = Test-Path -LiteralPath $path -PathType Leaf
        $rows += [ordered]@{
            name = $name
            present = $present
            sha256 = if ($present) { Get-FileSha256 $path } else { '' }
        }
    }
    return $rows
}

function Get-ConfigEntries([object]$Config, [string]$Name) {
    $raw = Get-ObjectProperty $Config $Name
    $entries = @()
    if ($null -ne $raw) { $entries = @($raw) }
    return ,$entries
}

function Save-CutoverManifest([object]$Manifest, [string]$Path) {
    Write-JsonAtomic -Path $Path -Object $Manifest
}

function Invoke-InstallerSchedulerAudit {
    param(
        [string]$Mode,
        [string]$ProjectRoot,
        [string]$MockPath,
        [string]$RepairBackupRoot,
        [string]$RepairManifestPath
    )

    $installerPath = Join-Path $ProjectRoot 'scripts\install_post_boot_task.ps1'
    if (-not (Test-Path -LiteralPath $installerPath -PathType Leaf)) { throw "scheduler-installer-missing: $installerPath" }
    $powerShellExe = Join-Path $PSHome 'powershell.exe'
    $arguments = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $installerPath, '-AuditAll')
    if ($Mode -eq 'Apply') {
        $arguments += '-Apply'
    } elseif ($Mode -eq 'Rollback') {
        $arguments += '-Rollback'
    } else {
        $arguments += '-DryRun'
    }
    if (-not [string]::IsNullOrWhiteSpace($MockPath)) { $arguments += @('-MockSchedulerPath', $MockPath) }
    if (-not [string]::IsNullOrWhiteSpace($RepairBackupRoot)) { $arguments += @('-BackupRoot', $RepairBackupRoot) }
    if (-not [string]::IsNullOrWhiteSpace($RepairManifestPath)) { $arguments += @('-ManifestPath', $RepairManifestPath) }

    $raw = & $powerShellExe @arguments 2>&1
    $exitCode = $LASTEXITCODE
    $lines = @($raw | ForEach-Object { [string]$_ } | Where-Object { $_.TrimStart().StartsWith('{') })
    if ($lines.Count -eq 0) { throw "scheduler-audit-output-missing-json: exit $exitCode" }
    $payload = $null
    try {
        $payload = $lines[-1] | ConvertFrom-Json -ErrorAction Stop
    } catch {
        throw "scheduler-audit-output-invalid-json: exit $exitCode"
    }
    if ($exitCode -ne 0) {
        $errorText = [string](Get-ObjectProperty $payload 'error')
        if ([string]::IsNullOrWhiteSpace($errorText)) { $errorText = 'unknown scheduler audit error' }
        throw "scheduler-audit-$Mode-failed: $errorText"
    }
    return $payload
}

function Get-CutoverSchedulerError([System.Management.Automation.ErrorRecord]$ErrorRecord) {
    $code = $ErrorRecord.Exception.HResult -band 4294967295L
    $errorId = $ErrorRecord.FullyQualifiedErrorId
    if ($code -eq 2147943140L -or $errorId -match '\b0x800702E4\b') { return 'elevation_required' }
    if ($ErrorRecord.CategoryInfo.Category -eq 'PermissionDenied' -or
        $ErrorRecord.Exception -is [UnauthorizedAccessException] -or
        $code -in @(2147942405L, 2147749891L) -or $errorId -match '\b0x(?:80070005|80041003)\b') {
        return 'access_denied'
    }
    if ($errorId -match '^CmdletizationQuery_NotFound|\b0x80070002\b' -or $code -eq 2147942402L) {
        return 'missing'
    }
    return 'scheduler_error'
}

function Get-CutoverTask([string]$Name) {
    try {
        return Get-ScheduledTask -TaskPath '\' -TaskName $Name -ErrorAction Stop
    } catch {
        if ((Get-CutoverSchedulerError $_) -eq 'missing') { return $null }
        throw
    }
}

function Get-CutoverPermissionGuidance([string]$Status) {
    if ($Status -eq 'elevation_required') {
        return 'Review an elevated -DryRun, then run -Apply in the same elevated PowerShell session.'
    }
    return 'Run an elevated -DryRun to confirm task access before -Apply. If access is still denied, review the task permissions and any prior cutover backup manifest.'
}

function Invoke-CutoverDryRun([array]$TaskEntries, [array]$ShortcutEntries, [array]$ProtectedNames, [array]$HealthServices, [string]$ProjectRoot, [string]$Folder) {
    $health = Get-CanonicalHealthReport $HealthServices
    $taskPlans = @()
    foreach ($entry in $TaskEntries) {
        $name = [string](Get-ObjectProperty $entry 'name')
        try {
            $task = Get-CutoverTask $name
            if ($null -ne $task) { $info = $task | Get-ScheduledTaskInfo -ErrorAction Stop }
        } catch {
            $status = Get-CutoverSchedulerError $_
            if ($status -notin @('access_denied', 'elevation_required')) { throw }
            $taskPlans += [ordered]@{
                name = $name
                plannedAction = $status
                eligible = $false
                reason = (Get-CutoverPermissionGuidance $status)
            }
            continue
        }
        if ($null -eq $task) {
            $taskPlans += [ordered]@{ name = $name; plannedAction = 'missing'; eligible = $false; reason = 'task not present' }
            continue
        }
        $eligibility = Get-TaskEligibility $entry $task $info $ProjectRoot
        $planned = if (-not $eligibility.eligible) { 'skip-unconfirmed' } elseif (-not $task.Settings.Enabled) { 'already-disabled' } else { 'disable' }
        $taskPlans += [ordered]@{
            name = $name
            plannedAction = $planned
            eligible = $eligibility.eligible
            reason = $eligibility.reason
            state = [string]$task.State
            enabled = [bool]$task.Settings.Enabled
            evidence = $eligibility.evidence
        }
    }
    $shortcutPlans = @()
    foreach ($entry in $ShortcutEntries) {
        $name = [string](Get-ObjectProperty $entry 'name')
        $path = Join-Path $Folder $name
        $exists = Test-Path -LiteralPath $path -PathType Leaf
        $shortcutPlans += [ordered]@{
            name = $name
            plannedAction = if ($exists) { 'quarantine' } else { 'missing' }
            path = $path
            reason = [string](Get-ObjectProperty $entry 'reason')
        }
    }
    return [ordered]@{
        status = 'DRY_RUN'
        mode = 'DryRun'
        healthReady = $health['healthy']
        applyBlockedByHealth = (-not $health['healthy'])
        health = $health
        tasks = $taskPlans
        shortcuts = $shortcutPlans
        protectedStartupShortcuts = (Get-ShortcutObservations $ProtectedNames $Folder)
        mutated = $false
    }
}

function Invoke-CutoverApply([array]$TaskEntries, [array]$ShortcutEntries, [array]$ProtectedNames, [array]$HealthServices, [string]$ProjectRoot, [string]$Folder, [string]$BaseStateRoot, [string]$RequestedBackupRoot) {
    $healthBefore = Get-CanonicalHealthReport $HealthServices
    if (-not $healthBefore['healthy']) {
        $names = (Get-RequiredHealthFailureNames $healthBefore) -join ', '
        throw "canonical-health-gate: required service unhealthy before cutover: $names"
    }
    Assert-PlainPath $Folder
    $context = New-CutoverBackupContext $BaseStateRoot $RequestedBackupRoot
    $taskRecords = [System.Collections.ArrayList]::new()
    $shortcutRecords = [System.Collections.ArrayList]::new()
    $manifest = [ordered]@{
        schema = 'post-boot-legacy-task-cutover-manifest/v1'
        status = 'in-progress'
        mode = 'Apply'
        createdAtUtc = (Get-Date).ToUniversalTime().ToString('o')
        projectRoot = (Get-NormalizedPath $ProjectRoot)
        startupFolder = (Get-NormalizedPath $Folder)
        backupDir = $context.backupDir
        healthBefore = $healthBefore
        tasks = @()
        shortcuts = @()
        protectedStartupShortcuts = @()
    }
    Save-CutoverManifest $manifest $context.manifestPath
    try {
        $manifest['protectedStartupShortcuts'] = Get-ShortcutObservations $ProtectedNames $Folder
        Save-CutoverManifest $manifest $context.manifestPath

        foreach ($entry in $TaskEntries) {
            $name = [string](Get-ObjectProperty $entry 'name')
            $record = [ordered]@{
                name = $name
                action = 'skipped-missing'
                reason = 'task not present'
                wasEnabled = $null
                xmlBackup = ''
                xmlSha256 = ''
            }
            $schedulerOperation = $true
            try {
                $task = Get-CutoverTask $name
                if ($null -ne $task) {
                    $info = $task | Get-ScheduledTaskInfo -ErrorAction Stop
                    $xml = Export-ScheduledTask -TaskPath '\' -TaskName $name -ErrorAction Stop
                    $schedulerOperation = $false
                    $xmlPath = Join-Path $context.tasksDir ($name + '.xml')
                    Write-XmlAtomic -Path $xmlPath -Xml ([string]$xml)
                    $record['xmlBackup'] = $xmlPath
                    $record['xmlSha256'] = Get-FileSha256 $xmlPath
                    $record['wasEnabled'] = [bool]$task.Settings.Enabled
                    $rollbackPolicy = [string](Get-ObjectProperty $entry 'rollbackPolicy')
                    if (-not [string]::IsNullOrWhiteSpace($rollbackPolicy)) {
                        $record['rollbackPolicy'] = $rollbackPolicy
                    }
                    $eligibility = Get-TaskEligibility $entry $task $info $ProjectRoot
                    $record['evidence'] = $eligibility.evidence
                    if (-not $eligibility.eligible) {
                        $record['action'] = 'skipped-unconfirmed'
                        $record['reason'] = $eligibility.reason
                    } elseif (-not $task.Settings.Enabled) {
                        $record['action'] = 'already-disabled'
                        $record['reason'] = 'task was already disabled; no scheduler mutation needed'
                    } else {
                        $schedulerOperation = $true
                        Disable-ScheduledTask -TaskPath '\' -TaskName $name -ErrorAction Stop | Out-Null
                        $schedulerOperation = $false
                        $record['action'] = 'disabled'
                        $record['reason'] = [string](Get-ObjectProperty $entry 'reason')
                    }
                }
            } catch {
                if (-not $schedulerOperation) { throw }
                $status = Get-CutoverSchedulerError $_
                if ($status -notin @('access_denied', 'elevation_required')) { throw }
                $record['action'] = 'skipped-permission-denied'
                $record['schedulerStatus'] = $status
                $record['reason'] = Get-CutoverPermissionGuidance $status
            }
            [void]$taskRecords.Add($record)
            $manifest['tasks'] = @($taskRecords)
            Save-CutoverManifest $manifest $context.manifestPath
            if ($record['action'] -eq 'disabled') {
                $readback = Get-ScheduledTask -TaskPath '\' -TaskName $name -ErrorAction Stop
                if ($readback.Settings.Enabled) { throw "disable-readback-failed: $name" }
            }
        }

        foreach ($entry in $ShortcutEntries) {
            $name = [string](Get-ObjectProperty $entry 'name')
            $source = Join-Path $Folder $name
            $record = [ordered]@{
                name = $name
                action = 'skipped-missing'
                reason = 'shortcut not present'
                originalPath = $source
                backupPath = ''
                quarantinePath = ''
                sha256 = ''
            }
            if (Test-Path -LiteralPath $source -PathType Leaf) {
                Assert-PlainPath $source
                $backupPath = Join-Path $context.startupBackupDir $name
                $quarantinePath = Join-Path $context.quarantineDir $name
                $hash = Copy-FileVerified -Source $source -Destination $backupPath
                Move-Item -LiteralPath $source -Destination $quarantinePath -ErrorAction Stop
                if ((Test-Path -LiteralPath $source) -or -not (Test-Path -LiteralPath $quarantinePath -PathType Leaf)) {
                    throw "shortcut-quarantine-readback-failed: $name"
                }
                if ((Get-FileSha256 $quarantinePath) -ne $hash) { throw "shortcut-quarantine-hash-mismatch: $name" }
                $record['action'] = 'quarantined'
                $record['reason'] = [string](Get-ObjectProperty $entry 'reason')
                $record['backupPath'] = $backupPath
                $record['quarantinePath'] = $quarantinePath
                $record['sha256'] = $hash
            }
            [void]$shortcutRecords.Add($record)
            $manifest['shortcuts'] = @($shortcutRecords)
            Save-CutoverManifest $manifest $context.manifestPath
        }

        $healthAfter = Get-CanonicalHealthReport $HealthServices
        $manifest['healthAfter'] = $healthAfter
        if (-not $healthAfter['healthy']) {
            $manifest['status'] = 'completed-health-warning'
            Save-CutoverManifest $manifest $context.manifestPath
            $names = (Get-RequiredHealthFailureNames $healthAfter) -join ', '
            throw "canonical-health-postcheck-failed: $names"
        }
        $manifest['status'] = 'completed'
        $manifest['completedAtUtc'] = (Get-Date).ToUniversalTime().ToString('o')
        Save-CutoverManifest $manifest $context.manifestPath
    } catch {
        $manifest['status'] = 'failed'
        $manifest['error'] = $_.Exception.Message
        Save-CutoverManifest $manifest $context.manifestPath
        throw
    }

    return [ordered]@{
        status = 'APPLY_OK'
        mode = 'Apply'
        healthReady = $true
        backupDir = $context.backupDir
        manifestPath = $context.manifestPath
        taskCounts = [ordered]@{
            disabled = @($taskRecords | Where-Object { $_['action'] -eq 'disabled' }).Count
            alreadyDisabled = @($taskRecords | Where-Object { $_['action'] -eq 'already-disabled' }).Count
            skippedMissing = @($taskRecords | Where-Object { $_['action'] -eq 'skipped-missing' }).Count
            skippedUnconfirmed = @($taskRecords | Where-Object { $_['action'] -eq 'skipped-unconfirmed' }).Count
            skippedPermissionDenied = @($taskRecords | Where-Object { $_['action'] -eq 'skipped-permission-denied' }).Count
        }
        shortcutCounts = [ordered]@{
            quarantined = @($shortcutRecords | Where-Object { $_['action'] -eq 'quarantined' }).Count
            skippedMissing = @($shortcutRecords | Where-Object { $_['action'] -eq 'skipped-missing' }).Count
        }
        mutated = $true
    }
}

function Resolve-RollbackManifestPath([string]$BaseStateRoot, [string]$RequestedBackupRoot, [string]$RequestedManifestPath) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedManifestPath)) {
        if (-not (Test-Path -LiteralPath $RequestedManifestPath -PathType Leaf)) { throw "rollback-manifest-missing: $RequestedManifestPath" }
        return (Get-NormalizedPath $RequestedManifestPath)
    }
    if (-not [string]::IsNullOrWhiteSpace($RequestedBackupRoot)) {
        if (Test-Path -LiteralPath $RequestedBackupRoot -PathType Leaf) { return (Get-NormalizedPath $RequestedBackupRoot) }
        $candidate = Join-Path $RequestedBackupRoot 'manifest.json'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return (Get-NormalizedPath $candidate) }
        throw "rollback-manifest-missing-in-backup-root: $RequestedBackupRoot"
    }
    if (-not (Test-Path -LiteralPath $BaseStateRoot -PathType Container)) { throw "rollback-state-root-missing: $BaseStateRoot" }
    $dirs = @(Get-ChildItem -LiteralPath $BaseStateRoot -Directory -Filter 'backup-*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
    foreach ($dir in $dirs) {
        $candidate = Join-Path $dir.FullName 'manifest.json'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    throw "rollback-manifest-not-found: $BaseStateRoot"
}

function Test-CutoverRollbackExcludedTask([string]$TaskName, [object]$Row, [string]$XmlBackup) {
    if ($TaskName -match '(?i)antigravity|^AgyAutoTrigger') { return $true }
    if ([string](Get-ObjectProperty $Row 'rollbackPolicy') -eq 'keep-disabled') { return $true }
    if (-not [string]::IsNullOrWhiteSpace($XmlBackup) -and (Test-Path -LiteralPath $XmlBackup -PathType Leaf)) {
        $xmlText = Get-Content -LiteralPath $XmlBackup -Raw -Encoding Unicode -ErrorAction SilentlyContinue
        if (-not $xmlText) { $xmlText = Get-Content -LiteralPath $XmlBackup -Raw -ErrorAction SilentlyContinue }
        if ($xmlText -match '(?i)antigravity|AgyAutoTrigger') { return $true }
    }
    return $false
}

function Invoke-CutoverRollback([array]$HealthServices, [string]$Folder, [string]$BaseStateRoot, [string]$RequestedBackupRoot, [string]$RequestedManifestPath) {
    $healthBefore = Get-CanonicalHealthReport $HealthServices
    $manifestPath = Resolve-RollbackManifestPath $BaseStateRoot $RequestedBackupRoot $RequestedManifestPath
    Assert-PlainPath $manifestPath
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ((Get-ObjectProperty $manifest 'schema') -ne 'post-boot-legacy-task-cutover-manifest/v1') { throw 'rollback-manifest-schema-mismatch' }
    $manifestStartup = [string](Get-ObjectProperty $manifest 'startupFolder')
    if (-not [string]::IsNullOrWhiteSpace($manifestStartup) -and
        (Get-NormalizedPath $manifestStartup) -ne (Get-NormalizedPath $Folder)) {
        throw 'rollback-startup-folder-mismatch'
    }

    $taskResults = @()
    $taskRowsRaw = Get-ObjectProperty $manifest 'tasks'
    $taskRows = @()
    if ($null -ne $taskRowsRaw) { $taskRows = @($taskRowsRaw) }
    foreach ($row in $taskRows) {
        $action = [string](Get-ObjectProperty $row 'action')
        $name = [string](Get-ObjectProperty $row 'name')
        if ($action -ne 'disabled') {
            $taskResults += [ordered]@{ name = $name; action = 'skipped-not-changed-by-apply' }
            continue
        }
        $xmlBackup = [string](Get-ObjectProperty $row 'xmlBackup')
        if (Test-CutoverRollbackExcludedTask $name $row $xmlBackup) {
            $existing = Get-CutoverTask $name
            if ($null -ne $existing -and [bool]$existing.Settings.Enabled) {
                Disable-ScheduledTask -TaskPath '\' -TaskName $name -ErrorAction Stop | Out-Null
            }
            $taskResults += [ordered]@{
                name = $name
                action = 'skipped-antigravity-account-protection'
                reason = 'Antigravity tasks are never registered or re-enabled during cutover rollback'
            }
            continue
        }
        $expectedHash = [string](Get-ObjectProperty $row 'xmlSha256')
        if (-not (Test-Path -LiteralPath $xmlBackup -PathType Leaf)) { throw "rollback-task-xml-missing: $name" }
        if ($expectedHash -and (Get-FileSha256 $xmlBackup) -ne $expectedHash) { throw "rollback-task-xml-hash-mismatch: $name" }
        $existing = Get-CutoverTask $name
        if ($null -eq $existing) {
            $xmlText = Get-Content -LiteralPath $xmlBackup -Raw
            Register-ScheduledTask -TaskPath '\' -TaskName $name -Xml $xmlText -Force -ErrorAction Stop | Out-Null
        }
        $wasEnabledValue = Get-ObjectProperty $row 'wasEnabled'
        $wasEnabled = ($null -eq $wasEnabledValue -or [bool]$wasEnabledValue)
        if ($wasEnabled) {
            Enable-ScheduledTask -TaskPath '\' -TaskName $name -ErrorAction Stop | Out-Null
        } else {
            Disable-ScheduledTask -TaskPath '\' -TaskName $name -ErrorAction Stop | Out-Null
        }
        $readback = Get-ScheduledTask -TaskPath '\' -TaskName $name -ErrorAction Stop
        if ([bool]$readback.Settings.Enabled -ne $wasEnabled) { throw "rollback-task-readback-failed: $name" }
        $taskResults += [ordered]@{ name = $name; action = if ($wasEnabled) { 're-enabled' } else { 'kept-disabled' } }
    }

    $shortcutResults = @()
    $shortcutRowsRaw = Get-ObjectProperty $manifest 'shortcuts'
    $shortcutRows = @()
    if ($null -ne $shortcutRowsRaw) { $shortcutRows = @($shortcutRowsRaw) }
    for ($index = $shortcutRows.Count - 1; $index -ge 0; $index--) {
        $row = $shortcutRows[$index]
        $action = [string](Get-ObjectProperty $row 'action')
        $name = [string](Get-ObjectProperty $row 'name')
        if ($action -ne 'quarantined') {
            $shortcutResults += [ordered]@{ name = $name; action = 'skipped-not-changed-by-apply' }
            continue
        }
        $originalPath = [string](Get-ObjectProperty $row 'originalPath')
        $quarantinePath = [string](Get-ObjectProperty $row 'quarantinePath')
        $expectedHash = [string](Get-ObjectProperty $row 'sha256')
        if ((Get-NormalizedPath (Split-Path -Parent $originalPath)) -ne (Get-NormalizedPath $Folder)) {
            throw "rollback-shortcut-path-outside-startup: $name"
        }
        if (Test-Path -LiteralPath $originalPath) { throw "rollback-shortcut-conflict: $originalPath" }
        if (-not (Test-Path -LiteralPath $quarantinePath -PathType Leaf)) { throw "rollback-shortcut-missing: $quarantinePath" }
        if ($expectedHash -and (Get-FileSha256 $quarantinePath) -ne $expectedHash) { throw "rollback-shortcut-hash-mismatch: $name" }
        Move-Item -LiteralPath $quarantinePath -Destination $originalPath -ErrorAction Stop
        if ((Get-FileSha256 $originalPath) -ne $expectedHash) { throw "rollback-shortcut-restore-hash-mismatch: $name" }
        $shortcutResults += [ordered]@{ name = $name; action = 'restored' }
    }

    return [ordered]@{
        status = 'ROLLBACK_OK'
        mode = 'Rollback'
        healthGate = 'report-only'
        healthReady = $healthBefore['healthy']
        health = $healthBefore
        manifestPath = $manifestPath
        tasks = $taskResults
        shortcuts = $shortcutResults
        mutated = $true
    }
}

try {
    Assert-PlainPath $ConfigPath
    if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) { throw "config-missing: $ConfigPath" }
    if (-not (Test-Path -LiteralPath $StartupFolder -PathType Container)) { throw "startup-folder-missing: $StartupFolder" }
    $config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ((Get-ObjectProperty $config 'schema') -ne 'post-boot-legacy-task-cutover/v1') { throw 'config-schema-mismatch' }
    $configRoot = [string](Get-ObjectProperty $config 'projectRoot')
    if (-not [string]::IsNullOrWhiteSpace($configRoot) -and (Get-NormalizedPath $configRoot) -ne (Get-NormalizedPath $root)) {
        throw 'config-project-root-mismatch'
    }

    $taskEntries = Get-ConfigEntries $config 'scheduledTasks'
    $shortcutEntries = Get-ConfigEntries $config 'startupShortcuts'
    $protectedNames = Get-ConfigEntries $config 'protectedStartupShortcuts'
    $healthServices = Get-ConfigEntries $config 'canonicalServices'
    if ($protectedNames.Count -eq 0) { throw 'config-protected-startup-shortcuts-missing' }

    foreach ($entry in $taskEntries) {
        $name = [string](Get-ObjectProperty $entry 'name')
        if ([string]::IsNullOrWhiteSpace($name)) { throw 'config-task-name-missing' }
        $action = [string](Get-ObjectProperty $entry 'action')
        if ($action -ne 'disable') { throw "config-unsupported-task-action: $name" }
        $condition = [string](Get-ObjectProperty $entry 'condition')
        if ([string]::IsNullOrWhiteSpace($condition)) { $condition = 'always' }
        if ($condition -notin @('always', 'nonDemo1AndBroken')) { throw "config-unsupported-task-condition: $name" }
    }
    foreach ($entry in $shortcutEntries) {
        $name = [string](Get-ObjectProperty $entry 'name')
        if ([string]::IsNullOrWhiteSpace($name)) { throw 'config-shortcut-name-missing' }
        if ($protectedNames -contains $name) { throw "config-protected-shortcut-in-cutover-list: $name" }
        $action = [string](Get-ObjectProperty $entry 'action')
        if ($action -ne 'quarantine') { throw "config-unsupported-shortcut-action: $name" }
    }
    foreach ($service in $healthServices) {
        $kind = [string](Get-ObjectProperty $service 'kind')
        if ($kind -notin @('tcp', 'http')) { throw "config-unsupported-health-kind: $kind" }
    }

    $schedulerAuditResult = $null
    if ($AuditAll -and $mode -eq 'Apply') {
        $healthPrecheck = Get-CanonicalHealthReport $healthServices
        if (-not $healthPrecheck['healthy']) {
            $names = (Get-RequiredHealthFailureNames $healthPrecheck) -join ', '
            throw "canonical-health-gate: required service unhealthy before scheduler repair: $names"
        }
        $schedulerAuditResult = Invoke-InstallerSchedulerAudit -Mode 'Apply' -ProjectRoot $root -MockPath $SchedulerMockPath -RepairBackupRoot $SchedulerBackupRoot -RepairManifestPath $SchedulerManifestPath
    }

    $result = if ($mode -eq 'Apply') {
        Invoke-CutoverApply $taskEntries $shortcutEntries $protectedNames $healthServices $root $StartupFolder $StateRoot $BackupRoot
    } elseif ($mode -eq 'Rollback') {
        Invoke-CutoverRollback $healthServices $StartupFolder $StateRoot $BackupRoot $ManifestPath
    } else {
        Invoke-CutoverDryRun $taskEntries $shortcutEntries $protectedNames $healthServices $root $StartupFolder
    }
    if ($AuditAll) {
        if ($mode -eq 'DryRun') {
            $schedulerAuditResult = Invoke-InstallerSchedulerAudit -Mode 'DryRun' -ProjectRoot $root -MockPath $SchedulerMockPath -RepairBackupRoot $SchedulerBackupRoot -RepairManifestPath $SchedulerManifestPath
        } elseif ($mode -eq 'Rollback') {
            $schedulerAuditResult = Invoke-InstallerSchedulerAudit -Mode 'Rollback' -ProjectRoot $root -MockPath $SchedulerMockPath -RepairBackupRoot $SchedulerBackupRoot -RepairManifestPath $SchedulerManifestPath
        }
        $result['schedulerAudit'] = $schedulerAuditResult
        $result['schedulerAuditOwner'] = 'scripts/install_post_boot_task.ps1 -AuditAll; cutover legacy rollback completes before inverse scheduler rollback'
    }
    $result['configPath'] = (Get-NormalizedPath $ConfigPath)
    Write-CutoverOutput $result
    exit 0
} catch {
    Write-CutoverOutput ([ordered]@{
        status = 'ERROR'
        mode = $mode
        error = $_.Exception.Message
        errorLine = $_.InvocationInfo.ScriptLineNumber
        errorPosition = $_.InvocationInfo.Line.Trim()
        mutated = 'unknown'
    })
    exit 1
}
