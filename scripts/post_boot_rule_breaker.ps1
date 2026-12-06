#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Json,
    [switch]$Headless,
    [switch]$NoOllama,
    [switch]$StatusOnly
)

$rbRuntime = 'C:\AbandonWare\rule-breaker'
$rbEntry = Join-Path $rbRuntime 'dist\main.js'
$rbGpuScript = Join-Path $rbRuntime 'ops\start-ollama-gpu.ps1'
$rbRecoveryDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'var\post-boot-recovery'
$rbHealthUrl = 'http://127.0.0.1:18290/health'
$rbLogId = '{0}-{1}' -f [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfff'), $PID

function Get-RbRouteProbeSpecs {
    return @(
        [pscustomobject]@{ path = '/runs/local-analysis'; method = 'POST'; headers = @{} },
        [pscustomobject]@{
            path = '/runs/telegram-chat'
            method = 'POST'
            headers = @{ 'x-rb-cancel-capability' = ('0' * 64) }
        }
    )
}

function New-RbRouteState([string]$Path, [string]$Method) {
    [pscustomobject]@{
        path = $Path
        method = $Method
        httpStatus = $null
        routePresent = $false
        readiness = 'unchecked'
        probe = 'invalid-body-validation-no-submit'
        detail = 'not_probed'
    }
}

function New-RbRouteReadiness {
    $routes = [pscustomobject]@{}
    foreach ($spec in Get-RbRouteProbeSpecs) {
        $routes | Add-Member -NotePropertyName $spec.path -NotePropertyValue (New-RbRouteState $spec.path $spec.method)
    }
    [pscustomobject]@{
        ready = $false
        ownerStable = $false
        baseUrl = ($rbHealthUrl -replace '/health$', '')
        routes = $routes
    }
}

function New-RbReceipt {
    [pscustomobject]@{
        schema = 'awx.rule-breaker-post-boot/v1'
        timestampUtc = [DateTime]::UtcNow.ToString('o')
        status = 'PENDING'
        stage = 'inspect'
        dryRun = [bool]$DryRun
        statusOnly = [bool]$StatusOnly
        headless = [bool]$Headless
        noOllama = [bool]$NoOllama
        workingDirectory = $rbRuntime
        buildNeeded = -not (Test-Path -LiteralPath $rbEntry -PathType Leaf)
        actions = @()
        server = [pscustomobject]@{ port = 18290; pid = $null; owner = 'unchecked' }
        health = [pscustomobject]@{ url = $rbHealthUrl; httpStatus = $null; ready = $false }
        routeReadiness = New-RbRouteReadiness
        ollama = [pscustomobject]@{
            positive = [pscustomobject]@{ port = 11437; context = 16384; pid = $null; state = 'unchecked' }
            neutral = [pscustomobject]@{ port = 11438; context = 8192; pid = $null; state = 'unchecked' }
        }
    }
}

function Test-RbNodeCommand([string]$CommandLine, [string]$RuntimeRoot, [string]$CurrentDirectory) {
    # Match the entry argument itself, never a path found elsewhere in argv.
    $argsMatch = [regex]::Match($CommandLine, '^\s*(?:"[^"]+"|\S+)\s+(?:"([^"]+)"|(\S+))(?:\s|$)')
    if (-not $argsMatch.Success) { return $false }
    $entry = ($argsMatch.Groups[1].Value + $argsMatch.Groups[2].Value).Replace('/', '\')
    if ($entry -ieq (Join-Path $RuntimeRoot 'dist\main.js')) { return $true }
    return ($entry -iin @('dist\main.js', '.\dist\main.js') -and
        $CurrentDirectory.Replace('/', '\').TrimEnd('\') -ieq $RuntimeRoot)
}

function Get-RbProcessDirectory([int]$ProcessId) {
    # Win32_Process omits CWD. Read only CurrentDirectory for legacy relative launches.
    if (-not ('AwxRuleBreakerProcessDirectory' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class AwxRuleBreakerProcessDirectory {
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(int rights, bool inherit, int pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")] static extern bool ReadProcessMemory(IntPtr handle, IntPtr address,
        byte[] data, UIntPtr size, out UIntPtr bytesRead);
    [DllImport("ntdll.dll")] static extern int NtQueryInformationProcess(IntPtr handle, int kind,
        [Out] IntPtr[] data, int size, out int returned);

    static byte[] Read(IntPtr handle, long address, int length) {
        var data = new byte[length];
        UIntPtr count;
        if (!ReadProcessMemory(handle, new IntPtr(address), data, new UIntPtr((uint)length),
            out count) || count.ToUInt64() != (ulong)length) return null;
        return data;
    }

    static long Pointer(byte[] bytes, int offset, bool wide) {
        return wide ? BitConverter.ToInt64(bytes, offset) : BitConverter.ToUInt32(bytes, offset);
    }

    public static string Get(int pid) {
        if (Environment.Is64BitOperatingSystem && IntPtr.Size != 8) return null;
        var handle = OpenProcess(0x410, false, pid);
        if (handle == IntPtr.Zero) return null;
        try {
            int returned;
            var basic = new IntPtr[6];
            if (NtQueryInformationProcess(handle, 0, basic, basic.Length * IntPtr.Size, out returned) != 0)
                return null;
            bool wide = IntPtr.Size == 8;
            long peb = basic[1].ToInt64();
            if (wide) {
                var wow = new IntPtr[1];
                if (NtQueryInformationProcess(handle, 26, wow, IntPtr.Size, out returned) != 0) return null;
                if (wow[0] != IntPtr.Zero) {
                    wide = false;
                    peb = wow[0].ToInt64();
                }
            }
            // PEB.ProcessParameters, then RTL_USER_PROCESS_PARAMETERS.CurrentDirectory.DosPath.
            var pp = Read(handle, peb + (wide ? 0x20 : 0x10), wide ? 8 : 4);
            if (pp == null) return null;
            var dir = Read(handle, Pointer(pp, 0, wide) + (wide ? 0x38 : 0x24), wide ? 16 : 8);
            if (dir == null) return null;
            int length = BitConverter.ToUInt16(dir, 0);
            if (length == 0 || length % 2 != 0 || length > 4096) return null;
            var text = Read(handle, Pointer(dir, wide ? 8 : 4, wide), length);
            return text == null ? null : Encoding.Unicode.GetString(text);
        }
        finally { CloseHandle(handle); }
    }
}
'@ -ErrorAction Stop
    }
    [AwxRuleBreakerProcessDirectory]::Get($ProcessId)
}

function Get-RbListenerPids([int]$Port) {
    # netstat supports unprivileged callers where the TCP CIM provider denies access.
    $rows = & (Join-Path $env:SystemRoot 'System32\netstat.exe') -ano
    if ($LASTEXITCODE -ne 0) { throw 'TCP inspection failed' }
    $pattern = '^\s*TCP\s+\S+:' + $Port + '\s+(?:0\.0\.0\.0:0|\[::\]:0)\s+\S+\s+(\d+)\s*$'
    $rows | ForEach-Object {
        if ($_ -match $pattern) { [int]$Matches[1] }
    } | Sort-Object -Unique
}

function Get-RbPortOwner([int]$Port, [string]$Kind) {
    $owners = @(Get-RbListenerPids $Port)
    $result = [pscustomobject]@{ state = 'unverified'; pid = $null }
    if ($owners.Count -eq 0) { $result.state = 'vacant'; return $result }
    if ($owners.Count -ne 1 -or $owners[0] -le 0) { return $result }
    $result.pid = $owners[0]
    $process = Get-Process -Id $result.pid -ErrorAction SilentlyContinue
    if ($null -eq $process) { return $result }
    if ($process.ProcessName -ine $Kind) { $result.state = 'foreign'; return $result }
    if ($Kind -eq 'ollama') { $result.state = 'owned'; return $result }

    try {
        $instance = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $result.pid) -ErrorAction Stop
        if ($null -eq $instance -or $instance.Name -ine 'node.exe' -or -not $instance.CommandLine) { return $result }
        $commandLine = [string]$instance.CommandLine
        if (Test-RbNodeCommand $commandLine $rbRuntime) {
            $result.state = 'owned'
        } elseif ($commandLine -match '^\s*(?:"[^"]+"|\S+)\s+"?(?:\.[\\/])?dist[\\/]main\.js(?:"|\s|$)') {
            $directory = Get-RbProcessDirectory $result.pid
            if ($directory) {
                $result.state = if (Test-RbNodeCommand $commandLine $rbRuntime $directory) { 'owned' } else { 'foreign' }
            }
        } else {
            $result.state = 'foreign'
        }
    } catch {
        $result.state = 'unverified'
    }
    return $result
}

function Read-RbJsonBody($Response) {
    $result = [pscustomobject]@{ body = $null; invalidJson = $false }
    if ($null -eq $Response) { return $result }
    $stream = $Response.GetResponseStream()
    if ($null -eq $stream) { return $result }
    $reader = [IO.StreamReader]::new($stream)
    try {
        $text = $reader.ReadToEnd()
        if ($text.Length -gt 4096) { $result.invalidJson = $true; return $result }
        try { $result.body = $text | ConvertFrom-Json -ErrorAction Stop }
        catch { $result.invalidJson = $true }
    } finally {
        $reader.Dispose()
    }
    return $result
}

function Get-RbHttp([string]$Url, [string]$Method = 'GET', [hashtable]$Headers = $null, [string]$Payload = $null) {
    $result = [pscustomobject]@{ statusCode = 0; body = $null; invalidJson = $false; transportError = $null }
    $response = $null
    try {
        $request = [Net.HttpWebRequest]::Create($Url)
        $request.Proxy = $null
        $request.AllowAutoRedirect = $false
        $request.Timeout = 2500
        $request.ReadWriteTimeout = 2500
        $request.Method = $Method
        if ($null -ne $Headers) {
            foreach ($name in $Headers.Keys) { $request.Headers[$name] = [string]$Headers[$name] }
        }
        if (-not [string]::IsNullOrEmpty($Payload)) {
            $bytes = [Text.Encoding]::UTF8.GetBytes($Payload)
            $request.ContentType = 'application/json'
            $request.ContentLength = $bytes.Length
            $requestStream = $request.GetRequestStream()
            try { $requestStream.Write($bytes, 0, $bytes.Length) }
            finally { $requestStream.Dispose() }
        }
        $response = $request.GetResponse()
        $result.statusCode = [int]$response.StatusCode
        if ($result.statusCode -eq 200) {
            $parsed = Read-RbJsonBody $response
            $result.body = $parsed.body
            $result.invalidJson = $parsed.invalidJson
        }
    } catch [Net.WebException] {
        if ($null -eq $response) { $response = $_.Exception.Response }
        if ($null -ne $response) {
            $result.statusCode = [int]$response.StatusCode
        } else {
            $result.transportError = if ($_.Exception.Status -eq [Net.WebExceptionStatus]::Timeout) { 'timeout' } else { 'network_error' }
        }
    } catch {
        $result.body = $null
        $result.transportError = 'network_error'
    } finally {
        if ($null -ne $response) { $response.Dispose() }
    }
    return $result
}

function Test-RbModels($Body) {
    return ($Body -is [pscustomobject] -and $null -eq $Body.PSObject.Properties['error'] -and
        $null -ne $Body.PSObject.Properties['models'] -and $Body.models -is [array])
}

function Test-RbHealth($Probe) {
    if ($Probe.statusCode -ne 200 -or $Probe.body -isnot [pscustomobject]) { return $false }
    $body = $Probe.body
    foreach ($field in @('ready', 'ok')) {
        $property = $body.PSObject.Properties[$field]
        if ($null -ne $property -and ($property.Value -isnot [bool] -or -not $property.Value)) { return $false }
    }
    if ($null -eq $body.PSObject.Properties['ollama'] -or $body.ollama -isnot [pscustomobject]) { return $false }
    foreach ($role in @('positive', 'neutral')) {
        $branch = $body.ollama.PSObject.Properties[$role]
        if ($null -eq $branch -or $branch.Value -isnot [pscustomobject] -or
            $null -eq $branch.Value.PSObject.Properties['ps'] -or -not (Test-RbModels $branch.Value.ps)) {
            return $false
        }
    }
    return $true
}

function Get-RbRouteProbeEntry($Spec, $Probe) {
    $statusCode = [int]$Probe.statusCode
    $entry = New-RbRouteState $Spec.path $Spec.method
    $entry.httpStatus = $statusCode
    $entry.routePresent = ($statusCode -ne 404 -and $statusCode -ne 0)
    $transportError = Get-RbProperty $Probe 'transportError'
    if ($transportError) {
        $entry.detail = [string]$transportError
        return $entry
    }
    if ($statusCode -in @(401, 403, 429)) {
        $entry.routePresent = $true
        $entry.readiness = 'auth_or_rate_limited'
        $entry.detail = 'no_retry_required'
        return $entry
    }
    if ($statusCode -eq 404) {
        $entry.readiness = 'not_found'
        $entry.detail = 'route_missing_or_hidden'
        return $entry
    }
    if ($statusCode -eq 0) {
        $entry.detail = 'network_error'
        return $entry
    }
    if ($statusCode -eq 400) {
        $entry.readiness = 'ready'
        $entry.detail = 'input_validation_reached_without_run'
    } elseif ($statusCode -in @(200, 201, 202)) {
        $entry.readiness = 'unexpected_status'
        $entry.detail = 'validation_probe_unexpectedly_accepted'
    } elseif ($statusCode -in @(409, 503)) {
        $entry.readiness = 'degraded'
        $entry.detail = 'route_reached_but_busy'
    } elseif ((Get-RbProperty $Probe 'invalidJson') -eq $true) {
        $entry.readiness = 'invalid_response'
        $entry.detail = 'non_json_or_oversized_response'
    } else {
        $entry.readiness = 'unexpected_status'
        $entry.detail = 'unexpected_validation_status'
    }
    return $entry
}

function Update-RbRouteReadiness($Receipt) {
    $state = New-RbRouteReadiness
    $owner = Get-RbPortOwner $Receipt.server.port 'node'
    $allReady = $true
    foreach ($spec in Get-RbRouteProbeSpecs) {
        if ($owner.state -ne 'owned') {
            $entry = Get-RbProperty $state.routes $spec.path
            if ($owner.state -eq 'vacant') { $entry.readiness = 'unreachable' } else { $entry.readiness = 'not_probed' }
            $entry.detail = 'server_owner_' + $owner.state
        } else {
            $probe = Get-RbHttp ($state.baseUrl + $spec.path) $spec.method $spec.headers '{}'
            $entry = Get-RbRouteProbeEntry $spec $probe
            Set-RbProperty $state.routes $spec.path $entry
        }
        if ($entry.readiness -ne 'ready') { $allReady = $false }
    }
    $stable = $false
    if ($owner.state -eq 'owned') {
        $current = Get-RbPortOwner $Receipt.server.port 'node'
        $stable = ($current.state -eq 'owned' -and $current.pid -eq $owner.pid)
    }
    Set-RbProperty $state 'ownerStable' $stable
    $state.ready = ($allReady -and $stable)
    Set-RbProperty $Receipt 'routeReadiness' $state
}

function Get-RbProperty($Target, [string]$Name) {
    if ($null -eq $Target) { return $null }
    if ($Target -is [System.Collections.IDictionary]) {
        if ($Target.Contains($Name)) { return $Target[$Name] }
        return $null
    }
    $property = $Target.PSObject.Properties[$Name]
    if ($null -ne $property) { return $property.Value }
    return $null
}

function Set-RbProperty($Target, [string]$Name, $Value) {
    if ($Target -is [System.Collections.IDictionary]) { $Target[$Name] = $Value }
    else { $Target | Add-Member -NotePropertyName $Name -NotePropertyValue $Value -Force }
}

function Update-RbOllama($Branch) {
    Set-RbProperty $Branch 'httpStatus' $null
    $owner = Get-RbPortOwner $Branch.port 'ollama'
    $Branch.pid = $owner.pid
    $Branch.state = $owner.state
    if ($owner.state -ne 'owned') { return }
    $probe = Get-RbHttp "http://127.0.0.1:$($Branch.port)/api/ps"
    Set-RbProperty $Branch 'httpStatus' $probe.statusCode
    if ($probe.statusCode -in @(401, 403, 429)) { $Branch.state = 'http_blocked'; return }
    if ($probe.statusCode -eq 200 -and (Test-RbModels $probe.body)) {
        $current = Get-RbPortOwner $Branch.port 'ollama'
        if ($current.state -eq 'owned' -and $current.pid -eq $owner.pid) {
            $Branch.state = 'ready'
            return
        }
    }
    $Branch.state = 'unready'
}

function Update-RbServer($Receipt) {
    $owner = Get-RbPortOwner $Receipt.server.port 'node'
    $Receipt.server.owner = $owner.state
    $Receipt.server.pid = $owner.pid
    $Receipt.health.ready = $false
    $Receipt.health.httpStatus = $null
    if ($owner.state -ne 'owned') {
        Update-RbRouteReadiness $Receipt
        return
    }
    $probe = Get-RbHttp $rbHealthUrl
    $Receipt.health.httpStatus = $probe.statusCode
    Update-RbRouteReadiness $Receipt
    if (Test-RbHealth $probe) {
        $current = Get-RbPortOwner $Receipt.server.port 'node'
        $Receipt.health.ready = $current.state -eq 'owned' -and $current.pid -eq $owner.pid
    }
}

function Test-RbServerReady($Receipt) {
    $routeReadiness = Get-RbProperty $Receipt 'routeReadiness'
    return ($Receipt.health.ready -and $null -ne $routeReadiness -and [bool](Get-RbProperty $routeReadiness 'ready'))
}

function Get-RbRouteBlockedHttpStatus($Receipt) {
    $routeReadiness = Get-RbProperty $Receipt 'routeReadiness'
    if ($null -eq $routeReadiness) { return $null }
    $routes = Get-RbProperty $routeReadiness 'routes'
    foreach ($spec in Get-RbRouteProbeSpecs) {
        $entry = Get-RbProperty $routes $spec.path
        $code = Get-RbProperty $entry 'httpStatus'
        if ($code -in @(401, 403, 429)) { return $code }
    }
    return $null
}

function Start-RbChild([string]$Label, [string]$Executable, [string]$Arguments, [IO.FileStream]$Lock) {
    $base = Join-Path $rbRecoveryDir "rule-breaker-$rbLogId-$Label"
    $start = @{
        FilePath = $Executable
        ArgumentList = $Arguments
        WorkingDirectory = $rbRuntime
        WindowStyle = 'Hidden'
        RedirectStandardOutput = "$base.stdout.log"
        RedirectStandardError = "$base.stderr.log"
        PassThru = $true
    }
    $child = Start-Process @start
    if (-not $child.HasExited) {
        $record = '{0} {1}' -f $child.Id, $child.StartTime.ToUniversalTime().Ticks
        $bytes = [Text.Encoding]::ASCII.GetBytes($record)
        $Lock.SetLength(0)
        $Lock.Position = 0
        $Lock.Write($bytes, 0, $bytes.Length)
        $Lock.Flush()
    }
    return $child
}

function Test-RbPendingChild([IO.FileStream]$Lock, $Server) {
    # Keep the last in-flight child identity across a launcher timeout.
    if ($null -eq $Lock -or $Lock.Length -eq 0) { return $false }
    $Lock.Position = 0
    $reader = [IO.StreamReader]::new($Lock, [Text.Encoding]::ASCII, $false, 128, $true)
    try { $record = $reader.ReadToEnd() }
    finally { $reader.Dispose() }
    if ($record -cnotmatch '^([1-9]\d{0,9}) ([1-9]\d{0,18})$') { throw 'Invalid launch lock record' }
    $process = Get-Process -Id ([int]$Matches[1]) -ErrorAction SilentlyContinue
    if ($null -eq $process -or $process.StartTime.ToUniversalTime().Ticks -ne [long]$Matches[2]) { return $false }
    return ($Server.owner -ne 'owned' -or $Server.pid -ne $process.Id)
}

function Get-RbGpuArguments([string]$Role, [int]$Context) {
    $tokens = $parseErrors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile($rbGpuScript, [ref]$tokens, [ref]$parseErrors)
    if ($parseErrors.Count -ne 0 -or $null -eq $ast.ParamBlock) { throw 'Invalid GPU launcher' }
    $parameters = @($ast.ParamBlock.Parameters | ForEach-Object { $_.Name.VariablePath.UserPath })
    if ($parameters -notcontains 'Role') { throw 'Missing GPU launcher role parameter' }
    $roleContext = if ($Role -eq 'positive') { 'PositiveCtxStage' } else { 'NeutralCtxStage' }
    $contextFlag = if ($parameters -contains $roleContext) { $roleContext } else { 'CtxStage' }
    if ($parameters -notcontains $contextFlag) { throw 'Missing GPU launcher context parameter' }
    return ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -Role {1} -{2} {3}' -f
        $rbGpuScript, $Role, $contextFlag, $Context)
}

function Wait-RbOllama($Receipt, [string]$Role, [IO.FileStream]$Lock, [DateTime]$Deadline) {
    $branch = $Receipt.ollama.$Role
    if ($branch.state -eq 'ready') { return $true }
    $child = $null
    if ($branch.state -eq 'vacant') {
        if ($Receipt.noOllama -or [DateTime]::UtcNow -ge $Deadline) { return $false }
        $arguments = Get-RbGpuArguments $Role $branch.context
        $child = Start-RbChild "ollama-$Role" (Join-Path $PSHOME 'powershell.exe') $arguments $Lock
        $Receipt.actions += "start-ollama-$Role"
    }
    $phaseDeadline = [DateTime]::UtcNow.AddSeconds(30)
    while ([DateTime]::UtcNow -lt $Deadline -and [DateTime]::UtcNow -lt $phaseDeadline) {
        Update-RbOllama $branch
        if ($branch.state -eq 'ready') { return $true }
        if ($branch.state -in @('foreign', 'unverified', 'http_blocked')) { return $false }
        if ($null -ne $child -and $child.HasExited -and $child.ExitCode -ne 0) {
            $branch.state = 'launcher_failed'
            return $false
        }
        Start-Sleep -Milliseconds 350
    }
    return $false
}

function Invoke-RbBuild($Receipt, [IO.FileStream]$Lock, [DateTime]$Deadline) {
    if (Test-Path -LiteralPath $rbEntry -PathType Leaf) { return $true }
    if ([DateTime]::UtcNow -ge $Deadline) { return $false }
    $npm = (Get-Command npm.cmd -CommandType Application -ErrorAction Stop).Path
    $arguments = '/d /s /c ""{0}" run build"' -f $npm
    $child = Start-RbChild 'build' (Join-Path $env:SystemRoot 'System32\cmd.exe') $arguments $Lock
    $Receipt.actions += 'npm-run-build'
    $remaining = [int][Math]::Max(0, [Math]::Min(55000, ($Deadline - [DateTime]::UtcNow).TotalMilliseconds))
    return ($child.WaitForExit($remaining) -and $child.ExitCode -eq 0 -and
        (Test-Path -LiteralPath $rbEntry -PathType Leaf))
}

function Wait-RbServer($Receipt, $Child, [DateTime]$Deadline) {
    $phaseDeadline = [DateTime]::UtcNow.AddSeconds(25)
    do {
        Update-RbServer $Receipt
        if ($Receipt.server.owner -in @('foreign', 'unverified')) {
            $Receipt.status = if ($Receipt.server.owner -eq 'foreign') { 'FOREIGN_LISTENER' } else { 'LISTENER_UNVERIFIED' }
            return
        }
        if (Test-RbServerReady $Receipt) {
            $Receipt.status = if ($null -eq $Child -or $Child.Id -ne $Receipt.server.pid) { 'ALREADY_RUNNING' } else { 'STARTED' }
            return
        }
        if ($Receipt.health.httpStatus -in @(401, 403, 429)) {
            Set-RbProperty $Receipt 'httpStatus' $Receipt.health.httpStatus
            $Receipt.status = 'HEALTH_HTTP_BLOCKED'
            return
        }
        $routeBlocked = Get-RbRouteBlockedHttpStatus $Receipt
        if ($null -ne $routeBlocked) {
            Set-RbProperty $Receipt 'httpStatus' $routeBlocked
            $Receipt.status = 'ROUTE_HTTP_BLOCKED'
            return
        }
        if ($null -ne $Child -and $Child.HasExited) { $Receipt.status = 'SERVER_EXITED'; return }
        Start-Sleep -Milliseconds 350
    } while ([DateTime]::UtcNow -lt $Deadline -and [DateTime]::UtcNow -lt $phaseDeadline)
    $Receipt.status = 'NOT_READY'
}

function Sync-RbBlockedHttpStatus($Receipt) {
    $candidates = @(
        (Get-RbProperty $Receipt.health 'httpStatus'),
        (Get-RbProperty $Receipt.ollama.positive 'httpStatus'),
        (Get-RbProperty $Receipt.ollama.neutral 'httpStatus'),
        (Get-RbRouteBlockedHttpStatus $Receipt)
    )
    foreach ($code in $candidates) {
        if ($code -in @(401, 403, 429)) {
            Set-RbProperty $Receipt 'httpStatus' $code
            return
        }
    }
}

function Invoke-RbRecovery($Receipt, [switch]$Observe, [IO.FileStream]$Lock) {
    $deadline = [DateTime]::UtcNow.AddSeconds(106)
    foreach ($role in @('positive', 'neutral')) { Update-RbOllama $Receipt.ollama.$role }
    Update-RbServer $Receipt
    Sync-RbBlockedHttpStatus $Receipt
    if ($Receipt.server.owner -in @('foreign', 'unverified')) {
        $Receipt.status = if ($Receipt.server.owner -eq 'foreign') { 'FOREIGN_LISTENER' } else { 'LISTENER_UNVERIFIED' }
        return
    }
    foreach ($role in @('positive', 'neutral')) {
        if ($Receipt.ollama.$role.state -in @('foreign', 'unverified', 'http_blocked')) {
            $Receipt.stage = "ollama-$role"
            $Receipt.status = 'OLLAMA_BLOCKED'
            if ($Receipt.ollama.$role.state -eq 'http_blocked') {
                Set-RbProperty $Receipt 'httpStatus' (Get-RbProperty $Receipt.ollama.$role 'httpStatus')
            }
            return
        }
    }
    if ((Test-RbServerReady $Receipt) -and $Receipt.ollama.positive.state -eq 'ready' -and
        $Receipt.ollama.neutral.state -eq 'ready') {
        $Receipt.status = 'ALREADY_RUNNING'
        return
    }
    if ($Receipt.health.httpStatus -in @(401, 403, 429)) {
        Set-RbProperty $Receipt 'httpStatus' $Receipt.health.httpStatus
        $Receipt.status = 'HEALTH_HTTP_BLOCKED'
        return
    }
    $routeBlocked = Get-RbRouteBlockedHttpStatus $Receipt
    if ($null -ne $routeBlocked) {
        Set-RbProperty $Receipt 'httpStatus' $routeBlocked
        $Receipt.status = 'ROUTE_HTTP_BLOCKED'
        return
    }
    if ($Observe) {
        $Receipt.status = if ($Receipt.server.owner -eq 'vacant') { 'NOT_RUNNING' } else { 'NOT_READY' }
        return
    }
    if (Test-RbPendingChild $Lock $Receipt.server) { $Receipt.status = 'START_IN_PROGRESS'; return }
    foreach ($role in @('positive', 'neutral')) {
        $Receipt.stage = "ollama-$role"
        if (-not (Wait-RbOllama $Receipt $role $Lock $deadline)) {
            Sync-RbBlockedHttpStatus $Receipt
            if ($Receipt.ollama.$role.state -in @('foreign', 'unverified', 'http_blocked')) {
                $Receipt.status = 'OLLAMA_BLOCKED'
            } else {
                $Receipt.status = 'OLLAMA_NOT_READY'
            }
            return
        }
    }
    $Receipt.stage = 'server'
    $owner = Get-RbPortOwner $Receipt.server.port 'node'
    if ($owner.state -ne 'vacant') { Wait-RbServer $Receipt $null $deadline; return }

    $Receipt.stage = 'build'
    if (-not (Invoke-RbBuild $Receipt $Lock $deadline)) { $Receipt.status = 'BUILD_FAILED_OR_TIMED_OUT'; return }
    $Receipt.stage = 'server'
    $owner = Get-RbPortOwner $Receipt.server.port 'node'
    if ($owner.state -ne 'vacant') { Wait-RbServer $Receipt $null $deadline; return }
    if ([DateTime]::UtcNow -ge $deadline) { $Receipt.status = 'START_TIMED_OUT'; return }
    $node = (Get-Command node.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Path
    $child = Start-RbChild 'node' $node ('"' + $rbEntry + '"') $Lock
    $Receipt.actions += 'start-node'
    Wait-RbServer $Receipt $child $deadline
}

function Write-RbReceipt($Receipt) {
    $path = Join-Path $rbRecoveryDir 'rule-breaker-latest.json'
    $temp = Join-Path $rbRecoveryDir "rule-breaker-$rbLogId.receipt.tmp"
    try {
        [IO.File]::WriteAllText($temp, ($Receipt | ConvertTo-Json -Depth 6), [Text.UTF8Encoding]::new($false))
        if ([IO.File]::Exists($path)) { [IO.File]::Replace($temp, $path, [NullString]::Value) }
        else { [IO.File]::Move($temp, $path) }
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
}

function Invoke-RbLockedRecovery($Receipt) {
    $mutex = $null
    $held = $false
    $lock = $null
    $writingReceipt = $false
    $Receipt.stage = 'lock'
    try {
        $mutex = [Threading.Mutex]::new($false, 'Global\AWX-RuleBreakerPostBoot')
        try { $held = $mutex.WaitOne(0) }
        catch [Threading.AbandonedMutexException] { $held = $true }
        if (-not $held) { $Receipt.status = 'START_IN_PROGRESS'; return }
        [void][IO.Directory]::CreateDirectory($rbRecoveryDir)
        $lockPath = Join-Path $rbRecoveryDir 'rule-breaker.lock'
        $lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        $Receipt.stage = 'inspect'
        try { Invoke-RbRecovery $Receipt -Lock $lock }
        catch { $Receipt.status = 'START_FAILED' }
        if ($Receipt.status -in @('STARTED', 'ALREADY_RUNNING')) { $lock.SetLength(0) }
        $writingReceipt = $true
        Write-RbReceipt $Receipt
    } catch {
        $Receipt.status = if ($writingReceipt) { 'RECEIPT_WRITE_FAILED' } else { 'LOCK_FAILED' }
    } finally {
        if ($null -ne $lock) { $lock.Dispose() }
        if ($held) { $mutex.ReleaseMutex() }
        if ($null -ne $mutex) { $mutex.Dispose() }
    }
}

if ($MyInvocation.InvocationName -eq '.') { return }

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$receipt = New-RbReceipt
if ($DryRun) {
    $receipt.stage = 'plan'
    try { Update-RbServer $receipt }
    catch { Set-RbProperty $receipt 'inspectionError' $_.Exception.Message }
    $receipt.status = 'DRY_RUN'
} elseif ($StatusOnly) {
    try { Invoke-RbRecovery $receipt -Observe }
    catch { $receipt.status = 'INSPECTION_FAILED' }
} else {
    Invoke-RbLockedRecovery $receipt
}

if ($Json -or $StatusOnly -or $Headless) {
    $receipt | ConvertTo-Json -Depth 6 -Compress
} else {
    $httpCode = Get-RbProperty $receipt 'httpStatus'
    $httpText = if ($null -ne $httpCode) { " (HTTP $httpCode)" } else { '' }
    Write-Output ('Rule Breaker {0} (stage {1}, server PID {2}){3}' -f $receipt.status, $receipt.stage, $receipt.server.pid, $httpText)
}
if ($receipt.status -in @('DRY_RUN', 'STARTED', 'ALREADY_RUNNING') -or
    ($StatusOnly -and $receipt.status -in @('NOT_RUNNING', 'NOT_READY'))) { exit 0 }
exit 1
