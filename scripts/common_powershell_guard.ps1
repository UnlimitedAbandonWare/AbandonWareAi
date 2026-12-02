# common_powershell_guard.ps1 -- shared defensive helpers for AWX PowerShell tooling.
# Dot-source:  . (Join-Path $PSScriptRoot 'common_powershell_guard.ps1')
# NOTE: keep comments ASCII-only -- ps1 files without BOM are read as ANSI by
# Windows PowerShell 5.1; multibyte comments can emit a backtick that swallows
# the next code line (observed on this checkout).
# Contract (awx.common-ps-guard.v2):
#   Normalize-SafePath            : strip CR/LF + outer whitespace, '/'->'\', \\?\ prefix on long rooted paths
#   Invoke-VerifiedNativeCommand  : run a native exe, verify $LASTEXITCODE precisely, return explicit error
#   Set-Utf8ConsoleEncoding       : $OutputEncoding + [Console] encodings -> UTF-8 (fail-soft)
#   Invoke-HeadlessScript         : hidden-window .ps1/.bat/.cmd/.py/.exe run; forced AWX_RAG_NO_PAUSE/AWX_NONINTERACTIVE
#                                 + UTF-8, optional -LogPath tee + -TracePath NDJSON, exitCode/durationMs/traceId/redacted errorMessage
#   Show-AwxSignalWindow          : non-blocking visible window ONLY on error/hold/approval; never on success;
#                                 suppressed by -SuppressAlert or $env:AWX_SUPPRESS_UI_ALERTS -eq '1'
#   Get-ReusableNamedProcess      : fast mutex/port/pidfile reuse check so duplicate watchers are not spawned

function Set-Utf8ConsoleEncoding {
    [CmdletBinding()] param()
    # Fail-soft: hosts without a console must not die here.
    try {
        $enc = New-Object System.Text.UTF8Encoding($false)
        [Console]::InputEncoding = $enc
        [Console]::OutputEncoding = $enc
        $global:OutputEncoding = $enc
    } catch { }
}

function Normalize-SafePath {
    [CmdletBinding()]
    param([AllowNull()][AllowEmptyString()][string]$Path)
    if ($null -eq $Path) { return '' }
    $p = $Path -replace "[`r`n]", ''          # P11: embedded newlines hide path failures
    $p = $p.Trim()
    $p = $p -replace '/', '\'                 # unify mixed separators
    while ($p.Length -gt 3 -and $p.EndsWith('\')) { $p = $p.Substring(0, $p.Length - 1) }
    if ($p.Length -eq 0) { return '' }
    # MAX_PATH(260) overflow: rooted paths only get the \\?\ prefix (UNC -> \\?\UNC\)
    $rooted = ($p -match '^[A-Za-z]:\\') -or $p.StartsWith('\\')
    if ($rooted -and $p.Length -ge 248 -and -not $p.StartsWith('\\?\')) {
        $p = if ($p.StartsWith('\\')) { '\\?\UNC\' + $p.Substring(2) } else { '\\?\' + $p }
    }
    return $p
}

function ConvertTo-NativeArgumentText {
    [CmdletBinding()]
    param([string[]]$ArgumentList = @())
    if (-not $ArgumentList -or $ArgumentList.Count -eq 0) { return '' }
    return ((@($ArgumentList) | ForEach-Object {
        $a = [string]$_
        if (($a -eq '') -or ($a -match '[\s"]')) {
            $q = $a -replace '(\\*)"', '$1$1\"'   # N backslashes + quote -> 2N + escaped quote
            $q = $q -replace '(?<!\\)"', '\"'      # remaining bare quotes -> \"
            $q = $q -replace '(\\+)$', '$1$1'      # backslashes before closing quote -> doubled
            '"' + $q + '"'
        } else { $a }
    }) -join ' ')
}

function ConvertTo-PsLiteralArgumentText {
    [CmdletBinding()]
    param([string[]]$ArgumentList = @())
    # Single-quote literals survive powershell.exe -Command re-parsing without
    # expansion ($, backtick and " stay literal); embedded quotes are doubled.
    if (-not $ArgumentList -or $ArgumentList.Count -eq 0) { return '' }
    return ((@($ArgumentList) | ForEach-Object { "'" + ([string]$_ -replace "'", "''") + "'" }) -join ' ')
}

function ConvertTo-RedactedText {
    [CmdletBinding()]
    param([AllowNull()][AllowEmptyString()][string]$Text)
    if ([string]::IsNullOrEmpty($Text)) { return '' }
    $t = [regex]::Replace($Text, '(?i)\b(authorization|api[-_]?key|apikey|access[-_]?key|secret|token|password|passwd|credential)\s*[:=]\s*[^\s;,]+', '$1=<redacted>')
    return [regex]::Replace($t, '(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+', 'Bearer <redacted>')
}

function Invoke-VerifiedNativeCommand {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][ValidateNotNullOrEmpty()][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [int[]]$AllowedExitCodes = @(0),
        [int]$TimeoutMs = 30000
    )
    # Native commands never throw on failure under $ErrorActionPreference='Stop';
    # they only set $LASTEXITCODE. Return an explicit result object so quiet
    # failures cannot pass as success.
    $exe = Normalize-SafePath $FilePath
    if (-not $exe) { throw 'native-command-empty-path' }
    $argText = ConvertTo-NativeArgumentText $ArgumentList
    $pinfo = [Diagnostics.ProcessStartInfo]::new()
    $pinfo.FileName = $exe
    if ($argText) { $pinfo.Arguments = $argText }
    $pinfo.UseShellExecute = $false
    $pinfo.RedirectStandardOutput = $true
    $pinfo.RedirectStandardError = $true
    $pinfo.CreateNoWindow = $true
    $p = [Diagnostics.Process]::new()
    $p.StartInfo = $pinfo
    try {
        try { [void]$p.Start() } catch {
            return [pscustomobject]@{ ok = $false; exitCode = -1; stdout = ''; stderr = '';
                error = ('native-command-start-failed: ' + $_.Exception.Message); timedOut = $false }
        }
        $outTask = $p.StandardOutput.ReadToEndAsync()
        $errTask = $p.StandardError.ReadToEndAsync()
        if (-not $p.WaitForExit($TimeoutMs)) {
            try { $p.Kill() } catch { }
            return [pscustomobject]@{ ok = $false; exitCode = -1; stdout = ''; stderr = '';
                error = ('native-command-timeout-' + $TimeoutMs + 'ms'); timedOut = $true }
        }
        $code = $p.ExitCode
        $ok = ($AllowedExitCodes -contains $code)
        [pscustomobject]@{ ok = $ok; exitCode = $code; stdout = $outTask.Result; stderr = $errTask.Result;
            error = ($(if ($ok) { '' } else { 'native-command-exit-' + $code })); timedOut = $false }
    } finally { $p.Dispose() }
}

function Invoke-HeadlessScript {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][ValidateNotNullOrEmpty()][string]$Path,
        [string[]]$ArgumentList = @(),
        [string]$WorkingDirectory = '',
        [string]$LogPath = '',
        [string]$TracePath = '',
        [string]$TraceId = '',
        [string]$PythonExe = 'python',
        [int]$TimeoutMs = 0,
        [int[]]$AllowedExitCodes = @(0),
        [switch]$AlertOnError,
        [switch]$SuppressAlert
    )
    # Hidden-window runner for .ps1/.bat/.cmd/.py/.exe. The child always gets
    # AWX_RAG_NO_PAUSE=1 + AWX_NONINTERACTIVE=1 so launchers cannot block on a
    # pause prompt; encodings are forced to UTF-8. Exact exitCode/durationMs/
    # traceId come back in the result object; errorMessage is secret-redacted.
    $sw = [Diagnostics.Stopwatch]::StartNew()
    if (-not $TraceId) { $TraceId = 'hs-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + ([guid]::NewGuid().ToString('N').Substring(0, 8)) }
    $early = { param([string]$Msg)
        [pscustomobject]@{ ok = $false; exitCode = -1; durationMs = [int]$sw.ElapsedMilliseconds; traceId = $TraceId;
            stdout = ''; stderr = ''; errorMessage = $Msg; timedOut = $false; pid = $null; logPath = '' } }
    $script = Normalize-SafePath $Path
    if (-not $script) { throw 'headless-empty-path' }
    if (-not (Test-Path -LiteralPath $script -PathType Leaf)) {
        return (& $early ('headless-not-found: ' + $script))
    }
    $ext = [IO.Path]::GetExtension($script).ToLowerInvariant()
    $argText = ConvertTo-NativeArgumentText $ArgumentList
    $exe = ''
    $arguments = ''
    if ($ext -eq '.ps1') {
        # -Command wrapper forces UTF-8 console encodings inside the child;
        # trailing args are single-quote literals so $/backtick cannot expand.
        $exe = Join-Path $PSHOME 'powershell.exe'
        $lit = ConvertTo-PsLiteralArgumentText $ArgumentList
        $esc = $script -replace "'", "''"
        $arguments = '-NoProfile -ExecutionPolicy Bypass -Command "& { try { $u = [System.Text.UTF8Encoding]::new($false); [Console]::OutputEncoding = $u; [Console]::InputEncoding = $u; $OutputEncoding = $u } catch {}; & ''' + $esc + ''' @args }"'
        if ($lit) { $arguments += ' ' + $lit }
    } elseif (($ext -eq '.bat') -or ($ext -eq '.cmd')) {
        $exe = Join-Path $env:SystemRoot 'System32\cmd.exe'
        $arguments = '/d /c chcp 65001>nul & call "' + $script + '"'
        if ($argText) { $arguments += ' ' + $argText }
    } elseif ($ext -eq '.py') {
        $resolved = $PythonExe
        if (-not (Split-Path $PythonExe)) {
            $gc = Get-Command $PythonExe -ErrorAction SilentlyContinue
            if (-not $gc) { return (& $early ('headless-python-not-found: ' + $PythonExe)) }
            $resolved = $gc.Source
        }
        $exe = $resolved
        $arguments = '-B "' + $script + '"'
        if ($argText) { $arguments += ' ' + $argText }
    } elseif ($ext -eq '.exe') {
        $exe = $script
        $arguments = $argText
    } else {
        return (& $early ('headless-unsupported-extension: ' + $ext))
    }
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    $pinfo = [Diagnostics.ProcessStartInfo]::new()
    $pinfo.FileName = $exe
    if ($arguments) { $pinfo.Arguments = $arguments }
    if ($WorkingDirectory) { $pinfo.WorkingDirectory = $WorkingDirectory }
    $pinfo.UseShellExecute = $false
    $pinfo.RedirectStandardOutput = $true
    $pinfo.RedirectStandardError = $true
    $pinfo.CreateNoWindow = $true
    $pinfo.StandardOutputEncoding = $utf8
    $pinfo.StandardErrorEncoding = $utf8
    foreach ($kv in @(@('AWX_RAG_NO_PAUSE', '1'), @('AWX_NONINTERACTIVE', '1'), @('AWX_HEADLESS_TRACE_ID', $TraceId), @('PYTHONIOENCODING', 'utf-8'), @('PYTHONUTF8', '1'))) {
        try { $pinfo.EnvironmentVariables[$kv[0]] = $kv[1] } catch { }
    }
    $p = [Diagnostics.Process]::new()
    $p.StartInfo = $pinfo
    $stdout = ''; $stderr = ''; $code = -1; $timedOut = $false; $startErr = ''; $procId = $null
    try {
        try { [void]$p.Start(); $procId = $p.Id } catch { $startErr = $_.Exception.Message }
        if (-not $startErr) {
            $outTask = $p.StandardOutput.ReadToEndAsync()
            $errTask = $p.StandardError.ReadToEndAsync()
            if ($TimeoutMs -gt 0) {
                if (-not $p.WaitForExit($TimeoutMs)) { try { $p.Kill() } catch { }; $timedOut = $true }
                else { $code = $p.ExitCode }
            } else {
                $p.WaitForExit()
                $code = $p.ExitCode
            }
            $stdout = $outTask.Result
            $stderr = $errTask.Result
        }
    } finally { $p.Dispose() }
    $dur = [int]$sw.ElapsedMilliseconds
    $ok = (-not $timedOut) -and (-not $startErr) -and ($AllowedExitCodes -contains $code)
    $errMsg = ''
    if ($startErr) { $errMsg = 'headless-start-failed: ' + (ConvertTo-RedactedText $startErr) }
    elseif ($timedOut) { $errMsg = 'headless-timeout-' + $TimeoutMs + 'ms' }
    elseif (-not $ok) {
        $firstErr = ($stderr -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1)
        $errMsg = if ($firstErr) { ConvertTo-RedactedText $firstErr } else { 'headless-exit-' + $code }
        if ($errMsg.Length -gt 240) { $errMsg = $errMsg.Substring(0, 240) }
    }
    $logUsed = ''
    if ($LogPath) {
        try {
            $lp = Normalize-SafePath $LogPath
            $dir = Split-Path -Parent $lp
            if ($dir -and -not (Test-Path -LiteralPath $dir)) { [void](New-Item -ItemType Directory -Path $dir -Force) }
            $blob = '=== traceId=' + $TraceId + ' ts=' + (Get-Date).ToString('o') + ' file=' + $script + ' exit=' + $code + " ===`n" + $stdout
            if ($stderr) { $blob += "`n--- stderr ---`n" + $stderr }
            [IO.File]::AppendAllText($lp, $blob + "`n", $utf8)
            $logUsed = $lp
        } catch { }
    }
    if ($TracePath) {
        try {
            $tp = Normalize-SafePath $TracePath
            $dir = Split-Path -Parent $tp
            if ($dir -and -not (Test-Path -LiteralPath $dir)) { [void](New-Item -ItemType Directory -Path $dir -Force) }
            $row = [ordered]@{ ts = (Get-Date).ToString('o'); traceId = $TraceId; kind = 'Invoke-HeadlessScript';
                file = $script; exitCode = $code; durationMs = $dur; ok = $ok; errorMessage = $errMsg }
            if ($logUsed) { $row['logPath'] = $logUsed }
            [IO.File]::AppendAllText($tp, (($row | ConvertTo-Json -Compress) + "`n"), $utf8)
        } catch { }
    }
    if (-not $ok -and $AlertOnError) {
        try {
            [void](Show-AwxSignalWindow -Kind Error -Title 'AWX headless failure' -Message $errMsg `
                -TracePath $TracePath -LogPath $LogPath -ExitCode $code -SuppressAlert:$SuppressAlert)
        } catch { }
    }
    [pscustomobject]@{ ok = $ok; exitCode = $code; durationMs = $dur; traceId = $TraceId; stdout = $stdout;
        stderr = $stderr; errorMessage = $errMsg; timedOut = $timedOut; pid = $procId; logPath = $logUsed }
}

function Show-AwxSignalWindow {
    [CmdletBinding()]
    param(
        [ValidateSet('Error', 'Hold', 'Approval')][string]$Kind = 'Error',
        [string]$Title = 'AWX signal',
        [string]$Message = '',
        [string]$TracePath = '',
        [string]$LogPath = '',
        [int]$ExitCode = -1,
        [switch]$SuppressAlert
    )
    # Non-blocking visible signal window for an operator. Gates, in order:
    # normal success (ExitCode 0) NEVER opens a window; -SuppressAlert or
    # $env:AWX_SUPPRESS_UI_ALERTS='1' disables; headless hosts cannot show UI.
    $skip = { param([string]$Why) [pscustomobject]@{ shown = $false; reason = $Why; kind = $Kind; pid = $null } }
    if ($PSBoundParameters.ContainsKey('ExitCode') -and $ExitCode -eq 0) { return (& $skip 'success-no-alert') }
    if ($SuppressAlert -or ($env:AWX_SUPPRESS_UI_ALERTS -eq '1')) { return (& $skip 'suppressed') }
    if (-not [Environment]::UserInteractive) { return (& $skip 'non-interactive') }
    $tail = ''
    $src = if ($TracePath) { $TracePath } elseif ($LogPath) { $LogPath } else { '' }
    if ($src) { $tail = "Get-Content -LiteralPath '" + ($src -replace "'", "''") + "' -Tail 40 -Wait; " }
    $msg = ($Message -replace "'", "''")
    $cmdText = "`$Host.UI.RawUI.WindowTitle='" + ($Title -replace "'", "''") + "'; Write-Output '[" + $Kind + "] " + $msg + "'; " + $tail + "Write-Output ''; Write-Output 'Close this window when done.'"
    try {
        $p = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') `
            -ArgumentList @('-NoProfile', '-NoExit', '-Command', $cmdText) -PassThru -ErrorAction Stop
        [pscustomobject]@{ shown = $true; reason = 'shown'; kind = $Kind; pid = $p.Id }
    } catch {
        [pscustomobject]@{ shown = $false; reason = ('spawn-failed: ' + (ConvertTo-RedactedText $_.Exception.Message)); kind = $Kind; pid = $null }
    }
}

function Get-ReusableNamedProcess {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][ValidateNotNullOrEmpty()][string]$Name,
        [int]$Port = 0,
        [string]$MutexName = '',
        [string]$PidFile = '',
        [switch]$CheckMutex
    )
    # Fast reuse check so repeated watchers are not spawned redundantly.
    # reusable=$true means a matching instance already exists (via mutex, a
    # listening TCP port, or a live pid from -PidFile); the caller should reuse
    # it instead of starting another. With only -Name, a mutex 'awx.<Name>' is
    # probed under Global\ then Local\.
    $res = [ordered]@{ name = $Name; reusable = $false; via = 'none'; port = $Port; pid = $null; detail = '' }
    $doMutex = $CheckMutex -or ($MutexName -ne '') -or (($Port -le 0) -and (-not $PidFile))
    if ($doMutex) {
        $mn = if ($MutexName) { $MutexName } else { 'awx.' + $Name }
        $names = if ($mn -match '\\') { @($mn) } else { @('Global\' + $mn, 'Local\' + $mn) }
        foreach ($full in $names) {
            try {
                $m = [System.Threading.Mutex]::OpenExisting($full)
                $m.Dispose()
                $res.reusable = $true; $res.via = 'mutex'; $res.detail = 'mutex: ' + $full
                return [pscustomobject]$res
            } catch [System.UnauthorizedAccessException] {
                $res.reusable = $true; $res.via = 'mutex'; $res.detail = 'mutex-access-denied: ' + $full
                return [pscustomobject]$res
            } catch { }
        }
    }
    if ($Port -gt 0) {
        try {
            foreach ($ep in [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()) {
                if ($ep.Port -eq $Port) {
                    $res.reusable = $true; $res.via = 'port'; $res.detail = 'tcp-listener: ' + $ep.ToString()
                    return [pscustomobject]$res
                }
            }
        } catch { }
    }
    if ($PidFile) {
        $pf = Normalize-SafePath $PidFile
        if ($pf -and (Test-Path -LiteralPath $pf -PathType Leaf)) {
            try {
                $raw = (Get-Content -LiteralPath $pf -TotalCount 1 -ErrorAction Stop).Trim()
                $num = 0
                if ([int]::TryParse($raw, [ref]$num)) {
                    if (Get-Process -Id $num -ErrorAction SilentlyContinue) {
                        $res.reusable = $true; $res.via = 'pidfile'; $res.pid = $num; $res.detail = 'pid-alive: ' + $num
                        return [pscustomobject]$res
                    }
                    $res.detail = 'pid-stale: ' + $num
                } else { $res.detail = 'pidfile-unparseable' }
            } catch { $res.detail = 'pidfile-read-failed' }
        } else { $res.detail = 'pidfile-absent' }
    }
    [pscustomobject]$res
}
