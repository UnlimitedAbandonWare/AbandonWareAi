#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Headless,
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
        parseError = ''
    }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $record }

    $record.present = $true
    try {
        $text = [IO.File]::ReadAllText($Path)
    } catch {
        $record.parseError = 'pid-file-read-failed'
        return $record
    }
    if ([string]::IsNullOrWhiteSpace($text)) {
        $record.parseError = 'pid-file-empty'
        return $record
    }

    $parsed = $null
    $jsonParsed = $false
    try {
        $parsed = $text | ConvertFrom-Json -ErrorAction Stop
        $jsonParsed = $true
    } catch { }

    if ($jsonParsed) {
        $pidValue = Get-ObjectProperty $parsed 'pid'
        if ($null -eq $pidValue -and ($parsed -is [int] -or $parsed -is [long])) { $pidValue = $parsed }
        if ($null -ne $pidValue) {
            try { $record.pid = [int]$pidValue } catch { }
        }
    }
    if ($record.pid -le 0) {
        $match = [regex]::Match($text, '^\s*(\d{1,10})\s*$')
        $parsedPid = 0
        if ($match.Success -and [int]::TryParse($match.Groups[1].Value, [ref]$parsedPid)) { $record.pid = $parsedPid }
    }
    if ($record.pid -le 0) {
        $record.parseError = 'pid-file-no-valid-pid'
    }
    return $record
}

function Get-GatewayProcessEvidence([int]$ProcessId, [string]$Executable, [string]$Directory) {
    $name = [IO.Path]::GetFileName($Executable).Replace("'", "''")
    $filter = if ($ProcessId -gt 0) { "ProcessId = $ProcessId" } else { "Name = '$name'" }

    try {
        foreach ($process in @(Get-CimInstance -ClassName Win32_Process -Filter $filter -ErrorAction Stop)) {
            $line = [string]$process.CommandLine
            $sameExecutable = ($process.ExecutablePath -eq $Executable -or $line -match ('^\s*"?' + [regex]::Escape($Executable) + '(?:"|\s|$)'))
            if ($ProcessId -le 0 -and -not $sameExecutable) { continue }
            $isGateway = Test-GatewayCommandLine $line
            if ($ProcessId -le 0 -and $isGateway) {
                Get-GatewayProcessEvidenceFallback ([int]$process.ProcessId) $Executable $Directory
            } else {
                [pscustomobject]@{ pid = [int]$process.ProcessId; readable = -not [string]::IsNullOrWhiteSpace($line); gateway = $isGateway }
            }
        }
    } catch {
        Get-GatewayProcessEvidenceFallback $ProcessId $Executable $Directory
    }
}

function Get-GatewayProcessEvidenceFallback([int]$ProcessId, [string]$Executable, [string]$Directory) {
    $python = Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
    # psutil is the host's process-inspection fallback when CIM is unavailable.
    # Return identity flags only, so process arguments never leave the probe.
    $probe = @'
import json, os, psutil, sys
pid, target, directory = int(sys.argv[1]), os.path.normcase(sys.argv[2]), sys.argv[3][4:]
rows = []
for proc in (psutil.Process(pid),) if pid and psutil.pid_exists(pid) else (() if pid else psutil.process_iter(['name'])):
    try:
        if not pid and (proc.info.get('name') or '').lower() != os.path.basename(target):
            continue
        args = proc.cmdline()
        if not pid and target not in (os.path.normcase(proc.exe()), os.path.normcase(args[0]) if args else ''):
            continue
        module = args[1:5] == ['-m', 'hermes_cli.main', 'gateway', 'run']
        script = len(args) >= 4 and os.path.normcase(args[1]).endswith('hermes_cli\\main.py') and args[2:4] == ['gateway', 'run']
        gateway = module or script
        if gateway and directory:
            gateway = os.path.normcase(os.path.normpath(proc.cwd())) == os.path.normcase(os.path.normpath(directory))
        rows.append(dict(pid=proc.pid, readable=bool(args), gateway=gateway))
    except psutil.NoSuchProcess:
        continue
    except psutil.AccessDenied:
        if pid or (proc.info.get('name') or '').lower() == os.path.basename(target):
            rows.append(dict(pid=proc.pid, readable=False, gateway=False))
print(json.dumps(rows))
'@
    $result = @($probe | & $python.Source -I -B - $ProcessId $Executable ('cwd:' + $Directory) 2>$null)
    if ($LASTEXITCODE -ne 0 -or $result.Count -ne 1) { throw 'hermes-process-inspection-failed' }
    $rows = $result[0] | ConvertFrom-Json
    foreach ($row in $rows) { $row }
}

function Test-GatewayCommandLine([string]$CommandLine) {
    if ([string]::IsNullOrWhiteSpace($CommandLine)) { return $false }
    return ($CommandLine -match '^\s*(?:"[^"]+"|\S+)\s+(?:-m\s+"?hermes_cli\.main"?|"?[^"\r\n]*hermes_cli[\\/]main\.py"?)\s+"?gateway"?\s+"?run"?(?=\s|$)')
}

function Get-GatewayPidStatus([string]$Path, [string]$Executable) {
    $record = Read-GatewayPidFile $Path
    $status = [pscustomobject]@{
        state = 'absent'
        pid = $record.pid
        present = $record.present
        detail = ''
    }
    if (-not $record.present) { return $status }
    if ($record.pid -le 0) {
        $status.state = 'invalid'
        $status.detail = $record.parseError
        return $status
    }

    try { $process = Get-GatewayProcessEvidence $record.pid $Executable } catch {
        $status.state = 'live-unverified'
        $status.detail = 'process-inspection-failed'
        return $status
    }
    if ($null -eq $process) {
        $status.state = 'not-running'
        return $status
    }
    if ($process.readable) {
        if ($process.gateway) {
            $status.state = 'live-gateway'
        } else {
            $status.state = 'foreign-commandline'
        }
        return $status
    }

    $status.state = 'live-unverified'
    $status.detail = 'process command line unavailable'
    return $status
}

$mutex = $null
$acquired = $false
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

    if (-not $DryRun) {
        $hash = [System.Security.Cryptography.SHA256]::Create()
        try { $scope = [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($PidFile.ToUpperInvariant()))) } finally { $hash.Dispose() }
        $mutex = [System.Threading.Mutex]::new($false, ('Global\PostBootHermesLaunch_' + $scope))
        try { $acquired = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $acquired = $true }
        if (-not $acquired) {
            Write-LauncherOutput @{ status = 'ALREADY_RUNNING'; reasonCode = 'ALREADY_RUNNING'; action = 'attach-launch-active'; dryRun = $false; headless = [bool]$Headless; spawned = $false; mutated = $false }
            exit 0
        }
    }

    $pidStatus = Get-GatewayPidStatus $PidFile $PythonwPath
    $gatewayPid = 0
    $inspectionFailed = $false
    if ($pidStatus.state -eq 'live-gateway') {
        $gatewayPid = $pidStatus.pid
    } elseif ($pidStatus.state -ne 'live-unverified') {
        try {
            $candidates = @(Get-GatewayProcessEvidence 0 $PythonwPath $WorkingDirectory)
            $gateway = $candidates | Where-Object { $_.gateway } | Select-Object -First 1
            if ($null -ne $gateway) { $gatewayPid = $gateway.pid }
            $inspectionFailed = @($candidates | Where-Object { -not $_.readable }).Count -gt 0
        } catch { $inspectionFailed = $true }
    }
    $executablePresent = Test-Path -LiteralPath $PythonwPath -PathType Leaf
    $workingDirectoryPresent = Test-Path -LiteralPath $WorkingDirectory -PathType Container

    if ($gatewayPid -gt 0) {
        $plannedAction = 'reuse-existing-gateway'
    } elseif ($pidStatus.state -eq 'live-unverified' -or $inspectionFailed) {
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
        headless = [bool]$Headless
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
        if ($gatewayPid -gt 0) { $output.pid = $gatewayPid }
        Write-LauncherOutput $output
        exit 0
    }

    if ($plannedAction -eq 'reuse-existing-gateway') {
        $output.status = 'REUSED'
        $output.reasonCode = 'ALREADY_RUNNING'
        $output.reused = $true
        $output.pid = $gatewayPid
        Write-LauncherOutput $output
        exit 0
    }
    if ($plannedAction -eq 'hold-unverified-pid') {
        $output.status = 'HOLD'
        $output.error = 'gateway-process-unverified'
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
} finally {
    if ($acquired) { $mutex.ReleaseMutex() }
    if ($null -ne $mutex) { $mutex.Dispose() }
}
