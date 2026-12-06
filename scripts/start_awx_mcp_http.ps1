[CmdletBinding()]
param(
    [ValidateSet('Status','Configure','Start','Run','InstallStartup')]
    [string]$Action = 'Status',
    [ValidateRange(1,65535)]
    [int]$Port = 8765,
    [string]$StateDirectory = (Join-Path $env:LOCALAPPDATA 'AwxMcpHttp'),
    [string]$Python = (Join-Path $env:USERPROFILE 'AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe'),
    [switch]$Headless
)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$stateRoot = [IO.Path]::GetFullPath($StateDirectory)
$credentialPath = Join-Path $stateRoot 'owner-key.xml'
$serverPath = Join-Path $PSScriptRoot 'awx_mcp_http_server.py'
$listener = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
$mutexName = 'Local\AwxMcpHttp-Port{0}' -f $Port

# W16 headless mode: -Headless or any agent/non-interactive marker -> launched
# children keep -WindowStyle Hidden with redirected var\mcp logs, every launch
# or reuse appends a JSONL record to var\mcp\mcp-trace.jsonl, and a detached
# alert window pops ONLY on failure (AWX_SUPPRESS_UI_ALERTS=1 silences it).
$headlessMode = [bool]($Headless -or (@('AWX_RAG_NO_PAUSE','AWX_NONINTERACTIVE','AWX_HEADLESS','CODEX_THREAD_ID','DEVIN','ANTIGRAVITY') |
    Where-Object { -not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($_,'Process')) } | Select-Object -First 1))
$mcpLogDir = Join-Path $taskRoot 'var\mcp'
$traceLog = Join-Path $mcpLogDir 'mcp-trace.jsonl'
function Write-McpLaunchTrace([string]$ChildScript, [int]$ChildPid = 0, [bool]$Reused = $false, $ExitCode = $null, [long]$DurationMs = 0, [string]$ErrorMessage = '', [string]$LogPath = '') {
    try {
        if (-not (Test-Path -LiteralPath $mcpLogDir -PathType Container)) { New-Item -ItemType Directory -Force -Path $mcpLogDir | Out-Null }
        $record = [ordered]@{ traceId=[guid]::NewGuid().ToString('N'); at=(Get-Date).ToUniversalTime().ToString('o');
            script=$ChildScript; pid=$ChildPid; reused=$Reused; exitCode=$ExitCode;
            durationMs=$DurationMs; errorMessage=$ErrorMessage; logPath=$LogPath }
        Add-Content -LiteralPath $traceLog -Value ($record | ConvertTo-Json -Compress) -Encoding UTF8
    } catch { }
}
function Send-McpFailureAlert([string]$Reason) {
    if (-not $headlessMode -or $env:AWX_SUPPRESS_UI_ALERTS -eq '1') { return }
    try {
        $env:AWX_LAUNCH_ALERT_BODY = [string]$Reason
        $alertCmd = '-NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show($env:AWX_LAUNCH_ALERT_BODY,''AWX MCP HTTP launch failed'',''OK'',''Error'')"'
        Start-Process -FilePath $powerShell -ArgumentList $alertCmd -WorkingDirectory $taskRoot -WindowStyle Hidden -ErrorAction Stop | Out-Null
    } catch { } finally { Remove-Item Env:AWX_LAUNCH_ALERT_BODY -ErrorAction SilentlyContinue }
}
if ($Action -eq 'Status') {
    [ordered]@{ ownerKeyStored = (Test-Path -LiteralPath $credentialPath); port = $Port; listenerCount = $listener.Count;
        oauthStateStored = (Test-Path -LiteralPath (Join-Path $stateRoot 'oauth-state.bin'));
        startupInstalled = (Test-Path -LiteralPath (Join-Path ([Environment]::GetFolderPath('Startup')) 'AWX MCP HTTP.lnk')) } | ConvertTo-Json
    exit 0
}
for ($checked = [IO.DirectoryInfo]::new($stateRoot); $null -ne $checked; $checked = $checked.Parent) {
    if ($checked.Exists -and ($checked.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'state_path_reparse_rejected' }
}
if ($Action -eq 'Configure') {
    if (Test-Path -LiteralPath $credentialPath) { Write-Output 'existing_owner_key_preserved'; exit 0 }
    New-Item -ItemType Directory -Path $stateRoot -Force | Out-Null
    $ownerSecret = Read-Host 'Existing AWX owner key (32-256 characters; never enter your ChatGPT password)' -AsSecureString
    $ownerCredential = [PSCredential]::new('awx-owner', $ownerSecret)
    $ownerValue = $ownerCredential.GetNetworkCredential().Password
    try {
        if ($ownerValue.Length -lt 32 -or $ownerValue.Length -gt 256 -or $ownerValue -match '[^\x21-\x7e]') { throw 'owner_key_invalid' }
        $ownerCredential | Export-Clixml -LiteralPath $credentialPath -Encoding UTF8
    } finally { $ownerValue = $null; $ownerSecret.Dispose() }
    Write-Output 'owner_key_saved_with_windows_current_user_dpapi'
    exit 0
}
if (-not (Test-Path -LiteralPath $credentialPath)) { throw 'owner_key_required_run_Configure_interactively' }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'python_unavailable' }
$powerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$arguments = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Action Run -StateDirectory "{1}" -Python "{2}" -Port {3}' -f $PSCommandPath, $stateRoot, $Python, $Port
if ($Action -eq 'InstallStartup') {
    $startupPath = Join-Path ([Environment]::GetFolderPath('Startup')) 'AWX MCP HTTP.lnk'
    $shell = New-Object -ComObject WScript.Shell
    try {
        if (Test-Path -LiteralPath $startupPath) {
            $existing = $shell.CreateShortcut($startupPath)
            if ($existing.TargetPath -ne $powerShell -or $existing.Arguments -ne $arguments) { throw 'startup_owner_conflict' }
            Write-Output 'existing_startup_preserved'
        } else {
            $shortcut = $shell.CreateShortcut($startupPath)
            $shortcut.TargetPath = $powerShell
            $shortcut.Arguments = $arguments
            $shortcut.WorkingDirectory = $taskRoot
            $shortcut.WindowStyle = 7
            $shortcut.Save()
            Write-Output 'same_user_logon_startup_installed'
        }
    } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell) }
    exit 0
}
if ($Action -eq 'Start') {
    if ($listener.Count) {
        Write-McpLaunchTrace -ChildScript 'awx_mcp_http_server.py' -ChildPid ([int]$listener[0].OwningProcess) -Reused $true -LogPath ''
        Write-Output ('port{0}_already_owned_no_process_started' -f $Port); exit 0
    }
    # W16 singleton: a live -Action Run instance holds the port-specific gate
    # for its whole lifetime (it may not have bound the configured port yet), so
    # a held gate means "reuse the in-progress launch", never "spawn a doomed duplicate".
    $gate = [Threading.Mutex]::new($false, $mutexName)
    $gateFree = $false
    try { $gateFree = $gate.WaitOne(0) } catch [Threading.AbandonedMutexException] { $gateFree = $true } catch { $gateFree = $false }
    if (-not $gateFree) {
        $gate.Dispose()
        Write-McpLaunchTrace -ChildScript 'awx_mcp_http_server.py' -Reused $true -LogPath ''
        Write-Output 'launcher_already_running_reused'; exit 0
    }
    $gate.ReleaseMutex(); $gate.Dispose()
    New-Item -ItemType Directory -Force -Path $mcpLogDir | Out-Null
    $stamp = '{0}-{1}' -f (Get-Date -Format 'yyyyMMdd-HHmmssfff'), $PID
    $outLog = Join-Path $mcpLogDir "$stamp.mcp-http.out.log"
    $errLog = Join-Path $mcpLogDir "$stamp.mcp-http.err.log"
    $launchAt = Get-Date
    $launcherPid = 0
    try {
        $env:AWX_MCP_LAUNCH_LOG = $outLog
        $wmiCmd = '"{0}" {1}' -f $powerShell, $arguments
        $cim = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $wmiCmd; CurrentDirectory = $taskRoot } -ErrorAction SilentlyContinue
        if ($null -ne $cim -and [int]$cim.ReturnValue -eq 0 -and $cim.ProcessId) {
            $launcherPid = [int]$cim.ProcessId
        } else {
            $started = Start-Process -FilePath $powerShell -ArgumentList $arguments -WorkingDirectory $taskRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput $outLog -RedirectStandardError $errLog
            $launcherPid = [int]$started.Id
        }
    } catch {
        Write-McpLaunchTrace -ChildScript 'start_awx_mcp_http.ps1 -Action Run' -DurationMs ([long]((Get-Date) - $launchAt).TotalMilliseconds) -ErrorMessage $_.Exception.Message -LogPath $errLog
        Send-McpFailureAlert ("start_awx_mcp_http -Action Start failed: " + $_.Exception.Message)
        throw
    } finally {
        Remove-Item Env:AWX_MCP_LAUNCH_LOG -ErrorAction SilentlyContinue
    }
    $verifiedListenerPid = 0
    $deadline = (Get-Date).AddSeconds(12)
    while ((Get-Date) -lt $deadline) {
        $readyConn = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
        if ($readyConn.Count) {
            try {
                $probeReq = [System.Net.HttpWebRequest]::Create(('http://127.0.0.1:{0}/.well-known/oauth-protected-resource/mcp' -f $Port))
                $probeReq.Method = 'GET'
                $probeReq.Host = 'abandonwareai.kro.kr'
                $probeReq.Proxy = $null
                $probeReq.Timeout = 1500
                $probeReq.ReadWriteTimeout = 1500
                $probeResp = [System.Net.HttpWebResponse]$probeReq.GetResponse()
                $code = [int]$probeResp.StatusCode
                $probeResp.Close()
                if ($code -eq 200) {
                    $candPid = [int]$readyConn[0].OwningProcess
                    $ownedByLaunch = $false
                    $curPid = $candPid
                    for ($hop = 0; $hop -lt 6 -and $curPid -gt 0; $hop++) {
                        if ($curPid -eq $launcherPid) {
                            $ownedByLaunch = $true
                            break
                        }
                        $procInfo = Get-CimInstance Win32_Process -Filter ("ProcessId={0}" -f $curPid) -ErrorAction SilentlyContinue
                        if ($null -eq $procInfo) { break }
                        $nextPid = [int]$procInfo.ParentProcessId
                        if ($nextPid -le 0 -or $nextPid -eq $curPid) { break }
                        $curPid = $nextPid
                    }
                    if (-not $ownedByLaunch) {
                        Write-McpLaunchTrace -ChildScript 'awx_mcp_http_server.py' -ChildPid $candPid -Reused $true -LogPath ''
                        Write-Output ('port{0}_already_owned_no_process_started' -f $Port); exit 0
                    }
                    $verifiedListenerPid = $candPid
                    break
                }
            } catch { }
        }
        if ($launcherPid -gt 0 -and -not (Get-Process -Id $launcherPid -ErrorAction SilentlyContinue)) {
            Start-Sleep -Milliseconds 150
            $lateConn = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
            if (-not $lateConn.Count) {
                $dur = [long]((Get-Date) - $launchAt).TotalMilliseconds
                Write-McpLaunchTrace -ChildScript 'start_awx_mcp_http.ps1 -Action Run' -ChildPid $launcherPid -DurationMs $dur -ErrorMessage 'awx_mcp_start_child_exited' -LogPath $errLog
                Send-McpFailureAlert 'start_awx_mcp_http -Action Start failed: awx_mcp_start_child_exited'
                throw 'awx_mcp_start_child_exited'
            }
        }
        Start-Sleep -Milliseconds 250
    }
    if ($verifiedListenerPid -le 0) {
        $dur = [long]((Get-Date) - $launchAt).TotalMilliseconds
        Write-McpLaunchTrace -ChildScript 'start_awx_mcp_http.ps1 -Action Run' -ChildPid $launcherPid -DurationMs $dur -ErrorMessage 'awx_mcp_start_readiness_timeout' -LogPath $errLog
        Send-McpFailureAlert 'start_awx_mcp_http -Action Start failed: awx_mcp_start_readiness_timeout'
        throw 'awx_mcp_start_readiness_timeout'
    }
    Write-McpLaunchTrace -ChildScript 'start_awx_mcp_http.ps1 -Action Run' -ChildPid $verifiedListenerPid -DurationMs ([long]((Get-Date) - $launchAt).TotalMilliseconds) -LogPath $outLog
    [ordered]@{status='started_verified';port=$Port;launcherPid=$launcherPid;listenerPid=$verifiedListenerPid;outLog=$outLog;errLog=$errLog} | ConvertTo-Json
    exit 0
}
$mutex = [Threading.Mutex]::new($false, $mutexName)
$acquired = $false
$runClock = [Diagnostics.Stopwatch]::StartNew()
try {
    try { $acquired = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $acquired = $true }
    $postLockListener = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    if (-not $acquired -or $postLockListener.Count) { throw ('port{0}_or_launcher_already_owned' -f $Port) }
    $ownerCredential = Import-Clixml -LiteralPath $credentialPath
    $env:AWX_MCP_OWNER_KEY = $ownerCredential.GetNetworkCredential().Password
    $env:AWX_MCP_PUBLIC_URL = 'https://abandonwareai.kro.kr'
    $env:AWX_MCP_OAUTH_STATE_PATH = Join-Path $stateRoot 'oauth-state.bin'
    # Preserve any explicit API key, tool allowlist and exact callback configuration.
    if (-not (Test-Path -LiteralPath $mcpLogDir -PathType Container)) { New-Item -ItemType Directory -Force -Path $mcpLogDir | Out-Null }
    $runLog = Join-Path $mcpLogDir ('{0}-{1}.mcp-http.run.log' -f (Get-Date -Format 'yyyyMMdd-HHmmssfff'), $PID)
    & $Python -B -X utf8 $serverPath --port $Port *>> $runLog
    if ($LASTEXITCODE -ne 0) { throw 'awx_http_process_failed' }
    Write-McpLaunchTrace -ChildScript 'awx_mcp_http_server.py' -ChildPid $PID -ExitCode 0 -DurationMs $runClock.ElapsedMilliseconds -LogPath $runLog
} catch {
    Write-McpLaunchTrace -ChildScript 'awx_mcp_http_server.py' -ChildPid $PID -ExitCode $(if ($null -ne $LASTEXITCODE) { $LASTEXITCODE } else { $null }) -DurationMs $runClock.ElapsedMilliseconds -ErrorMessage $_.Exception.Message -LogPath ([string]$env:AWX_MCP_LAUNCH_LOG)
    Send-McpFailureAlert ("start_awx_mcp_http -Action Run failed: " + $_.Exception.Message)
    throw
} finally {
    Remove-Item Env:AWX_MCP_OWNER_KEY -ErrorAction SilentlyContinue
    if ($acquired) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
