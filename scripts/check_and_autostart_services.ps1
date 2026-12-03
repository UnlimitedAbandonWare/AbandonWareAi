<#
.SYNOPSIS
  Check and autostart Demo-1 essential services after reboot.
  Rule: "If it is running, leave it alone. If it is stopped, start exactly one owner."
.DESCRIPTION
  Dependency-ordered components:
    1. Caddy HTTPS reverse proxy      (port 443)
    2. Spring Boot RAG backend        (port 18180)
    3. Ollama Tier 1 embedding        (port 11435)
    4. MemSync shared memory          (GrokDotMemSync heartbeat + scheduler result)
    5. Live-State snapshot            (Get-LiveState.ps1 freshness)
    6. DevinDispatchWatch             (scheduled watch or live -Watch process)
    7. DevinSubTick                   (persistent devin_sub tick loop)

  Every stage waits for readiness before the next stage is evaluated. Running
  healthy processes are reused and never killed. A component is launched only
  when no listener, canonical launcher, scheduled-task instance, or in-progress
  recovery owner exists. Overlapping sweeps are serialized with a local mutex.
.PARAMETER Quiet
  Only print non-INFO status lines.
.PARAMETER DryRun
  Report what would be started or repaired without launching anything.
.PARAMETER Headless
  Force W16 hidden windowless behavior for child launches.
.PARAMETER Only
  Optional comma-separated component filter. Accepted names include caddy,
  spring/rag, ollama, memsync, livestate, devindispatchwatch/dispatcher, and
  devinsubtick/subtick.
.OUTPUTS
  Lines tagged ALREADY_RUNNING_PRESERVED / ALREADY_LAUNCHING_PRESERVED /
  AUTOSTART_LAUNCHED / REFRESHED / REPAIRED / SKIPPED_NESTED / CHECK_FAILED /
  DRYRUN_WOULD_START / DRYRUN_WOULD_REPAIR plus SWEEP_RESULT.
  Machine-readable copy: var\autostart-sweep\last-sweep.json
#>
[CmdletBinding()]
param(
  [switch]$Quiet,
  [switch]$DryRun,
  [switch]$Headless,
  [string[]]$Only = @()
)

$ErrorActionPreference = 'Continue'
$Root  = 'C:\AbandonWare\demo-1\demo-1\src'
$Tools = 'C:\Users\nninn\grokbot-tools'
$LogDir = Join-Path $Root 'var\autostart-sweep'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$ComponentOrder = @('Caddy','Spring','Ollama','MemSync','LiveState','DevinDispatchWatch','DevinSubTick')
$MemSyncMaxHeartbeatAgeSec = 600
$LiveStateMaxAgeSec = 1800
$CaddyReadyTimeoutSec = 60
$SpringReadyTimeoutSec = 180
$OllamaReadyTimeoutSec = 180
$ServiceTaskReadyTimeoutSec = 45
$BenignScheduledTaskResults = @(0, 267009, 267010, 267011, 267014)

# W16 headless mode: -Headless or any agent/non-interactive marker -> every
# child stays on -WindowStyle Hidden with file logs (PS 5.1 Start-Process has
# no -CreateNoWindow), launches/reuses append JSONL records to
# launcher-trace.jsonl, and a detached alert window pops ONLY on failure
# (AWX_SUPPRESS_UI_ALERTS=1 silences it).
$HeadlessMode = [bool]($Headless -or (@('AWX_RAG_NO_PAUSE','AWX_NONINTERACTIVE','AWX_HEADLESS','CODEX_THREAD_ID','DEVIN','ANTIGRAVITY') |
  Where-Object { -not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($_,'Process')) } | Select-Object -First 1))
$TraceLog = Join-Path $LogDir 'launcher-trace.jsonl'

function Write-SweepTrace([string]$ChildScript, [int]$ChildPid = 0, [bool]$Reused = $false, $ExitCode = $null, [long]$DurationMs = 0, [string]$ErrorMessage = '', [string]$LogPath = '') {
  try {
    $record = [ordered]@{ traceId=[guid]::NewGuid().ToString('N'); at=(Get-Date).ToUniversalTime().ToString('o');
      script=$ChildScript; pid=$ChildPid; reused=$Reused; exitCode=$ExitCode;
      durationMs=$DurationMs; errorMessage=$ErrorMessage; logPath=$LogPath }
    Add-Content -LiteralPath $TraceLog -Value ($record | ConvertTo-Json -Compress) -Encoding UTF8
  } catch { }
}

function Send-SweepFailureAlert([string]$Reason) {
  if (-not $HeadlessMode -or $env:AWX_SUPPRESS_UI_ALERTS -eq '1') { return }
  try {
    $env:AWX_LAUNCH_ALERT_BODY = [string]$Reason
    $alertCmd = '-NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show($env:AWX_LAUNCH_ALERT_BODY,''AWX autostart sweep failed'',''OK'',''Error'')"'
    Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -ArgumentList $alertCmd -WorkingDirectory $Root -WindowStyle Hidden -ErrorAction Stop | Out-Null
  } catch { } finally { Remove-Item Env:AWX_LAUNCH_ALERT_BODY -ErrorAction SilentlyContinue }
}

$results = New-Object System.Collections.ArrayList

function Log-Msg([string]$Level, [string]$Msg) {
  if ($Quiet -and $Level -eq 'INFO') { return }
  $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
  Write-Output "[$ts][$Level] $Msg"
}

function New-ResultRow([string]$Name, [string]$Status, [string]$Detail) {
  return [pscustomobject]@{Component=$Name; Status=$Status; Detail=$Detail}
}

function Add-Result([string]$Name, [string]$Status, [string]$Detail) {
  [void]$results.Add((New-ResultRow $Name $Status $Detail))
  Log-Msg $Status ("{0}: {1}" -f $Name, $Detail)
}

function Add-ResultRow($Row) {
  if ($null -eq $Row) { return }
  [void]$results.Add($Row)
  Log-Msg ([string]$Row.Status) ("{0}: {1}" -f $Row.Component, $Row.Detail)
}

function Get-Listeners([int]$Port) {
  # Callers wrap the result in @(...); PowerShell pipelines unroll zero/one/many rows.
  return @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}

function ConvertTo-ProcessArgumentString([string[]]$Arguments) {
  $quote = [string][char]34
  $parts = @()
  foreach ($arg in @($Arguments)) {
    $text = [string]$arg
    if ($text -match '[\s"]') {
      $text = $quote + ($text -replace '"', '\"') + $quote
    }
    $parts += $text
  }
  return ($parts -join ' ')
}

function Start-Detached([string]$FilePath, [string[]]$Arguments, [string]$Tag, [string]$WorkingDirectory = $Root) {
  $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
  $out = Join-Path $LogDir "$stamp.$Tag.out.log"
  $err = Join-Path $LogDir "$stamp.$Tag.err.log"
  $sp = @{ FilePath=$FilePath; WorkingDirectory=$WorkingDirectory; WindowStyle='Hidden';
           RedirectStandardOutput=$out; RedirectStandardError=$err; PassThru=$true }
  if ($Arguments -and $Arguments.Count -gt 0) { $sp['ArgumentList'] = (ConvertTo-ProcessArgumentString $Arguments) }
  $sw = [Diagnostics.Stopwatch]::StartNew()
  try {
    $proc = Start-Process @sp
    Write-SweepTrace -ChildScript $Tag -ChildPid $proc.Id -LogPath $out
    return $proc
  } catch {
    $sw.Stop()
    Write-SweepTrace -ChildScript $Tag -DurationMs $sw.ElapsedMilliseconds -ErrorMessage $_.Exception.Message -LogPath $err
    throw
  }
}

function Wait-ForCondition([scriptblock]$Condition, [int]$TimeoutSeconds, [int]$PollMilliseconds = 500) {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ($true) {
    $ok = $false
    try { $ok = [bool](& $Condition) } catch { $ok = $false }
    if ($ok) { return $true }
    if ((Get-Date) -ge $deadline) { return $false }
    Start-Sleep -Milliseconds $PollMilliseconds
  }
}

function Get-HttpStatus([string]$Url, [int]$TimeoutSeconds = 3) {
  $response = $null
  $request = $null
  try {
    $request = [Net.HttpWebRequest]::Create($Url)
    $request.Proxy = $null
    $request.AllowAutoRedirect = $false
    $request.Timeout = [Math]::Max(1000, $TimeoutSeconds * 1000)
    $request.ReadWriteTimeout = [Math]::Max(1000, $TimeoutSeconds * 1000)
    $request.Method = 'GET'
    try { $response = $request.GetResponse() } catch [Net.WebException] { $response = $_.Exception.Response }
    if ($null -eq $response) { return 0 }
    return [int]$response.StatusCode
  } catch {
    return 0
  } finally {
    if ($null -ne $response) { try { $response.Dispose() } catch { } }
    if ($null -ne $request) { try { $request.Abort() } catch { } }
  }
}

function Find-ManagedProcesses([string]$Needle, [string[]]$ProcessNames) {
  $rows = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ProcessId -ne $PID -and
    ($ProcessNames.Count -eq 0 -or $ProcessNames -contains $_.Name) -and
    $_.CommandLine -and
    $_.CommandLine.IndexOf($Needle, [StringComparison]::OrdinalIgnoreCase) -ge 0
  })
  return $rows
}

function Get-ProcessById([int]$ProcessId) {
  if ($ProcessId -le 0) { return $null }
  return (Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue | Select-Object -First 1)
}

function Test-FileLocked([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
  $stream = $null
  try {
    $stream = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
    return $false
  } catch [System.IO.IOException] {
    return $true
  } catch [System.UnauthorizedAccessException] {
    return $true
  } finally {
    if ($null -ne $stream) { $stream.Dispose() }
  }
}

function Get-TaskSnapshot([string]$TaskName) {
  $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  $info = $null
  if ($null -ne $task) {
    try { $info = $task | Get-ScheduledTaskInfo -ErrorAction Stop } catch { $info = $null }
  }
  $enabled = $false
  if ($null -ne $task) {
    $enabled = ($task.State -ne 'Disabled')
    try { if ($null -ne $task.Settings -and -not [bool]$task.Settings.Enabled) { $enabled = $false } } catch { }
  }
  return [pscustomobject]@{
    Name = $TaskName
    Exists = ($null -ne $task)
    Task = $task
    Info = $info
    State = if ($null -ne $task) { [string]$task.State } else { 'MISSING' }
    Enabled = $enabled
    LastTaskResult = if ($null -ne $info) { [int64]$info.LastTaskResult } else { $null }
    LastRunTime = if ($null -ne $info) { $info.LastRunTime } else { $null }
    NextRunTime = if ($null -ne $info) { $info.NextRunTime } else { $null }
  }
}

function Test-BenignTaskResult($Snapshot) {
  if ($null -eq $Snapshot -or -not $Snapshot.Exists) { return $false }
  if ($Snapshot.State -eq 'Running') { return $true }
  if ($null -eq $Snapshot.LastTaskResult) { return $false }
  return ($BenignScheduledTaskResults -contains [int64]$Snapshot.LastTaskResult)
}

function ConvertTo-CanonicalComponent([string]$Token) {
  $key = $Token.Trim().ToLowerInvariant()
  $aliases = @{
    'caddy'='Caddy'; 'caddy-https-443'='Caddy'; 'https'='Caddy'; '443'='Caddy'
    'spring'='Spring'; 'rag'='Spring'; 'backend'='Spring'; 'rag-backend-18180'='Spring'; '18180'='Spring'
    'ollama'='Ollama'; 'embed'='Ollama'; 'embedding'='Ollama'; 'ollama-embed-11435'='Ollama'; '11435'='Ollama'
    'memsync'='MemSync'; 'memory'='MemSync'; 'grokdotmemsync'='MemSync'
    'livestate'='LiveState'; 'live-state'='LiveState'; 'live_state'='LiveState'
    'devindispatchwatch'='DevinDispatchWatch'; 'devin-dispatch-watch'='DevinDispatchWatch'; 'devin-dispatch'='DevinDispatchWatch'; 'devindispatcher'='DevinDispatchWatch'; 'devin-dispatcher'='DevinDispatchWatch'; 'dispatcher'='DevinDispatchWatch'; 'watch'='DevinDispatchWatch'
    'devinsubtick'='DevinSubTick'; 'devin-sub-tick'='DevinSubTick'; 'devinsub'='DevinSubTick'; 'devin-sub'='DevinSubTick'; 'subtick'='DevinSubTick'; 'tick'='DevinSubTick'
  }
  if ($aliases.ContainsKey($key)) { return $aliases[$key] }
  foreach ($canonical in $ComponentOrder) {
    if ($key -eq $canonical.ToLowerInvariant()) { return $canonical }
  }
  return $null
}

$OnlyTokens = @()
foreach ($onlyItem in @($Only)) {
  if ($null -eq $onlyItem) { continue }
  foreach ($part in ([string]$onlyItem -split '[,;\s]+')) {
    if (-not [string]::IsNullOrWhiteSpace($part)) { $OnlyTokens += $part }
  }
}
$OnlySet = @{}
$invalidOnly = @()
foreach ($token in $OnlyTokens) {
  $canonical = ConvertTo-CanonicalComponent $token
  if ($null -eq $canonical) { $invalidOnly += $token } else { $OnlySet[$canonical] = $true }
}
if ($invalidOnly.Count -gt 0) {
  Write-Output ("SWEEP_RESULT: INVALID_ONLY unknown component(s): " + ($invalidOnly -join ', '))
  exit 2
}
function Test-ComponentSelected([string]$Component) {
  if ($OnlySet.Count -eq 0) { return $true }
  return $OnlySet.ContainsKey($Component)
}

# Nested-sweep detection: the at-logon startup script invokes us via & (same
# process/thread), where Mutex.WaitOne(0) always succeeds on the owning thread
# -- so the real in-process signal is our own call stack containing the startup
# script. The mutex check covers the cross-process case.
$startupLeaf = 'Start-Demo1ExistingService.ps1'
$NestedCall = $false
try {
  foreach ($f in (Get-PSCallStack -ErrorAction SilentlyContinue)) {
    if ($f.ScriptName -and $f.ScriptName.IndexOf($startupLeaf, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $NestedCall = $true; break }
  }
} catch {}
$StartupMutexBusy = $false
if (-not $NestedCall) {
  $startupMutex = New-Object System.Threading.Mutex($false, 'Local\AWX-Demo1-Logon-Startup')
  $gotStartupMutex = $false
  try { $gotStartupMutex = $startupMutex.WaitOne(0) }
  catch [System.Threading.AbandonedMutexException] { $gotStartupMutex = $true }
  catch { $gotStartupMutex = $true }
  if ($gotStartupMutex) { try { $startupMutex.ReleaseMutex() } catch {} } else { $StartupMutexBusy = $true }
  $startupMutex.Dispose()
}

function Get-CaddyObservedState {
  $listeners = @(Get-Listeners 443)
  $caddyOwned = @()
  $foreignOwned = @()
  foreach ($listener in @($listeners)) {
    $ownerPid = 0
    try { $ownerPid = [int]$listener.OwningProcess } catch { $ownerPid = 0 }
    $proc = Get-ProcessById $ownerPid
    if ($null -ne $proc -and [string]$proc.Name -ieq 'caddy.exe') { $caddyOwned += $proc } else { $foreignOwned += $listener }
  }
  $managed = @(Get-CimInstance Win32_Process -Filter "Name='caddy.exe'" -ErrorAction SilentlyContinue)
  return [pscustomobject]@{
    ListenerCount = @($listeners).Count
    Healthy = (@($listeners).Count -gt 0 -and $foreignOwned.Count -eq 0 -and $caddyOwned.Count -gt 0)
    ForeignListenerCount = $foreignOwned.Count
    CaddyOwnerCount = @($caddyOwned | Select-Object -ExpandProperty ProcessId -Unique -ErrorAction SilentlyContinue).Count
    CaddyProcessCount = $managed.Count
    FirstListenerPid = if (@($listeners).Count -gt 0) { [int]$listeners[0].OwningProcess } else { 0 }
  }
}

function Test-CaddyReady {
  return (Get-CaddyObservedState).Healthy
}

function Test-SpringReady {
  if (@(Get-NetTCPConnection -State Listen -LocalPort 18180 -ErrorAction SilentlyContinue).Count -eq 0) { return $false }
  return ((Get-HttpStatus 'http://127.0.0.1:18180/chat' 3) -eq 200)
}

function Test-RagLauncherActive {
  $ownerFile = Join-Path $Root 'var\rag-launcher\mutex-owner.json'
  try {
    if (Test-Path -LiteralPath $ownerFile -PathType Leaf) {
      $meta = Get-Content -Raw -LiteralPath $ownerFile | ConvertFrom-Json
      $launcherPid = [int]$meta.launcherPid
      $proc = Get-ProcessById $launcherPid
      if ($null -ne $proc -and ([string]$proc.CommandLine).IndexOf('start_rag_stack.ps1', [StringComparison]::OrdinalIgnoreCase) -ge 0) {
        return $true
      }
    }
  } catch { }
  return (@(Find-ManagedProcesses 'start_rag_stack.ps1' @('powershell.exe','pwsh.exe')).Count -gt 0)
}

function Test-OllamaReady {
  $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 11435 -ErrorAction SilentlyContinue)
  if ($listeners.Count -eq 0) { return $false }
  $ownerPid = [int]$listeners[0].OwningProcess
  $owner = Get-ProcessById $ownerPid
  if ($null -eq $owner -or [string]$owner.Name -inotmatch '^ollama(?:\.exe)?$') { return $false }
  return ((Get-HttpStatus 'http://127.0.0.1:11435/api/tags' 3) -eq 200)
}

function Get-OllamaListenerOwner {
  $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 11435 -ErrorAction SilentlyContinue)
  if ($listeners.Count -eq 0) { return $null }
  return (Get-ProcessById ([int]$listeners[0].OwningProcess))
}

function Test-OllamaRecoveryActive {
  if (@(Find-ManagedProcesses 'post_boot_ollama_wrapper.ps1' @('powershell.exe','pwsh.exe')).Count -gt 0) { return $true }
  if (@(Find-ManagedProcesses 'Start-OllamaUnifiedEndpoints.ps1' @('powershell.exe','pwsh.exe')).Count -gt 0) { return $true }
  $lockPath = Join-Path $Root 'var\post-boot-ollama-wrapper.lock'
  return (Test-FileLocked $lockPath)
}

function Get-MemSyncObservation {
  $snapshot = Get-TaskSnapshot 'GrokDotMemSync'
  $heartbeatPath = Join-Path $Root 'data\agent-handoff\shared-memory\heartbeat.json'
  $heartbeatAgeSec = $null
  $heartbeatExists = Test-Path -LiteralPath $heartbeatPath -PathType Leaf
  if ($heartbeatExists) {
    try {
      $hb = Get-Content -LiteralPath $heartbeatPath -Raw -Encoding UTF8 | ConvertFrom-Json -ErrorAction Stop
      $epoch = [int64]$hb.epoch
      if ($epoch -gt 0) {
        $heartbeatAgeSec = [Math]::Max(0, [int64]([DateTimeOffset]::Now.ToUnixTimeSeconds() - $epoch))
      }
    } catch { }
    if ($null -eq $heartbeatAgeSec) {
      try { $heartbeatAgeSec = [Math]::Max(0, [int64]((Get-Date) - (Get-Item -LiteralPath $heartbeatPath).LastWriteTime).TotalSeconds) } catch { }
    }
  }
  $stale = ($null -eq $heartbeatAgeSec -or $heartbeatAgeSec -gt $MemSyncMaxHeartbeatAgeSec)
  $lastResultBad = ($null -eq $snapshot.LastTaskResult -or [int64]$snapshot.LastTaskResult -ne 0)
  $reasons = @()
  if (-not $snapshot.Exists) { $reasons += 'task-missing' }
  if ($snapshot.Exists -and -not $snapshot.Enabled) { $reasons += 'task-disabled' }
  if ($stale) { $reasons += $(if ($null -eq $heartbeatAgeSec) { 'heartbeat-missing' } else { "heartbeat-age-${heartbeatAgeSec}s-gt-${MemSyncMaxHeartbeatAgeSec}s" }) }
  if ($lastResultBad) { $reasons += ("LastTaskResult=" + $(if ($null -eq $snapshot.LastTaskResult) { 'unknown' } else { [string]$snapshot.LastTaskResult })) }
  return [pscustomobject]@{
    Task = $snapshot
    HeartbeatPath = $heartbeatPath
    HeartbeatExists = $heartbeatExists
    HeartbeatAgeSec = $heartbeatAgeSec
    Stale = $stale
    LastResultBad = $lastResultBad
    Ready = ($snapshot.Exists -and $snapshot.Enabled -and -not $stale -and -not $lastResultBad)
    Reasons = $reasons
  }
}

function Get-LiveStateObservation {
  $lsMd = Join-Path $Tools 'live-state\LIVE_STATE.md'
  $exists = Test-Path -LiteralPath $lsMd -PathType Leaf
  $mtime = $null
  $ageSec = $null
  if ($exists) {
    try {
      $mtime = (Get-Item -LiteralPath $lsMd).LastWriteTime
      $ageSec = [Math]::Max(0, [int]((Get-Date) - $mtime).TotalSeconds)
    } catch { }
  }
  $boot = $null
  try { $boot = (Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).LastBootUpTime } catch { }
  $olderThanBoot = ($null -ne $boot -and $null -ne $mtime -and $mtime -lt $boot)
  $tooOld = ($null -eq $ageSec -or $ageSec -gt $LiveStateMaxAgeSec)
  $reasons = @()
  if (-not $exists) { $reasons += 'LIVE_STATE.md-missing' }
  if ($olderThanBoot) { $reasons += 'mtime-before-LastBootUpTime' }
  if ($tooOld) { $reasons += $(if ($null -eq $ageSec) { 'age-unknown' } else { "age-${ageSec}s-gt-${LiveStateMaxAgeSec}s" }) }
  return [pscustomobject]@{
    Path = $lsMd
    Exists = $exists
    LastWriteTime = $mtime
    AgeSec = $ageSec
    BootTime = $boot
    Ready = ($exists -and -not $olderThanBoot -and -not $tooOld)
    Reasons = $reasons
  }
}

function Get-DevinDispatchWatchObservation {
  $disp = Join-Path $Tools 'devin-dispatch\devin_dispatch.ps1'
  $snapshot = Get-TaskSnapshot 'DevinDispatchWatch'
  $watchProc = @(Find-ManagedProcesses 'devin_dispatch.ps1' @('powershell.exe','pwsh.exe') | Where-Object {
    $_.CommandLine -and $_.CommandLine.IndexOf('-Watch', [StringComparison]::OrdinalIgnoreCase) -ge 0
  })
  $scheduledReady = ($snapshot.Exists -and $snapshot.Enabled -and $snapshot.State -in @('Ready','Running') -and (Test-BenignTaskResult $snapshot))
  return [pscustomobject]@{
    ScriptPath = $disp
    ScriptExists = (Test-Path -LiteralPath $disp -PathType Leaf)
    Task = $snapshot
    WatchProcessCount = $watchProc.Count
    Ready = ((Test-Path -LiteralPath $disp -PathType Leaf) -and ($watchProc.Count -gt 0 -or $scheduledReady))
  }
}

function Get-DevinSubTickObservation {
  $subRoot = Join-Path $Tools 'devin-sub'
  $subPy = Join-Path $subRoot 'devin_sub.py'
  $snapshot = Get-TaskSnapshot 'DevinSubTick'
  $pythonRows = @(Find-ManagedProcesses 'devin_sub' @('python.exe','pythonw.exe'))
  $tickLoop = @($pythonRows | Where-Object { $_.CommandLine -match 'tick-loop' })
  $ensureRows = @($pythonRows | Where-Object { $_.CommandLine -match 'ensure_ticker' })
  return [pscustomobject]@{
    ScriptPath = $subPy
    ScriptExists = (Test-Path -LiteralPath $subPy -PathType Leaf)
    Task = $snapshot
    TickProcessCount = $tickLoop.Count
    EnsureProcessCount = $ensureRows.Count
    Ready = ((Test-Path -LiteralPath $subPy -PathType Leaf) -and ($tickLoop.Count -gt 0 -or $ensureRows.Count -gt 0 -or $snapshot.State -eq 'Running'))
  }
}

function Invoke-CaddyCheck {
  $component = 'Caddy-HTTPS-443'
  $state = Get-CaddyObservedState
  if ($state.Healthy) {
    Write-SweepTrace -ChildScript $component -ChildPid $state.FirstListenerPid -Reused $true
    return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' ("port 443 LISTEN pid {0}; healthy caddy.exe left untouched" -f $state.FirstListenerPid))
  }
  if ($state.ForeignListenerCount -gt 0) {
    return (New-ResultRow $component 'CHECK_FAILED' ("port 443 is owned by a non-caddy process pid {0}; no process killed or replaced" -f $state.FirstListenerPid))
  }

  $startup = Join-Path $env:LOCALAPPDATA 'AbandonWareAI\startup\Start-Demo1ExistingService.ps1'
  $startupRunning = @(Find-ManagedProcesses $startupLeaf @('powershell.exe','pwsh.exe'))
  $inProgress = ($state.CaddyProcessCount -gt 0 -or $startupRunning.Count -gt 0 -or $StartupMutexBusy -or $NestedCall)
  if ($inProgress) {
    if ($DryRun) {
      return (New-ResultRow $component 'ALREADY_LAUNCHING_PRESERVED' ("port 443 down but caddy/startup owner already exists (caddyProc={0}, startupProc={1}, mutexBusy={2}); no duplicate would be launched" -f $state.CaddyProcessCount, $startupRunning.Count, $StartupMutexBusy))
    }
    $ready = Wait-ForCondition { Test-CaddyReady } $CaddyReadyTimeoutSec 500
    if ($ready) {
      $after = Get-CaddyObservedState
      Write-SweepTrace -ChildScript $component -ChildPid $after.FirstListenerPid -Reused $true
      return (New-ResultRow $component 'ALREADY_LAUNCHING_PRESERVED' ("existing caddy/startup owner became ready on port 443 pid {0}; no duplicate launched" -f $after.FirstListenerPid))
    }
    $status = if ($NestedCall -or $StartupMutexBusy) { 'SKIPPED_NESTED' } else { 'CHECK_FAILED' }
    return (New-ResultRow $component $status ("port 443 did not become ready within ${CaddyReadyTimeoutSec}s; existing owner preserved and no duplicate launched"))
  }

  if (-not (Test-Path -LiteralPath $startup -PathType Leaf)) {
    return (New-ResultRow $component 'CHECK_FAILED' "startup script missing: $startup")
  }
  if ($DryRun) {
    return (New-ResultRow $component 'DRYRUN_WOULD_START' "would launch $startup -ProxyOnly once, then wait for port 443")
  }
  try {
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $p = Start-Detached $shell @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File',$startup,'-ProxyOnly') 'caddy-startup'
    $ready = Wait-ForCondition { Test-CaddyReady } $CaddyReadyTimeoutSec 500
    if ($ready) {
      $after = Get-CaddyObservedState
      return (New-ResultRow $component 'AUTOSTART_LAUNCHED' ("startup -ProxyOnly launcher pid {0}; port 443 ready pid {1}" -f $p.Id, $after.FirstListenerPid))
    }
    return (New-ResultRow $component 'CHECK_FAILED' ("startup launcher pid {0} did not make port 443 ready within ${CaddyReadyTimeoutSec}s; inspect {1}" -f $p.Id, $LogDir))
  } catch {
    return (New-ResultRow $component 'CHECK_FAILED' ("launch failed: {0}" -f $_.Exception.Message))
  }
}

function Invoke-SpringCheck {
  $component = 'RAG-Backend-18180'
  if (Test-SpringReady) {
    $ln = @(Get-Listeners 18180)
    Write-SweepTrace -ChildScript $component -ChildPid ([int]$ln[0].OwningProcess) -Reused $true
    return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' ("port 18180 LISTEN pid {0}; /chat HTTP 200; left untouched" -f $ln[0].OwningProcess))
  }

  $launcherBusy = Test-RagLauncherActive
  $listenerCount = @(Get-NetTCPConnection -State Listen -LocalPort 18180 -ErrorAction SilentlyContinue).Count
  if ($listenerCount -gt 0) {
    if ($DryRun) {
      return (New-ResultRow $component 'ALREADY_LAUNCHING_PRESERVED' 'port 18180 is listening but /chat is not HTTP 200 yet; existing service would be preserved')
    }
    $ready = Wait-ForCondition { Test-SpringReady } 60 1000
    if ($ready) {
      $ln = @(Get-Listeners 18180)
      return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' ("port 18180 pid {0} became /chat HTTP 200; no restart or duplicate" -f $ln[0].OwningProcess))
    }
    return (New-ResultRow $component 'CHECK_FAILED' 'port 18180 is listening but /chat did not become HTTP 200; existing process left untouched')
  }

  if ($launcherBusy -or $StartupMutexBusy -or $NestedCall) {
    if ($DryRun) {
      return (New-ResultRow $component 'ALREADY_LAUNCHING_PRESERVED' ("port 18180 down but startup/launcher owner exists (launcherBusy={0}, startupMutexBusy={1}); no duplicate would be launched" -f $launcherBusy, $StartupMutexBusy))
    }
    $ready = Wait-ForCondition { Test-SpringReady } $SpringReadyTimeoutSec 1000
    if ($ready) {
      $ln = @(Get-Listeners 18180)
      Write-SweepTrace -ChildScript 'start_rag_stack.ps1' -Reused $true
      return (New-ResultRow $component 'ALREADY_LAUNCHING_PRESERVED' ("existing launcher produced /chat HTTP 200 on pid {0}; no duplicate launched" -f $ln[0].OwningProcess))
    }
    $status = if ($NestedCall -or $StartupMutexBusy) { 'SKIPPED_NESTED' } else { 'CHECK_FAILED' }
    return (New-ResultRow $component $status ("port 18180 did not become ready within ${SpringReadyTimeoutSec}s; existing launcher preserved"))
  }

  $runner = Join-Path $Root 'scripts\start_rag_stack.ps1'
  if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) {
    return (New-ResultRow $component 'CHECK_FAILED' "launcher missing: $runner")
  }
  if ($DryRun) {
    return (New-ResultRow $component 'DRYRUN_WOULD_START' "would launch start_rag_stack.ps1 -ManagedMain -Headless once, then wait for /chat HTTP 200")
  }
  try {
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $p = Start-Detached $shell @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File',$runner,'-ManagedMain','-Headless') 'rag-backend'
    $ready = Wait-ForCondition { Test-SpringReady } $SpringReadyTimeoutSec 1000
    if ($ready) {
      $ln = @(Get-Listeners 18180)
      return (New-ResultRow $component 'AUTOSTART_LAUNCHED' ("start_rag_stack.ps1 launcher pid {0}; /chat HTTP 200 on pid {1}" -f $p.Id, $ln[0].OwningProcess))
    }
    return (New-ResultRow $component 'CHECK_FAILED' ("launcher pid {0} did not make /chat ready within ${SpringReadyTimeoutSec}s" -f $p.Id))
  } catch {
    return (New-ResultRow $component 'CHECK_FAILED' ("launch failed: {0}" -f $_.Exception.Message))
  }
}

function Invoke-OllamaCheck {
  $component = 'Ollama-Embed-11435'
  if (Test-OllamaReady) {
    $owner = Get-OllamaListenerOwner
    Write-SweepTrace -ChildScript $component -ChildPid ([int]$owner.ProcessId) -Reused $true
    return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' ("port 11435 LISTEN pid {0}; /api/tags HTTP 200; left untouched" -f $owner.ProcessId))
  }

  $owner = Get-OllamaListenerOwner
  if ($null -ne $owner) {
    if ([string]$owner.Name -inotmatch '^ollama(?:\.exe)?$') {
      return (New-ResultRow $component 'CHECK_FAILED' ("port 11435 is owned by non-ollama process {0} pid {1}; no process killed or replaced" -f $owner.Name, $owner.ProcessId))
    }
    if ($DryRun) {
      return (New-ResultRow $component 'ALREADY_LAUNCHING_PRESERVED' ("ollama.exe pid {0} owns port 11435 but /api/tags is not ready; existing process would be preserved" -f $owner.ProcessId))
    }
    $ready = Wait-ForCondition { Test-OllamaReady } 60 1000
    if ($ready) {
      return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' ("existing ollama.exe pid {0} became /api/tags HTTP 200; no duplicate" -f $owner.ProcessId))
    }
    return (New-ResultRow $component 'CHECK_FAILED' ("existing ollama.exe pid {0} did not become ready; left untouched" -f $owner.ProcessId))
  }

  $recoveryActive = Test-OllamaRecoveryActive
  if ($recoveryActive) {
    if ($DryRun) {
      return (New-ResultRow $component 'ALREADY_LAUNCHING_PRESERVED' 'port 11435 down but unified Ollama recovery owner/lock is active; no duplicate would be launched')
    }
    $ready = Wait-ForCondition { Test-OllamaReady } $OllamaReadyTimeoutSec 1000
    if ($ready) {
      $afterOwner = Get-OllamaListenerOwner
      Write-SweepTrace -ChildScript 'post_boot_ollama_wrapper.ps1' -Reused $true
      return (New-ResultRow $component 'ALREADY_LAUNCHING_PRESERVED' ("existing Ollama recovery produced /api/tags HTTP 200 on pid {0}; no duplicate launched" -f $afterOwner.ProcessId))
    }
    return (New-ResultRow $component 'CHECK_FAILED' ("port 11435 did not become ready within ${OllamaReadyTimeoutSec}s; existing recovery owner preserved"))
  }

  $ollamaWrapper = Join-Path $Root 'scripts\post_boot_ollama_wrapper.ps1'
  if (-not (Test-Path -LiteralPath $ollamaWrapper -PathType Leaf)) {
    return (New-ResultRow $component 'CHECK_FAILED' "wrapper missing: $ollamaWrapper")
  }
  if ($DryRun) {
    return (New-ResultRow $component 'DRYRUN_WOULD_START' 'would launch post_boot_ollama_wrapper.ps1 -Run -Port 11435 once, then wait for /api/tags HTTP 200')
  }
  try {
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $p = Start-Detached $shell @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File',$ollamaWrapper,'-Run','-Port','11435') 'ollama-embed-11435'
    $ready = Wait-ForCondition { Test-OllamaReady } $OllamaReadyTimeoutSec 1000
    if ($ready) {
      $afterOwner = Get-OllamaListenerOwner
      return (New-ResultRow $component 'AUTOSTART_LAUNCHED' ("post_boot_ollama_wrapper.ps1 launcher pid {0}; /api/tags HTTP 200 on pid {1}" -f $p.Id, $afterOwner.ProcessId))
    }
    return (New-ResultRow $component 'CHECK_FAILED' ("Ollama wrapper pid {0} did not make port 11435 ready within ${OllamaReadyTimeoutSec}s" -f $p.Id))
  } catch {
    return (New-ResultRow $component 'CHECK_FAILED' ("launch failed: {0}" -f $_.Exception.Message))
  }
}

function Invoke-MemSyncCheck {
  $component = 'MemSync'
  $obs = Get-MemSyncObservation
  if ($obs.Ready) {
    return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' ("GrokDotMemSync {0}; heartbeat age {1}s <= ${MemSyncMaxHeartbeatAgeSec}s; LastTaskResult=0" -f $obs.Task.State, $obs.HeartbeatAgeSec))
  }

  $msPy = Join-Path $Root 'scripts\memsync.py'
  if (-not (Test-Path -LiteralPath $msPy -PathType Leaf)) {
    return (New-ResultRow $component 'CHECK_FAILED' "memsync.py missing: $msPy")
  }
  if (-not $obs.Task.Exists) {
    return (New-ResultRow $component 'CHECK_FAILED' 'scheduled task GrokDotMemSync missing; automatic recreation is not owned by this sweep')
  }

  if ($obs.Task.State -eq 'Running' -and -not $DryRun) {
    $becameReady = Wait-ForCondition { (Get-MemSyncObservation).Ready } $ServiceTaskReadyTimeoutSec 1000
    if ($becameReady) {
      return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' 'running GrokDotMemSync task completed with fresh heartbeat and LastTaskResult=0')
    }
  }

  $reasonText = ($obs.Reasons -join ', ')
  if ($DryRun) {
    return (New-ResultRow $component 'DRYRUN_WOULD_REPAIR' ("would enable/start GrokDotMemSync once and wait for heartbeat age <= ${MemSyncMaxHeartbeatAgeSec}s plus LastTaskResult=0; current: $reasonText"))
  }

  try {
    if (-not $obs.Task.Enabled) {
      Enable-ScheduledTask -TaskName 'GrokDotMemSync' -ErrorAction Stop | Out-Null
    }
    $nowObs = Get-MemSyncObservation
    if ($nowObs.Task.State -ne 'Running') {
      Start-ScheduledTask -TaskName 'GrokDotMemSync' -ErrorAction Stop
    }
    $ready = Wait-ForCondition { (Get-MemSyncObservation).Ready } $ServiceTaskReadyTimeoutSec 1000
    if ($ready) {
      $after = Get-MemSyncObservation
      return (New-ResultRow $component 'REPAIRED' ("GrokDotMemSync recovered; heartbeat age {0}s; LastTaskResult=0" -f $after.HeartbeatAgeSec))
    }
    $after = Get-MemSyncObservation
    return (New-ResultRow $component 'CHECK_FAILED' ("GrokDotMemSync still unhealthy after one scheduler recovery; " + (($after.Reasons) -join ', ')))
  } catch {
    return (New-ResultRow $component 'CHECK_FAILED' ("task recovery failed: {0}; current: {1}" -f $_.Exception.Message, $reasonText))
  }
}

function Invoke-LiveStateCheck {
  $component = 'LiveState'
  $lsPs1 = Join-Path $Tools 'live-state\Get-LiveState.ps1'
  $obs = Get-LiveStateObservation
  if ($obs.Ready) {
    return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' ("LIVE_STATE.md age {0}s <= ${LiveStateMaxAgeSec}s and mtime is after LastBootUpTime" -f $obs.AgeSec))
  }
  if (-not (Test-Path -LiteralPath $lsPs1 -PathType Leaf)) {
    return (New-ResultRow $component 'CHECK_FAILED' "Get-LiveState.ps1 missing: $lsPs1")
  }
  $reasonText = ($obs.Reasons -join ', ')
  if ($DryRun) {
    return (New-ResultRow $component 'DRYRUN_WOULD_REPAIR' "would run Get-LiveState.ps1 once and require mtime >= LastBootUpTime plus age <= ${LiveStateMaxAgeSec}s; current: $reasonText")
  }
  $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  & $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File $lsPs1 2>&1 | Out-Null
  $after = Get-LiveStateObservation
  if ($after.Ready) {
    return (New-ResultRow $component 'REFRESHED' ("LIVE_STATE.md regenerated; age {0}s; mtime after LastBootUpTime" -f $after.AgeSec))
  }
  return (New-ResultRow $component 'CHECK_FAILED' ("Get-LiveState.ps1 ran but LIVE_STATE.md is still stale/missing: " + (($after.Reasons) -join ', ')))
}

function Invoke-DevinDispatchWatchCheck {
  $component = 'DevinDispatchWatch'
  $obs = Get-DevinDispatchWatchObservation
  if ($obs.Ready) {
    $detail = "watchProc={0}; task {1}; LastTaskResult={2}" -f $obs.WatchProcessCount, $obs.Task.State, $(if ($null -eq $obs.Task.LastTaskResult) { 'unknown' } else { [string]$obs.Task.LastTaskResult })
    return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' ($detail + '; existing watch owner preserved'))
  }
  if (-not $obs.ScriptExists) {
    return (New-ResultRow $component 'CHECK_FAILED' "devin_dispatch.ps1 missing: $($obs.ScriptPath)")
  }
  if ($DryRun) {
    if ($obs.Task.Exists) {
      return (New-ResultRow $component 'DRYRUN_WOULD_REPAIR' ("would enable/start DevinDispatchWatch once; state={0}; LastTaskResult={1}; watchProc={2}" -f $obs.Task.State, $obs.Task.LastTaskResult, $obs.WatchProcessCount))
    }
    return (New-ResultRow $component 'DRYRUN_WOULD_START' 'DevinDispatchWatch task missing; would launch devin_dispatch.ps1 -Watch -MaxRuns 1 once as a bounded fallback')
  }

  try {
    if ($obs.Task.Exists) {
      if (-not $obs.Task.Enabled) { Enable-ScheduledTask -TaskName 'DevinDispatchWatch' -ErrorAction Stop | Out-Null }
      $current = Get-DevinDispatchWatchObservation
      if ($current.Task.State -ne 'Running' -and $current.WatchProcessCount -eq 0) {
        Start-ScheduledTask -TaskName 'DevinDispatchWatch' -ErrorAction Stop
      }
      $ready = Wait-ForCondition { (Get-DevinDispatchWatchObservation).Ready } $ServiceTaskReadyTimeoutSec 1000
      if ($ready) {
        return (New-ResultRow $component 'REPAIRED' 'DevinDispatchWatch scheduler/watch ownership recovered without a duplicate process')
      }
      $after = Get-DevinDispatchWatchObservation
      return (New-ResultRow $component 'CHECK_FAILED' ("DevinDispatchWatch still unhealthy; state={0}; LastTaskResult={1}; watchProc={2}" -f $after.Task.State, $after.Task.LastTaskResult, $after.WatchProcessCount))
    }

    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $p = Start-Detached $shell @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File',$obs.ScriptPath,'-Watch','-MaxRuns','1') 'devin-watch'
    Start-Sleep -Seconds 2
    $after = Get-DevinDispatchWatchObservation
    if ($after.WatchProcessCount -gt 0) {
      return (New-ResultRow $component 'AUTOSTART_LAUNCHED' ("manual -Watch sweep launched pid {0}; scheduled task missing" -f $p.Id))
    }
    return (New-ResultRow $component 'AUTOSTART_LAUNCHED' ("manual bounded -Watch launched pid {0}; process may have completed before the probe" -f $p.Id))
  } catch {
    return (New-ResultRow $component 'CHECK_FAILED' ("watch recovery failed: {0}" -f $_.Exception.Message))
  }
}

function Invoke-DevinSubTickCheck {
  $component = 'DevinSubTick'
  $obs = Get-DevinSubTickObservation
  if ($obs.Ready) {
    $detail = "tickLoopProc={0}; ensureProc={1}; task {2}" -f $obs.TickProcessCount, $obs.EnsureProcessCount, $obs.Task.State
    if ($obs.TickProcessCount -gt 1) { $detail += '; pre-existing duplicate tick loops observed but left untouched' }
    return (New-ResultRow $component 'ALREADY_RUNNING_PRESERVED' ($detail + '; no new tick process launched'))
  }
  if (-not $obs.ScriptExists) {
    return (New-ResultRow $component 'CHECK_FAILED' "devin_sub.py missing: $($obs.ScriptPath)")
  }
  if ($DryRun) {
    if ($obs.Task.Exists) {
      return (New-ResultRow $component 'DRYRUN_WOULD_REPAIR' ("would enable/start DevinSubTick once and wait for a live tick-loop; task state={0}; tickLoopProc={1}" -f $obs.Task.State, $obs.TickProcessCount))
    }
    return (New-ResultRow $component 'DRYRUN_WOULD_START' 'DevinSubTick task missing; would launch one devin_sub.py tick-loop fallback process')
  }

  try {
    if ($obs.Task.Exists) {
      if (-not $obs.Task.Enabled) { Enable-ScheduledTask -TaskName 'DevinSubTick' -ErrorAction Stop | Out-Null }
      $current = Get-DevinSubTickObservation
      if ($current.Task.State -ne 'Running' -and $current.TickProcessCount -eq 0 -and $current.EnsureProcessCount -eq 0) {
        Start-ScheduledTask -TaskName 'DevinSubTick' -ErrorAction Stop
      }
      $ready = Wait-ForCondition { (Get-DevinSubTickObservation).Ready } $ServiceTaskReadyTimeoutSec 1000
      if ($ready) {
        $after = Get-DevinSubTickObservation
        return (New-ResultRow $component 'REPAIRED' ("DevinSubTick recovered; tickLoopProc={0}; ensureProc={1}" -f $after.TickProcessCount, $after.EnsureProcessCount))
      }
      $after = Get-DevinSubTickObservation
      return (New-ResultRow $component 'CHECK_FAILED' ("DevinSubTick did not produce a live tick-loop; state={0}; LastTaskResult={1}" -f $after.Task.State, $after.Task.LastTaskResult))
    }

    $pythonw = Get-Command 'pythonw.exe' -ErrorAction SilentlyContinue
    if (-not $pythonw) { $pythonw = Get-Command 'pythonw' -ErrorAction SilentlyContinue }
    if (-not $pythonw) {
      return (New-ResultRow $component 'CHECK_FAILED' 'DevinSubTick task missing and pythonw is unavailable for fallback launch')
    }
    $subRoot = Split-Path -Parent $obs.ScriptPath
    $p = Start-Detached $pythonw.Source @('-B',$obs.ScriptPath,'tick-loop') 'devin-sub-tick' $subRoot
    Start-Sleep -Seconds 2
    $after = Get-DevinSubTickObservation
    if ($after.TickProcessCount -gt 0) {
      return (New-ResultRow $component 'AUTOSTART_LAUNCHED' ("devin_sub.py tick-loop fallback launched pid {0}" -f $p.Id))
    }
    return (New-ResultRow $component 'CHECK_FAILED' ("fallback tick-loop pid {0} exited or did not register within 2s" -f $p.Id))
  } catch {
    return (New-ResultRow $component 'CHECK_FAILED' ("DevinSubTick recovery failed: {0}" -f $_.Exception.Message))
  }
}

Log-Msg 'INFO' '=== Demo-1 Core Services Health & Autostart Sweep ==='
if ($OnlySet.Count -gt 0) {
  Log-Msg 'INFO' ("Component filter: " + (($ComponentOrder | Where-Object { $OnlySet.ContainsKey($_) }) -join ', '))
}

$sweepMutex = New-Object System.Threading.Mutex($false, 'Local\AWX-Demo1-Autostart-Sweep-v2')
$sweepOwned = $false
$code = 0
try {
  try { $sweepOwned = $sweepMutex.WaitOne(10000) }
  catch [System.Threading.AbandonedMutexException] { $sweepOwned = $true }
  catch { $sweepOwned = $false }
  if (-not $sweepOwned) {
    Add-Result 'Sweep' 'SKIPPED_CONCURRENT' 'another check_and_autostart_services.ps1 sweep is active; no duplicate launcher decisions made'
    Write-Output 'SWEEP_RESULT: SKIPPED_CONCURRENT'
    $code = 0
  } else {
    foreach ($componentName in $ComponentOrder) {
      if (-not (Test-ComponentSelected $componentName)) { continue }
      $row = $null
      switch ($componentName) {
        'Caddy' { $row = Invoke-CaddyCheck }
        'Spring' { $row = Invoke-SpringCheck }
        'Ollama' { $row = Invoke-OllamaCheck }
        'MemSync' { $row = Invoke-MemSyncCheck }
        'LiveState' { $row = Invoke-LiveStateCheck }
        'DevinDispatchWatch' { $row = Invoke-DevinDispatchWatchCheck }
        'DevinSubTick' { $row = Invoke-DevinSubTickCheck }
      }
      Add-ResultRow $row
    }

    # Summary
    $preserved = @($results | Where-Object { $_.Status -in @('ALREADY_RUNNING_PRESERVED','ALREADY_LAUNCHING_PRESERVED') }).Count
    $recovered = @($results | Where-Object { $_.Status -in @('AUTOSTART_LAUNCHED','REPAIRED','REFRESHED') }).Count
    $skipped   = @($results | Where-Object { $_.Status -in @('SKIPPED_NESTED','SKIPPED_CONCURRENT') }).Count
    $dryRows   = @($results | Where-Object { $_.Status -in @('DRYRUN_WOULD_START','DRYRUN_WOULD_REPAIR') }).Count
    $failed    = @($results | Where-Object { $_.Status -eq 'CHECK_FAILED' }).Count

    $verdict = if ($failed -gt 0) { 'FAILURES_PRESENT' }
               elseif ($DryRun -and $dryRows -gt 0) { 'DRYRUN_WOULD_RECOVER' }
               elseif ($recovered -gt 0) { 'RECOVERY_LAUNCHED' }
               else { 'ALL_PRESERVED' }
    Log-Msg 'INFO' ("Summary: {0} preserved, {1} recovered/launched, {2} skipped-nested/concurrent, {3} dryrun-recoverable, {4} failed" -f $preserved, $recovered, $skipped, $dryRows, $failed)
    Write-Output "SWEEP_RESULT: $verdict"
    if ($failed -gt 0) {
      $failedNames = @($results | Where-Object { $_.Status -eq 'CHECK_FAILED' } | ForEach-Object { $_.Component }) -join ', '
      Send-SweepFailureAlert "Demo-1 autostart sweep failed: $failedNames"
    }
    Log-Msg 'INFO' '=== Sweep Complete ==='
    $code = if ($failed -gt 0) { 1 } else { 0 }
  }
} finally {
  if ($sweepOwned) { try { $sweepMutex.ReleaseMutex() } catch { } }
  $sweepMutex.Dispose()
}

try { $results | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $LogDir 'last-sweep.json') -Encoding UTF8 } catch {}

if ($NestedCall) { return } else { exit $code }
