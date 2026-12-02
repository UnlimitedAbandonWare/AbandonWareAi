#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$Run,
    [switch]$DryRun,
    [int]$Port = 0,
    [int[]]$Ports = @(),
    [switch]$AllPorts,
    [switch]$IncludeOnDemand,
    [string]$ConfigPath = '',
    [string]$TargetScript = '',
    [string]$LockPath = '',
    [int]$ReadyTimeoutSeconds = -1,
    [int]$TargetTimeoutSeconds = -1,
    [string]$PowerShellPath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $candidates = @(
        (Join-Path $root 'configs\post-boot.d\ollama.json'),
        (Join-Path $root 'configs\startup.d\ollama.json'),
        (Join-Path $root 'data\agent-handoff\post-boot-20261127\staged_configs\startup.d\ollama.json')
    )
    $ConfigPath = $candidates[-1]
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $ConfigPath = $candidate
            break
        }
    }
}

function Get-ObjectProperty([object]$Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function Write-WrapperOutput([object]$Object) {
    Write-Output ($Object | ConvertTo-Json -Compress -Depth 14)
}

function Resolve-RootedPath([string]$Path, [string]$Base) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    if ([IO.Path]::IsPathRooted($expanded)) {
        return [IO.Path]::GetFullPath($expanded)
    }
    return [IO.Path]::GetFullPath((Join-Path $Base $expanded))
}

function Get-NormalizedPath([string]$Path) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    return [IO.Path]::GetFullPath($expanded).TrimEnd('\', '/')
}

function Get-NormalizedExecutablePath([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return '' }
    try {
        return (Get-NormalizedPath $Path).ToLowerInvariant()
    } catch {
        return $Path.Trim().ToLowerInvariant()
    }
}

function Get-TextHash([string]$Text) {
    $hash = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)))).Replace('-', '').ToLowerInvariant()
    } finally {
        $hash.Dispose()
    }
}

function Get-IntArray([object]$Value) {
    if ($null -eq $Value) { return @() }
    return @($Value | ForEach-Object { [int]$_ })
}

function Quote-ProcessArgument([string]$Argument) {
    if ($null -eq $Argument) { return '""' }
    $quote = [string][char]34
    $backslash = [string][char]92
    $builder = [System.Text.StringBuilder]::new()
    [void]$builder.Append($quote)
    $slashes = 0
    foreach ($char in $Argument.ToCharArray()) {
        $code = [int][char]$char
        if ($code -eq 92) {
            $slashes += 1
            continue
        }
        if ($code -eq 34) {
            if ($slashes -gt 0) {
                [void]$builder.Append($backslash * ($slashes * 2))
            }
            [void]$builder.Append($backslash + $quote)
            $slashes = 0
            continue
        }
        if ($slashes -gt 0) {
            [void]$builder.Append($backslash * $slashes)
            $slashes = 0
        }
        [void]$builder.Append($char)
    }
    if ($slashes -gt 0) {
        [void]$builder.Append($backslash * ($slashes * 2))
    }
    [void]$builder.Append($quote)
    return $builder.ToString()
}

function Get-ProcessIdentity([int]$ProcessId) {
    $identity = [ordered]@{
        exists = $false
        processId = $ProcessId
        executablePath = ''
        parentProcessId = 0
        creationDateUtc = ''
        commandLineLength = 0
        commandLineHasServe = $false
        commandLineHash = ''
        probeError = ''
    }
    if ($ProcessId -le 0) { return [pscustomobject]$identity }

    try {
        $process = Get-CimInstance -ClassName Win32_Process -Filter ("ProcessId = " + $ProcessId) -ErrorAction Stop
        if ($null -ne $process) {
            $identity.exists = $true
            if ($null -ne $process.ExecutablePath) { $identity.executablePath = [string]$process.ExecutablePath }
            if ($null -ne $process.ParentProcessId) { $identity.parentProcessId = [int]$process.ParentProcessId }
            if ($null -ne $process.CreationDate) {
                try { $identity.creationDateUtc = ([DateTime]$process.CreationDate).ToUniversalTime().ToString('o') } catch { }
            }
            if ($null -ne $process.CommandLine) {
                $commandLine = [string]$process.CommandLine
                $identity.commandLineLength = $commandLine.Length
                $identity.commandLineHasServe = ($commandLine -match '\bserve\b')
                if ($commandLine.Length -gt 0) { $identity.commandLineHash = Get-TextHash $commandLine }
            }
        }
    } catch {
        $identity.probeError = $_.Exception.Message
        try {
            $fallback = Get-Process -Id $ProcessId -ErrorAction Stop
            if ($null -ne $fallback) {
                $identity.exists = $true
                if (-not [string]::IsNullOrWhiteSpace($fallback.Path)) { $identity.executablePath = [string]$fallback.Path }
                try { $identity.creationDateUtc = $fallback.StartTime.ToUniversalTime().ToString('o') } catch { }
            }
        } catch { }
    }
    return [pscustomobject]$identity
}

function Get-OllamaOwnerState([int]$PortNumber, [string]$ExpectedExecutable) {
    $state = [ordered]@{
        port = $PortNumber
        state = 'absent'
        listenerCount = 0
        ownerPids = @()
        pid = 0
        parentProcessId = 0
        executablePath = ''
        creationDateUtc = ''
        commandLineLength = 0
        commandLineHasServe = $false
        commandLineHash = ''
        loopbackOnly = $true
        detail = ''
    }

    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $PortNumber -ErrorAction SilentlyContinue)
    $state.listenerCount = $listeners.Count
    if ($listeners.Count -eq 0) { return [pscustomobject]$state }

    $nonLoopback = @($listeners | Where-Object { ([string]$_.LocalAddress) -notin @('127.0.0.1', '::1') })
    if ($nonLoopback.Count -gt 0) {
        $state.state = 'binding-conflict'
        $state.loopbackOnly = $false
        $state.detail = 'listener includes a non-loopback local address'
        return [pscustomobject]$state
    }

    $owners = @($listeners | ForEach-Object { [int]$_.OwningProcess } | Where-Object { $_ -gt 0 } | Select-Object -Unique)
    $state.ownerPids = $owners
    if ($owners.Count -ne 1) {
        $state.state = 'multiple-owners'
        $state.detail = 'listener does not have exactly one owning process'
        return [pscustomobject]$state
    }

    $identity = Get-ProcessIdentity $owners[0]
    $state.pid = $identity.processId
    $state.parentProcessId = $identity.parentProcessId
    $state.executablePath = $identity.executablePath
    $state.creationDateUtc = $identity.creationDateUtc
    $state.commandLineLength = $identity.commandLineLength
    $state.commandLineHasServe = $identity.commandLineHasServe
    $state.commandLineHash = $identity.commandLineHash

    if (-not $identity.exists) {
        $state.state = 'owner-missing'
        $state.detail = 'listener owner process was not found'
        if (-not [string]::IsNullOrWhiteSpace($identity.probeError)) { $state.detail = $identity.probeError }
        return [pscustomobject]$state
    }
    if ([string]::IsNullOrWhiteSpace($identity.executablePath)) {
        $state.state = 'owner-unverified'
        $state.detail = 'listener owner executable path is unavailable'
        return [pscustomobject]$state
    }

    $actualExecutable = Get-NormalizedExecutablePath $identity.executablePath
    $expected = Get-NormalizedExecutablePath $ExpectedExecutable
    if ($actualExecutable -ne $expected) {
        $state.state = 'foreign-executable'
        $state.detail = 'listener owner executable does not match the configured Ollama executable'
        return [pscustomobject]$state
    }

    $state.state = 'valid'
    $state.detail = 'single loopback listener owned by the configured executable'
    return [pscustomobject]$state
}

function Get-OllamaTagsObservation([string]$Url, [int]$ExpectedStatus, [int]$TimeoutSeconds) {
    $observation = [ordered]@{
        url = $Url
        expectedStatus = $ExpectedStatus
        statusCode = 0
        ready = $false
        modelsPropertyPresent = $false
        error = ''
    }
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSeconds -ErrorAction Stop
        $observation.statusCode = [int]$response.StatusCode
        try {
            $document = $response.Content | ConvertFrom-Json -ErrorAction Stop
            $observation.modelsPropertyPresent = ($null -ne $document.PSObject.Properties['models'])
        } catch { }
        $observation.ready = ($observation.statusCode -eq $ExpectedStatus)
    } catch {
        try {
            if ($null -ne $_.Exception.Response) { $observation.statusCode = [int]$_.Exception.Response.StatusCode }
        } catch { }
        $message = $_.Exception.Message
        if ($message.Length -gt 180) { $message = $message.Substring(0, 180) }
        $observation.error = $message
    }
    return [pscustomobject]$observation
}

function Test-BlockingOwnerState([object]$Owner) {
    return ($Owner.state -in @('binding-conflict', 'multiple-owners', 'owner-missing', 'owner-unverified', 'foreign-executable'))
}

function Test-SameProcessOwner([object]$Before, [object]$After) {
    if ($null -eq $Before -or $null -eq $After) { return $false }
    if ($Before.state -ne 'valid' -or $After.state -ne 'valid') { return $false }
    if ([int]$Before.pid -le 0 -or [int]$Before.pid -ne [int]$After.pid) { return $false }
    if (-not [string]::IsNullOrWhiteSpace([string]$Before.creationDateUtc) -and
        -not [string]::IsNullOrWhiteSpace([string]$After.creationDateUtc)) {
        return ([string]$Before.creationDateUtc -eq [string]$After.creationDateUtc)
    }
    return $true
}

function Wait-EndpointReadiness([object]$Endpoint, [string]$ExpectedExecutable, [int]$TimeoutSeconds, [int]$PollMilliseconds) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $lastOwner = Get-OllamaOwnerState $Endpoint.port $ExpectedExecutable
    $lastHttp = Get-OllamaTagsObservation $Endpoint.healthUrl $Endpoint.expectedStatus $Endpoint.httpTimeoutSeconds
    while ($true) {
        if ($lastOwner.state -eq 'valid' -and $lastHttp.ready) {
            return [pscustomobject]@{ ready = $true; hold = $false; owner = $lastOwner; http = $lastHttp }
        }
        if (Test-BlockingOwnerState $lastOwner) {
            return [pscustomobject]@{ ready = $false; hold = $true; owner = $lastOwner; http = $lastHttp }
        }
        if ((Get-Date) -ge $deadline) {
            return [pscustomobject]@{ ready = $false; hold = $false; owner = $lastOwner; http = $lastHttp }
        }
        Start-Sleep -Milliseconds $PollMilliseconds
        $lastOwner = Get-OllamaOwnerState $Endpoint.port $ExpectedExecutable
        $lastHttp = Get-OllamaTagsObservation $Endpoint.healthUrl $Endpoint.expectedStatus $Endpoint.httpTimeoutSeconds
    }
}

function Acquire-WrapperLock([string]$Path) {
    $parent = Split-Path -Parent $Path
    if (-not [string]::IsNullOrWhiteSpace($parent) -and -not (Test-Path -LiteralPath $parent -PathType Container)) {
        [void][IO.Directory]::CreateDirectory($parent)
    }
    return [System.IO.FileStream]::new(
        $Path,
        [System.IO.FileMode]::OpenOrCreate,
        [System.IO.FileAccess]::ReadWrite,
        [System.IO.FileShare]::None
    )
}

function Invoke-UnifiedEndpointTarget([string]$PowerShellExe, [string]$UnifiedScript, [string]$WorkingDirectory, [int[]]$SelectedPorts, [int]$TimeoutSeconds) {
    $argumentValues = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $UnifiedScript, '-Ports')
    foreach ($portValue in $SelectedPorts) { $argumentValues += [string]$portValue }
    $quotedArguments = @()
    foreach ($argument in $argumentValues) { $quotedArguments += Quote-ProcessArgument $argument }

    $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $PowerShellExe
    $startInfo.Arguments = [string]::Join(' ', $quotedArguments)
    $startInfo.WorkingDirectory = $WorkingDirectory
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true

    $process = [System.Diagnostics.Process]::new()
    try {
        $process.StartInfo = $startInfo
        if (-not $process.Start()) { throw 'unified-endpoint-child-start-failed' }
        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $timedOut = $false
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            $timedOut = $true
            try { $process.Kill() } catch { }
        }
        $process.WaitForExit()
        $stdout = $stdoutTask.Result
        $stderr = $stderrTask.Result
        return [pscustomobject]@{
            invoked = $true
            exitCode = if ($timedOut) { -1 } else { [int]$process.ExitCode }
            timedOut = $timedOut
            childProcessId = [int]$process.Id
            stdoutLength = if ($null -eq $stdout) { 0 } else { $stdout.Length }
            stderrLength = if ($null -eq $stderr) { 0 } else { $stderr.Length }
            argumentLength = $startInfo.Arguments.Length
        }
    } finally {
        $process.Dispose()
    }
}

try {
    if ($Run -and $DryRun) { throw 'mode-conflict: choose only one of -Run or -DryRun' }
    $mode = if ($DryRun) { 'DryRun' } else { 'Run' }

    if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) { throw "config-missing: $ConfigPath" }
    $config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ((Get-ObjectProperty $config 'schema') -ne 'post-boot-startup-dropin/v1') { throw 'config-schema-mismatch' }
    if ((Get-ObjectProperty $config 'name') -ne 'ollama-unified-endpoints') { throw 'config-name-mismatch' }

    $enabledValue = Get-ObjectProperty $config 'enabled'
    if ($null -ne $enabledValue -and -not [bool]$enabledValue) {
        Write-WrapperOutput ([ordered]@{
            status = 'DISABLED'
            mode = $mode
            configPath = (Get-NormalizedPath $ConfigPath)
            mutated = $false
        })
        exit 0
    }

    $target = Get-ObjectProperty $config 'target'
    $launcher = Get-ObjectProperty $config 'launcher'
    $readiness = Get-ObjectProperty $config 'readiness'
    $selection = Get-ObjectProperty $config 'selection'
    $rawEndpoints = Get-ObjectProperty $config 'endpoints'
    if ($null -eq $target -or $null -eq $launcher -or $null -eq $readiness -or $null -eq $rawEndpoints) { throw 'config-section-missing' }

    $configuredTargetScript = [string](Get-ObjectProperty $target 'script')
    if ([string]::IsNullOrWhiteSpace($configuredTargetScript)) { throw 'config-target-script-missing' }
    $targetScriptResolved = if ([string]::IsNullOrWhiteSpace($TargetScript)) { Resolve-RootedPath $configuredTargetScript $root } else { Resolve-RootedPath $TargetScript $root }
    $targetScriptPresent = Test-Path -LiteralPath $targetScriptResolved -PathType Leaf

    $expectedExecutable = [string](Get-ObjectProperty $target 'ollamaExecutable')
    if ([string]::IsNullOrWhiteSpace($expectedExecutable)) { throw 'config-ollama-executable-missing' }
    $expectedExecutable = Resolve-RootedPath $expectedExecutable $root
    $expectedExecutablePresent = Test-Path -LiteralPath $expectedExecutable -PathType Leaf

    $configuredWorkingDirectory = [string](Get-ObjectProperty $target 'workingDirectory')
    if ([string]::IsNullOrWhiteSpace($configuredWorkingDirectory)) { $configuredWorkingDirectory = '.' }
    $targetWorkingDirectory = Resolve-RootedPath $configuredWorkingDirectory $root

    $configuredLock = [string](Get-ObjectProperty $launcher 'lock')
    if ([string]::IsNullOrWhiteSpace($configuredLock)) { $configuredLock = 'var\post-boot-ollama-wrapper.lock' }
    $lockPathResolved = if ([string]::IsNullOrWhiteSpace($LockPath)) { Resolve-RootedPath $configuredLock $root } else { Resolve-RootedPath $LockPath $root }

    $endpointMap = @{}
    $endpointRows = @()
    foreach ($endpoint in @($rawEndpoints)) {
        $portNumber = [int](Get-ObjectProperty $endpoint 'port')
        if ($portNumber -lt 1 -or $portNumber -gt 65535) { throw 'config-endpoint-port-out-of-range' }
        if ($endpointMap.ContainsKey($portNumber)) { throw "config-endpoint-port-duplicate: $portNumber" }

        $health = Get-ObjectProperty $endpoint 'health'
        if ($null -eq $health) { throw "config-endpoint-health-missing: $portNumber" }
        $healthUrl = [string](Get-ObjectProperty $health 'url')
        $urlMatch = [regex]::Match($healthUrl, '^http://127\.0\.0\.1:(\d+)/api/tags$')
        if (-not $urlMatch.Success -or [int]$urlMatch.Groups[1].Value -ne $portNumber) {
            throw "config-endpoint-health-url-mismatch: $portNumber"
        }
        $expectedValue = Get-ObjectProperty $health 'expectedStatus'
        $expectedStatus = if ($null -eq $expectedValue) { 200 } else { [int]$expectedValue }
        if ($expectedStatus -ne 200) { throw "config-endpoint-expected-status-mismatch: $portNumber" }
        $httpTimeoutValue = Get-ObjectProperty $health 'timeoutSeconds'
        $httpTimeoutSeconds = if ($null -eq $httpTimeoutValue) { 3 } else { [int]$httpTimeoutValue }
        if ($httpTimeoutSeconds -lt 1 -or $httpTimeoutSeconds -gt 10) { throw "config-endpoint-http-timeout-out-of-bounds: $portNumber" }
        $endpointEnabledValue = Get-ObjectProperty $endpoint 'enabled'
        $endpointEnabled = ($null -eq $endpointEnabledValue -or [bool]$endpointEnabledValue)

        $row = [pscustomobject]@{
            port = $portNumber
            name = [string](Get-ObjectProperty $endpoint 'name')
            tier = [string](Get-ObjectProperty $endpoint 'tier')
            priority = [int](Get-ObjectProperty $endpoint 'priority')
            role = [string](Get-ObjectProperty $endpoint 'role')
            gpu = [string](Get-ObjectProperty $endpoint 'gpu')
            startPolicy = [string](Get-ObjectProperty $endpoint 'startPolicy')
            required = [bool](Get-ObjectProperty $endpoint 'required')
            enabled = $endpointEnabled
            healthUrl = $healthUrl
            expectedStatus = $expectedStatus
            httpTimeoutSeconds = $httpTimeoutSeconds
        }
        $endpointMap[$portNumber] = $row
        $endpointRows += $row
    }
    if ($endpointRows.Count -eq 0) { throw 'config-endpoints-empty' }

    $explicitPorts = @()
    if ($Port -gt 0) { $explicitPorts += $Port }
    foreach ($portValue in @(Get-IntArray $Ports)) {
        if ($portValue -gt 0) { $explicitPorts += $portValue }
    }
    $explicitPorts = @($explicitPorts | Select-Object -Unique)

    if ($explicitPorts.Count -gt 0) {
        $selectedPorts = $explicitPorts
    } elseif ($AllPorts -or $IncludeOnDemand) {
        $selectedPorts = @($endpointRows | Where-Object { $_.enabled } | ForEach-Object { $_.port })
    } else {
        $selectedPorts = @(Get-IntArray (Get-ObjectProperty $selection 'defaultPorts'))
        if ($selectedPorts.Count -eq 0) {
            $selectedPorts = @($endpointRows | Where-Object { $_.tier -eq 'tier1_critical' -and $_.enabled } | ForEach-Object { $_.port })
        }
    }
    if ($selectedPorts.Count -eq 0) { throw 'config-selected-ports-empty' }
    foreach ($portNumber in $selectedPorts) {
        if (-not $endpointMap.ContainsKey($portNumber)) { throw "selected-port-not-in-config: $portNumber" }
        if (-not $endpointMap[$portNumber].enabled) { throw "selected-port-disabled: $portNumber" }
    }
    $selectedEndpoints = @($selectedPorts | ForEach-Object { $endpointMap[$_] } | Sort-Object priority, port)

    $readinessTimeoutValue = Get-ObjectProperty $readiness 'timeoutSeconds'
    $configuredReadyTimeout = if ($null -eq $readinessTimeoutValue) { 45 } else { [int]$readinessTimeoutValue }
    $effectiveReadyTimeout = if ($ReadyTimeoutSeconds -ge 0) { $ReadyTimeoutSeconds } else { $configuredReadyTimeout }
    if ($effectiveReadyTimeout -lt 1 -or $effectiveReadyTimeout -gt 300) { throw 'config-readiness-timeout-out-of-bounds' }

    $pollValue = Get-ObjectProperty $readiness 'pollIntervalMilliseconds'
    $pollMilliseconds = if ($null -eq $pollValue) { 500 } else { [int]$pollValue }
    if ($pollMilliseconds -lt 100 -or $pollMilliseconds -gt 5000) { throw 'config-readiness-poll-out-of-bounds' }

    $launcherTimeoutValue = Get-ObjectProperty $launcher 'timeoutSeconds'
    $configuredTargetTimeout = if ($null -eq $launcherTimeoutValue) { 150 } else { [int]$launcherTimeoutValue }
    $effectiveTargetTimeout = if ($TargetTimeoutSeconds -ge 0) { $TargetTimeoutSeconds } else { $configuredTargetTimeout }
    if ($effectiveTargetTimeout -lt 10 -or $effectiveTargetTimeout -gt 600) { throw 'config-target-timeout-out-of-bounds' }

    if ([string]::IsNullOrWhiteSpace($PowerShellPath)) {
        $PowerShellPath = Join-Path $PSHOME 'powershell.exe'
    }
    $powerShellResolved = Resolve-RootedPath $PowerShellPath $root

    $rows = @()
    foreach ($endpoint in $selectedEndpoints) {
        $ownerBefore = Get-OllamaOwnerState $endpoint.port $expectedExecutable
        $httpBefore = Get-OllamaTagsObservation $endpoint.healthUrl $endpoint.expectedStatus $endpoint.httpTimeoutSeconds
        $initiallyReady = ($ownerBefore.state -eq 'valid' -and $httpBefore.ready)
        $rows += [ordered]@{
            port = $endpoint.port
            name = $endpoint.name
            tier = $endpoint.tier
            role = $endpoint.role
            gpu = $endpoint.gpu
            startPolicy = $endpoint.startPolicy
            required = $endpoint.required
            ownerBefore = $ownerBefore
            httpBefore = $httpBefore
            initiallyReady = $initiallyReady
            ownerAfter = $null
            httpAfter = $null
            ready = $initiallyReady
            ownerReused = $false
            processOwnerVerified = ($ownerBefore.state -eq 'valid')
            action = if ($initiallyReady) { 'reused' } else { 'pending' }
        }
    }

    $blockingRows = @($rows | Where-Object { Test-BlockingOwnerState $_['ownerBefore'] })
    if ($blockingRows.Count -gt 0) {
        Write-WrapperOutput ([ordered]@{
            status = 'OWNER_HOLD'
            mode = $mode
            configPath = (Get-NormalizedPath $ConfigPath)
            targetScript = $targetScriptResolved
            selectedPorts = @($selectedPorts)
            endpoints = $rows
            windowless = $true
            targetInvoked = $false
            mutated = $false
            error = 'foreign-or-ambiguous-listener-owner'
        })
        exit 2
    }

    $notReadyRows = @($rows | Where-Object { -not $_['initiallyReady'] })
    if ($mode -eq 'DryRun') {
        Write-WrapperOutput ([ordered]@{
            status = 'DRY_RUN'
            mode = $mode
            configPath = (Get-NormalizedPath $ConfigPath)
            targetScript = $targetScriptResolved
            targetScriptPresent = $targetScriptPresent
            expectedExecutable = $expectedExecutable
            expectedExecutablePresent = $expectedExecutablePresent
            targetWorkingDirectory = $targetWorkingDirectory
            lockPath = $lockPathResolved
            selectedPorts = @($selectedPorts)
            endpoints = $rows
            wouldInvokeTarget = ($notReadyRows.Count -gt 0)
            wouldLaunchPorts = @($notReadyRows | ForEach-Object { $_['port'] })
            windowless = $true
            targetInvoked = $false
            mutated = $false
        })
        exit 0
    }

    if (-not $targetScriptPresent) { throw "unified-endpoint-script-missing: $targetScriptResolved" }
    if (-not $expectedExecutablePresent) { throw "ollama-executable-missing: $expectedExecutable" }
    if (-not (Test-Path -LiteralPath $powerShellResolved -PathType Leaf)) { throw "powershell-missing: $powerShellResolved" }
    if (-not (Test-Path -LiteralPath $targetWorkingDirectory -PathType Container)) { throw "target-working-directory-missing: $targetWorkingDirectory" }

    $targetResult = [pscustomobject]@{
        invoked = $false
        exitCode = 0
        timedOut = $false
        childProcessId = 0
        stdoutLength = 0
        stderrLength = 0
        argumentLength = 0
    }
    $lockStream = $null
    if ($notReadyRows.Count -gt 0) {
        try {
            $lockStream = Acquire-WrapperLock $lockPathResolved
        } catch [System.IO.IOException] {
            Write-WrapperOutput ([ordered]@{
                status = 'ALREADY_RUNNING'
                mode = $mode
                configPath = (Get-NormalizedPath $ConfigPath)
                targetScript = $targetScriptResolved
                lockPath = $lockPathResolved
                selectedPorts = @($selectedPorts)
                endpoints = $rows
                windowless = $true
                targetInvoked = $false
                mutated = $false
            })
            exit 0
        }

        try {
            $targetResult = Invoke-UnifiedEndpointTarget $powerShellResolved $targetScriptResolved $targetWorkingDirectory ([int[]]$selectedPorts) $effectiveTargetTimeout
        } finally {
            if ($null -ne $lockStream) { $lockStream.Dispose() }
        }
    }

    $holdAfterTarget = $false
    foreach ($row in $rows) {
        if ($row['initiallyReady']) {
            $row['ownerAfter'] = $row['ownerBefore']
            $row['httpAfter'] = $row['httpBefore']
            $row['ready'] = $true
            $row['ownerReused'] = $true
            $row['processOwnerVerified'] = $true
            $row['action'] = 'reused'
            continue
        }

        $endpoint = $endpointMap[[int]$row['port']]
        $final = Wait-EndpointReadiness $endpoint $expectedExecutable $effectiveReadyTimeout $pollMilliseconds
        $row['ownerAfter'] = $final.owner
        $row['httpAfter'] = $final.http
        $row['ready'] = [bool]$final.ready
        $row['processOwnerVerified'] = ($final.owner.state -eq 'valid')
        if ($final.hold) { $holdAfterTarget = $true }

        if ($final.ready) {
            if (Test-SameProcessOwner $row['ownerBefore'] $final.owner) {
                $row['ownerReused'] = $true
                $row['action'] = 'reused'
            } elseif ($row['ownerBefore'].state -eq 'absent') {
                $row['action'] = 'started'
            } elseif ($row['ownerBefore'].state -eq 'valid') {
                $row['action'] = 'owner-changed'
            } else {
                $row['action'] = 'attached'
            }
        } else {
            $row['action'] = if ($final.hold) { 'owner-hold' } else { 'not-ready' }
        }
    }

    $readyRows = @($rows | Where-Object { $_['ready'] })
    $reusedRows = @($rows | Where-Object { $_['ready'] -and $_['ownerReused'] })
    $startedRows = @($rows | Where-Object { $_['ready'] -and $_['action'] -eq 'started' })
    $allReady = ($readyRows.Count -eq $rows.Count)
    $mutated = ($startedRows.Count -gt 0)

    if ($allReady) {
        if ($startedRows.Count -eq 0) {
            $status = 'READY_REUSED'
        } elseif ($reusedRows.Count -eq 0) {
            $status = 'READY_STARTED'
        } else {
            $status = 'READY_MIXED'
        }
        $exitCode = 0
    } elseif ($holdAfterTarget) {
        $status = 'OWNER_HOLD'
        $exitCode = 2
    } else {
        $status = 'NOT_READY'
        $exitCode = 1
    }

    Write-WrapperOutput ([ordered]@{
        status = $status
        mode = $mode
        configPath = (Get-NormalizedPath $ConfigPath)
        targetScript = $targetScriptResolved
        expectedExecutable = $expectedExecutable
        targetWorkingDirectory = $targetWorkingDirectory
        lockPath = $lockPathResolved
        selectedPorts = @($selectedPorts)
        endpoints = $rows
        target = $targetResult
        targetInvoked = [bool]$targetResult.invoked
        reusedCount = $reusedRows.Count
        startedCount = $startedRows.Count
        readyCount = $readyRows.Count
        selectedCount = $rows.Count
        windowless = $true
        mutated = $mutated
    })
    exit $exitCode
} catch {
    Write-WrapperOutput ([ordered]@{
        status = 'ERROR'
        mode = if ($DryRun) { 'DryRun' } else { 'Run' }
        error = $_.Exception.Message
        errorLine = $_.InvocationInfo.ScriptLineNumber
        mutated = 'unknown'
    })
    exit 1
}
