#requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateRange(0,65535)][int]$Port = 0,
    [ValidateRange(0,65535)][int]$OllamaPort = 0,
    [ValidateRange(10,1800)][int]$TimeoutSeconds = 600,
    [switch]$MetaDisplay,
    [switch]$ManagedMain,
    [switch]$Wear,
    [switch]$CheckOnly,
    [switch]$OpenBrowser,
    [switch]$ForceRestart,
    [switch]$DevWatch,
    [switch]$Preload,
    [switch]$NoGpu,
    [switch]$SkipBuildCheck,
    [switch]$ClearManualStop,
    [string]$Caller = '',
    [switch]$UserRequestedRestart,
    [switch]$NoReapConflicts,
    [switch]$Headless
)

$ErrorActionPreference = 'Stop'
$script:RagRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$script:RagListenerScript = Join-Path $PSScriptRoot 'chat_ui_vibe_listener.ps1'
. (Join-Path $PSScriptRoot 'chat_ui_vibe_lifecycle.ps1')
$script:RagStage = 'PREFLIGHT'
$script:RagLog = ''
$script:RagPhaseTimings = [Collections.Generic.List[object]]::new()
$script:RagReadiness = $null
$script:RagRestartPreparation = $null
$script:RagFixedPorts = @(18180, 18181, 18182)
if ($env:AWX_RAG_FIXED_PORTS -match '^\d{1,5}(,\d{1,5}){0,2}$') {
    $script:RagFixedPorts = @($env:AWX_RAG_FIXED_PORTS -split ',' | ForEach-Object { [int]$_ })
}

$script:RagTraceLog = Join-Path $script:RagRoot 'var\rag-launcher\launcher-trace.jsonl'

function Test-RagHeadlessLaunch {
    # W16: any agent/non-interactive marker or -Headless means no console windows.
    if ($Headless) { return $true }
    foreach ($name in @('AWX_RAG_NO_PAUSE','AWX_NONINTERACTIVE','AWX_HEADLESS','CODEX_THREAD_ID','DEVIN','ANTIGRAVITY')) {
        if (-not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name,'Process'))) { return $true }
    }
    return $false
}
$script:RagHeadless = Test-RagHeadlessLaunch

function Write-RagLaunchTrace {
    # W16: append one JSONL launch record; fail-soft so tracing never blocks a launch.
    param([string]$ChildScript, [int]$ChildPid = 0, [bool]$Reused = $false,
          $ExitCode = $null, [long]$DurationMs = 0, [string]$ErrorMessage = '', [string]$LogPath = '')
    try {
        $dir = Split-Path -Parent $script:RagTraceLog
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
        $record = [ordered]@{ traceId=[guid]::NewGuid().ToString('N'); at=(Get-Date).ToUniversalTime().ToString('o');
            script=$ChildScript; pid=$ChildPid; reused=$Reused; exitCode=$ExitCode;
            durationMs=$DurationMs; errorMessage=$ErrorMessage; logPath=$LogPath }
        Add-Content -LiteralPath $script:RagTraceLog -Value ($record | ConvertTo-Json -Compress) -Encoding UTF8
    } catch { }
}

function Send-RagFailureAlert {
    # W16: detached visible alert on failure only, and only while headless; AWX_SUPPRESS_UI_ALERTS=1 silences it.
    param([string]$Reason, [string]$LogPath)
    if (-not $script:RagHeadless -or $env:AWX_SUPPRESS_UI_ALERTS -eq '1') { return }
    try {
        $env:AWX_LAUNCH_ALERT_BODY = Protect-RagLogLine ("start_rag_stack.ps1 failed: " + $Reason + " | Logs: " + $LogPath)
        $alertCmd = '-NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show($env:AWX_LAUNCH_ALERT_BODY,''AWX RAG launch failed'',''OK'',''Error'')"'
        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -ArgumentList $alertCmd -WorkingDirectory $script:RagRoot -WindowStyle Hidden -ErrorAction Stop | Out-Null
    } catch { } finally { Remove-Item Env:AWX_LAUNCH_ALERT_BODY -ErrorAction SilentlyContinue }
}

function Write-RagStage {
    param([string]$Stage, [string]$Status, [string]$Message)
    $script:RagStage = $Stage
    $line = '{0} [{1}] {2} {3}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Stage, $Status, $Message
    Write-Host $line
    if ($script:RagLog) { Add-Content -LiteralPath $script:RagLog -Value $line -Encoding UTF8 }
}

function Invoke-RagCoordPreflightStop {
    param([switch]$CheckOnly, [switch]$DryRun, [switch]$UserRequestedRestart)
    if ($CheckOnly -or $DryRun -or $UserRequestedRestart) {
        return [pscustomobject]@{skipped=$true;available=$false;deferred=$false;reason='skipped-by-mode';document=$null}
    }
    $coord = Join-Path $script:RagRoot 'scripts\rag_server_coord.py'
    if (-not (Test-Path -LiteralPath $coord -PathType Leaf)) {
        return [pscustomobject]@{skipped=$false;available=$false;deferred=$false;reason='coordinator-missing';document=$null}
    }
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($null -eq $pythonCommand) { $pythonCommand = Get-Command python -ErrorAction SilentlyContinue }
    if ($null -eq $pythonCommand) {
        return [pscustomobject]@{skipped=$false;available=$false;deferred=$false;reason='python-missing';document=$null}
    }
    $coordArgs = @('-B', $coord, 'preflight-stop', '--root', $script:RagRoot, '--json')
    $coordOutput = $null
    $coordExit = 1
    try {
        $coordOutput = & $pythonCommand.Source @coordArgs 2>$null
        $coordExit = $LASTEXITCODE
    } catch {
        return [pscustomobject]@{skipped=$false;available=$false;deferred=$false;reason='coordinator-invocation-failed';document=$null}
    }
    $coordDoc = $null
    try { $coordDoc = ($coordOutput | Out-String) | ConvertFrom-Json } catch { }
    $coordStatus = ''
    if ($null -ne $coordDoc -and $coordDoc.PSObject.Properties['status']) { $coordStatus = [string]$coordDoc.status }
    if ($coordExit -eq 7) {
        return [pscustomobject]@{skipped=$false;available=$true;deferred=$true;reason=$(if ($coordStatus) { $coordStatus } else { 'DEFER_ACTIVE_AGENT' });document=$coordDoc}
    }
    if ($coordExit -ne 0) {
        return [pscustomobject]@{skipped=$false;available=$false;deferred=$false;reason=('coordinator-exit-' + $coordExit);document=$coordDoc}
    }
    return [pscustomobject]@{skipped=$false;available=$true;deferred=$false;reason=$(if ($coordStatus) { $coordStatus } else { 'CLEAR' });document=$coordDoc}
}

function Invoke-RagCoordStopGate {
    param([switch]$CheckOnly, [switch]$DryRun, [switch]$UserRequestedRestart)
    $preflight = Invoke-RagCoordPreflightStop -CheckOnly:$CheckOnly -DryRun:$DryRun -UserRequestedRestart:$UserRequestedRestart
    if ($preflight.deferred) {
        Write-RagStage 'PREFLIGHT' 'DEFER' 'rag_server_coord preflight-stop DEFER_ACTIVE_AGENT'
        throw 'rag-active-agent-deferred'
    }
    if (-not $preflight.skipped -and -not $preflight.available) {
        Write-RagStage 'PREFLIGHT' 'INFO' ('rag_server_coord preflight-stop fail-soft: ' + $preflight.reason)
    }
    return $preflight
}

function Get-RagHttp {
    param([string]$Url, [string]$Method = 'GET', [string]$Body = '', [hashtable]$Headers = @{})
    # Loopback health traffic must not be redirected to a login page or system proxy.
    $request = [Net.HttpWebRequest]::Create($Url)
    $request.Proxy = $null
    $request.AllowAutoRedirect = $false
    $request.Timeout = 3000
    $request.ReadWriteTimeout = 3000
    $request.Method = $Method
    foreach ($name in $Headers.Keys) { $request.Headers[$name] = [string]$Headers[$name] }
    $response = $null
    try {
        if ($Method -eq 'POST') {
            $request.ContentType = 'application/json'
            $bytes = [Text.Encoding]::UTF8.GetBytes($Body)
            $request.ContentLength = $bytes.Length
            $stream = $request.GetRequestStream()
            try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
        }
        try { $response = $request.GetResponse() } catch [Net.WebException] { $response = $_.Exception.Response }
        if ($null -eq $response) { return @{status=0;content='';contentType=''} }
        $reader = [IO.StreamReader]::new($response.GetResponseStream())
        try {
            $buffer = New-Object char[] 524288
            $length = $reader.ReadBlock($buffer, 0, $buffer.Length)
            return @{status=[int]$response.StatusCode;content=[string]::new($buffer,0,$length);contentType=[string]$response.ContentType}
        } finally { $reader.Dispose() }
    } catch { return @{status=0;content='';contentType=''} }
    finally { if ($null -ne $response) { $response.Dispose() }; $request.Abort() }
}

function Get-RagPortOwner {
    param([int]$Port)
    $rows = [Collections.Generic.List[object]]::new()
    try {
        Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop | ForEach-Object { [void]$rows.Add($_) }
    } catch {
        if ($rows.Count -eq 0 -and $_.CategoryInfo.Category -eq [Management.Automation.ErrorCategory]::ObjectNotFound -and
            $_.FullyQualifiedErrorId -match '^CmdletizationQuery_NotFound(?:_(?:LocalPort|State))?,Get-NetTCPConnection$') { return $null }
        throw 'port-owner-query-unavailable'
    }
    $owners = @($rows | Select-Object -ExpandProperty OwningProcess -Unique)
    if ($owners.Count -eq 0) { return $null }
    if ($owners.Count -ne 1) { throw 'multiple-port-owners' }
    $identity = Get-AwxProcessIdentity -ProcessId ([int]$owners[0])
    if ($null -eq $identity) { throw 'port-owner-identity-unavailable' }
    return $identity
}

function Test-RagOllama {
    param([int]$Port)
    $owner = Get-RagPortOwner -Port $Port
    if ($null -eq $owner -or $owner.processName -notmatch '^(?i:ollama)(?:\.exe)?$') { return $false }
    $version = Get-RagHttp "http://127.0.0.1:$Port/api/version"
    $tags = Get-RagHttp "http://127.0.0.1:$Port/api/tags"
    try {
        $v = $version.content | ConvertFrom-Json
        $t = $tags.content | ConvertFrom-Json
        return ($version.status -eq 200 -and $tags.status -eq 200 -and
            [string](Get-AwxObjectProperty $v 'version') -match '^\d+\.' -and
            $null -ne $t.PSObject.Properties['models'])
    } catch { return $false }
}

function Test-RagWeb {
    param([int]$Port, [switch]$MetaDisplay)
    $page = Get-RagHttp "http://127.0.0.1:$Port/chat-ui"
    if ($page.status -ne 200 -or $page.content -notmatch '/js/chat\.js|/assets/interview/app\.js') { return $false }
    if ($MetaDisplay) {
        $display = Get-RagHttp "http://127.0.0.1:$Port/assets/display/index.html"
        $lensPage = $display.content -match 'src="lens\.js(?:\?[^"<>\s]+)?"'
        $phonePage = $display.content -match 'data-fold6-test' -and $display.content -match 'id="microphone"' -and $display.content -match 'src="app\.js(?:\?[^"<>\s]+)?"'
        if ($display.status -ne 200 -or $display.content -notmatch 'display-core\.js' -or -not ($lensPage -or $phonePage)) { return $false }
        # Invalid client identity is rejected before session allocation or generation.
        $validation = Get-RagHttp "http://127.0.0.1:$Port/api/assist/display/bootstrap" 'POST' '{"clientId":""}' @{
            Origin = "http://127.0.0.1:$Port"; 'X-Display-Client' = '1'
        }
        return ($validation.status -eq 400 -and $validation.contentType -match 'application/json')
    }
    # The established sync controller rejects an empty message before retrieval/generation.
    # GET can return 404 for this POST-only route, so it is not a readiness test.
    $validation = Get-RagHttp "http://127.0.0.1:$Port/api/chat/sync" 'POST' '{"message":""}'
    return ($validation.status -eq 400 -and $validation.contentType -match 'application/json')
}

function Get-RagSpringCandidates {
    $prefix = $script:RagRoot.TrimEnd('\').Replace('/','\') + '\'
    foreach ($process in @(Get-CimInstance Win32_Process -Filter "Name='java.exe' OR Name='javaw.exe'")) {
        $command = [string]$process.CommandLine
        $normalized = $command.Replace('/','\')
        $fromRoot = $normalized.IndexOf($prefix, [StringComparison]::OrdinalIgnoreCase) -ge 0
        $mainClass = $command -match '(?:^|\s)com\.example\.lms\.LmsApplication(?:\s|$)'
        $jar = [regex]::Match($command, '(?:^|\s)-jar\s+(?:"([^"]+)"|(\S+))')
        $rootJar = $false
        if ($jar.Success) {
            $jarPath = if ($jar.Groups[1].Success) { $jar.Groups[1].Value } else { $jar.Groups[2].Value }
            if ([IO.Path]::IsPathRooted($jarPath)) {
                $rootJar = [IO.Path]::GetFullPath($jarPath).StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)
            }
        }
        if (-not (($fromRoot -and $mainClass) -or $rootJar)) {
            # Command line unreadable or foreign-looking: still ours when the
            # recorded owned-runtime manifest proves this exact process
            # (pid + creation tick + name + server-port owner under this root).
            $manifest = Find-RagRuntimeManifest -ProcessId ([int]$process.ProcessId)
            $listener = Get-AwxObjectProperty -Object $manifest -Name 'listener'
            $runId = [string](Get-AwxObjectProperty -Object $manifest -Name 'runId')
            $manifestPorts = Get-AwxObjectProperty -Object $manifest -Name 'ports'
            $manifestServer = [int](Get-AwxObjectProperty -Object $manifestPorts -Name 'server')
            $serverOwners = @()
            if ($manifestServer -gt 0) {
                $serverOwners = @(Get-NetTCPConnection -State Listen -LocalPort $manifestServer -ErrorAction SilentlyContinue |
                    Select-Object -ExpandProperty OwningProcess -Unique)
            }
            if ($null -eq $manifest -or $null -eq $listener -or
                [int](Get-AwxObjectProperty -Object $listener -Name 'processId') -ne [int]$process.ProcessId -or
                [string](Get-AwxObjectProperty -Object $manifest -Name 'schemaVersion') -cne 'awx.chat_ui_owned_runtime.v1' -or
                [string](Get-AwxObjectProperty -Object $manifest -Name 'rootHash') -cne (Get-AwxCanonicalRootHash -Root $script:RagRoot) -or
                [string]::IsNullOrWhiteSpace($runId) -or
                [string](Get-AwxObjectProperty -Object $manifest -Name 'runIdHash') -cne (Get-AwxSha256Hex -Bytes ([Text.Encoding]::UTF8.GetBytes($runId))) -or
                [string](Get-AwxObjectProperty -Object $listener -Name 'processName') -cne [string]$process.Name -or
                -not (Test-AwxSameCreationDate -Left (Get-AwxObjectProperty -Object $listener -Name 'creationDate') -Right $process.CreationDate) -or
                $serverOwners.Count -ne 1 -or [int]$serverOwners[0] -ne [int]$process.ProcessId) { continue }
            $manifestProfile = [string](Get-AwxObjectProperty -Object $manifest -Name 'springProfile')
            $manifestRole = [string](Get-AwxObjectProperty -Object $manifest -Name 'runtimeRole')
            [pscustomobject]@{
                processId = [int]$process.ProcessId
                port = $manifestServer
                metaDisplay = (@($manifestProfile.Split(',')) -contains 'meta-display')
                role = if ([string]::IsNullOrWhiteSpace($manifestRole)) { 'dev' } else { $manifestRole.ToLowerInvariant() }
            }
            continue
        }
        $ports = @(Get-NetTCPConnection -State Listen -OwningProcess $process.ProcessId -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty LocalPort -Unique)
        $portMatch = [regex]::Match($command, '(?:--|-D)server\.port=(\d+)')
        $serverPort = if ($portMatch.Success) { [int]$portMatch.Groups[1].Value } else { 0 }
        if (-not $serverPort) {
            foreach ($candidatePort in $ports) {
                if (Test-RagWeb -Port $candidatePort) { $serverPort = $candidatePort; break }
            }
        }
        # A starting/unhealthy canonical process still prevents a duplicate launch.
        $profile = [regex]::Match($command, '(?:--|-D)spring\.profiles\.active=([^\s"]+)')
        $isDisplay = $profile.Success -and (@($profile.Groups[1].Value.Split(',')) -contains 'meta-display')
        $roleMatch = [regex]::Match($command, '--awx\.runtime\.role=([^\s"]+)')
        $role = if ($roleMatch.Success) { $roleMatch.Groups[1].Value.ToLowerInvariant() } else { 'dev' }
        [pscustomobject]@{processId=[int]$process.ProcessId;port=$serverPort;metaDisplay=$isDisplay;role=$role}
    }
}

function Find-RagRuntimeManifest {
    param([int]$ProcessId)
    $base = Join-Path $script:RagRoot 'var\rag-launcher'
    if (-not (Test-Path -LiteralPath $base -PathType Container)) { return $null }
    $files = @(Get-ChildItem -LiteralPath $base -Filter 'spring-owned.json' -Recurse -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending)
    foreach ($file in $files) {
        $manifest = Read-AwxRuntimeManifest -Path $file.FullName
        if ($null -eq $manifest) { continue }
        $listenerPid = [int](Get-AwxObjectProperty (Get-AwxObjectProperty $manifest 'listener') 'processId')
        $launcherPid = [int](Get-AwxObjectProperty (Get-AwxObjectProperty $manifest 'launcher') 'processId')
        if ($listenerPid -eq $ProcessId -or $launcherPid -eq $ProcessId) { return $manifest }
    }
    return $null
}

function Get-RagProcessRole {
    # Runtime role is proven by the live command line first; the ownership manifest
    # corroborates it when the argument is absent (fail-closed toward 'wear' protection).
    param([int]$ProcessId, [string]$CommandLine = '')
    if ($CommandLine -match '--awx\.runtime\.role=([^\s"]+)') { return $Matches[1].ToLowerInvariant() }
    $manifest = Find-RagRuntimeManifest -ProcessId $ProcessId
    $manifestRole = [string](Get-AwxObjectProperty $manifest 'runtimeRole')
    if (-not [string]::IsNullOrWhiteSpace($manifestRole)) { return $manifestRole.ToLowerInvariant() }
    return 'dev'
}

function Clear-RagPortConflict {
    # Bounded cleanup of a stale demo-1-owned listener squatting a needed port:
    # only java/powershell processes whose command line lives under RagRoot are
    # reaped, the opposite wear/dev role and foreign processes stay untouched.
    # Returns $true when the port is free afterwards (BudgetSeconds caps the wait).
    param([int]$Port, [object]$Owner, [switch]$Wear, [int]$BudgetSeconds = 15)
    $ownerPid = [int](Get-AwxObjectProperty -Object $Owner -Name 'processId')
    if ($ownerPid -le 4 -or $ownerPid -eq $PID) { return $false }
    $name = ([string](Get-AwxObjectProperty -Object $Owner -Name 'processName')).ToLowerInvariant()
    if (@('java.exe', 'java', 'javaw.exe', 'javaw', 'powershell.exe', 'pwsh.exe') -notcontains $name) { return $false }
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerPid" -ErrorAction SilentlyContinue
    $command = if ($null -ne $proc) { [string]$proc.CommandLine } else { '' }
    $prefix = $script:RagRoot.TrimEnd('\').Replace('/', '\') + '\'
    if ([string]::IsNullOrWhiteSpace($command) -or
        $command.Replace('/', '\').IndexOf($prefix, [StringComparison]::OrdinalIgnoreCase) -lt 0) { return $false }
    $ownerRole = Get-RagProcessRole -ProcessId $ownerPid -CommandLine $command
    if (($ownerRole -eq 'wear') -ne [bool]$Wear) { return $false }
    Write-RagStage 'PREFLIGHT' 'REAP' "port=$Port stale demo-1 owner pid=$ownerPid process=$name role=$ownerRole; stopping (budget=${BudgetSeconds}s)"
    & cmd.exe /c "taskkill /F /T /PID $ownerPid >nul 2>&1"
    return (Wait-AwxPortsReleased -Ports @($Port) -TimeoutSeconds $BudgetSeconds)
}

function Resolve-RagSpring {
    param([int]$RequestedPort, [switch]$MetaDisplay, [switch]$Wear, [switch]$NoReap)
    if ($MetaDisplay -and $RequestedPort -notin @(0,18180)) { throw 'meta-display-fixed-port-required' }
    $candidates = @(Get-RagSpringCandidates)
    if ($MetaDisplay) {
        $dedicated = @($candidates | Where-Object { [bool](Get-AwxObjectProperty $_ 'metaDisplay') })
        # The wear runtime is a distinct identity: a dev-meta launch must never adopt it,
        # and a wear launch must never adopt a dev-meta runtime on the same fixed ports.
        $wearCands = @($dedicated | Where-Object { (Get-AwxObjectProperty $_ 'role') -eq 'wear' })
        $peers = @($dedicated | Where-Object { ((Get-AwxObjectProperty $_ 'role') -eq 'wear') -eq [bool]$Wear })
        if ($Wear -and $wearCands.Count -gt 1) { throw 'multiple-wear-runtimes' }
        if (-not $Wear -and $peers.Count -gt 1) { throw 'multiple-meta-display-runtimes' }
        $selfPid = if ($peers.Count -eq 1) { [int]$peers[0].processId } else { 0 }
        # Check all fixed ports before starting dependencies, and again immediately before launch.
        foreach ($fixedPort in $script:RagFixedPorts) {
            $owner = Get-RagPortOwner -Port $fixedPort
            if ($null -ne $owner -and ($selfPid -eq 0 -or $owner.processId -ne $selfPid)) {
                Write-RagStage 'PREFLIGHT' 'CONFLICT' "PORT_IN_USE port=$fixedPort pid=$($owner.processId) process=$($owner.processName)"
                $ownerIsWear = @($wearCands | Where-Object { [int]$_.processId -eq [int]$owner.processId }).Count -gt 0
                if ($ownerIsWear -and -not $Wear) { throw 'meta-display-wear-runtime-protected' }
                if (-not $NoReap -and (Clear-RagPortConflict -Port $fixedPort -Owner $owner -Wear:$Wear)) {
                    Write-RagStage 'PREFLIGHT' 'REAPED' "port=$fixedPort released by stale-owner reap"
                    continue
                }
                throw 'meta-display-port-conflict'
            }
        }
        if ($peers.Count -eq 1) {
            if ($peers[0].port -ne 18180) { throw 'existing-spring-port-mismatch' }
            if (-not (Test-RagWeb -Port 18180 -MetaDisplay)) { throw 'existing-spring-not-ready' }
            return @{port=18180;processId=$selfPid;reuse=$true}
        }
        return @{port=18180;processId=0;reuse=$false}
    }
    $candidates = @($candidates | Where-Object { -not [bool](Get-AwxObjectProperty $_ 'metaDisplay') })
    if ($candidates.Count -gt 0) {
        $eligible = @($candidates | Where-Object { $RequestedPort -eq 0 -or $_.port -eq $RequestedPort } | Sort-Object { [int]$_.port })
        if ($eligible.Count -eq 0) { throw 'existing-spring-port-mismatch' }
        foreach ($candidate in $eligible) {
            if ($candidate.port -gt 0 -and (Test-RagWeb -Port $candidate.port)) {
                return @{port=[int]$candidate.port;processId=[int]$candidate.processId;reuse=$true}
            }
        }
        throw 'existing-spring-not-ready'
    }
    $selected = if ($RequestedPort -gt 0) { $RequestedPort } else { 8080 }
    $owner = Get-RagPortOwner -Port $selected
    if ($null -ne $owner) {
        Write-RagStage 'PREFLIGHT' 'CONFLICT' "PORT_IN_USE port=$selected pid=$($owner.processId) process=$($owner.processName)"
        if ($NoReap -or -not (Clear-RagPortConflict -Port $selected -Owner $owner -Wear:$Wear)) { throw 'spring-port-conflict' }
    }
    return @{port=$selected;processId=0;reuse=$false}
}


function Stop-RagSpringForRestart {
    param([switch]$MetaDisplay, [switch]$Wear)
    $candidates = @(Get-RagSpringCandidates)
    if ($MetaDisplay) {
        $candidates = @($candidates | Where-Object {
            [bool](Get-AwxObjectProperty $_ 'metaDisplay') -and (((Get-AwxObjectProperty $_ 'role') -eq 'wear') -eq [bool]$Wear)
        })
    } else {
        # A generic development restart never targets the wear runtime.
        $candidates = @($candidates | Where-Object { (Get-AwxObjectProperty $_ 'role') -ne 'wear' })
    }
    foreach ($candidate in $candidates) {
        $procId = [int](Get-AwxObjectProperty $candidate 'processId')
        if ($procId -le 0) { continue }
        $identity = Get-AwxProcessIdentity -ProcessId $procId
        $command = ''
        if ($null -ne $identity) {
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
            if ($null -ne $proc) { $command = [string]$proc.CommandLine }
        }
        $role = Get-RagProcessRole -ProcessId $procId -CommandLine $command
        if (($role -eq 'wear') -ne [bool]$Wear) {
            Write-RagStage 'SPRING' 'SKIP' "pid=$procId role=$role protected-by-runtime-role"
            continue
        }
        if ($null -eq $identity) {
            Write-RagStage 'SPRING' 'SKIP' "pid=$procId identity-unproven; left running"
            continue
        }
        Write-RagStage 'SPRING' 'STOP' "pid=$procId process=$($identity.processName) role=$role force-restart"
        Stop-AwxStartedProcessTree -LauncherIdentity $identity -TimeoutSeconds 60 | Out-Null
    }
    if ($MetaDisplay) {
        foreach ($fixedPort in $script:RagFixedPorts) {
            $owner = Get-RagPortOwner -Port $fixedPort
            if ($null -eq $owner) { continue }
            $ownerPid = [int]$owner.processId
            $ownerRole = Get-RagProcessRole -ProcessId $ownerPid
            if (($ownerRole -eq 'wear') -ne [bool]$Wear) {
                Write-RagStage 'SPRING' 'SKIP' "port=$fixedPort leftover pid=$ownerPid role=$ownerRole protected-by-runtime-role"
                continue
            }
            $manifest = Find-RagRuntimeManifest -ProcessId $ownerPid
            $validation = Test-AwxOwnedRuntimeIdentity -Manifest $manifest -Root $script:RagRoot
            if (-not $validation.ok) {
                Write-RagStage 'SPRING' 'SKIP' "port=$fixedPort pid=$ownerPid ownership-unproven; left running"
                continue
            }
            Write-RagStage 'SPRING' 'STOP' "port=$fixedPort leftover pid=$ownerPid owned-runtime"
            Stop-AwxOwnedRuntime -Manifest $manifest -Root $script:RagRoot -TimeoutSeconds 30 | Out-Null
        }
    }
    Start-Sleep -Seconds 2
}

function Start-RagOllama {
    param([int]$Port, [string]$RunDirectory, [int]$TimeoutSeconds)
    if (Test-RagOllama -Port $Port) { return }
    if ($null -ne (Get-RagPortOwner -Port $Port)) { throw 'ollama-port-conflict' }
    $executable = Get-Command ollama.exe -ErrorAction SilentlyContinue
    $file = if ($executable) { $executable.Source } else { Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe' }
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw 'ollama-executable-missing' }
    $oldHost = $env:OLLAMA_HOST
    $launchAt = Get-Date
    try {
        $env:OLLAMA_HOST = "127.0.0.1:$Port"
        $child = Start-Process -FilePath $file -ArgumentList 'serve' -WorkingDirectory $script:RagRoot -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $RunDirectory 'ollama.out.log') -RedirectStandardError (Join-Path $RunDirectory 'ollama.err.log')
    } finally { $env:OLLAMA_HOST = $oldHost }
    $identity = Get-AwxProcessIdentity -ProcessId $child.Id
    $deadline = (Get-Date).AddSeconds([Math]::Min($TimeoutSeconds,60))
    try {
        do {
            $child.Refresh()
            if ($child.HasExited) { throw 'ollama-child-exited' }
            if (Test-RagOllama -Port $Port) {
                $owner = Get-RagPortOwner -Port $Port
                if ($owner.processId -ne $child.Id) { throw 'ollama-owner-changed' }
                Write-RagStage 'OLLAMA' 'STARTED' "port=$Port pid=$($child.Id)"
                Write-RagLaunchTrace -ChildScript 'ollama.exe serve' -ChildPid ([int]$child.Id) -DurationMs ([long]((Get-Date) - $launchAt).TotalMilliseconds) -LogPath (Join-Path $RunDirectory 'ollama.out.log')
                return
            }
            Start-Sleep -Milliseconds 500
        } while ((Get-Date) -lt $deadline)
        throw 'ollama-readiness-timeout'
    } catch {
        if ($null -ne $identity) { Stop-AwxStartedProcessTree -LauncherIdentity $identity -TimeoutSeconds 5 | Out-Null }
        Write-RagLaunchTrace -ChildScript 'ollama.exe serve' -ChildPid ([int]$child.Id) -ExitCode $(if ($child.HasExited) { $child.ExitCode } else { $null }) -DurationMs ([long]((Get-Date) - $launchAt).TotalMilliseconds) -ErrorMessage $_.Exception.Message -LogPath (Join-Path $RunDirectory 'ollama.err.log')
        throw
    }
}

function ConvertTo-RagNoGpuWatcherWarn {
    param($Caught)
    if ($Caught.Exception.Message -eq 'no-gpu-watchers-unproven' -and
        $Caught.Exception.Data['RagNoGpuWatcherReason'] -eq 'scan-unavailable' -and
        -not (Test-Path -LiteralPath (Join-Path $script:RagRoot 'var\meta-display.local.properties') -PathType Leaf)) {
        Write-RagStage 'ASR' 'WARN' 'gpu watcher scan unproven and local ASR config absent; continuing (a proven dev_reload_watch.ps1 still refuses NoGpu)'
        return $true
    }
    return $false
}

function Start-RagSpring {
    param([int]$Port, [string]$RunDirectory, [int]$TimeoutSeconds, [switch]$MetaDisplay, [switch]$Wear, [switch]$NoGpu, [switch]$NoReapConflicts)
    $watchTargets = @()
    if ($NoGpu) {
        try { $watchTargets = @(Get-StopWatchTargets -RequireEvidence) }
        catch { if (-not (ConvertTo-RagNoGpuWatcherWarn -Caught $_)) { throw } }
    }
    if ($NoGpu -and $watchTargets.Count -gt 0) { throw 'no-gpu-existing-devwatch' }
    # Recheck immediately before delegating. Never feed another task's state into the restart helper.
    $decision = Resolve-RagSpring -RequestedPort $Port -MetaDisplay:$MetaDisplay -Wear:$Wear -NoReap:$NoReapConflicts
    if ($decision.reuse) {
        if ($NoGpu) { throw 'no-gpu-requires-fresh-runtime' }
        Write-RagLaunchTrace -ChildScript 'spring-runtime' -ChildPid ([int]$decision.processId) -Reused $true -LogPath $RunDirectory
        return $decision
    }
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $helper = $script:RagListenerScript
    $state = Join-Path $RunDirectory 'spring-owned.json'
    $cache = Join-Path $env:LOCALAPPDATA 'AWX\rag-launcher\project-cache'
    $gradleHome = Join-Path $env:USERPROFILE '.gradle-awx-rag-launcher'
    $buildHost = 'desktop-rag-launcher'
    if ($MetaDisplay) {
        $cache = Join-Path $env:LOCALAPPDATA 'AWX\meta-display\project-cache'
        $buildHost = 'desktop-meta-display'
    }
    if ($Wear) {
        # The wear runtime keeps its own split output so a dev-meta compile can never
        # rewrite classpath or static assets underneath the running glasses session.
        $cache = Join-Path $env:LOCALAPPDATA 'AWX\meta-display-wear\project-cache'
        $buildHost = 'desktop-meta-display-wear'
    }
    $role = if ($Wear) { 'wear' } else { 'dev' }
    $arguments = '-NoProfile -File "{0}" -Port {1} -FixedPorts -StatePath "{2}" -BuildHostId {7} -ProjectCacheDir "{3}" -GradleUserHome "{4}" -OutDir "{5}" -ReadyTimeoutSeconds {6} -RuntimeRole {8}' -f $helper,$Port,$state,$cache,$gradleHome,$RunDirectory,$TimeoutSeconds,$buildHost,$role
    if ($NoGpu) { $arguments += ' -NoGpu' }
    if ($MetaDisplay) { $arguments += ' -ManagementPort 18181 -NettyPort 18182 -UiSurface meta-display -SpringProfile local,meta-display' }
    # This launcher has already made Ollama healthy. The Java manager's automatic
    # GPU discovery can otherwise select another managed port and launch a second
    # Ollama. Delegate process startup to exactly one owner for this child only.
    $priorAutostart = $env:LOCAL_LLM_AUTOSTART
    $launchAt = Get-Date
    try {
        $env:LOCAL_LLM_AUTOSTART = 'false'
        $child = Start-Process -FilePath $shell -ArgumentList $arguments -WorkingDirectory $script:RagRoot -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $RunDirectory 'spring-helper.out.log') -RedirectStandardError (Join-Path $RunDirectory 'spring-helper.err.log')
    } finally { $env:LOCAL_LLM_AUTOSTART = $priorAutostart }
    # Retain the native handle before a short-lived helper can disappear (PS 5.1).
    $null = $child.Handle
    $identity = Get-AwxProcessIdentity -ProcessId $child.Id
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $nextProgress = Get-Date
    try {
        while (-not $child.HasExited) {
            if ((Get-Date) -ge $deadline) { throw 'spring-start-timeout' }
            if ((Get-Date) -ge $nextProgress) {
                $phase = if (Test-Path (Join-Path $RunDirectory "chat-ui-vibe-listener-$Port.out.log")) { 'boot-and-readiness' } else { 'gradle-verification' }
                Write-RagStage 'SPRING' 'WAIT' "phase=$phase port=$Port logs=$RunDirectory"
                $nextProgress = (Get-Date).AddSeconds(10)
            }
            Start-Sleep -Milliseconds 500
            $child.Refresh()
        }
        $child.WaitForExit()
        $child.Refresh()
        if ($child.ExitCode -ne 0) {
            $resultPath = Join-Path $RunDirectory "chat-ui-vibe-listener-$Port.result.json"
            if (Test-Path -LiteralPath $resultPath) {
                $result = Get-Content -Raw -LiteralPath $resultPath | ConvertFrom-Json
                $status = [string](Get-AwxObjectProperty $result 'status')
                if ($status -match '^[a-z-]{1,80}$') { Write-RagStage 'SPRING' 'FAILED' "reason=$status exit=$($child.ExitCode)" }
            }
            throw 'spring-start-failed'
        }
        $manifest = Read-AwxRuntimeManifest -Path $state
        $proof = Test-AwxOwnedRuntimeIdentity -Manifest $manifest -Root $script:RagRoot
        if (-not $proof.ok) { throw 'spring-identity-not-proven' }
        Write-RagLaunchTrace -ChildScript 'chat_ui_vibe_listener.ps1' -ChildPid ([int]$child.Id) -ExitCode $child.ExitCode -DurationMs ([long]((Get-Date) - $launchAt).TotalMilliseconds) -LogPath (Join-Path $RunDirectory 'spring-helper.out.log')
        return @{port=$Port;processId=[int]$proof.listenerPid;reuse=$false}
    } catch {
        # On timeout this is our helper and descendants only; prior services are untouched.
        if (-not $child.HasExited -and $null -ne $identity) { Stop-AwxStartedProcessTree -LauncherIdentity $identity -TimeoutSeconds 10 | Out-Null }
        Write-RagLaunchTrace -ChildScript 'chat_ui_vibe_listener.ps1' -ChildPid ([int]$child.Id) -ExitCode $(if ($child.HasExited) { $child.ExitCode } else { $null }) -DurationMs ([long]((Get-Date) - $launchAt).TotalMilliseconds) -ErrorMessage $_.Exception.Message -LogPath (Join-Path $RunDirectory 'spring-helper.err.log')
        throw
    }
}

function Get-RagBuildInputFingerprint {
    param([string]$Root = $script:RagRoot)
    # Only declared source/build inputs; never enumerate the repository or user profile.
    $files = [Collections.Generic.List[string]]::new()
    foreach ($relative in @('main/java','main/resources','app/src/main','buildSrc','gradle')) {
        $directory = Join-Path $Root $relative
        if (-not (Test-Path -LiteralPath $directory -PathType Container)) { continue }
        foreach ($item in @(Get-ChildItem -LiteralPath $directory -Recurse -Force)) {
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'restart-input-reparse-point' }
            if ($item.PSIsContainer) { continue }
            $name = $item.Name
            if ($name -match '^(?i:\.env.*|\.secrets.*|auth\.json)$' -or $item.Extension -match '^(?i:\.pem|\.key|\.pfx|\.p12|\.jks)$') { continue }
            # Build outputs are not inputs, including buildSrc outputs and caches.
            $path = $item.FullName.Substring($Root.TrimEnd('\','/').Length + 1).Replace('\','/')
            if ($path -match '(^|/)(build|\.gradle|\.secrets)(/|$)') { continue }
            $files.Add($item.FullName)
        }
    }
    foreach ($relative in @('build.gradle.kts','build.gradle','settings.gradle.kts','settings.gradle','gradle.properties','gradlew.bat','app/build.gradle.kts','app/build.gradle')) {
        $file = Join-Path $Root $relative
        if (Test-Path -LiteralPath $file -PathType Leaf) { $files.Add($file) }
    }
    $records = foreach ($file in @($files | Sort-Object -Unique)) {
        $relative = $file.Substring($Root.TrimEnd('\','/').Length + 1).Replace('\','/')
        $relative + ':' + (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes(($records -join "`n"))))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Get-RagRestartRuntimeGeneration {
    param([switch]$MetaDisplay, [switch]$Wear)
    # Reuse the launcher's normal candidate + manifest + owner contracts. No
    # new process discovery/fallback is introduced by this observation.
    $candidates = @(Get-RagSpringCandidates)
    if ($MetaDisplay) {
        $candidates = @($candidates | Where-Object {
            [bool](Get-AwxObjectProperty $_ 'metaDisplay') -and (((Get-AwxObjectProperty $_ 'role') -eq 'wear') -eq [bool]$Wear)
        })
    } else {
        $candidates = @($candidates | Where-Object { (Get-AwxObjectProperty $_ 'role') -ne 'wear' })
    }
    $records = @(
        foreach ($candidate in @($candidates | Sort-Object { [int]$_.processId })) {
            $processId = [int](Get-AwxObjectProperty $candidate 'processId')
            $manifest = Find-RagRuntimeManifest -ProcessId $processId
            $proof = Test-AwxOwnedRuntimeIdentity -Manifest $manifest -Root $script:RagRoot
            $listener = Get-AwxObjectProperty $manifest 'listener'
            $launcher = Get-AwxObjectProperty $manifest 'launcher'
            $ports = Get-AwxObjectProperty $manifest 'ports'
            $runId = [string](Get-AwxObjectProperty $manifest 'runId')
            $runIdHash = [string](Get-AwxObjectProperty $manifest 'runIdHash')
            if ($null -eq $manifest -or -not $proof.ok -or $processId -le 0 -or
                [int](Get-AwxObjectProperty $listener 'processId') -ne $processId -or
                [string]::IsNullOrWhiteSpace($runId) -or
                $runIdHash -cne (Get-AwxSha256Hex -Bytes ([Text.Encoding]::UTF8.GetBytes($runId)))) {
                throw 'restart-runtime-generation-unproven'
            }
            [ordered]@{rootHash=[string](Get-AwxObjectProperty $manifest 'rootHash');
                runtimeRole=[string](Get-AwxObjectProperty $manifest 'runtimeRole');
                springProfile=[string](Get-AwxObjectProperty $manifest 'springProfile');runIdHash=$runIdHash;
                listenerPid=$processId;listenerCreationDate=[string](Get-AwxObjectProperty $listener 'creationDate');
                launcherPid=[int](Get-AwxObjectProperty $launcher 'processId');
                launcherCreationDate=[string](Get-AwxObjectProperty $launcher 'creationDate');
                serverPort=[int](Get-AwxObjectProperty $ports 'server');
                managementPort=[int](Get-AwxObjectProperty $ports 'management');
                nettyPort=[int](Get-AwxObjectProperty $ports 'netty')}
        }
    )
    # Only the allowlisted generation hash leaves this function, not commands.
    $json = ConvertTo-Json -InputObject $records -Depth 5 -Compress
    return (Get-AwxSha256Hex -Bytes ([Text.Encoding]::UTF8.GetBytes($json)))
}

function Invoke-RagRestartPreparation {
    param([string]$RunDirectory, [switch]$MetaDisplay, [switch]$Wear)
    $startedAtUtc = (Get-Date).ToUniversalTime().ToString('o')
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $inputFingerprint = Get-RagBuildInputFingerprint
    $preparationDirectory = Join-Path $RunDirectory 'restart-preparation'
    $hostId = 'restart-verify-' + [guid]::NewGuid().ToString('N')
    $outputRoot = Join-Path $preparationDirectory 'outputs'
    New-Item -ItemType Directory -Force -Path $preparationDirectory | Out-Null
    $priorHost = $env:AWX_BUILD_HOST_ID
    $priorSplit = $env:AWX_SPLIT_BUILD_OUTPUTS
    $status = 'FAIL'
    $verification = $null
    try {
        $env:AWX_BUILD_HOST_ID = $hostId
        $env:AWX_SPLIT_BUILD_OUTPUTS = '1'
        # The explicit Gradle properties override gradle.properties as well as
        # inherited environment values, like the existing DevWatch preflight.
        $tasks = @('checkLangchain4jVersionPurity','checkSourceSetHygiene','compileJava','processResources',
            '-Pawx.splitBuildOutputs=true',("-Pawx.buildHostId=$hostId"),("-Pawx.buildRootDir=$outputRoot"))
        $verification = Invoke-AwxGradleVerification -Root $script:RagRoot -GradlePath (Join-Path $script:RagRoot 'gradlew.bat') `
            -Tasks $tasks -ProjectCacheDir (Join-Path $preparationDirectory 'project-cache') `
            -OutLog (Join-Path $preparationDirectory 'verification.out.log') -ErrLog (Join-Path $preparationDirectory 'verification.err.log')
        $verificationExitValue = $verification.exitCode
        $verificationExitIsInteger = $null -ne $verificationExitValue -and (@([sbyte], [byte], [int16], [uint16], [int32], [uint32], [int64], [uint64]) -contains $verificationExitValue.GetType())
        if ($null -eq $verification -or -not $verificationExitIsInteger -or $verificationExitValue -ne 0 -or
            [string]::IsNullOrWhiteSpace([string]$verification.status) -or [string]$verification.status -match 'skip|unknown' -or
            $null -eq $verification.taskCount -or [int]$verification.taskCount -lt 4) { throw 'restart-preparation-failed' }
        if ((Get-RagBuildInputFingerprint) -cne $inputFingerprint) { throw 'restart-input-changed-during-preparation' }
        $status = 'PASS'
        return [ordered]@{status='prepared';inputFingerprint=$inputFingerprint;buildHostId=$hostId;
            outputRoot=$outputRoot;verificationTaskCount=4;helperReportedArgumentCount=[int]$verification.taskCount;
            startedAtUtc=$startedAtUtc;elapsedMs=$clock.Elapsed.TotalMilliseconds}
    } finally {
        $env:AWX_BUILD_HOST_ID = $priorHost
        $env:AWX_SPLIT_BUILD_OUTPUTS = $priorSplit
        $clock.Stop()
        $script:RagRestartPreparation = [ordered]@{status=$status;inputFingerprint=$inputFingerprint;buildHostId=$hostId;
            verificationExitCode=$(if ($null -ne $verification) { $verification.exitCode } else { $null });
            verificationRequestedTaskCount=4;runtimeOutputsReused=$false;elapsedMs=$clock.Elapsed.TotalMilliseconds}
        $script:RagPhaseTimings.Add([ordered]@{phase='isolated-restart-preparation';status=$status;startedAtUtc=$startedAtUtc;
            endedAtUtc=(Get-Date).ToUniversalTime().ToString('o');elapsedMs=$clock.Elapsed.TotalMilliseconds})
    }
}

function Invoke-RagServices {
    param([int]$RequestedPort, [int]$OllamaPort, [string]$RunDirectory, [int]$TimeoutSeconds, [switch]$CheckOnly, [switch]$MetaDisplay, [switch]$ForceRestart, [switch]$Wear, [switch]$Preload, [switch]$NoGpu, [switch]$NoReapConflicts)
    $script:RagPhaseTimings = [Collections.Generic.List[object]]::new()
    $script:RagReadiness = $null
    $script:RagRestartPreparation = $null
    $watchTargets = @()
    if ($NoGpu) {
        try { $watchTargets = @(Get-StopWatchTargets -RequireEvidence) }
        catch { if (-not (ConvertTo-RagNoGpuWatcherWarn -Caught $_)) { throw } }
    }
    if ($NoGpu -and $watchTargets.Count -gt 0) { throw 'no-gpu-existing-devwatch' }
    Write-RagStage 'PREFLIGHT' 'CHECK' 'Checking existing Spring identity and port ownership.'
    if ($ForceRestart -and -not $CheckOnly) {
        Write-RagStage 'SPRING' 'PREPARE' 'Validating isolated build outputs before owned runtime replacement.'
        $runtimeGeneration = Get-RagRestartRuntimeGeneration -MetaDisplay:$MetaDisplay -Wear:$Wear
        $prepared = Invoke-RagRestartPreparation -RunDirectory $RunDirectory -MetaDisplay:$MetaDisplay -Wear:$Wear
        $script:RagRestartPreparation['runtimeGenerationHash'] = $runtimeGeneration
        $script:RagRestartPreparation['runtimeGenerationAdmission'] = 'NOT_REACHED'
        if ((Get-RagBuildInputFingerprint) -cne $prepared.inputFingerprint) { throw 'restart-input-changed-before-stop' }
        $watchTargets = @()
        if ($NoGpu) {
            try { $watchTargets = @(Get-StopWatchTargets -RequireEvidence) }
            catch { if (-not (ConvertTo-RagNoGpuWatcherWarn -Caught $_)) { throw } }
        }
        if ($NoGpu -and $watchTargets.Count -gt 0) { throw 'no-gpu-existing-devwatch' }
        # Prepared outputs are validation evidence only. The normal listener still
        # verifies its own role-specific lane after the existing owned stop.
        Write-RagStage 'SPRING' 'RESTART' 'Isolated verification passed: replacing the owned Spring runtime.'
        $stopClock = [Diagnostics.Stopwatch]::StartNew()
        $stopStatus = 'FAIL'
        $stopStartedUtc = (Get-Date).ToUniversalTime().ToString('o')
        try {
            $script:RagRestartPreparation['runtimeGenerationAdmission'] = 'UNKNOWN'
            $runtimeGenerationBeforeStop = Get-RagRestartRuntimeGeneration -MetaDisplay:$MetaDisplay -Wear:$Wear
            $script:RagRestartPreparation['runtimeGenerationBeforeStopHash'] = $runtimeGenerationBeforeStop
            $script:RagRestartPreparation['runtimeGenerationAdmission'] = if ($runtimeGenerationBeforeStop -ceq $runtimeGeneration) { 'PASS' } else { 'CHANGED' }
            if ($runtimeGenerationBeforeStop -cne $runtimeGeneration) {
                throw 'restart-runtime-generation-changed-before-stop'
            }
            Stop-RagSpringForRestart -MetaDisplay:$MetaDisplay -Wear:$Wear
            $stopStatus = 'PASS'
        } finally {
            $stopClock.Stop()
            $script:RagPhaseTimings.Add([ordered]@{phase='owned-runtime-stop';status=$stopStatus;startedAtUtc=$stopStartedUtc;
                endedAtUtc=(Get-Date).ToUniversalTime().ToString('o');elapsedMs=$stopClock.Elapsed.TotalMilliseconds})
        }
    }
    $spring = Resolve-RagSpring -RequestedPort $RequestedPort -MetaDisplay:$MetaDisplay -Wear:$Wear -NoReap:($CheckOnly -or $NoReapConflicts)
    if ($NoGpu -and $spring.reuse) { throw 'no-gpu-requires-fresh-runtime' }
    if (-not $NoGpu -and ($spring.port -eq $OllamaPort -or ($MetaDisplay -and $OllamaPort -in @(18181,18182)))) { throw 'service-ports-overlap' }
    if ($NoGpu) {
        Write-RagStage 'OLLAMA' 'SKIP' 'NoGpu requested: no local model startup or preload.'
    } else {
        Write-RagStage 'OLLAMA' 'CHECK' "http://127.0.0.1:$OllamaPort"
        if (Test-RagOllama -Port $OllamaPort) {
            Write-RagStage 'OLLAMA' 'REUSED' "port=$OllamaPort"
            $ollamaOwner = Get-RagPortOwner -Port $OllamaPort
            Write-RagLaunchTrace -ChildScript 'ollama.exe' -ChildPid $(if ($null -ne $ollamaOwner) { [int]$ollamaOwner.processId } else { 0 }) -Reused $true -LogPath ''
        } else {
            if ($CheckOnly) { throw 'ollama-not-ready' }
            Start-RagOllama -Port $OllamaPort -RunDirectory $RunDirectory -TimeoutSeconds $TimeoutSeconds
        }
    }
    if ($Preload -and -not $CheckOnly -and -not $NoGpu) {
        # Ollama is confirmed ready above (reused or just started). Warm light
        # models in the background so the first real request skips cold load;
        # this must never block the boot path.
        $preloadScript = Join-Path $PSScriptRoot 'ollama-light-preload.ps1'
        if (Test-Path -LiteralPath $preloadScript) {
            $preArgs = @('-NoProfile','-File',$preloadScript,'-Port',"$OllamaPort",'-KeepAlive','60m','-Force')
            $preChild = Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') `
                -ArgumentList $preArgs -WorkingDirectory $script:RagRoot -WindowStyle Hidden -PassThru `
                -RedirectStandardOutput (Join-Path $RunDirectory 'ollama-preload.out.log') `
                -RedirectStandardError (Join-Path $RunDirectory 'ollama-preload.err.log')
            Write-RagStage 'PRELOAD' 'STARTED' "port=$OllamaPort pid=$($preChild.Id) keepAlive=60m"
            Write-RagLaunchTrace -ChildScript 'ollama-light-preload.ps1' -ChildPid ([int]$preChild.Id) -LogPath (Join-Path $RunDirectory 'ollama-preload.out.log')
        } else {
            Write-RagStage 'PRELOAD' 'SKIP' 'ollama-light-preload.ps1 missing'
        }
    }
    Write-RagStage 'SPRING' 'CHECK' "port=$($spring.port)"
    if ($spring.reuse) {
        Write-RagStage 'SPRING' 'REUSED' "port=$($spring.port) pid=$($spring.processId)"
        Write-RagLaunchTrace -ChildScript 'spring-runtime' -ChildPid ([int]$spring.processId) -Reused $true -LogPath $RunDirectory
    } else {
        if ($CheckOnly) { throw 'spring-not-running' }
        $spring = Start-RagSpring -Port $spring.port -RunDirectory $RunDirectory -TimeoutSeconds $TimeoutSeconds -MetaDisplay:$MetaDisplay -Wear:$Wear -NoGpu:$NoGpu -NoReapConflicts:$NoReapConflicts
    }
    Write-RagStage 'RAG' 'CHECK' 'Checking UI and input-validation API; no model-generation request.'
    $httpClock = [Diagnostics.Stopwatch]::StartNew()
    $httpStatus = 'FAIL'
    $httpStartedUtc = (Get-Date).ToUniversalTime().ToString('o')
    try {
        if (-not (Test-RagWeb -Port $spring.port -MetaDisplay:$MetaDisplay)) { throw 'rag-web-not-ready' }
        $primary = Get-RagHttp "http://127.0.0.1:$($spring.port)/chat"
        if ($primary.status -ne 200 -or $primary.content -notmatch '/js/chat\.js') { throw 'primary-chat-not-ready' }
        $httpStatus = 'PASS'
    } finally {
        $httpClock.Stop()
        $script:RagPhaseTimings.Add([ordered]@{phase='http-shell-and-input-validation';status=$httpStatus;startedAtUtc=$httpStartedUtc;
            endedAtUtc=(Get-Date).ToUniversalTime().ToString('o');elapsedMs=$httpClock.Elapsed.TotalMilliseconds})
    }
    $script:RagReadiness = [ordered]@{primaryChat='PASS';httpShell='PASS';inputValidation='PASS';
        displayHttp=$(if ($MetaDisplay) { 'PASS' } else { 'NOT_REQUESTED' });
        changedAssetBundle='NOT_RUN';browserFirstFrame='NOT_RUN';lens600x600='NOT_RUN';modelGeneration='NOT_RUN'}
    if (-not $NoGpu -and -not (Test-RagOllama -Port $OllamaPort)) { throw 'ollama-lost-before-ready' }
    return $spring
}

function Get-RagDisplayRegistrationUrl {
    # Reuse the existing public-base setting; printing it does not verify the external gateway.
    $base = $env:APP_PUBLIC_BASE_URL
    if ([string]::IsNullOrWhiteSpace($base)) {
        $config = Get-Content -LiteralPath (Join-Path $script:RagRoot 'main/resources/application.yml') -Raw -Encoding UTF8
        $match = [regex]::Match($config, '(?m)^\s+public-base-url:\s*\$\{APP_PUBLIC_BASE_URL:(https://[^}\s]+)\}\s*$')
        if (-not $match.Success) { return '' }
        $base = $match.Groups[1].Value
    }
    $uri = $null
    if (-not [uri]::TryCreate($base, [UriKind]::Absolute, [ref]$uri) -or $uri.Scheme -ne 'https' -or
        $uri.UserInfo -or $uri.Query -or $uri.Fragment -or [uri]::CheckHostName($uri.Host) -eq [UriHostNameType]::Unknown) {
        throw 'meta-display-public-url-invalid'
    }
    return $uri.AbsoluteUri.TrimEnd('/') + '/assets/display/index.html'
}

function Test-RagHttpsOptIn {
    $value = $env:AWX_OPTIONAL_HTTPS_ENABLED
    if ($null -eq $value) { $value = [Environment]::GetEnvironmentVariable('AWX_OPTIONAL_HTTPS_ENABLED', 'User') }
    return $null -ne $value -and $value.Trim().ToLowerInvariant() -in @('true','1','yes','y','on')
}

function Invoke-RagHttpsStart {
    # Helper output goes to files, not an inherited pipe: a pipe-captured child
    # hands its stdout handle to caddy.exe (bInheritHandles) and the launcher then
    # waits on pipe EOF forever even after the helper exits (2026-10-12 stall).
    param([uri]$PublicUrl, [int]$BackendPort, [string]$RunDirectory)
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $helper = Join-Path $script:RagRoot 'scripts\domain_optional_https.ps1'
    $priorModulePath = $env:PSModulePath
    try {
        $env:PSModulePath = ''
        $startAt = Get-Date
        $start = Start-Process -FilePath $shell -WindowStyle Hidden -PassThru `
            -ArgumentList @('-NoProfile','-NonInteractive','-File',$helper,
                '-Mode','start','-EnableHttps','-Domain',$PublicUrl.Host,'-HttpsPort',[string]$PublicUrl.Port,
                '-BackendAddress',"127.0.0.1:$BackendPort") `
            -RedirectStandardOutput (Join-Path $RunDirectory 'https-start.out.log') `
            -RedirectStandardError (Join-Path $RunDirectory 'https-start.err.log')
        if (-not $start.WaitForExit(30000)) {
            try { Stop-Process -Id $start.Id -Force -ErrorAction Stop } catch { }
            Write-RagLaunchTrace -ChildScript 'domain_optional_https.ps1 start' -ChildPid $start.Id -DurationMs ([long]((Get-Date) - $startAt).TotalMilliseconds) -ErrorMessage 'optional-https-start-timeout' -LogPath (Join-Path $RunDirectory 'https-start.err.log')
            throw 'optional-https-start-timeout'
        }
        if ($start.ExitCode -ne 0) {
            Write-RagLaunchTrace -ChildScript 'domain_optional_https.ps1 start' -ChildPid $start.Id -ExitCode $start.ExitCode -DurationMs ([long]((Get-Date) - $startAt).TotalMilliseconds) -ErrorMessage 'optional-https-start-failed' -LogPath (Join-Path $RunDirectory 'https-start.err.log')
            throw 'optional-https-start-failed'
        }
        Write-RagLaunchTrace -ChildScript 'domain_optional_https.ps1 start' -ChildPid $start.Id -ExitCode 0 -DurationMs ([long]((Get-Date) - $startAt).TotalMilliseconds) -LogPath (Join-Path $RunDirectory 'https-start.out.log')
        # A single certificate observation per opted-in boot; no issuance here.
        $statusAt = Get-Date
        $status = Start-Process -FilePath $shell -WindowStyle Hidden -PassThru `
            -ArgumentList @('-NoProfile','-NonInteractive','-File',$helper,
                '-Mode','status','-RecordTlsObservation','-Domain',$PublicUrl.Host,'-HttpsPort',[string]$PublicUrl.Port) `
            -RedirectStandardOutput (Join-Path $RunDirectory 'https-status.out.log') `
            -RedirectStandardError (Join-Path $RunDirectory 'https-status.err.log')
        if (-not $status.WaitForExit(30000)) {
            try { Stop-Process -Id $status.Id -Force -ErrorAction Stop } catch { }
            Write-RagLaunchTrace -ChildScript 'domain_optional_https.ps1 status' -ChildPid $status.Id -DurationMs ([long]((Get-Date) - $statusAt).TotalMilliseconds) -ErrorMessage 'optional-https-status-timeout' -LogPath (Join-Path $RunDirectory 'https-status.err.log')
            throw 'optional-https-status-timeout'
        }
        Write-RagLaunchTrace -ChildScript 'domain_optional_https.ps1 status' -ChildPid $status.Id -ExitCode $status.ExitCode -DurationMs ([long]((Get-Date) - $statusAt).TotalMilliseconds) -LogPath (Join-Path $RunDirectory 'https-status.out.log')
    } finally { $env:PSModulePath = $priorModulePath }
}

function Ensure-RagDisplayHttps {
    param([string]$RegistrationUrl, [int]$BackendPort, [switch]$CheckOnly, [string]$RunDirectory)
    if (-not (Test-RagHttpsOptIn)) { return 'not_enabled' }
    $public = $null
    if (-not [uri]::TryCreate($RegistrationUrl, [UriKind]::Absolute, [ref]$public) -or
        $public.Scheme -ne 'https' -or $public.UserInfo) { throw 'meta-display-public-url-invalid' }
    $helperWarn = $null
    if (-not $CheckOnly) {
        # Optional helper must fail soft: a timeout/crash there must not fail or
        # hang the whole launch while the mutex is held.
        try { Invoke-RagHttpsStart -PublicUrl $public -BackendPort $BackendPort -RunDirectory $RunDirectory | Out-Host }
        catch { $helperWarn = (Protect-RagLogLine $_.Exception.Message) }
    }
    # When :443 is already listening (helper start succeeded or Caddy reused), a
    # warning/timeout from the auxiliary status call must not skip the real
    # local+public probes: both returning 200 still proves the path verified.
    $httpsListening = $false
    try { $httpsListening = (@(Get-NetTCPConnection -State Listen -LocalPort $public.Port -ErrorAction SilentlyContinue).Count -gt 0) } catch { }
    if ($null -ne $helperWarn -and -not $httpsListening) {
        Write-RagStage 'HTTPS' 'WARN' ("optional HTTPS helper skipped: " + $helperWarn)
        return 'https-helper-timeout-or-failed'
    }
    if ($null -ne $helperWarn) {
        Write-RagStage 'HTTPS' 'WARN' ("optional HTTPS helper warned but port $($public.Port) listens; probing anyway: " + $helperWarn)
    }
    $local = Get-RagHttp "http://127.0.0.1:$BackendPort/assets/display/index.html"
    $remote = Get-RagHttp $RegistrationUrl
    if ($local.status -ne 200 -or $remote.status -ne 200 -or $remote.content -cne $local.content) {
        if ($null -ne $helperWarn) {
            Write-RagStage 'HTTPS' 'WARN' ("optional HTTPS helper skipped: " + $helperWarn)
            return 'https-helper-timeout-or-failed'
        }
        throw 'meta-display-public-https-not-ready'
    }
    return 'tls-and-current-page-verified'
}

function Get-RagDisplayBrowserUrl {
    param([string]$Base)
    # A desktop launcher must not claim the microphone from a connected Fold6.
    $view = Get-RagHttp "$Base/api/assist/display/relay/poll" 'POST' '{"clientId":"01a0accbf1f37a60b80e6d3d1ca00001"}' @{Origin=$Base;'X-Display-Client'='1'}
    if ($view.status -eq 200) {
        try {
            if (($view.content | ConvertFrom-Json).producerConnected -eq $false) { return "$Base/assets/display/index.html" }
        } catch { }
    }
    return "$Base/assets/display/meta/index.html"
}

function Read-RagMetaAsrDefaults {
    param([string]$Path = (Join-Path $script:RagRoot 'var\meta-display.local.properties'))
    $values = @{}
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        Write-RagStage 'ASR' 'INFO' 'Local ASR config absent; inherited settings and text input remain available.'
        return $values
    }
    try {
        if ((Get-Item -LiteralPath $Path).Length -gt 32768) { throw 'asr-config-size' }
        $allowed = @('CONVERSATE_ENABLED','CONVERSATE_ASR_ENABLED','CONVERSATE_ASR_PROVIDER',
            'CONVERSATE_ASR_PYTHON','CONVERSATE_ASR_SCRIPT','CONVERSATE_ASR_MODEL',
            'CONVERSATE_ASR_CPU_THREADS','CONVERSATE_ASR_DEVICE','CONVERSATE_ASR_GPU_UUID',
            'CONVERSATE_ASR_CPU_MODEL','CONVERSATE_ASR_NATIVE_LIB','CONVERSATE_ASR_CLOUD_ENABLED')
        foreach ($line in [IO.File]::ReadAllLines($Path)) {
            if ([string]::IsNullOrWhiteSpace($line) -or $line.TrimStart().StartsWith('#')) { continue }
            if ($line -notmatch '^\s*([A-Za-z][A-Za-z0-9_.-]*)\s*=(.*)$') { throw 'asr-config-line' }
            $name = $Matches[1].ToUpperInvariant() -replace '[.-]','_'
            $value = $Matches[2].Trim()
            if ($name -notin $allowed -or $values.ContainsKey($name) -or -not $value -or $value.Length -gt 4096) { throw 'asr-config-field' }
            $values[$name] = $value
        }
        foreach ($name in @('CONVERSATE_ENABLED','CONVERSATE_ASR_ENABLED','CONVERSATE_ASR_CLOUD_ENABLED')) {
            if ($values.ContainsKey($name) -and $values[$name] -notin @('true','false')) { throw 'asr-config-boolean' }
        }
        if ($values.ContainsKey('CONVERSATE_ASR_PROVIDER') -and $values.CONVERSATE_ASR_PROVIDER -ne 'local') { throw 'asr-config-provider' }
        if ($values.ContainsKey('CONVERSATE_ASR_DEVICE') -and $values.CONVERSATE_ASR_DEVICE -notin @('cpu','cuda')) { throw 'asr-config-device' }
        if ($values.ContainsKey('CONVERSATE_ASR_CPU_THREADS') -and $values.CONVERSATE_ASR_CPU_THREADS -notmatch '^[1-8]$') { throw 'asr-config-threads' }
        if ($values.CONVERSATE_ASR_ENABLED -eq 'true') {
            foreach ($name in @('CONVERSATE_ASR_PYTHON','CONVERSATE_ASR_SCRIPT','CONVERSATE_ASR_MODEL')) {
                $kind = if ($name -eq 'CONVERSATE_ASR_MODEL') { 'Container' } else { 'Leaf' }
                if (-not $values.ContainsKey($name) -or -not [IO.Path]::IsPathRooted($values[$name]) -or
                    -not (Test-Path -LiteralPath $values[$name] -PathType $kind)) { throw 'asr-config-path' }
            }
        }
        Write-RagStage 'ASR' 'CONFIG' ('Local defaults loaded: fields={0}. Effective capture readiness is checked on microphone start.' -f $values.Count)
        return $values
    } catch {
        Write-RagStage 'ASR' 'WARN' 'Local ASR config rejected; no file values applied. Inherited settings and text input remain available.'
        return @{}
    }
}


function Start-RagDevWatch {
    param([switch]$MetaDisplay, [int]$Port = 18180)
    $watch = Join-Path $PSScriptRoot 'dev_reload_watch.ps1'
    if (-not (Test-Path -LiteralPath $watch)) {
        Write-RagStage 'DEV-RELOAD' 'SKIP' 'dev_reload_watch.ps1 missing'
        return
    }
    if ($Port -lt 1) { $Port = 18180 }
    $logDir = Join-Path $script:RagRoot 'var\dev-reload'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $out = Join-Path $logDir 'watcher.out.log'
    $err = Join-Path $logDir 'watcher.err.log'
    $argList = New-Object System.Collections.Generic.List[string]
    [void]$argList.Add('-NoLogo')
    [void]$argList.Add('-NoProfile')
    [void]$argList.Add('-File')
    [void]$argList.Add($watch)
    [void]$argList.Add('-Port')
    [void]$argList.Add([string]$Port)
    if ($MetaDisplay) { [void]$argList.Add('-MetaDisplay') }
    $child = Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') `
        -ArgumentList $argList.ToArray() -WorkingDirectory $script:RagRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err
    Write-RagStage 'DEV-RELOAD' 'STARTED' "pid=$($child.Id) port=$Port meta=$([bool]$MetaDisplay) log=$logDir\dev-reload.log"
    Write-RagLaunchTrace -ChildScript 'dev_reload_watch.ps1' -ChildPid ([int]$child.Id) -LogPath $out
}

function Get-RagListenerResult {
    param([string]$RunDirectory, [int]$Port = 0)
    if ([string]::IsNullOrWhiteSpace($RunDirectory) -or -not (Test-Path -LiteralPath $RunDirectory -PathType Container)) { return $null }
    $files = @(Get-ChildItem -LiteralPath $RunDirectory -Filter 'chat-ui-vibe-listener*.result.json' -File -ErrorAction SilentlyContinue)
    if ($files.Count -eq 0) { return $null }
    if ($Port -gt 0) {
        $exact = @($files | Where-Object { $_.Name -eq "chat-ui-vibe-listener-$Port.result.json" })
        if ($exact.Count -gt 0) { $files = $exact }
    }
    $file = $files | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    try { return (Get-Content -Raw -LiteralPath $file.FullName -Encoding UTF8 | ConvertFrom-Json) } catch { return $null }
}

function Protect-RagLogLine {
    # 로그 발췌는 에이전트 컨텍스트/JSON에 들어가므로 비밀 유사 할당·베어러 토큰을 마스킹한다.
    param([string]$Text)
    $t = [string]$Text
    $t = [regex]::Replace($t, '(?i)((?:api[-_.]?key|token|secret|password|passwd|authorization|credential)[\w.-]*\s*[:=]\s*)[^\s,;'']+', '$1<redacted>')
    $t = [regex]::Replace($t, '(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}', '$1<redacted>')
    if ($t.Length -gt 220) { $t = $t.Substring(0, 220) }
    return $t
}

function Get-RagErrorWindow {
    # 한 로그의 첫 오류 라인부터 최대 MaxLines 줄 창(3~8줄). 큰 로그는 꼬리 512KB만 읽는다.
    param([string]$Path, [int]$MaxLines = 8)
    if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) { return @() }
    $lines = @()
    try {
        $fs = [IO.FileStream]::new($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        try {
            if ($fs.Length -gt 524288) { [void]$fs.Seek(-524288, [IO.SeekOrigin]::End) }
            $reader = [IO.StreamReader]::new($fs, [Text.Encoding]::UTF8, $true)
            try { $lines = @($reader.ReadToEnd() -split "`r?`n") } finally { $reader.Dispose() }
        } finally { $fs.Dispose() }
    } catch { return @() }
    $patterns = @('\.(java|kt|groovy|scala):\d+(:\d+)?:\s*error', 'APPLICATION FAILED TO START',
        'Application run failed', 'BeanCreationException', 'BUILD FAILED', 'FAILURE:', 'error:',
        '\sERROR\s', 'Port \d+ was already in use', 'BindException', 'Address already in use',
        '(?:Caused by: )?[a-zA-Z_][\w.$]*(?:Exception|Error)(?::| at |$)')
    $hit = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        foreach ($pat in $patterns) { if ([string]$lines[$i] -match $pat) { $hit = $i; break } }
        if ($hit -ge 0) { break }
    }
    if ($hit -lt 0) { return @() }
    $start = $hit
    $end = [Math]::Min($hit + $MaxLines - 1, $lines.Count - 1)
    if (($end - $start + 1) -lt 3) { $start = [Math]::Max(0, $end - 2) }
    return @($lines[$start..$end] | ForEach-Object { Protect-RagLogLine ([string]$_) } | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
}

function Get-RagRunEvidence {
    # evidencePaths는 루트 기준 상대경로, firstErrorExcerpt는 마스킹된 첫 오류 창(3~8줄).
    # 컴파일 진단(.java:N: error)이 보이면 그 창을 우선 채택한다.
    param([string]$RunDirectory)
    $scan = [System.Collections.Generic.List[string]]::new()
    if (Test-Path -LiteralPath $RunDirectory -PathType Container) {
        foreach ($f in @(Get-ChildItem -LiteralPath $RunDirectory -Filter 'chat-ui-vibe-listener-*.err.log' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)) { $scan.Add($f.FullName) | Out-Null }
        foreach ($name in @('chat-ui-vibe-verification.err.log','spring-helper.err.log','ollama.err.log','launcher.log','chat-ui-vibe-verification.out.log')) {
            $p = Join-Path $RunDirectory $name
            if (Test-Path -LiteralPath $p -PathType Leaf) { $scan.Add($p) | Out-Null }
        }
        foreach ($f in @(Get-ChildItem -LiteralPath $RunDirectory -Filter 'chat-ui-vibe-listener-*.out.log' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)) { $scan.Add($f.FullName) | Out-Null }
        foreach ($name in @('spring-helper.out.log','ollama.out.log')) {
            $p = Join-Path $RunDirectory $name
            if (Test-Path -LiteralPath $p -PathType Leaf) { $scan.Add($p) | Out-Null }
        }
    }
    $firstErrorExcerpt = [string[]]@()
    $compileFound = $false
    $excerptSource = ''
    foreach ($path in $scan) {
        $ex = [string[]]@(Get-RagErrorWindow -Path $path)
        if ($ex.Count -eq 0) { continue }
        if (@($ex) -match '(?i)\.(java|kt|groovy|scala):\d+(:\d+)?:\s*error|:compileJava|Compilation failed') {
            $firstErrorExcerpt = $ex; $compileFound = $true; $excerptSource = $path; break
        }
        if ($firstErrorExcerpt.Count -eq 0) { $firstErrorExcerpt = $ex; $excerptSource = $path }
    }
    $seen = [System.Collections.Generic.HashSet[string]]::new()
    $evidencePaths = [System.Collections.Generic.List[string]]::new()
    $addEvidence = {
        param([string]$p)
        $rel = ConvertTo-AwxRelativePath -Root $script:RagRoot -Path $p
        if ($seen.Add($rel)) { $evidencePaths.Add($rel) | Out-Null }
    }
    if ($excerptSource) { & $addEvidence $excerptSource }
    if (Test-Path -LiteralPath $RunDirectory -PathType Container) {
        foreach ($f in @(Get-ChildItem -LiteralPath $RunDirectory -Filter 'chat-ui-vibe-listener*.result.json' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)) { & $addEvidence $f.FullName }
        foreach ($path in $scan) { & $addEvidence $path }
        foreach ($name in @('spring-owned.json','result.json')) {
            $p = Join-Path $RunDirectory $name
            if (Test-Path -LiteralPath $p -PathType Leaf) { & $addEvidence $p }
        }
    }
    return [pscustomobject][ordered]@{
        evidencePaths = [string[]]$evidencePaths.ToArray()
        firstErrorExcerpt = $firstErrorExcerpt
        compileFound = $compileFound
    }
}

function Resolve-RagFailurePoint {
    param([string]$Reason, [string]$ListenerStatus, [bool]$CompileEvidence)
    if ($CompileEvidence) { return 'compile' }
    switch ($ListenerStatus) {
        'verification-failed' { return 'verification' }
        { $_ -in @('fresh-runtime-provenance-failed','owned-runtime-attribution-failed','manifest-consume-failed','manifest-changed-after-cleanup') } { return 'provenance' }
        { $_ -in @('foreign-port-owner','protected-port-conflict') } { return 'port-conflict' }
    }
    if ($Reason -match '^ollama-') { return 'ollama' }
    if ($Reason -match 'port-conflict|port-mismatch|ports-overlap|multiple-\w+-runtimes|wear-runtime-protected') { return 'port-conflict' }
    if ($Reason -match 'provenance|identity|manifest|attribution') { return 'provenance' }
    if ($Reason -match '^spring-|existing-spring|rag-web-not-ready|bootrun|listener-|readiness|runtime-start') { return 'spring-start' }
    return 'launcher'
}

function Get-RagFailureNextAction {
    param([string]$FailurePoint)
    switch ($FailurePoint) {
        'compile' { return 'fix_compile_errors_then_rerun' }
        'verification' { return 'fix_verification_before_runtime_cleanup' }
        'ollama' { return 'inspect_ollama_runtime' }
        'port-conflict' { return 'resolve_port_or_owner_conflict' }
        'provenance' { return 'inspect_fresh_runtime_provenance' }
        'spring-start' { return 'inspect_spring_boot_logs' }
        default { return 'inspect_launcher_log' }
    }
}

function Get-RagSummaryPorts {
    param([object]$Listener, [int]$ServerPort, [bool]$MetaDisplay)
    $ports = [ordered]@{server=0;management=0;netty=0}
    if ($MetaDisplay) {
        $ports.server = 18180; $ports.management = 18181; $ports.netty = 18182
    } elseif ($ServerPort -gt 0) {
        $ports.server = $ServerPort
    }
    $selected = Get-AwxObjectProperty -Object $Listener -Name 'selectedPorts'
    foreach ($name in @('server','management','netty')) {
        $value = [int](Get-AwxObjectProperty -Object $selected -Name $name)
        if ($value -gt 0) { $ports[$name] = $value }
    }
    return $ports
}

function Write-RagRunResult {
    # result.json is the per-run record; LATEST.json is the single pointer an
    # agent reads first: same summary plus the run it points at.
    param([string]$RunDirectory, [System.Collections.IDictionary]$Summary)
    $Summary['phaseTimings'] = @($script:RagPhaseTimings.ToArray())
    $Summary['readiness'] = $script:RagReadiness
    $Summary['restartPreparation'] = $script:RagRestartPreparation
    $Summary['timingScope'] = 'launcher-phases-only; listener-phases-separate; do-not-sum-overlapping-spans'
    $Summary['cacheCondition'] = 'UNKNOWN'
    Write-AwxJsonAtomic -Path (Join-Path $RunDirectory 'result.json') -Data $Summary
    $latest = [ordered]@{schemaVersion='awx.rag_launcher_latest.v1'}
    foreach ($key in $Summary.Keys) { $latest[$key] = $Summary[$key] }
    $latest['runDirectory'] = $RunDirectory
    $latest['resultPath'] = ConvertTo-AwxRelativePath -Root $script:RagRoot -Path (Join-Path $RunDirectory 'result.json')
    Write-AwxJsonAtomic -Path (Join-Path $script:RagRoot 'var\rag-launcher\LATEST.json') -Data $latest
}

function Get-RagEvidencePaths {
    param([string]$RunDirectory)
    $paths = [System.Collections.Generic.List[string]]::new()
    foreach ($name in @('launcher.log','spring-helper.err.log','spring-helper.out.log','ollama.err.log','ollama.out.log')) {
        $p = Join-Path $RunDirectory $name
        if (Test-Path -LiteralPath $p -PathType Leaf) { $paths.Add($p) }
    }
    foreach ($f in @(Get-ChildItem -LiteralPath $RunDirectory -Filter 'chat-ui-vibe-*' -File -ErrorAction SilentlyContinue | Sort-Object Name)) {
        $paths.Add($f.FullName)
    }
    foreach ($name in @('spring-owned.json','result.json')) {
        $p = Join-Path $RunDirectory $name
        if (Test-Path -LiteralPath $p -PathType Leaf) { $paths.Add($p) }
    }
    return @($paths)
}

function Test-RagLiveTestWindow {
    # Live user-test marker written atomically by scripts/live_test_window.py.
    # While active, launchers refuse and dev_reload_watch defers compile+restart
    # so no agent can recycle 18180 mid-test. Rule SSOT:
    # .agents/skills/demo1-live-test-window/SKILL.md
    $marker = Join-Path $script:RagRoot 'var\live-test\active.json'
    if (-not (Test-Path -LiteralPath $marker -PathType Leaf)) { return $false }
    try {
        $data = Get-Content -LiteralPath $marker -Raw -Encoding UTF8 | ConvertFrom-Json
        $untilText = [string](Get-AwxObjectProperty $data 'untilKst')
        if ([string]::IsNullOrWhiteSpace($untilText)) { throw 'no-until' }
        $until = [datetimeoffset]::Parse($untilText)
        return ([datetimeoffset]::Now -lt $until)
    } catch {
        # Exists but cannot be fully evaluated: protect a possibly-live test,
        # bounded by file freshness so stale corruption cannot block forever.
        try { return ((Get-Item -LiteralPath $marker).LastWriteTime -gt (Get-Date).AddHours(-24)) } catch { return $false }
    }
}

function Test-RagStaleLauncherRun {
    # Zombie-wrapper verdict for one launcher run:
    #  (A) completed listener result + launcher.log quiet >= ReadyQuietSeconds, or
    #  (B) launcher.log quiet >= DeadQuietSeconds (wrapper start time when no log).
    # A healthy launcher refreshes launcher.log about every 10s while it works.
    param([string]$RunDirectory, [datetime]$ProcessStart, [datetime]$Now,
          [int]$ReadyQuietSeconds = 60, [int]$DeadQuietSeconds = 180)
    $log = $null
    if ($RunDirectory -and (Test-Path -LiteralPath $RunDirectory -PathType Container)) {
        $candidate = Join-Path $RunDirectory 'launcher.log'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { $log = $candidate }
    }
    $quiet = if ($log) { ($Now - (Get-Item -LiteralPath $log).LastWriteTime).TotalSeconds } else { ($Now - $ProcessStart).TotalSeconds }
    if ($quiet -lt 0) { $quiet = 0 }
    $done = $false
    if ($RunDirectory) {
        $status = [string](Get-AwxObjectProperty (Get-RagListenerResult -RunDirectory $RunDirectory) 'status')
        $done = $status -in @('listener-ready', 'verification-failed', 'failed')
    }
    if ($done -and $quiet -ge $ReadyQuietSeconds) { return $true }
    return ($quiet -ge $DeadQuietSeconds)
}

function Test-RagLauncherParentCmd {
    # Only a Start-*.bat wrapper cmd.exe may be reaped with its powershell child;
    # an interactive shell or unrelated host sharing the lineage stays untouched.
    param([string]$Name, [string]$CommandLine)
    return ($Name -match '^(?i)cmd\.exe$' -and $CommandLine -match 'Start-(?:RAG|Meta-Display)\.bat')
}

function Clear-StaleRagLauncher {
    # Reaps finished/hung start_rag_stack.ps1 wrappers still holding Local\AWX-RAG-*:
    # a helper's inherited pipe handle (caddy.exe) once kept a completed run's wrapper
    # blocked on Out-Host for hours after listener-ready (2026-10-12). java.exe,
    # caddy.exe, ollama.exe and any wrapper still logging stay untouched.
    # Returns the stopped wrapper pids.
    param([int]$ReadyQuietSeconds = 60, [int]$DeadQuietSeconds = 180)
    $base = Join-Path $script:RagRoot 'var\rag-launcher'
    $ownerMeta = $null
    try {
        $ownerPath = Join-Path $base 'mutex-owner.json'
        if (Test-Path -LiteralPath $ownerPath -PathType Leaf) {
            $ownerMeta = Get-Content -Raw -LiteralPath $ownerPath -Encoding UTF8 | ConvertFrom-Json
        }
    } catch { $ownerMeta = $null }
    $prefix = $script:RagRoot.TrimEnd('\').Replace('/', '\') + '\'
    $stopped = @()
    foreach ($proc in @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue)) {
        $wpid = [int]$proc.ProcessId
        if ($wpid -eq $PID -or $wpid -le 4) { continue }
        $command = [string]$proc.CommandLine
        if ($command -notmatch 'start_rag_stack\.ps1') { continue }
        if ($command.Replace('/', '\').IndexOf($prefix, [StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
        $runDirectory = $null
        if ($null -ne $ownerMeta -and [int](Get-AwxObjectProperty $ownerMeta 'launcherPid') -eq $wpid) {
            $runDirectory = [string](Get-AwxObjectProperty $ownerMeta 'runDirectory')
        }
        if (-not $runDirectory -and (Test-Path -LiteralPath $base -PathType Container)) {
            # Legacy wrappers have no owner file: run dirs are named yyyyMMdd-HHmmss-*
            # local time, so attribute by the name stamp nearest the process start.
            $best = $null; $bestDelta = [double]::MaxValue
            foreach ($dir in @(Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue)) {
                if ($dir.Name -notmatch '^(\d{8}-\d{6})-') { continue }
                try { $stamp = [datetime]::ParseExact($Matches[1], 'yyyyMMdd-HHmmss', $null) } catch { continue }
                $delta = [math]::Abs(($stamp - [datetime]$proc.CreationDate).TotalSeconds)
                if ($delta -lt $bestDelta) { $bestDelta = $delta; $best = $dir.FullName }
            }
            if ($bestDelta -le 30) { $runDirectory = $best }
        }
        if (-not (Test-RagStaleLauncherRun -RunDirectory $runDirectory -ProcessStart ([datetime]$proc.CreationDate) -Now (Get-Date) -ReadyQuietSeconds $ReadyQuietSeconds -DeadQuietSeconds $DeadQuietSeconds)) { continue }
        $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($proc.ParentProcessId)" -ErrorAction SilentlyContinue
        try {
            Stop-Process -Id $wpid -Force -ErrorAction Stop
            $stopped += $wpid
            Write-RagStage 'PREFLIGHT' 'REAP' "stale launcher wrapper pid=$wpid runDir=$runDirectory"
        } catch { continue }
        if ($null -ne $parent -and (Test-RagLauncherParentCmd -Name ([string]$parent.Name) -CommandLine ([string]$parent.CommandLine))) {
            try { Stop-Process -Id ([int]$parent.ProcessId) -Force -ErrorAction Stop } catch { }
        }
    }
    return $stopped
}

function Resolve-RagManagedCaller {
    param([string]$ExplicitCaller = '')

    $candidate = [string]$ExplicitCaller
    if ([string]::IsNullOrWhiteSpace($candidate)) { $candidate = [string]$env:AWX_CALLER }
    if ([string]::IsNullOrWhiteSpace($candidate)) { $candidate = [string]$env:RAG_LIFECYCLE_CALLER }
    if ([string]::IsNullOrWhiteSpace($candidate)) {
        if ($env:AWX_BAT_INTERACTIVE -eq '1') { $candidate = 'user' }
        elseif ($env:DEVIN -or $env:DEVIN_SESSION -or $env:DEVIN_SESSION_ID -or $env:DEVIN_RUN_ID) { $candidate = 'devin' }
        elseif ($env:CODEX_CI -or $env:CODEX_SANDBOX -or $env:CODEX_THREAD_ID -or $env:CODEX_HOME -or $env:CODEX_SESSION) { $candidate = 'codex' }
        elseif ($env:CI -or $env:CONTINUOUS_INTEGRATION) { $candidate = 'ci' }
        elseif ($env:ANTIGRAVITY -or $env:AGY_SESSION) { $candidate = 'agy' }
        elseif ($env:AGENT_SESSION -or $env:AWX_AGENT_WORKER) { $candidate = 'agent' }
        elseif ($script:RagHeadless) { $candidate = 'agent' }
        else { $candidate = 'user' }
    }
    $candidate = $candidate.Trim().ToLowerInvariant()
    $candidate = [regex]::Replace($candidate, '[^a-z0-9_.-]+', '-')
    $candidate = $candidate -replace '^[-.:]+|[-.:]+$', ''
    if ($candidate.Length -gt 80) { $candidate = $candidate.Substring(0, 80) }
    if ([string]::IsNullOrWhiteSpace($candidate)) { return 'unknown' }
    return $candidate
}

function Invoke-RagManagedMain {
    param(
        [switch]$CheckOnly,
        [switch]$OpenBrowser,
        [switch]$ForceRestart,
        [switch]$SkipBuildCheck,
        [switch]$ClearManualStop,
        [switch]$NoGpu,
        [switch]$MetaDisplay,
        [string]$Caller = ''
    )

    $effectiveForceRestart = if ($PSBoundParameters.ContainsKey('ForceRestart')) { [bool]$ForceRestart } else { [bool]$script:ForceRestart }
    $effectiveSkipBuildCheck = if ($PSBoundParameters.ContainsKey('SkipBuildCheck')) { [bool]$SkipBuildCheck } else { [bool]$script:SkipBuildCheck }
    $effectiveClearManualStop = if ($PSBoundParameters.ContainsKey('ClearManualStop')) { [bool]$ClearManualStop } else { [bool]$script:ClearManualStop }
    $effectiveNoGpu = if ($PSBoundParameters.ContainsKey('NoGpu')) { [bool]$NoGpu } else { [bool]$script:NoGpu }
    $effectiveMetaDisplay = if ($PSBoundParameters.ContainsKey('MetaDisplay')) { [bool]$MetaDisplay } else { [bool]$script:MetaDisplay }
    $callerSeed = if ($PSBoundParameters.ContainsKey('Caller') -and -not [string]::IsNullOrWhiteSpace($Caller)) { [string]$Caller } else { [string]$script:Caller }
    $effectiveCaller = Resolve-RagManagedCaller -ExplicitCaller $callerSeed
    $lifecycleCommand = if ($CheckOnly) { 'status' } else { 'start' }
    $runDirectory = Join-Path $script:RagRoot ('var\rag-launcher\' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-managed-' + [guid]::NewGuid().ToString('N').Substring(0,8))
    $runId = Split-Path -Leaf $runDirectory
    $script:RagLog = Join-Path $runDirectory 'launcher.log'
    $latestPath = Join-Path $script:RagRoot 'var\rag-launcher\LATEST.json'
    $lifecycle = Join-Path $script:RagRoot 'scripts\rag_main_lifecycle.py'
    $lifecycleArgs = @()
    $lifecycleResult = [pscustomobject]@{stdout='';stderr='';exitCode=0;invokeError=''}
    $compatibility = [ordered]@{attempted=$false;reason='';droppedArgs=@();clearManualStopExit=$null;forceRestartStop=$null}
    $receipt = $null
    $readiness = $null
    $attempt = 0
    $mutex = [Threading.Mutex]::new($false, ('Local\AWX-RAG-' + (Get-AwxCanonicalRootHash -Root $script:RagRoot).Substring(0,20)))
    $acquired = $false
    $savedManagedEnv = @{}

    $writeManagedResult = {
        param([bool]$OkValue, [string]$StatusValue, [string]$ReasonValue, [int]$ReturnCode)
        $summary = [ordered]@{
            schemaVersion='awx.rag_managed_main_result.v1';ok=$OkValue;status=$StatusValue;stage='MANAGED_MAIN';
            caller=$effectiveCaller;runId=$runId;action=$lifecycleCommand;reason=$ReasonValue;exitCode=$ReturnCode;
            forceRestart=$effectiveForceRestart;skipBuildCheck=$effectiveSkipBuildCheck;clearManualStop=$effectiveClearManualStop;
            noGpu=$effectiveNoGpu;metaDisplay=$effectiveMetaDisplay;logDirectory=$runDirectory;launcherLog=$script:RagLog;
            latestPath=$latestPath;lifecycle=[ordered]@{
                command='python -B scripts/rag_main_lifecycle.py';action=$lifecycleCommand;attempt=$attempt;
                exitCode=$lifecycleResult.exitCode;arguments=@($lifecycleArgs);compatibility=$compatibility;
                stdoutPath=(Join-Path $runDirectory ('lifecycle-' + $lifecycleCommand + '.stdout.log'));
                stderrPath=(Join-Path $runDirectory ('lifecycle-' + $lifecycleCommand + '.stderr.log'))
            };
            readiness=$readiness;receipt=$receipt;completedAtUtc=(Get-Date).ToUniversalTime().ToString('o')
        }
        Write-RagRunResult -RunDirectory $runDirectory -Summary $summary
        return $summary
    }

    try {
        New-Item -ItemType Directory -Path $runDirectory -Force | Out-Null
        try { $acquired = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $acquired = $true }
        if (-not $acquired) {
            $null = Clear-StaleRagLauncher
            try { $acquired = $mutex.WaitOne(5000) } catch [Threading.AbandonedMutexException] { $acquired = $true }
        }
        if (-not $acquired) { throw 'launcher-already-running' }
        Write-RagStage 'MANAGED_MAIN' 'START' "Logs: $runDirectory"
        try {
            $selfProc = Get-CimInstance Win32_Process -Filter "ProcessId=$PID" -ErrorAction SilentlyContinue
            Write-AwxJsonAtomic -Path (Join-Path $script:RagRoot 'var\rag-launcher\mutex-owner.json') -Data ([ordered]@{
                launcherPid=$PID;parentPid=$(if ($selfProc) { [int]$selfProc.ParentProcessId } else { 0 });
                runDirectory=$runDirectory;startedAtUtc=(Get-Date).ToUniversalTime().ToString('o');caller=$effectiveCaller;
                managedMain=$true;action=$lifecycleCommand })
        } catch { }

        if (-not $CheckOnly -and -not $UserRequestedRestart -and (Test-RagLiveTestWindow)) {
            Write-RagStage 'MANAGED_MAIN' 'WAIT' 'reason=live-test-window-active'
            $null = & $writeManagedResult -OkValue $false -StatusValue 'deferred' -ReasonValue 'live-test-window-active' -ReturnCode 2
            return 2
        }
        $null = Invoke-RagCoordStopGate -CheckOnly:$CheckOnly -UserRequestedRestart:$UserRequestedRestart
        if (-not (Test-Path -LiteralPath $lifecycle -PathType Leaf)) { throw 'rag-main-lifecycle-missing' }
        $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($null -eq $pythonCommand) { $pythonCommand = Get-Command python -ErrorAction SilentlyContinue }
        if ($null -eq $pythonCommand) { throw 'python-executable-missing' }
        $pythonSource = [string]$pythonCommand.Source

        $managedEnv = @{}
        if ($effectiveNoGpu) {
            $managedEnv['LOCAL_LLM_ENABLED'] = 'false'
            $managedEnv['LOCAL_LLM_AUTOSTART'] = 'false'
            $managedEnv['CONVERSATE_ASR_DEVICE'] = 'cpu'
            $managedEnv['CUDA_VISIBLE_DEVICES'] = '-1'
            $managedEnv['AWX_RAG_NO_GPU'] = '1'
        }
        if ($effectiveMetaDisplay) { $managedEnv['AWX_RAG_META_DISPLAY'] = '1' }
        foreach ($key in @($managedEnv.Keys)) {
            $savedManagedEnv[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
            [Environment]::SetEnvironmentVariable($key, $managedEnv[$key], 'Process')
        }

        $baseLifecycleArgs = @('-B', $lifecycle, $lifecycleCommand, '--root', $script:RagRoot, '--json', '--caller', $effectiveCaller, '--log-dir', $runDirectory)
        $featureLifecycleArgs = @()
        if ($effectiveForceRestart) { $featureLifecycleArgs += '--force-restart' }
        if ($effectiveSkipBuildCheck) { $featureLifecycleArgs += '--skip-build-check' }
        if ($effectiveClearManualStop) { $featureLifecycleArgs += '--clear-manual-stop' }
        if ($effectiveNoGpu) { $featureLifecycleArgs += '--no-gpu' }
        if ($effectiveMetaDisplay) { $featureLifecycleArgs += '--meta-display' }
        $lifecycleArgs = @($baseLifecycleArgs + $featureLifecycleArgs)

        $invokeNative = {
            param([string[]]$Arguments, [string]$StdoutPath, [string]$StderrPath)
            $stdout = ''
            $stderr = ''
            $exitCode = 1
            $invokeError = ''
            $previousActionPreference = $ErrorActionPreference
            try {
                $ErrorActionPreference = 'Continue'
                $stdout = [string](& $pythonSource @Arguments 2>$StderrPath | Out-String)
                if ($null -ne $LASTEXITCODE) { $exitCode = [int]$LASTEXITCODE }
            } catch {
                $invokeError = Protect-RagLogLine $_.Exception.Message
                if ($null -ne $LASTEXITCODE) { $exitCode = [int]$LASTEXITCODE }
            } finally {
                $ErrorActionPreference = $previousActionPreference
            }
            try {
                $utf8NoBom = [Text.UTF8Encoding]::new($false)
                [IO.File]::WriteAllText($StdoutPath, [string]$stdout, $utf8NoBom)
                if (-not (Test-Path -LiteralPath $StderrPath -PathType Leaf)) { [IO.File]::WriteAllText($StderrPath, '', $utf8NoBom) }
                $stderr = [IO.File]::ReadAllText($StderrPath)
            } catch { }
            return [pscustomobject]@{stdout=[string]$stdout;stderr=[string]$stderr;exitCode=$exitCode;invokeError=$invokeError}
        }

        $stdoutPath = Join-Path $runDirectory ('lifecycle-' + $lifecycleCommand + '.stdout.log')
        $stderrPath = Join-Path $runDirectory ('lifecycle-' + $lifecycleCommand + '.stderr.log')
        Write-RagStage 'MANAGED_MAIN' 'INVOKE' "python -B scripts/rag_main_lifecycle.py $lifecycleCommand log=$stdoutPath"
        $attempt = 1
        $lifecycleResult = & $invokeNative -Arguments $lifecycleArgs -StdoutPath $stdoutPath -StderrPath $stderrPath
        $combinedLifecycleError = ([string]$lifecycleResult.stderr + "`n" + [string]$lifecycleResult.stdout + "`n" + [string]$lifecycleResult.invokeError)
        $unsupportedArguments = ($lifecycleResult.exitCode -eq 2 -and $combinedLifecycleError -match 'unrecognized arguments')

        if ($unsupportedArguments) {
            $compatibility['attempted'] = $true
            $compatibility['reason'] = 'lifecycle-unrecognized-feature-args'
            $compatibility['droppedArgs'] = @($featureLifecycleArgs)
            Write-RagStage 'MANAGED_MAIN' 'WARN' 'lifecycle feature arguments unrecognized; retrying once without them after explicit compatibility steps'
            if (-not $CheckOnly -and $effectiveClearManualStop) {
                $clearArgs = @('-B', $lifecycle, 'clear-manual-stop', '--root', $script:RagRoot, '--json', '--caller', $effectiveCaller, '--log-dir', $runDirectory, '--reason', 'start-rag-stack-clear-manual-stop')
                $clearResult = & $invokeNative -Arguments $clearArgs -StdoutPath (Join-Path $runDirectory 'lifecycle-clear-manual-stop.stdout.log') -StderrPath (Join-Path $runDirectory 'lifecycle-clear-manual-stop.stderr.log')
                $compatibility['clearManualStopExit'] = [int]$clearResult.exitCode
                Write-RagStage 'MANAGED_MAIN' 'INFO' "clear-manual-stop compatibility exit=$($clearResult.exitCode)"
                if ([int]$clearResult.exitCode -ne 0) { throw 'manual-stop-clear-failed' }
            }
            if (-not $CheckOnly -and $effectiveForceRestart) {
                $managePy = Join-Path $script:RagRoot 'run\g2-runtime\manage.py'
                if (-not (Test-Path -LiteralPath $managePy -PathType Leaf)) { throw 'force-restart-manage-missing' }
                $stopArgs = @('-B', $managePy, 'stop-main', '--grace-seconds', '20', '--timeout-seconds', '45')
                $stopResult = & $invokeNative -Arguments $stopArgs -StdoutPath (Join-Path $runDirectory 'manage-stop-main.stdout.log') -StderrPath (Join-Path $runDirectory 'manage-stop-main.stderr.log')
                $compatibility['forceRestartStop'] = [ordered]@{attempted=$true;exitCode=[int]$stopResult.exitCode;stdoutPath=(Join-Path $runDirectory 'manage-stop-main.stdout.log');stderrPath=(Join-Path $runDirectory 'manage-stop-main.stderr.log')}
                Write-RagStage 'MANAGED_MAIN' 'INFO' "force-restart compatibility stop-main exit=$($stopResult.exitCode)"
                if ([int]$stopResult.exitCode -ne 0) { throw 'force-restart-stop-failed' }
            }
            $lifecycleArgs = @($baseLifecycleArgs)
            $attempt = 2
            $lifecycleResult = & $invokeNative -Arguments $lifecycleArgs -StdoutPath $stdoutPath -StderrPath $stderrPath
        }
        Write-RagStage 'MANAGED_MAIN' 'LIFECYCLE' "exit=$($lifecycleResult.exitCode) log=$stdoutPath err=$stderrPath"

        $parseError = ''
        $stdoutText = [string]$lifecycleResult.stdout
        $trimmedStdout = $stdoutText.Trim()
        $firstBrace = $trimmedStdout.IndexOf('{')
        $lastBrace = $trimmedStdout.LastIndexOf('}')
        if ($firstBrace -ge 0 -and $lastBrace -gt $firstBrace) {
            $jsonText = $trimmedStdout.Substring($firstBrace, $lastBrace - $firstBrace + 1)
            try { $receipt = $jsonText | ConvertFrom-Json } catch { $parseError = 'managed-main-invalid-json' }
        } else {
            $parseError = 'managed-main-invalid-receipt'
        }
        $readiness = Get-AwxObjectProperty -Object $receipt -Name 'readiness'
        $receiptOk = ($null -ne $receipt -and [bool](Get-AwxObjectProperty -Object $receipt -Name 'ok'))
        $deepReady = ($null -ne $readiness -and [bool](Get-AwxObjectProperty -Object $readiness -Name 'ready'))
        $receiptStatus = [string](Get-AwxObjectProperty -Object $receipt -Name 'status')
        $receiptDecision = [string](Get-AwxObjectProperty -Object $receipt -Name 'decision')
        $receiptErrorType = [string](Get-AwxObjectProperty -Object $receipt -Name 'errorType')
        $receiptReason = [string](Get-AwxObjectProperty -Object $receipt -Name 'reason')
        $readinessReason = [string](Get-AwxObjectProperty -Object $readiness -Name 'reason')

        $failureReason = ''
        if ($parseError) {
            $failureReason = $parseError
        } elseif ([int]$lifecycleResult.exitCode -ne 0 -or -not $receiptOk) {
            $failureReason = ''
            foreach ($candidate in @($receiptReason, $receiptDecision, $receiptErrorType, $receiptStatus)) {
                if (-not [string]::IsNullOrWhiteSpace($candidate)) { $failureReason = $candidate; break }
            }
            if ([string]::IsNullOrWhiteSpace($failureReason)) { $failureReason = 'managed-main-exit-' + [int]$lifecycleResult.exitCode }
        } elseif (-not $deepReady) {
            $failureReason = if (-not [string]::IsNullOrWhiteSpace($readinessReason)) { $readinessReason } else { 'managed-main-not-ready' }
        }

        if ($failureReason) {
            $reason = Protect-RagLogLine $failureReason
            $reason = $reason -replace '\s+', '-'
            $reason = [regex]::Replace($reason, '[^A-Za-z0-9_.:-]', '-')
            if ($reason.Length -gt 120) { $reason = $reason.Substring(0, 120) }
            if ([string]::IsNullOrWhiteSpace($reason)) { $reason = 'managed-main-failed' }
            $returnCode = if ([int]$lifecycleResult.exitCode -ne 0) { [int]$lifecycleResult.exitCode } else { 2 }
            Write-RagStage 'MANAGED_MAIN' 'FAIL' "reason=$reason log=$script:RagLog latest=$latestPath"
            $null = & $writeManagedResult -OkValue $false -StatusValue 'failed' -ReasonValue $reason -ReturnCode $returnCode
            return $returnCode
        }

        Write-RagStage 'MANAGED_MAIN' 'READY' "log=$script:RagLog latest=$latestPath"
        $null = & $writeManagedResult -OkValue $true -StatusValue 'ready' -ReasonValue '' -ReturnCode 0
        if (-not $CheckOnly -and $OpenBrowser) {
            if ($script:RagHeadless) {
                Write-RagStage 'MANAGED_MAIN' 'INFO' 'OpenBrowser suppressed: headless launch.'
            } else {
                try { Start-Process 'http://127.0.0.1:18180/chat' } catch { Write-RagStage 'MANAGED_MAIN' 'WARN' 'reason=browser-open-failed' }
            }
        }
        return 0
    } catch {
        $reason = Protect-RagLogLine $_.Exception.Message
        $reason = $reason -replace '\s+', '-'
        $reason = [regex]::Replace($reason, '[^A-Za-z0-9_.:-]', '-')
        if ($reason.Length -gt 120) { $reason = $reason.Substring(0, 120) }
        if ([string]::IsNullOrWhiteSpace($reason)) { $reason = 'managed-main-unexpected-error' }
        Write-RagStage 'MANAGED_MAIN' 'FAIL' "reason=$reason log=$script:RagLog latest=$latestPath"
        try { $null = & $writeManagedResult -OkValue $false -StatusValue 'failed' -ReasonValue $reason -ReturnCode 2 } catch { }
        return 2
    } finally {
        foreach ($key in $savedManagedEnv.Keys) { [Environment]::SetEnvironmentVariable($key, $savedManagedEnv[$key], 'Process') }
        if ($acquired) { try { $mutex.ReleaseMutex() } catch { } }
        $mutex.Dispose()
    }
}

function Invoke-RagLauncher {
    if ($ManagedMain -and -not $Wear) {
        if ($Port -notin @(0, 18180) -or $OllamaPort -ne 0 -or $DevWatch -or $Preload) {
            Write-RagStage 'MANAGED_MAIN' 'FAIL' 'For source deployment use python -B scripts/chat_patch_verify_cycle.py --target main'
            return 2
        }
        return (Invoke-RagManagedMain -CheckOnly:$CheckOnly -OpenBrowser:$OpenBrowser)
    }
    $runDirectory = Join-Path $script:RagRoot ('var\rag-launcher\' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
    New-Item -ItemType Directory -Path $runDirectory -Force | Out-Null
    $script:RagLog = Join-Path $runDirectory 'launcher.log'
    $mutex = [Threading.Mutex]::new($false, ('Local\AWX-RAG-' + (Get-AwxCanonicalRootHash -Root $script:RagRoot).Substring(0,20)))
    $acquired = $false
    $saved = @{}
    # awx.bat_run.v1 caller tag (env names only, no values recorded)
    $caller = 'user'
    if ($env:AWX_CALLER) { $caller = $env:AWX_CALLER }
    elseif ($env:DEVIN -or $env:DEVIN_API_KEY) { $caller = 'devin' }
    elseif ($env:CODEX_CI -or $env:CODEX_SANDBOX -or $env:CODEX_THREAD_ID -or $env:CODEX_HOME) { $caller = 'codex' }
    elseif ($env:AGENT_SESSION -or $env:AWX_AGENT_WORKER) { $caller = 'agent' }
    # Defaults so the catch block can record ports even when preflight fails early.
    $chosenPort = $Port
    $chosenOllamaPort = $OllamaPort
    $spring = $null
    $launcherClock = [Diagnostics.Stopwatch]::StartNew()
    try {
        try { $acquired = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $acquired = $true }
        if (-not $acquired) {
            # A completed/hung wrapper can still own the mutex; reap it and retry once.
            $null = Clear-StaleRagLauncher
            try { $acquired = $mutex.WaitOne(5000) } catch [Threading.AbandonedMutexException] { $acquired = $true }
        }
        if (-not $acquired) { throw 'launcher-already-running' }
        Write-RagStage 'PREFLIGHT' 'START' "Logs: $runDirectory"
        Write-RagStage 'PREFLIGHT' 'MODE' ("headless=" + $script:RagHeadless + " alertSuppressed=" + ($env:AWX_SUPPRESS_UI_ALERTS -eq '1'))
        try {
            $selfProc = Get-CimInstance Win32_Process -Filter "ProcessId=$PID" -ErrorAction SilentlyContinue
            Write-AwxJsonAtomic -Path (Join-Path $script:RagRoot 'var\rag-launcher\mutex-owner.json') -Data ([ordered]@{
                launcherPid = $PID; parentPid = $(if ($selfProc) { [int]$selfProc.ParentProcessId } else { 0 })
                runDirectory = $runDirectory; startedAtUtc = (Get-Date).ToUniversalTime().ToString('o'); caller = $caller })
        } catch { }
        if (-not $CheckOnly -and -not $UserRequestedRestart -and (Test-RagLiveTestWindow)) { throw 'live-test-window-active' }
        $null = Invoke-RagCoordStopGate -CheckOnly:$CheckOnly -UserRequestedRestart:$UserRequestedRestart
        $java = Get-Command java.exe -ErrorAction SilentlyContinue
        if ($null -eq $java) { throw 'java-executable-missing' }
        # Java writes a successful version query to stderr. Windows PowerShell 5.1
        # otherwise treats that native stderr as a terminating NativeCommandError.
        $previousAction = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $javaVersion = (& $java.Source -version 2>&1 | Out-String)
            $javaExit = $LASTEXITCODE
        } finally { $ErrorActionPreference = $previousAction }
        if ($javaExit -ne 0 -or $javaVersion -notmatch 'version "17\.') { throw 'java-17-required' }
        if ($Wear -and -not $MetaDisplay) { $MetaDisplay = $true }
        if ($Wear -and $DevWatch) { throw 'wear-devwatch-conflict' }
        $chosenPort = $Port
        $displayRegistrationUrl = ''
        if ($MetaDisplay) {
            if ($chosenPort -notin @(0,18180)) { throw 'meta-display-fixed-port-required' }
            $chosenPort = 18180
            $displayRegistrationUrl = Get-RagDisplayRegistrationUrl
            $roleLabel = if ($Wear) { 'wear' } else { 'dev' }
            Write-RagStage 'PREFLIGHT' 'FIXED' "Meta Display profile=local,meta-display server=18180 management=18181 netty=18182 role=$roleLabel"
        } elseif ($chosenPort -eq 0 -and $env:SERVER_PORT) {
            if ($env:SERVER_PORT -notmatch '^\d+$') { throw 'invalid-server-port' }
            $chosenPort = [int]$env:SERVER_PORT
        }
        $chosenOllamaPort = $OllamaPort
        if (-not $NoGpu -and $env:OLLAMA_HOST) {
            $hostText = $env:OLLAMA_HOST -replace '^https?://',''
            if ($hostText -notmatch '^(?:127\.0\.0\.1|localhost):([0-9]{1,5})/?$') { throw 'ollama-loopback-host-required' }
            $configuredPort = [int]$Matches[1]
            if ($chosenOllamaPort -gt 0 -and $chosenOllamaPort -ne $configuredPort) { throw 'ollama-port-config-mismatch' }
            $chosenOllamaPort = $configuredPort
        }
        # Meta's primary model uses the existing 3090 lane, leaving 3060 capacity for STT.
        if (-not $chosenOllamaPort) { $chosenOllamaPort = if ($MetaDisplay) { 11434 } else { 11435 } }
        if ($chosenOllamaPort -lt 1 -or $chosenOllamaPort -gt 65535 -or $chosenPort -lt 0 -or $chosenPort -gt 65535) { throw 'invalid-service-port' }
        # Inherit model, GPU, secret, DB and provider settings. Set process-local startup defaults only.
        $defaults = @{LOCAL_LLM_ENABLED='true';LOCAL_LLM_AUTOSTART='true';OLLAMA_HOST="127.0.0.1:$chosenOllamaPort";
            LOCAL_LLM_HEALTH_CHECK_URL="http://127.0.0.1:$chosenOllamaPort/api/version";LOCAL_LLM_FAIL_FAST='true'}
        if ($MetaDisplay) {
            $asrDefaults = Read-RagMetaAsrDefaults
            foreach ($key in $asrDefaults.Keys) { $defaults[$key] = $asrDefaults[$key] }
        }
        if ($NoGpu) {
            $defaults['LOCAL_LLM_ENABLED'] = 'false'
            $defaults['LOCAL_LLM_AUTOSTART'] = 'false'
            $defaults['CONVERSATE_ASR_DEVICE'] = 'cpu'
            $defaults['CUDA_VISIBLE_DEVICES'] = '-1'
        }
        if (-not $NoGpu -and $chosenOllamaPort -ne 11435) {
            $defaults['LLM_BASE_URL'] = "http://127.0.0.1:$chosenOllamaPort/v1"
            $defaults['EMBED_BASE_URL'] = "http://127.0.0.1:$chosenOllamaPort/api/embed"
        }
        foreach ($key in $defaults.Keys) {
            $previous = [Environment]::GetEnvironmentVariable($key,'Process')
            $forceNoGpu = $NoGpu -and $key -in @('LOCAL_LLM_ENABLED','LOCAL_LLM_AUTOSTART','CONVERSATE_ASR_DEVICE','CUDA_VISIBLE_DEVICES')
            if ($forceNoGpu -or [string]::IsNullOrWhiteSpace($previous)) {
                $saved[$key] = $previous
                [Environment]::SetEnvironmentVariable($key,$defaults[$key],'Process')
            }
        }
        # [fixloop-2105] 18180 app-JVM heap: host has ~63.9 GiB RAM. The app JVM is a
        # bootRun-forked process (scripts\chat_ui_vibe_listener.ps1) that ignores
        # org.gradle.jvmargs, so -Xmx rides in via JAVA_TOOL_OPTIONS on the
        # inherited environment (restored in finally below). An operator-supplied
        # -Xmx in JAVA_TOOL_OPTIONS/JDK_JAVA_OPTIONS wins; -Xms is never invented.
        $jtoPrior = [Environment]::GetEnvironmentVariable('JAVA_TOOL_OPTIONS','Process')
        $jdkPrior = [Environment]::GetEnvironmentVariable('JDK_JAVA_OPTIONS','Process')
        if (($jtoPrior -notmatch '(?:^|\s)-Xmx') -and ($jdkPrior -notmatch '(?:^|\s)-Xmx')) {
            $saved['JAVA_TOOL_OPTIONS'] = $jtoPrior
            [Environment]::SetEnvironmentVariable('JAVA_TOOL_OPTIONS', ('-Xmx12g ' + [string]$jtoPrior).Trim(), 'Process')
            Write-RagStage 'PREFLIGHT' 'HEAP' 'JAVA_TOOL_OPTIONS += -Xmx12g for the bootRun-forked app JVM (no existing -Xmx; -Xms untouched)'
        } else {
            Write-RagStage 'PREFLIGHT' 'HEAP' 'operator -Xmx already present in JAVA_TOOL_OPTIONS/JDK_JAVA_OPTIONS; heap left unchanged'
        }
        $spring = Invoke-RagServices -RequestedPort $chosenPort -OllamaPort $chosenOllamaPort -RunDirectory $runDirectory -TimeoutSeconds $TimeoutSeconds -CheckOnly:$CheckOnly -MetaDisplay:$MetaDisplay -ForceRestart:$ForceRestart -Wear:$Wear -Preload:$Preload -NoGpu:$NoGpu -NoReapConflicts:$NoReapConflicts
        $base = "http://127.0.0.1:$($spring.port)"
        $managementUrl = ''
        $springProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$($spring.processId)" -ErrorAction SilentlyContinue
        if ($springProcess) {
            $management = [regex]::Match([string]$springProcess.CommandLine, '(?:--|-D)management\.server\.port=(\d+)')
            if ($management.Success) {
                $healthUrl = "http://127.0.0.1:$($management.Groups[1].Value)/actuator/health"
                if ((Get-RagHttp $healthUrl).status -eq 200) { $managementUrl = $healthUrl }
            }
        }
        $summary = [ordered]@{schemaVersion='awx.rag_launcher_result.v1';ok=$true;status='ready';stage='READY';caller=$caller;
            runId=(Split-Path -Leaf $runDirectory);role=$(if ($Wear) { 'wear' } elseif ($MetaDisplay) { 'dev' } else { 'rag' });
            springPid=$spring.processId;springReused=$spring.reuse;ragUrl="$base/chat-ui";springUrl=$base;
            ollamaUrl="http://127.0.0.1:$chosenOllamaPort";ollamaApiUrl="http://127.0.0.1:$chosenOllamaPort/v1";managementHealthUrl=$managementUrl;
            ports=[ordered]@{server=[int]$spring.port;management=$(if ($MetaDisplay) { 18181 } else { 0 });netty=$(if ($MetaDisplay) { 18182 } else { 0 });ollama=[int]$chosenOllamaPort};
            generationProof='not_requested';logDirectory=$runDirectory;noGpu=[bool]$NoGpu;
            evidencePaths=@(Get-RagEvidencePaths -RunDirectory $runDirectory);
            completedAtUtc=(Get-Date).ToUniversalTime().ToString('o')}
        $browserUrl = "$base/chat-ui"
        if ($MetaDisplay) {
            $browserUrl = "$base/assets/display/index.html"
            $summary['displayOriginUrl'] = $browserUrl
            $summary['displayRegistrationUrl'] = $displayRegistrationUrl
            $summary['publicHttpsProof'] = Ensure-RagDisplayHttps -RegistrationUrl $displayRegistrationUrl -BackendPort $spring.port -CheckOnly:$CheckOnly -RunDirectory $runDirectory
            $summary['springProfile'] = 'local,meta-display'
            $summary['runtimeRole'] = if ($Wear) { 'wear' } else { 'dev' }
            $summary['fixedPorts'] = @{server=18180;management=18181;netty=18182}
        }
        $readyListener = Get-RagListenerResult -RunDirectory $runDirectory -Port ([int]$spring.port)
        $summary['stage'] = 'READY'
        $summary['failurePoint'] = $null
        $summary['listenerStatus'] = [string](Get-AwxObjectProperty $readyListener 'status')
        $summary['listenerReason'] = [string](Get-AwxObjectProperty $readyListener 'reason')
        $summary['listenerPhaseTimings'] = @(Get-AwxObjectProperty $readyListener 'phaseTimings')
        $summary['nextAction'] = [string](Get-AwxObjectProperty $readyListener 'nextAction')
        $readyEvidence = Get-RagRunEvidence -RunDirectory $runDirectory
        $summary['firstErrorExcerpt'] = $readyEvidence.firstErrorExcerpt
        $summary['evidencePaths'] = $readyEvidence.evidencePaths
        $summary['ports'] = Get-RagSummaryPorts -Listener $readyListener -ServerPort ([int]$spring.port) -MetaDisplay:([bool]$MetaDisplay)
        $summary['ollamaPort'] = if ($NoGpu) { 0 } else { [int]$chosenOllamaPort }
        if ($NoGpu) {
            $summary['ollamaUrl'] = ''; $summary['ollamaApiUrl'] = ''
            $summary['ports']['ollama'] = 0
            $summary['devWatchStartup'] = 'not_requested_no_gpu'
        }
        if (-not $MetaDisplay) { $summary['runtimeRole'] = if ($Wear) { 'wear' } else { 'dev' } }
        Write-RagRunResult -RunDirectory $runDirectory -Summary $summary
        # The run record is durable here; DevWatch/browser tail steps must not keep
        # the launcher mutex captive (a stuck tail once held it for 5.5 hours).
        try { $mutex.ReleaseMutex(); $acquired = $false } catch { }
        Write-RagStage 'READY' 'OK' "RAG web: $base/chat-ui"
        Write-RagStage 'READY' 'OK' "Spring server: $base"
        if ($MetaDisplay) {
            Write-RagStage 'READY' 'OK' "Meta Display fixed local origin: $browserUrl"
            if ($displayRegistrationUrl) { Write-RagStage 'READY' 'INFO' "Meta Display configured HTTPS URL: $displayRegistrationUrl" }
            Write-RagStage 'READY' 'INFO' ("Public HTTPS: " + $summary['publicHttpsProof'] + '; Fold6 microphone and glasses hardware require device confirmation.')
        }
        if (-not $NoGpu) {
            Write-RagStage 'READY' 'OK' "Ollama server: http://127.0.0.1:$chosenOllamaPort"
            Write-RagStage 'READY' 'OK' "Ollama API: http://127.0.0.1:$chosenOllamaPort/v1"
        }
        if ($managementUrl) { Write-RagStage 'READY' 'OK' "Spring health: $managementUrl" }
        Write-RagStage 'READY' 'INFO' 'Core RAG runs inside Spring. Python MCP/HTTPS helpers are independent optional services.'
        if ($DevWatch -and -not $CheckOnly -and -not $NoGpu) {
            Start-RagDevWatch -MetaDisplay:$MetaDisplay -Port ([int]$spring.port)
        }
        if ($OpenBrowser -and -not $CheckOnly) {
            if ($script:RagHeadless) { Write-RagStage 'READY' 'INFO' 'OpenBrowser suppressed: headless launch.' }
            else {
                if ($MetaDisplay) { $browserUrl = Get-RagDisplayBrowserUrl -Base $base }
                try { Start-Process $browserUrl | Out-Null } catch { Write-RagStage 'READY' 'INFO' 'Open the printed web URL in your browser.' }
            }
        }
        Write-RagLaunchTrace -ChildScript 'start_rag_stack.ps1' -ChildPid $PID -Reused ([bool](Get-AwxObjectProperty $spring 'reuse')) -ExitCode 0 -DurationMs $launcherClock.ElapsedMilliseconds -LogPath $script:RagLog
        return 0
    } catch {
        $reason = $_.Exception.Message
        if ($reason -notmatch '^[a-z0-9-]{1,100}$') { $reason = 'launcher-unexpected-error' }
        $failedStage = $script:RagStage
        $errorType = $_.Exception.GetType().Name
        $lineNumber = $_.InvocationInfo.ScriptLineNumber
        Write-RagStage $failedStage 'FAILED' "reason=$reason type=$errorType line=$lineNumber log=$script:RagLog"
    if ($reason -eq 'meta-display-wear-runtime-protected') { Write-RagStage $failedStage 'INFO' 'a wear runtime owns fixed ports 18180/18181/18182; manage it with Start-Meta-Display.bat / Close-Meta-Display.bat (role=wear), not Start-RAG.bat [AWX-WEAR-GUIDE]' }
        $listener = Get-RagListenerResult -RunDirectory $runDirectory -Port ([int]$chosenPort)
        $listenerStatus = [string](Get-AwxObjectProperty $listener 'status')
        $listenerReason = [string](Get-AwxObjectProperty $listener 'reason')
        $nextAction = [string](Get-AwxObjectProperty $listener 'nextAction')
        # The helper's own verdict beats the generic wrapper: a child compile or
        # provenance failure must not be flattened into 'spring-start-failed'.
        if ($reason -match '^spring-start-' -and $null -ne $listener -and [bool](Get-AwxObjectProperty $listener 'ok') -eq $false) {
            if ($listenerReason -match '^[a-z0-9-]{1,100}$') { $reason = $listenerReason }
            elseif ($listenerStatus -match '^[a-z0-9-]{1,100}$') { $reason = $listenerStatus }
        }
        $evidence = Get-RagRunEvidence -RunDirectory $runDirectory
        $failurePoint = Resolve-RagFailurePoint -Reason $reason -ListenerStatus $listenerStatus -CompileEvidence ([bool]$evidence.compileFound)
        if ([string]::IsNullOrWhiteSpace($nextAction)) { $nextAction = Get-RagFailureNextAction -FailurePoint $failurePoint }
        Write-RagRunResult -RunDirectory $runDirectory -Summary ([ordered]@{
            ok=$false;status='failed';stage=$failedStage;caller=$caller;reason=$reason;failurePoint=$failurePoint;
            listenerStatus=$listenerStatus;listenerReason=$listenerReason;nextAction=$nextAction;
            firstErrorExcerpt=$evidence.firstErrorExcerpt;evidencePaths=$evidence.evidencePaths;
            ports=(Get-RagSummaryPorts -Listener $listener -ServerPort ([int]$chosenPort) -MetaDisplay:([bool]$MetaDisplay));
            runtimeRole=$(if ($Wear) { 'wear' } else { 'dev' });ollamaPort=[int]$chosenOllamaPort;
            logDirectory=$runDirectory})
        Write-RagLaunchTrace -ChildScript 'start_rag_stack.ps1' -ChildPid $PID -Reused ($null -ne $spring -and [bool](Get-AwxObjectProperty $spring 'reuse')) -ExitCode 1 -DurationMs $launcherClock.ElapsedMilliseconds -ErrorMessage $reason -LogPath $script:RagLog
        Send-RagFailureAlert -Reason $reason -LogPath $runDirectory
        return 1
    } finally {
        foreach ($key in $saved.Keys) { [Environment]::SetEnvironmentVariable($key,$saved[$key],'Process') }
        if ($acquired) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

if ($MyInvocation.InvocationName -ne '.') { exit (Invoke-RagLauncher) }
