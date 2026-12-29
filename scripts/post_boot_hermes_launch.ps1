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
    # The scheduled tasks have no stdout consumer. Keep a bounded-field receipt.
    if (-not $DryRun -and $HermesHome -and (Test-Path -LiteralPath "$HermesHome\logs" -PathType Container)) {
        $receipt = [ordered]@{ at = [DateTime]::UtcNow.ToString('o') }
        foreach ($key in 'status','action','pid','launchPid','gatewayState','exitCode','spawned') {
            if ($Object.Contains($key)) { $receipt[$key] = $Object[$key] }
        }
        try {
            [IO.File]::AppendAllText("$HermesHome\logs\gateway-launcher.log", (($receipt | ConvertTo-Json -Compress) + [Environment]::NewLine))
        } catch { Write-Warning 'gateway-launch-receipt-unavailable' }
    }
    Write-Output ($Object | ConvertTo-Json -Compress -Depth 8)
}

function Get-GatewayState([int]$OwnerPid) {
    if ($OwnerPid -le 0) { return 'unknown' }
    try {
        $state = [IO.File]::ReadAllText("$HermesHome\gateway_state.json") | ConvertFrom-Json
        if ($state.pid -eq $OwnerPid -and $state.gateway_state -in @('starting','running','stopping','stopped','failed','degraded')) {
            return $state.gateway_state
        }
    } catch { }
    return 'unknown'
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
        # Hermes keeps gateway.lock open for writing while it owns the gateway.
        $stream = [IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite')
        try {
            $reader = [IO.StreamReader]::new($stream)
            try { $text = $reader.ReadToEnd() } finally { $reader.Dispose() }
        } finally { $stream.Dispose() }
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
    $filter = if ($ProcessId -gt 0) { "ProcessId = $ProcessId" } else { "Name = '$name' OR Name = 'python.exe' OR Name = 'pythonw.exe'" }

    try {
        foreach ($process in @(Get-CimInstance -ClassName Win32_Process -Filter $filter -ErrorAction Stop)) {
            $line = [string]$process.CommandLine
            $sameExecutable = ($process.ExecutablePath -eq $Executable -or $line -match ('^\s*"?' + [regex]::Escape($Executable) + '(?:"|\s|$)'))
            $isGateway = Test-GatewayCommandLine $line
            if ($ProcessId -le 0 -and -not ($sameExecutable -or $isGateway)) { continue }
            if ($isGateway) {
                $evidence = Get-GatewayProcessEvidenceFallback ([int]$process.ProcessId) $Executable $Directory
                if ($null -ne $evidence -and ($ProcessId -gt 0 -or -not $evidence.otherDirectory)) { $evidence }
            } else {
                [pscustomobject]@{ pid = [int]$process.ProcessId; readable = -not [string]::IsNullOrWhiteSpace($line); gateway = $isGateway }
            }
        }
    } catch {
        Get-GatewayProcessEvidenceFallback $ProcessId $Executable $Directory
    }
}

function Get-GatewayProcessEvidenceFallback([int]$ProcessId, [string]$Executable, [string]$Directory) {
    # psutil is the host's process-inspection fallback when CIM is unavailable.
    # Return identity flags only, so process arguments never leave the probe.
    $probe = @'
import json, os, psutil, sys
def owns_profile(owner):
    # gateway/status.py locks one byte at 1 MiB. Metadata can outlive
    # the process or have been copied, so also require a real lock conflict.
    import ctypes, msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    try:
        with open(sys.argv[4], 'rb') as f:
            if json.load(f).get('pid') != owner:
                return False
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(f.fileno()))
            if kernel.LockFile(handle, 1024 * 1024, 0, 1, 0):
                kernel.UnlockFile(handle, 1024 * 1024, 0, 1, 0)
                return False
            return ctypes.get_last_error() == 33  # ERROR_LOCK_VIOLATION
    except (OSError, ValueError, AttributeError):
        return False

pid, target, directory = int(sys.argv[1]), os.path.normcase(sys.argv[2]), sys.argv[3][4:]
rows = []
for proc in (psutil.Process(pid),) if pid and psutil.pid_exists(pid) else (() if pid else psutil.process_iter(['name'])):
    try:
        if not pid and (proc.info.get('name') or '').lower() not in ('python.exe', 'pythonw.exe', os.path.basename(target)):
            continue
        args = proc.cmdline()
        module = args[1:5] == ['-m', 'hermes_cli.main', 'gateway', 'run']
        script = len(args) >= 4 and os.path.normcase(args[1]).endswith('hermes_cli\\main.py') and args[2:4] == ['gateway', 'run']
        gateway = module or script
        verified = bool(args)
        other = False
        if gateway:
            # A uv venv wrapper and its base interpreter can have different PIDs.
            trusted = {target, os.path.normcase(sys._base_executable)}
            other = os.path.normcase(os.path.normpath(proc.cwd())) != os.path.normcase(os.path.normpath(directory))
            if not pid and other:
                continue
            # The uv installation can expose the same image via a junction.
            verified = (not other and any(os.path.isfile(path) and os.path.samefile(proc.exe(), path)
                                          for path in trusted) and owns_profile(proc.pid))
        rows.append(dict(pid=proc.pid, readable=verified, gateway=gateway and verified, otherDirectory=other))
    except psutil.NoSuchProcess:
        continue
    except psutil.AccessDenied:
        if pid or (proc.info.get('name') or '').lower() == os.path.basename(target):
            rows.append(dict(pid=proc.pid, readable=False, gateway=False, otherDirectory=False))
print(json.dumps(rows))
'@
    $result = @($probe | & $probePython -I -B - $ProcessId $Executable ('cwd:' + $Directory) "$HermesHome\gateway.lock" 2>$null)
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

    try { $process = Get-GatewayProcessEvidence $record.pid $Executable $WorkingDirectory } catch {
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
            $owner = Read-GatewayPidFile "$HermesHome\gateway.lock"
            if (-not $owner.present -or $owner.pid -ne $record.pid) {
                $status.state = 'live-unverified'
                $status.detail = 'profile-lock-changed'
                return $status
            }
            $status.state = 'live-gateway'
        } else {
            $status.state = 'foreign-commandline'
        }
        return $status
    }

    $status.state = 'live-unverified'
    $status.detail = 'process-or-profile-unverified'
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
    # Match Hermes gateway_windows._resolve_detached_python. uv's pythonw
    # stub starts a console python.exe child even when the stub is hidden.
    $probePython = Join-Path $VirtualEnvPath 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $probePython -PathType Leaf)) {
        $probePython = (Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    }
    $extraPath = ''
    $cfg = Join-Path $VirtualEnvPath 'pyvenv.cfg'
    if ($PythonwPath -eq (Join-Path $VirtualEnvPath 'Scripts\pythonw.exe') -and (Test-Path -LiteralPath $cfg -PathType Leaf)) {
        $lines = [IO.File]::ReadAllLines($cfg)
        if ($lines -match '^uv\s*=') {
            $baseHome = [string]($lines -match '^home\s*=' | Select-Object -First 1)
            $baseHome = ($baseHome -replace '^home\s*=\s*','').Trim()
            $site = Join-Path $VirtualEnvPath 'Lib\site-packages'
            if (-not [IO.Path]::IsPathRooted($baseHome) -or -not (Test-Path -LiteralPath $site -PathType Container)) {
                throw 'hermes-uv-runtime-invalid'
            }
            $PythonwPath = Join-Path $baseHome 'pythonw.exe'
            $extraPath = "$WorkingDirectory;$site"
        }
    }
    if ([string]::IsNullOrWhiteSpace($PidFile)) {
        $PidFile = Join-Path $HermesHome 'gateway.pid'
    } else {
        $PidFile = Resolve-LauncherPath $PidFile
    }

    if (-not $DryRun) {
        $hash = [System.Security.Cryptography.SHA256]::Create()
        try { $scope = [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($PidFile.ToUpperInvariant()))) } finally { $hash.Dispose() }
        $mutex = [System.Threading.Mutex]::new($false, ('Global\PostBootHermesLaunch_' + $scope))
        try { $acquired = $mutex.WaitOne(15000) } catch [System.Threading.AbandonedMutexException] { $acquired = $true }
        if (-not $acquired) {
            Write-LauncherOutput @{ status = 'HOLD'; reasonCode = 'LAUNCH_PENDING'; action = 'attach-launch-active'; dryRun = $false; headless = [bool]$Headless; spawned = $false; mutated = $false }
            exit 2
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
            # A matching command without this profile's PID may still be
            # starting. Never adopt a different home or race the existing owner.
            $inspectionFailed = @($candidates | Where-Object { $_.gateway -or -not $_.readable }).Count -gt 0
        } catch { $inspectionFailed = $true }
    }
    $executablePresent = Test-Path -LiteralPath $PythonwPath -PathType Leaf
    $workingDirectoryPresent = Test-Path -LiteralPath $WorkingDirectory -PathType Container

    # During a rolling transition an old registered action may already be
    # running before even the interpreter exists. Never race that action.
    if (-not $gatewayPid -and $HermesHome -eq (Join-Path $localAppData 'hermes')) {
        try {
            $legacy = Join-Path $HermesHome 'gateway-service'
            $inFlight = Get-ScheduledTask -TaskPath '\' -TaskName 'Hermes_Gateway*' -ErrorAction Stop | Where-Object {
                $_.TaskName -eq 'Hermes_Gateway' -and $_.State -in 'Queued','Running' -and
                $_.Actions.Execute -contains (Join-Path $legacy ($_.TaskName + '.cmd'))
            }
            if ($inFlight) { $inspectionFailed = $true; $pidStatus.detail = 'legacy-task-in-flight' }
        } catch { $inspectionFailed = $true; $pidStatus.detail = 'task-inspection-failed' }
    }

    if ($gatewayPid -gt 0) {
        $plannedAction = 'reuse-existing-gateway'
    } elseif ($pidStatus.state -eq 'live-unverified' -or $inspectionFailed -or
              (Test-Path -LiteralPath "$HermesHome\active_profile" -PathType Leaf)) {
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
        gatewayState = Get-GatewayState $gatewayPid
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
    if ($extraPath) {
        if ($env:PYTHONPATH) { $extraPath += ';' + $env:PYTHONPATH }
        $env:PYTHONPATH = $extraPath
    }

    $logs = [IO.Directory]::CreateDirectory((Join-Path $HermesHome 'logs'))
    $stem = Join-Path $logs.FullName ('gateway-launch-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfff'))
    $output.stdoutLog = "$stem.stdout.log"
    $output.stderrLog = "$stem.stderr.log"
    # Windows PowerShell 5.1 Start-Process redirection can leave inherited
    # pipe handles alive until gateway shutdown. Give the child only log files.
    $launch = @'
import json, os, subprocess, sys, time
exe, work, stdout, stderr, pid_file, old_pid = sys.argv[1:]
with open(stdout, 'ab', buffering=0) as out, open(stderr, 'ab', buffering=0) as err:
    proc = subprocess.Popen([exe, '-m', 'hermes_cli.main', 'gateway', 'run'],
                            cwd=work, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                            close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW |
                            subprocess.CREATE_NEW_PROCESS_GROUP)
deadline = time.monotonic() + 10
while time.monotonic() < deadline:
    try:
        with open(pid_file, encoding='utf-8-sig') as handle:
            record = json.load(handle)
        pid = int(record.get('pid', 0) if isinstance(record, dict) else record)
        if pid > 0 and (pid != int(old_pid) or pid == proc.pid):
            break
    except (OSError, ValueError, TypeError):
        pass
    if proc.poll() not in (None, 0):
        break
    time.sleep(.15)
print(json.dumps(dict(launchPid=proc.pid, exitCode=proc.poll())))
'@
    $result = @($launch | & $probePython -I -B - $PythonwPath $WorkingDirectory $output.stdoutLog $output.stderrLog $PidFile $pidStatus.pid)
    if ($LASTEXITCODE -ne 0 -or $result.Count -ne 1) { throw 'hermes-launch-unconfirmed' }
    $child = $result[0] | ConvertFrom-Json
    $output.mutated = $true
    $output.spawned = $true
    $output.launchPid = $child.launchPid
    $output.exitCode = $child.exitCode
    $owner = Get-GatewayPidStatus $PidFile $PythonwPath
    if ($owner.state -eq 'live-gateway') {
        $output.status = 'LAUNCHED'
        $output.pid = $owner.pid
        $output.gatewayState = Get-GatewayState $owner.pid
        Write-LauncherOutput $output
        exit 0
    }
    if ($null -ne $child.exitCode -and $child.exitCode -ne 0) {
        $output.status = 'ERROR'
        $output.error = 'gateway-exited-before-ready'
        Write-LauncherOutput $output
        exit 1
    }
    $output.status = 'HOLD'
    $output.reasonCode = 'GATEWAY_PID_PENDING'
    Write-LauncherOutput $output
    exit 2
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
