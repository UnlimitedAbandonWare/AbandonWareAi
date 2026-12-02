#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$PythonwPath = '',
    [string]$HermesHome = '',
    [string]$WorkingDirectory = '',
    [string]$VirtualEnvPath = '',
    [string]$PidFile = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$gatewayArguments = @('-m', 'hermes_cli.main', 'gateway', 'run')
$gatewayArgumentString = '-m hermes_cli.main gateway run'

function Get-ObjectProperty([object]$Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function Resolve-LauncherPath([string]$Path) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    if (-not [IO.Path]::IsPathRooted($expanded)) {
        $expanded = Join-Path (Split-Path -Parent $PSScriptRoot) $expanded
    }
    return [IO.Path]::GetFullPath($expanded)
}

function Write-LauncherOutput([object]$Object) {
    Write-Output ($Object | ConvertTo-Json -Compress -Depth 8)
}

function Read-GatewayPidFile([string]$Path) {
    $record = [pscustomobject]@{
        present = $false
        pid = 0
        argv = @()
        parseError = ''
        rawLength = 0
    }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $record }

    $record.present = $true
    try {
        $text = [IO.File]::ReadAllText($Path)
        $record.rawLength = $text.Length
    } catch {
        $record.parseError = 'pid-file-read-failed: ' + $_.Exception.Message
        return $record
    }
    if ([string]::IsNullOrWhiteSpace($text)) {
        $record.parseError = 'pid-file-empty'
        return $record
    }

    $jsonError = ''
    $parsed = $null
    $jsonParsed = $false
    try {
        $parsed = $text | ConvertFrom-Json -ErrorAction Stop
        $jsonParsed = $true
    } catch {
        $jsonError = $_.Exception.Message
    }

    if ($jsonParsed) {
        $pidValue = Get-ObjectProperty $parsed 'pid'
        if ($null -eq $pidValue -and ($parsed -is [int] -or $parsed -is [long])) { $pidValue = $parsed }
        if ($null -ne $pidValue) {
            try { $record.pid = [int]$pidValue } catch { }
        }
        $argvValue = Get-ObjectProperty $parsed 'argv'
        if ($null -ne $argvValue) {
            $record.argv = @($argvValue | ForEach-Object { [string]$_ })
        }
    }
    if ($record.pid -le 0) {
        $match = [regex]::Match($text, '^\s*(\d{1,10})\s*$')
        if ($match.Success) { $record.pid = [int]$match.Groups[1].Value }
    }
    if ($record.pid -le 0) {
        $record.parseError = if ($jsonError) { 'pid-file-parse-failed: ' + $jsonError } else { 'pid-file-no-pid' }
    }
    return $record
}

function Get-ProcessIdentity([int]$ProcessId) {
    $identity = [pscustomobject]@{
        exists = $false
        commandLine = ''
        commandLineAvailable = $false
        executablePath = ''
        probeError = ''
    }
    if ($ProcessId -le 0) { return $identity }

    try {
        $process = Get-CimInstance -ClassName Win32_Process -Filter ("ProcessId = " + $ProcessId) -ErrorAction Stop
        if ($null -ne $process) {
            $identity.exists = $true
            if ($null -ne $process.CommandLine) {
                $identity.commandLine = [string]$process.CommandLine
                $identity.commandLineAvailable = -not [string]::IsNullOrWhiteSpace($identity.commandLine)
            }
            if ($null -ne $process.ExecutablePath) { $identity.executablePath = [string]$process.ExecutablePath }
        }
    } catch {
        $identity.probeError = $_.Exception.Message
        try {
            $fallback = Get-Process -Id $ProcessId -ErrorAction Stop
            if ($null -ne $fallback) { $identity.exists = $true }
        } catch { }
    }
    return $identity
}

function Test-GatewayCommandLine([string]$CommandLine) {
    if ([string]::IsNullOrWhiteSpace($CommandLine)) { return $false }
    $normalized = $CommandLine.ToLowerInvariant()
    $hasModule = ($normalized -match 'hermes_cli\.main\b') -or ($normalized -match 'hermes_cli[\\/]main\.py\b')
    $hasGateway = ($normalized -match '\bgateway\b')
    $hasRun = ($normalized -match '\brun\b')
    return ($hasModule -and $hasGateway -and $hasRun)
}

function Get-GatewayPidStatus([string]$Path) {
    $record = Read-GatewayPidFile $Path
    $status = [pscustomobject]@{
        state = 'absent'
        pid = $record.pid
        present = $record.present
        commandLine = ''
        executablePath = ''
        detail = ''
    }
    if (-not $record.present) { return $status }
    if ($record.pid -le 0) {
        $status.state = 'invalid'
        $status.detail = $record.parseError
        return $status
    }

    $process = Get-ProcessIdentity $record.pid
    $status.commandLine = $process.commandLine
    $status.executablePath = $process.executablePath
    if (-not $process.exists) {
        $status.state = 'not-running'
        return $status
    }
    if ($process.commandLineAvailable) {
        if (Test-GatewayCommandLine $process.commandLine) {
            $status.state = 'live-gateway'
        } else {
            $status.state = 'foreign-commandline'
        }
        return $status
    }

    $status.state = 'live-unverified'
    $status.detail = if ($process.probeError) { $process.probeError } else { 'process command line unavailable' }
    return $status
}

try {
    $localAppData = [string]$env:LOCALAPPDATA
    if ([string]::IsNullOrWhiteSpace($localAppData)) {
        $localAppData = Join-Path ([string]$env:USERPROFILE) 'AppData\Local'
    }
    if ([string]::IsNullOrWhiteSpace($HermesHome)) {
        if (-not [string]::IsNullOrWhiteSpace([string]$env:HERMES_HOME)) {
            $HermesHome = [string]$env:HERMES_HOME
        } else {
            $HermesHome = Join-Path $localAppData 'hermes'
        }
    }
    if ([string]::IsNullOrWhiteSpace($PythonwPath)) {
        $PythonwPath = Join-Path $localAppData 'hermes\hermes-agent\venv\Scripts\pythonw.exe'
    }
    if ([string]::IsNullOrWhiteSpace($WorkingDirectory)) {
        $WorkingDirectory = Join-Path $localAppData 'hermes\hermes-agent'
    }
    if ([string]::IsNullOrWhiteSpace($VirtualEnvPath)) {
        $VirtualEnvPath = Join-Path $localAppData 'hermes\hermes-agent\venv'
    }

    $HermesHome = Resolve-LauncherPath $HermesHome
    $PythonwPath = Resolve-LauncherPath $PythonwPath
    $WorkingDirectory = Resolve-LauncherPath $WorkingDirectory
    $VirtualEnvPath = Resolve-LauncherPath $VirtualEnvPath
    if ([string]::IsNullOrWhiteSpace($PidFile)) {
        $PidFile = Join-Path $HermesHome 'gateway.pid'
    } else {
        $PidFile = Resolve-LauncherPath $PidFile
    }

    $pidStatus = Get-GatewayPidStatus $PidFile
    $executablePresent = Test-Path -LiteralPath $PythonwPath -PathType Leaf
    $workingDirectoryPresent = Test-Path -LiteralPath $WorkingDirectory -PathType Container

    if ($pidStatus.state -eq 'live-gateway') {
        $plannedAction = 'reuse-existing-gateway'
    } elseif ($pidStatus.state -eq 'live-unverified') {
        $plannedAction = 'hold-unverified-pid'
    } elseif (-not $executablePresent) {
        $plannedAction = 'missing-executable'
    } elseif (-not $workingDirectoryPresent) {
        $plannedAction = 'missing-working-directory'
    } else {
        $plannedAction = 'launch'
    }

    $launchEnvironment = [ordered]@{
        HERMES_HOME = $HermesHome
        PYTHONIOENCODING = 'utf-8'
        HERMES_GATEWAY_DETACHED = '1'
        VIRTUAL_ENV = $VirtualEnvPath
    }
    $output = [ordered]@{
        status = 'PLANNED'
        action = $plannedAction
        dryRun = [bool]$DryRun
        mutated = $false
        spawned = $false
        reused = $false
        pid = 0
        executable = $PythonwPath
        arguments = $gatewayArguments
        argumentString = $gatewayArgumentString
        workingDirectory = $WorkingDirectory
        hermesHome = $HermesHome
        virtualEnv = $VirtualEnvPath
        pidFile = $PidFile
        pidFileState = $pidStatus.state
        pidFilePid = $pidStatus.pid
        pidFileDetail = $pidStatus.detail
        environment = $launchEnvironment
        windowless = $true
    }

    if ($DryRun) {
        $output.status = 'DRY_RUN'
        $output.wouldLaunch = ($plannedAction -eq 'launch')
        $output.wouldReuse = ($plannedAction -eq 'reuse-existing-gateway')
        if ($pidStatus.state -eq 'live-gateway') { $output.pid = $pidStatus.pid }
        Write-LauncherOutput $output
        exit 0
    }

    if ($plannedAction -eq 'reuse-existing-gateway') {
        $output.status = 'REUSED'
        $output.reused = $true
        $output.pid = $pidStatus.pid
        Write-LauncherOutput $output
        exit 0
    }
    if ($plannedAction -eq 'hold-unverified-pid') {
        $output.status = 'HOLD'
        $output.error = 'pid-file-live-process-unverified'
        Write-LauncherOutput $output
        exit 2
    }
    if (-not $executablePresent) { throw ('hermes-pythonw-missing: ' + $PythonwPath) }
    if (-not $workingDirectoryPresent) { throw ('hermes-working-directory-missing: ' + $WorkingDirectory) }

    $env:HERMES_HOME = $HermesHome
    $env:PYTHONIOENCODING = 'utf-8'
    $env:HERMES_GATEWAY_DETACHED = '1'
    $env:VIRTUAL_ENV = $VirtualEnvPath

    $process = Start-Process -FilePath $PythonwPath -ArgumentList $gatewayArgumentString -WorkingDirectory $WorkingDirectory -WindowStyle Hidden -PassThru -ErrorAction Stop
    if ($null -eq $process -or $process.Id -le 0) { throw 'hermes-launch-no-process' }

    $output.status = 'LAUNCHED'
    $output.mutated = $true
    $output.spawned = $true
    $output.pid = [int]$process.Id
    Write-LauncherOutput $output
    exit 0
} catch {
    Write-LauncherOutput ([ordered]@{
        status = 'ERROR'
        dryRun = [bool]$DryRun
        mutated = $false
        spawned = $false
        reused = $false
        error = $_.Exception.Message
    })
    exit 1
}
