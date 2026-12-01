<#
.SYNOPSIS
  Check and autostart Demo-1 essential services after reboot.
  Rule: "If it is running, leave it alone. If it is stopped, start it."
.DESCRIPTION
  Components covered (order of check):
    1. Caddy HTTPS reverse proxy      (port 443)
    2. Spring Boot RAG backend        (port 18180)
    3. Ollama local LLM               (port 11434)
    4. MemSync shared memory          (GrokDotMemSync task + tick probe)
    5. Live-State snapshot            (Get-LiveState.ps1 freshness)
    6. Devin dispatcher watch         (DevinDispatchWatch/-Watch process)

  Never kills a running process. Down components are started fully detached.
  Nested-sweep guard: while the at-logon startup script
  (Local\AWX-Demo1-Logon-Startup mutex) owns the boot flow, port autostart
  is delegated to it and this script only reports (SKIPPED_NESTED).
.PARAMETER Quiet
  Only print non-INFO status lines.
.PARAMETER DryRun
  Report what would be started without launching anything.
.OUTPUTS
  Lines tagged ALREADY_RUNNING_PRESERVED / AUTOSTART_LAUNCHED / REFRESHED /
  REPAIRED / SKIPPED_NESTED / CHECK_FAILED + SWEEP_RESULT summary.
  Machine-readable copy: var\autostart-sweep\last-sweep.json
#>
param(
  [switch]$Quiet,
  [switch]$DryRun,
  [switch]$Headless
)

$ErrorActionPreference = 'Continue'
$Root  = 'C:\AbandonWare\demo-1\demo-1\src'
$Tools = 'C:\Users\nninn\grokbot-tools'
$LogDir = Join-Path $Root 'var\autostart-sweep'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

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
function Add-Result([string]$Name, [string]$Status, [string]$Detail) {
  [void]$results.Add([pscustomobject]@{Component=$Name; Status=$Status; Detail=$Detail})
  Log-Msg $Status ("{0}: {1}" -f $Name, $Detail)
}
function Get-Listeners([int]$Port) {
  # leading comma preserves the array: a bare 'return @(...)' unrolls it, and a
  # single CIM instance has no .Count ($null -gt 0 -> false -> false 'down').
  return ,@(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}
function Start-Detached([string]$FilePath, [string[]]$Arguments, [string]$Tag) {
  $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
  $out = Join-Path $LogDir "$stamp.$Tag.out.log"
  $err = Join-Path $LogDir "$stamp.$Tag.err.log"
  $sp = @{ FilePath=$FilePath; WorkingDirectory=$Root; WindowStyle='Hidden';
           RedirectStandardOutput=$out; RedirectStandardError=$err; PassThru=$true }
  if ($Arguments -and $Arguments.Count -gt 0) { $sp['ArgumentList'] = $Arguments }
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

# Nested-sweep detection: the at-logon startup script invokes us via & (same
# process/thread), where Mutex.WaitOne(0) always succeeds on the owning thread
# -- so the real signal is our own call stack containing the startup script.
# The mutex check still covers the cross-process case (we run while a separate
# startup instance holds it): launching it again is harmless (it self-SKIPs)
# but SKIPPED_NESTED reports the delegation more honestly.
$startupLeaf = 'Start-Demo1ExistingService.ps1'
$Nested = $false
try {
  foreach ($f in (Get-PSCallStack -ErrorAction SilentlyContinue)) {
    if ($f.ScriptName -and $f.ScriptName.IndexOf($startupLeaf, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $Nested = $true; break }
  }
} catch {}
if (-not $Nested) {
  $mutex = New-Object System.Threading.Mutex($false, 'Local\AWX-Demo1-Logon-Startup')
  $got = $false
  try { $got = $mutex.WaitOne(0) }
  catch [System.Threading.AbandonedMutexException] { $got = $true }
  catch { $got = $true }
  if ($got) { try { $mutex.ReleaseMutex() } catch {} } else { $Nested = $true }
  $mutex.Dispose()
}

Log-Msg 'INFO' '=== Demo-1 Core Services Health & Autostart Sweep ==='

# 1. Caddy HTTPS reverse proxy (port 443)
$ln = Get-Listeners 443
if ($ln.Count -gt 0) {
  Add-Result 'Caddy-HTTPS-443' 'ALREADY_RUNNING_PRESERVED' ("port 443 LISTEN pid {0}; left untouched" -f $ln[0].OwningProcess)
  Write-SweepTrace -ChildScript 'Caddy-HTTPS-443' -ChildPid ([int]$ln[0].OwningProcess) -Reused $true
} elseif ($Nested) {
  Add-Result 'Caddy-HTTPS-443' 'SKIPPED_NESTED' 'port 443 down; autostart owned by parent startup script'
} else {
  $startup = Join-Path $env:LOCALAPPDATA 'AbandonWareAI\startup\Start-Demo1ExistingService.ps1'
  if (-not (Test-Path $startup)) {
    Add-Result 'Caddy-HTTPS-443' 'CHECK_FAILED' "startup script missing: $startup"
  } elseif ($DryRun) {
    Add-Result 'Caddy-HTTPS-443' 'DRYRUN_WOULD_START' "would launch $startup (mutex-protected, idempotent)"
  } else {
    try {
      $p = Start-Detached 'powershell.exe' @('-NoProfile','-ExecutionPolicy','Bypass','-File',$startup) 'caddy-startup'
      Add-Result 'Caddy-HTTPS-443' 'AUTOSTART_LAUNCHED' ("startup script launched pid {0}; logs in {1}" -f $p.Id, $LogDir)
    } catch { Add-Result 'Caddy-HTTPS-443' 'CHECK_FAILED' ("launch failed: {0}" -f $_.Exception.Message) }
  }
}

# 2. Spring Boot RAG backend (port 18180)
$ln = Get-Listeners 18180
if ($ln.Count -gt 0) {
  $http = 'n/a'
  try {
    $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:18180/chat' -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
    $http = [string]$resp.StatusCode
  } catch { $http = 'probe-failed' }
  Add-Result 'RAG-Backend-18180' 'ALREADY_RUNNING_PRESERVED' ("port 18180 LISTEN pid {0} http={1}; left untouched" -f $ln[0].OwningProcess, $http)
  Write-SweepTrace -ChildScript 'RAG-Backend-18180' -ChildPid ([int]$ln[0].OwningProcess) -Reused $true
} elseif ($Nested) {
  Add-Result 'RAG-Backend-18180' 'SKIPPED_NESTED' 'port 18180 down; autostart owned by parent startup script'
} else {
  $runner = Join-Path $Root 'scripts\start_rag_stack.ps1'
  # W16 singleton: a live start_rag_stack.ps1 wrapper already holds
  # Local\AWX-RAG-* and owns this boot - reuse it instead of spawning a second
  # launcher that would die on launcher-already-running.
  $launcherBusy = $false; $launcherPid = 0
  $ownerFile = Join-Path $Root 'var\rag-launcher\mutex-owner.json'
  try {
    if (Test-Path $ownerFile) {
      $meta = Get-Content -Raw -LiteralPath $ownerFile | ConvertFrom-Json
      $launcherPid = [int]$meta.launcherPid
      if ($launcherPid -gt 0) {
        $w = Get-CimInstance Win32_Process -Filter "ProcessId=$launcherPid" -ErrorAction SilentlyContinue
        $launcherBusy = ($null -ne $w -and ([string]$w.CommandLine).IndexOf('start_rag_stack.ps1', [StringComparison]::OrdinalIgnoreCase) -ge 0)
      }
    }
  } catch { $launcherBusy = $false }
  if (-not (Test-Path $runner)) {
    Add-Result 'RAG-Backend-18180' 'CHECK_FAILED' "launcher missing: $runner"
  } elseif ($DryRun) {
    Add-Result 'RAG-Backend-18180' 'DRYRUN_WOULD_START' "would launch start_rag_stack.ps1 -ManagedMain -Headless"
  } elseif ($launcherBusy) {
    Add-Result 'RAG-Backend-18180' 'ALREADY_LAUNCHING_PRESERVED' ("port 18180 down but launcher pid {0} holds the AWX-RAG mutex; reuse in-progress launch" -f $launcherPid)
    Write-SweepTrace -ChildScript 'start_rag_stack.ps1' -ChildPid $launcherPid -Reused $true -LogPath $ownerFile
  } else {
    try {
      $p = Start-Detached 'powershell.exe' @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',$runner,'-ManagedMain','-Headless') 'rag-backend'
      Add-Result 'RAG-Backend-18180' 'AUTOSTART_LAUNCHED' ("start_rag_stack.ps1 launched pid {0}; logs in {1}" -f $p.Id, $LogDir)
    } catch { Add-Result 'RAG-Backend-18180' 'CHECK_FAILED' ("launch failed: {0}" -f $_.Exception.Message) }
  }
}

# 3. Ollama local LLM (port 11434)
$ln = Get-Listeners 11434
if ($ln.Count -gt 0) {
  Add-Result 'Ollama-LLM-11434' 'ALREADY_RUNNING_PRESERVED' ("port 11434 LISTEN pid {0}; left untouched" -f $ln[0].OwningProcess)
  Write-SweepTrace -ChildScript 'Ollama-LLM-11434' -ChildPid ([int]$ln[0].OwningProcess) -Reused $true
} else {
  $ollamaApp = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama app.exe'
  $ollamaCli = Get-Command 'ollama' -ErrorAction SilentlyContinue
  if ($DryRun) {
    Add-Result 'Ollama-LLM-11434' 'DRYRUN_WOULD_START' 'would start Ollama tray app / ollama serve'
  } elseif (Test-Path $ollamaApp) {
    try {
      $p = Start-Detached $ollamaApp @() 'ollama'
      Add-Result 'Ollama-LLM-11434' 'AUTOSTART_LAUNCHED' ("ollama app launched pid {0}" -f $p.Id)
    } catch { Add-Result 'Ollama-LLM-11434' 'CHECK_FAILED' ("launch failed: {0}" -f $_.Exception.Message) }
  } elseif ($ollamaCli) {
    try {
      $p = Start-Detached $ollamaCli.Source @('serve') 'ollama-serve'
      Add-Result 'Ollama-LLM-11434' 'AUTOSTART_LAUNCHED' ("ollama serve launched pid {0}" -f $p.Id)
    } catch { Add-Result 'Ollama-LLM-11434' 'CHECK_FAILED' ("launch failed: {0}" -f $_.Exception.Message) }
  } else {
    Add-Result 'Ollama-LLM-11434' 'CHECK_FAILED' 'no Ollama app or CLI found on PATH'
  }
}

# 4. MemSync (GrokDotMemSync scheduled task + live tick probe)
$msTask = Get-ScheduledTask -TaskName 'GrokDotMemSync' -ErrorAction SilentlyContinue
$msPy = Join-Path $Root 'scripts\memsync.py'
$msTaskOk = ($msTask -and $msTask.State -ne 'Disabled')
if (-not $msTaskOk -and $msTask) {
  try { Enable-ScheduledTask -TaskName 'GrokDotMemSync' -ErrorAction Stop | Out-Null; $msTaskOk = $true } catch {}
}
$tickOk = $false; $tickNote = 'skipped'
if (Test-Path $msPy) {
  $py = Get-Command 'python' -ErrorAction SilentlyContinue
  if (-not $py) { $py = Get-Command 'pythonw' -ErrorAction SilentlyContinue }
  if ($DryRun) { $tickNote = 'dryrun' }
  elseif ($py) {
    & $py.Source -B $msPy tick --quiet 2>&1 | Out-Null
    $tickOk = ($LASTEXITCODE -eq 0); $tickNote = "exit $LASTEXITCODE"
  } else { $tickNote = 'no python on PATH' }
} else { $tickNote = "memsync.py missing: $msPy" }
if (($tickOk -or $DryRun) -and $msTaskOk) {
  Add-Result 'MemSync' 'ALREADY_RUNNING_PRESERVED' ("task GrokDotMemSync {0}; tick {1}" -f $msTask.State, $tickNote)
} elseif ($tickOk) {
  Add-Result 'MemSync' 'REPAIRED' "tick $tickNote but scheduled task not active"
} else {
  Add-Result 'MemSync' 'CHECK_FAILED' "tick probe: $tickNote; task active: $msTaskOk"
}

# 5. Live-State snapshot (Get-LiveState.ps1 freshness)
$lsPs1 = Join-Path $Tools 'live-state\Get-LiveState.ps1'
$lsMd  = Join-Path $Tools 'live-state\LIVE_STATE.md'
if (-not (Test-Path $lsPs1)) {
  Add-Result 'LiveState' 'CHECK_FAILED' "Get-LiveState.ps1 missing: $lsPs1"
} else {
  $ageH = if (Test-Path $lsMd) { [math]::Round(((Get-Date) - (Get-Item $lsMd).LastWriteTime).TotalHours, 2) } else { $null }
  if ($null -ne $ageH -and $ageH -lt 24) {
    Add-Result 'LiveState' 'ALREADY_RUNNING_PRESERVED' ("Get-LiveState.ps1 present; LIVE_STATE.md age {0}h" -f $ageH)
  } elseif ($DryRun) {
    Add-Result 'LiveState' 'DRYRUN_WOULD_START' "would refresh stale/missing LIVE_STATE.md (age: $ageH h)"
  } else {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $lsPs1 2>&1 | Out-Null
    if (Test-Path $lsMd) {
      Add-Result 'LiveState' 'REFRESHED' "LIVE_STATE.md regenerated by Get-LiveState.ps1"
    } else {
      Add-Result 'LiveState' 'CHECK_FAILED' 'Get-LiveState.ps1 ran but LIVE_STATE.md still absent'
    }
  }
}

# 6. Devin dispatcher watch (script + scheduled watch tasks + live -Watch process)
$disp = Join-Path $Tools 'devin-dispatch\devin_dispatch.ps1'
$watchProc = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -match 'powershell|pwsh' -and $_.CommandLine -and
                 $_.CommandLine.IndexOf('devin_dispatch.ps1', [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
                 $_.CommandLine.IndexOf('-Watch', [StringComparison]::OrdinalIgnoreCase) -ge 0 })
$taskStates = @{}
foreach ($tn in 'DevinDispatchWatch','DevinSubTick','GrokBot-Devin10-SOL3-AutoChain') {
  $t = Get-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue
  $taskStates[$tn] = if ($t) { [string]$t.State } else { 'MISSING' }
}
$watchActive = ($watchProc.Count -gt 0) -or ($taskStates['DevinDispatchWatch'] -in 'Ready','Running')
if (-not (Test-Path $disp)) {
  Add-Result 'DevinDispatcher' 'CHECK_FAILED' "devin_dispatch.ps1 missing: $disp"
} elseif ($watchActive) {
  $det = "devin_dispatch.ps1 present; watchProc={0}; DevinDispatchWatch={1}; DevinSubTick={2}; AutoChain={3}" -f `
         $watchProc.Count, $taskStates['DevinDispatchWatch'], $taskStates['DevinSubTick'], $taskStates['GrokBot-Devin10-SOL3-AutoChain']
  Add-Result 'DevinDispatcher' 'ALREADY_RUNNING_PRESERVED' $det
} else {
  try {
    if ($taskStates['DevinDispatchWatch'] -eq 'Disabled') {
      Enable-ScheduledTask -TaskName 'DevinDispatchWatch' -ErrorAction Stop | Out-Null
      Start-ScheduledTask -TaskName 'DevinDispatchWatch' -ErrorAction Stop
      Add-Result 'DevinDispatcher' 'REPAIRED' 'DevinDispatchWatch was Disabled; re-enabled and started'
    } elseif ($DryRun) {
      Add-Result 'DevinDispatcher' 'DRYRUN_WOULD_START' 'would run devin_dispatch.ps1 -Watch -MaxRuns 1'
    } else {
      $p = Start-Detached 'powershell.exe' @('-NoProfile','-ExecutionPolicy','Bypass','-File',$disp,'-Watch','-MaxRuns','1') 'devin-watch'
      Add-Result 'DevinDispatcher' 'AUTOSTART_LAUNCHED' ("manual -Watch sweep launched pid {0} (task {1})" -f $p.Id, $taskStates['DevinDispatchWatch'])
    }
  } catch { Add-Result 'DevinDispatcher' 'CHECK_FAILED' ("watch recovery failed: {0}" -f $_.Exception.Message) }
}

# Summary
$preserved = @($results | Where-Object { $_.Status -eq 'ALREADY_RUNNING_PRESERVED' }).Count
$recovered = @($results | Where-Object { $_.Status -in @('AUTOSTART_LAUNCHED','REPAIRED','REFRESHED') }).Count
$skipped   = @($results | Where-Object { $_.Status -eq 'SKIPPED_NESTED' }).Count
$failed    = @($results | Where-Object { $_.Status -eq 'CHECK_FAILED' }).Count

$verdict = if ($failed -gt 0) { 'FAILURES_PRESENT' }
           elseif ($recovered -gt 0) { 'RECOVERY_LAUNCHED' }
           else { 'ALL_PRESERVED' }
Log-Msg 'INFO' ("Summary: {0} preserved, {1} recovered/launched, {2} skipped-nested, {3} failed" -f $preserved, $recovered, $skipped, $failed)
Write-Output "SWEEP_RESULT: $verdict"
if ($failed -gt 0) {
  $failedNames = @($results | Where-Object { $_.Status -eq 'CHECK_FAILED' } | ForEach-Object { $_.Component }) -join ', '
  Send-SweepFailureAlert "Demo-1 autostart sweep failed: $failedNames"
}
Log-Msg 'INFO' '=== Sweep Complete ==='

try { $results | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $LogDir 'last-sweep.json') -Encoding UTF8 } catch {}

$code = if ($failed -gt 0) { 1 } else { 0 }
if ($Nested) { return } else { exit $code }
