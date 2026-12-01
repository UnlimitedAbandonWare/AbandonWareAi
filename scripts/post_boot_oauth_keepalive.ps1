#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$Run,
    [switch]$DryRun,
    [string]$ConfigPath = '',
    [string]$PythonwPath = '',
    [string]$KeepaliveScript = '',
    [string]$ReceiptPath = '',
    [string]$LockPath = '',
    [int]$TimeoutSeconds = -1
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $candidates = @(
        (Join-Path $root 'configs\post-boot.d\oauth.json'),
        (Join-Path $root 'configs\startup.d\oauth.json'),
        (Join-Path $root 'data\agent-handoff\post-boot-20261127\staged_configs\startup.d\oauth.json')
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

function Write-LauncherOutput([object]$Object) {
    Write-Output ($Object | ConvertTo-Json -Compress -Depth 12)
}

function Get-NormalizedPath([string]$Path) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    return [IO.Path]::GetFullPath($expanded).TrimEnd('\', '/')
}

function Resolve-RootedPath([string]$Path, [string]$Base) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    if ([IO.Path]::IsPathRooted($expanded)) {
        return [IO.Path]::GetFullPath($expanded)
    }
    return [IO.Path]::GetFullPath((Join-Path $Base $expanded))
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

function Get-NetworkInterfaceObservation {
    try {
        if (-not [System.Net.NetworkInformation.NetworkInterface]::GetIsNetworkAvailable()) {
            return [ordered]@{
                probeType = 'interface'
                available = $false
                reason = 'network-interface-unavailable'
                upAdapterCount = 0
                usableUnicastCount = 0
            }
        }
        $upCount = 0
        $usableCount = 0
        $adapters = @([System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces())
        foreach ($adapter in $adapters) {
            if ($adapter.OperationalStatus -ne [System.Net.NetworkInformation.OperationalStatus]::Up) { continue }
            if ($adapter.NetworkInterfaceType -eq [System.Net.NetworkInformation.NetworkInterfaceType]::Loopback) { continue }
            if ($adapter.NetworkInterfaceType -eq [System.Net.NetworkInformation.NetworkInterfaceType]::Tunnel) { continue }
            $upCount += 1
            try {
                foreach ($unicast in @($adapter.GetIPProperties().UnicastAddresses)) {
                    $addressText = $unicast.Address.ToString()
                    if ($unicast.Address.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork -and
                        $addressText.StartsWith('169.254.')) {
                        continue
                    }
                    if ($addressText -eq '127.0.0.1' -or $addressText -eq '::1') { continue }
                    $usableCount += 1
                }
            } catch {
                # Adapter enumeration is best-effort; another up adapter may still prove availability.
            }
        }
        $available = ($upCount -gt 0 -and $usableCount -gt 0)
        return [ordered]@{
            probeType = 'interface'
            available = $available
            reason = if ($available) { 'interface-up' } elseif ($upCount -eq 0) { 'no-up-non-loopback-interface' } else { 'no-usable-unicast-address' }
            upAdapterCount = $upCount
            usableUnicastCount = $usableCount
        }
    } catch {
        return [ordered]@{
            probeType = 'interface'
            available = $false
            reason = 'network-probe-error'
            upAdapterCount = 0
            usableUnicastCount = 0
        }
    }
}

function Get-NetworkObservation([string]$ProbeType) {
    if ($ProbeType -eq 'interface') {
        return Get-NetworkInterfaceObservation
    }
    if ($ProbeType -eq 'fixedAvailable') {
        return [ordered]@{ probeType = $ProbeType; available = $true; reason = 'fixed-available'; upAdapterCount = 0; usableUnicastCount = 0 }
    }
    if ($ProbeType -eq 'fixedUnavailable') {
        return [ordered]@{ probeType = $ProbeType; available = $false; reason = 'fixed-unavailable'; upAdapterCount = 0; usableUnicastCount = 0 }
    }
    throw "config-unsupported-network-probe-type: $ProbeType"
}

function Wait-NetworkGate([object]$Gate) {
    $probeTypeValue = Get-ObjectProperty $Gate 'probeType'
    $probeType = if ([string]::IsNullOrWhiteSpace([string]$probeTypeValue)) { 'interface' } else { [string]$probeTypeValue }
    $waitValue = Get-ObjectProperty $Gate 'waitSeconds'
    $waitSeconds = if ($null -eq $waitValue) { 0 } else { [int]$waitValue }
    $pollValue = Get-ObjectProperty $Gate 'pollIntervalSeconds'
    $pollSeconds = if ($null -eq $pollValue) { 3 } else { [int]$pollValue }
    if ($waitSeconds -lt 0 -or $waitSeconds -gt 300) { throw 'config-network-wait-out-of-bounds' }
    if ($pollSeconds -lt 1 -or $pollSeconds -gt 30) { throw 'config-network-poll-out-of-bounds' }

    $started = Get-Date
    $attempts = 0
    while ($true) {
        $attempts += 1
        $observation = Get-NetworkObservation $probeType
        $elapsed = [int][Math]::Floor(((Get-Date) - $started).TotalSeconds)
        $observation['attempts'] = $attempts
        $observation['waitSeconds'] = $waitSeconds
        if ($observation['available']) { return $observation }
        if ($elapsed -ge $waitSeconds) { return $observation }
        $remaining = $waitSeconds - $elapsed
        Start-Sleep -Seconds ([Math]::Min($pollSeconds, $remaining))
    }
}

function Resolve-WindowlessPython([string]$RequestedPath, [string]$Base) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedPath)) {
        $resolved = Resolve-RootedPath $RequestedPath $Base
        if (-not (Test-Path -LiteralPath $resolved -PathType Leaf)) { throw "pythonw-missing: $resolved" }
        return $resolved
    }
    $command = Get-Command 'pythonw.exe' -ErrorAction SilentlyContinue
    if ($null -ne $command -and (Test-Path -LiteralPath $command.Source -PathType Leaf)) {
        return [IO.Path]::GetFullPath($command.Source)
    }
    $pythonCommand = Get-Command 'python.exe' -ErrorAction SilentlyContinue
    if ($null -ne $pythonCommand) {
        $sibling = Join-Path (Split-Path -Parent $pythonCommand.Source) 'pythonw.exe'
        if (Test-Path -LiteralPath $sibling -PathType Leaf) {
            return [IO.Path]::GetFullPath($sibling)
        }
    }
    throw 'pythonw-missing'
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

function Invoke-KeepaliveProcess([string]$PythonPath, [string]$ScriptPath, [string]$WorkingDirectory, [int]$TimeoutSeconds) {
    $argumentValues = @('-B', $ScriptPath, '--run')
    $quotedArguments = @()
    foreach ($argument in $argumentValues) {
        $quotedArguments += Quote-ProcessArgument $argument
    }
    $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $PythonPath
    $startInfo.Arguments = [string]::Join(' ', $quotedArguments)
    $startInfo.WorkingDirectory = $WorkingDirectory
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true

    $process = [System.Diagnostics.Process]::new()
    try {
        $process.StartInfo = $startInfo
        if (-not $process.Start()) { throw 'keepalive-process-start-failed' }
        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            try { $process.Kill() } catch { }
            throw "keepalive-timeout-$TimeoutSeconds"
        }
        $process.WaitForExit()
        $stdout = $stdoutTask.Result
        $stderr = $stderrTask.Result
        return [ordered]@{
            exitCode = $process.ExitCode
            stdoutLength = if ($null -eq $stdout) { 0 } else { $stdout.Length }
            stderrLength = if ($null -eq $stderr) { 0 } else { $stderr.Length }
        }
    } finally {
        $process.Dispose()
    }
}

function Acquire-LauncherLock([string]$Path) {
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

function Get-FileVersion([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return '' }
    $item = Get-Item -LiteralPath $Path -Force
    return "$($item.Length):$($item.LastWriteTimeUtc.Ticks)"
}

function Get-ReceiptSummary([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "receipt-missing: $Path" }
    $document = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    if ((Get-ObjectProperty $document 'schemaVersion') -ne 'awx.chatgpt-oauth-keepalive.v1') {
        throw 'receipt-schema-mismatch'
    }
    $status = [string](Get-ObjectProperty $document 'status')
    $reason = [string](Get-ObjectProperty $document 'reason')
    $alert = [string](Get-ObjectProperty $document 'alert')
    $atUtc = [string](Get-ObjectProperty $document 'atUtc')
    if ($status -notin @('healthy', 'reauth_required', 'access_blocked', 'transient')) { throw 'receipt-status-invalid' }
    if ([string]::IsNullOrWhiteSpace($reason) -or $reason.Length -gt 128) { throw 'receipt-reason-invalid' }
    if ($alert -notin @('sent', 'recipient_refused', 'transport_unavailable', 'delivery_unconfirmed', 'silent', 'attempted', 'suppressed')) {
        throw 'receipt-alert-invalid'
    }
    if ([string]::IsNullOrWhiteSpace($atUtc)) { throw 'receipt-time-invalid' }
    return [ordered]@{
        schemaVersion = 'awx.chatgpt-oauth-keepalive.v1'
        status = $status
        reason = $reason
        alert = $alert
        atUtc = $atUtc
    }
}

try {
    if ($Run -and $DryRun) { throw 'mode-conflict: choose only one of -Run or -DryRun' }
    $mode = if ($DryRun) { 'DryRun' } else { 'Run' }

    Assert-PlainPath $ConfigPath
    if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) { throw "config-missing: $ConfigPath" }
    $config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ((Get-ObjectProperty $config 'schema') -ne 'post-boot-startup-dropin/v1') { throw 'config-schema-mismatch' }
    if ((Get-ObjectProperty $config 'name') -ne 'chatgpt-oauth-keepalive') { throw 'config-name-mismatch' }

    $target = Get-ObjectProperty $config 'target'
    $launcher = Get-ObjectProperty $config 'launcher'
    $networkGate = Get-ObjectProperty $config 'networkGate'
    if ($null -eq $target -or $null -eq $launcher -or $null -eq $networkGate) { throw 'config-section-missing' }
    if ([string](Get-ObjectProperty $target 'executable') -ne 'pythonw.exe') { throw 'config-target-executable-mismatch' }
    $targetArguments = @()
    $rawTargetArguments = Get-ObjectProperty $target 'arguments'
    if ($null -ne $rawTargetArguments) { $targetArguments = @($rawTargetArguments) }
    if ($targetArguments -notcontains '-B' -or $targetArguments -notcontains '--run') { throw 'config-target-arguments-mismatch' }

    $configuredScript = [string](Get-ObjectProperty $target 'script')
    if ([string]::IsNullOrWhiteSpace($configuredScript)) { throw 'config-target-script-missing' }
    $configuredReceipt = [string](Get-ObjectProperty $target 'receipt')
    if ([string]::IsNullOrWhiteSpace($configuredReceipt)) { throw 'config-target-receipt-missing' }

    $scriptPath = if ([string]::IsNullOrWhiteSpace($KeepaliveScript)) { Resolve-RootedPath $configuredScript $root } else { Resolve-RootedPath $KeepaliveScript $root }
    $receiptPathResolved = if ([string]::IsNullOrWhiteSpace($ReceiptPath)) { Resolve-RootedPath $configuredReceipt $root } else { Resolve-RootedPath $ReceiptPath $root }
    $configuredLock = [string](Get-ObjectProperty $launcher 'lock')
    if ([string]::IsNullOrWhiteSpace($configuredLock)) { $configuredLock = 'var\post-boot-oauth-keepalive.launcher.lock' }
    $lockPathResolved = if ([string]::IsNullOrWhiteSpace($LockPath)) { Resolve-RootedPath $configuredLock $root } else { Resolve-RootedPath $LockPath $root }
    Assert-PlainPath $scriptPath
    Assert-PlainPath $receiptPathResolved
    Assert-PlainPath $lockPathResolved
    if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) { throw "keepalive-script-missing: $scriptPath" }

    $enabledValue = Get-ObjectProperty $config 'enabled'
    $enabled = ($null -eq $enabledValue -or [bool]$enabledValue)
    if (-not $enabled) {
        Write-LauncherOutput ([ordered]@{
            status = 'DISABLED'
            mode = $mode
            configPath = (Get-NormalizedPath $ConfigPath)
            mutated = $false
        })
        exit 0
    }

    $requiresNetworkValue = Get-ObjectProperty $config 'requiresNetwork'
    $requiresNetwork = ($null -eq $requiresNetworkValue -or [bool]$requiresNetworkValue)
    $gateEnabledValue = Get-ObjectProperty $networkGate 'enabled'
    $gateEnabled = ($null -eq $gateEnabledValue -or [bool]$gateEnabledValue)
    if ($requiresNetwork -and -not $gateEnabled) { throw 'config-network-gate-disabled' }

    if ($mode -eq 'DryRun') {
        $probeTypeValue = Get-ObjectProperty $networkGate 'probeType'
        $probeType = if ([string]::IsNullOrWhiteSpace([string]$probeTypeValue)) { 'interface' } else { [string]$probeTypeValue }
        $network = if ($gateEnabled) { Get-NetworkObservation $probeType } else { [ordered]@{ probeType = 'disabled'; available = $true; reason = 'gate-disabled'; upAdapterCount = 0; usableUnicastCount = 0 } }
        Write-LauncherOutput ([ordered]@{
            status = 'DRY_RUN'
            mode = $mode
            configPath = (Get-NormalizedPath $ConfigPath)
            network = $network
            wouldLaunch = [bool]$network['available']
            pythonwPath = if ([string]::IsNullOrWhiteSpace($PythonwPath)) { 'pythonw.exe' } else { Resolve-RootedPath $PythonwPath $root }
            keepaliveScript = $scriptPath
            receiptPath = $receiptPathResolved
            lockPath = $lockPathResolved
            windowless = $true
            mutated = $false
        })
        exit 0
    }

    $network = if ($gateEnabled) { Wait-NetworkGate $networkGate } else { [ordered]@{ probeType = 'disabled'; available = $true; reason = 'gate-disabled'; attempts = 1; waitSeconds = 0; upAdapterCount = 0; usableUnicastCount = 0 } }
    if (-not $network['available']) {
        Write-LauncherOutput ([ordered]@{
            status = 'NETWORK_GATE_HOLD'
            mode = $mode
            configPath = (Get-NormalizedPath $ConfigPath)
            network = $network
            launched = $false
            receiptPath = $receiptPathResolved
            mutated = $false
        })
        exit 0
    }

    $pythonPath = Resolve-WindowlessPython $PythonwPath $root
    $timeoutValue = Get-ObjectProperty $launcher 'timeoutSeconds'
    $configuredTimeout = if ($null -eq $timeoutValue) { 120 } else { [int]$timeoutValue }
    $effectiveTimeout = if ($TimeoutSeconds -ge 0) { $TimeoutSeconds } else { $configuredTimeout }
    if ($effectiveTimeout -lt 5 -or $effectiveTimeout -gt 600) { throw 'config-timeout-out-of-bounds' }

    $lockStream = $null
    try {
        $lockStream = Acquire-LauncherLock $lockPathResolved
    } catch [System.IO.IOException] {
        Write-LauncherOutput ([ordered]@{
            status = 'ALREADY_RUNNING'
            mode = $mode
            configPath = (Get-NormalizedPath $ConfigPath)
            network = $network
            launched = $false
            lockPath = $lockPathResolved
            mutated = $false
        })
        exit 0
    }

    try {
        $beforeVersion = Get-FileVersion $receiptPathResolved
        $processResult = Invoke-KeepaliveProcess $pythonPath $scriptPath $root $effectiveTimeout
        $afterVersion = Get-FileVersion $receiptPathResolved
        if ([string]::IsNullOrWhiteSpace($afterVersion) -or $afterVersion -eq $beforeVersion) {
            throw 'receipt-not-updated'
        }
        $receipt = Get-ReceiptSummary $receiptPathResolved
    } finally {
        if ($null -ne $lockStream) { $lockStream.Dispose() }
    }

    Write-LauncherOutput ([ordered]@{
        status = 'RUN_COMPLETED'
        mode = $mode
        configPath = (Get-NormalizedPath $ConfigPath)
        network = $network
        launched = $true
        pythonwPath = $pythonPath
        keepaliveScript = $scriptPath
        receiptPath = $receiptPathResolved
        receipt = $receipt
        childExitCode = $processResult['exitCode']
        stdoutLength = $processResult['stdoutLength']
        stderrLength = $processResult['stderrLength']
        windowless = $true
        mutated = $true
    })
    exit [int]$processResult['exitCode']
} catch {
    Write-LauncherOutput ([ordered]@{
        status = 'ERROR'
        mode = if ($DryRun) { 'DryRun' } else { 'Run' }
        error = $_.Exception.Message
        errorLine = $_.InvocationInfo.ScriptLineNumber
        mutated = 'unknown'
    })
    exit 1
}
