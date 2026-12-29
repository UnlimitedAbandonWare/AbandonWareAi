# Rule Breaker GPU-pinned Ollama instances
param(
  [Parameter(Mandatory=$true)][ValidateSet('positive','neutral')][string]$Role,
  [ValidateSet(8192,16384,32768)][int]$CtxStage,
  [switch]$DryRun,
  [ValidateSet(8192,16384,32768)][int]$PositiveCtxStage = 8192,
  [ValidateSet(8192,16384,32768)][int]$NeutralCtxStage = 8192
)
$ErrorActionPreference = 'Stop'
$cfg = @{
  positive = @{ Uuid='GPU-3d34d77c-1173-6bc7-a96d-c2d9b7c4e670'; Port=11437; Ctx=8192; BudgetMiB=9500; Overhead=2923429888 }
  neutral  = @{ Uuid='GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586'; Port=11438; Ctx=8192; BudgetMiB=18000; Overhead=6895435776 }
}[$Role]
if (!$PSBoundParameters.ContainsKey('CtxStage')) {
  if ($Role -eq 'positive' -and $PSBoundParameters.ContainsKey('PositiveCtxStage')) { $CtxStage = $PositiveCtxStage }
  elseif ($Role -eq 'neutral' -and $PSBoundParameters.ContainsKey('NeutralCtxStage')) { $CtxStage = $NeutralCtxStage }
  else { $CtxStage = $cfg.Ctx }
}
if ($DryRun) {
  "dry-run role=$Role port=$($cfg.Port) gpu=$($cfg.Uuid) num_ctx=$CtxStage budgetMiB=$($cfg.BudgetMiB) overhead=$($cfg.Overhead) kv=q8_0 flash=1 parallel=1 maxLoaded=1 vulkan=0 vkVisible=-1"
  exit 0
}

function Test-Listening([int]$Port) {
  $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
  return [bool]($listeners | Where-Object { $_.Port -eq $Port } | Select-Object -First 1)
}

function Get-OllamaListener([int]$Port) {
  if (!(Test-Listening $Port)) { return $null }
  $owners = @(Get-NetTCPConnection -State Listen | Where-Object LocalPort -eq $Port |
    Select-Object -ExpandProperty OwningProcess -Unique)
  if ($owners.Count -ne 1 -or $owners[0] -le 0) {
    throw "Cannot verify a unique listener owner on port $Port"
  }
  $owner = Get-CimInstance Win32_Process -Filter "ProcessId = $($owners[0])"
  if ($null -eq $owner -or $owner.Name -ne 'ollama.exe' -or
      $owner.CommandLine -notmatch '^\s*(?:"[^"]+"|.+?)\s+serve\s*$') {
    throw "Port $Port is held by PID $($owners[0]) without a verified ollama.exe serve command"
  }
  return [int]$owners[0]
}

function Assert-OllamaReady([int]$Port) {
  $ps = Invoke-RestMethod "http://127.0.0.1:$Port/api/ps" -TimeoutSec 2 -MaximumRedirection 0
  if ($null -eq $ps -or $null -ne $ps.PSObject.Properties['error'] -or $ps.models -isnot [array]) {
    throw "Ollama /api/ps readiness response on port $Port is invalid"
  }
}

function Assert-LaunchHeadroom {
  if (Test-Listening 11434) {
    $other = Invoke-RestMethod 'http://127.0.0.1:11434/api/ps' -TimeoutSec 3 -MaximumRedirection 0
    if ($null -eq $other -or $null -ne $other.PSObject.Properties['error'] -or $other.models -isnot [array]) {
      throw 'Competing Ollama residency could not be verified'
    }
    $resident = @($other.models | Where-Object { $null -eq $_.size_vram -or $_.size_vram -gt 0 })
    if ($resident.Count -gt 0) {
      $rawUsage = nvidia-smi "--id=$($cfg.Uuid)" '--query-gpu=memory.used' '--format=csv,noheader,nounits'
      $usedMiB = 0
      if ($LASTEXITCODE -ne 0 -or ![int]::TryParse([string]$rawUsage, [ref]$usedMiB) -or $usedMiB -lt 0) {
        throw 'Target GPU headroom could not be verified while port 11434 has resident models'
      }
      if ($usedMiB -ge $cfg.BudgetMiB) { throw 'Target GPU is at its VRAM budget while port 11434 has resident models' }
      "port 11434 gpu-resident count=$($resident.Count) targetUsedMiB=$usedMiB"
    }
  }

  $memory = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
  if ($null -eq $memory -or $null -eq $memory.CommitLimit -or $null -eq $memory.CommittedBytes) {
    throw 'Windows commit headroom could not be verified'
  }
  $commitFree = [decimal]$memory.CommitLimit - [decimal]$memory.CommittedBytes
  if ($commitFree -lt 6144MB) { throw 'Windows commit headroom below 6144 MiB' }
  if ($null -eq $memory.AvailableMBytes -or $memory.AvailableMBytes -lt 3072) {
    throw 'Free physical RAM below 3072 MiB or unavailable'
  }
}

function Start-PinnedOllama([string]$Log, [string]$LaunchFile) {
  $ollama = 'ollama.exe'
  if (([Environment]::GetEnvironmentVariable('Path', 'User') -split ';') -contains 'E:\Ollama\program') {
    $ollama = 'E:\Ollama\program\ollama.exe'
    if (-not (Test-Path -LiteralPath 'E:\models\blobs' -PathType Container) -or
        -not (Test-Path -LiteralPath 'E:\models\manifests' -PathType Container)) { throw 'ollama-model-store-missing' }
    $env:OLLAMA_MODELS = 'E:\models'
  }
  $env:CUDA_VISIBLE_DEVICES = $cfg.Uuid
  $env:OLLAMA_HOST = "127.0.0.1:$($cfg.Port)"
  $env:OLLAMA_FLASH_ATTENTION = '1'
  $env:OLLAMA_VULKAN = '0'
  $env:GGML_VK_VISIBLE_DEVICES = '-1'
  $env:OLLAMA_KV_CACHE_TYPE = 'q8_0'
  $env:OLLAMA_NUM_PARALLEL = '1'
  $env:OLLAMA_MAX_LOADED_MODELS = '1'
  $env:OLLAMA_CONTEXT_LENGTH = "$CtxStage"
  $env:OLLAMA_KEEP_ALIVE = '10m'
  $env:OLLAMA_GPU_OVERHEAD = "$($cfg.Overhead)"
  $env:OLLAMA_MAX_QUEUE = '16'
  $server = Start-Process -PassThru -WindowStyle Hidden -FilePath $ollama -ArgumentList 'serve' -RedirectStandardError $Log -RedirectStandardOutput "$Log.out"
  if ($server.HasExited) { throw "Ollama exited before readiness on $($cfg.Port)" }
  # Keep the launch identity if the child is still starting when this invocation times out.
  [IO.File]::WriteAllText($LaunchFile, "$($server.Id) $($server.StartTime.ToUniversalTime().Ticks)")
  return $server
}

function Wait-OllamaReady($Server, [int]$Port) {
  $deadline = [DateTime]::UtcNow.AddSeconds(25)
  while ([DateTime]::UtcNow -lt $deadline) {
    if ($Server.HasExited) { throw "Ollama exited before readiness on $Port" }
    $listener = Get-OllamaListener $Port
    if ($null -ne $listener) {
      if ($listener -ne $Server.Id) { throw "A different Ollama process owns port $Port" }
      try {
        Assert-OllamaReady $Port
        if ((Get-OllamaListener $Port) -ne $listener) { throw "Listener changed on port $Port" }
        return
      } catch [System.Net.WebException] {
        if ($_.Exception.Response -or $_.Exception.Status -notin @('ConnectFailure','Timeout')) { throw }
      }
    }
    Start-Sleep -Milliseconds 400
  }
  throw "Ollama readiness timed out on $Port"
}

$guard = [Threading.Mutex]::new($false, "Global\RuleBreakerOllama-$($cfg.Port)")
$locked = $false
try {
  try { $locked = $guard.WaitOne([TimeSpan]::FromSeconds(30)) }
  catch [Threading.AbandonedMutexException] { $locked = $true }
  if (!$locked) { throw "Another Ollama launch is in progress on port $($cfg.Port)" }

  $port = $cfg.Port
  $listener = Get-OllamaListener $port
  if ($null -ne $listener) {
    Assert-OllamaReady $port
    if ((Get-OllamaListener $port) -ne $listener) { throw "Listener changed on port $port" }
    "ready existing Ollama on $port"
    exit 0
  }

  $logDir = Join-Path $PSScriptRoot '..\var\logs'
  $log = Join-Path $logDir "ollama-$Role.log"
  $launchFile = Join-Path $logDir "ollama-$Role.pid"
  if (Test-Path -LiteralPath $launchFile -PathType Leaf) {
    $launch = [IO.File]::ReadAllText($launchFile)
    if ($launch -notmatch '^(\d+) (\d+)$') { throw "Invalid Ollama launch record for port $port" }
    $pending = Get-Process -Id ([int]$Matches[1]) -ErrorAction SilentlyContinue
    if ($pending -and $pending.StartTime.ToUniversalTime().Ticks -eq [long]$Matches[2]) {
      Wait-OllamaReady $pending $port
      "ready existing Ollama on $port"
      exit 0
    }
  }

  Assert-LaunchHeadroom
  if (Test-Listening $port) { throw "Port $port acquired a listener during launch checks" }
  [IO.Directory]::CreateDirectory($logDir) | Out-Null
  $server = Start-PinnedOllama $log $launchFile
  Wait-OllamaReady $server $port
  "ready $Role on $port pinned to $($cfg.Uuid)"
} finally {
  if ($locked) { $guard.ReleaseMutex() }
  $guard.Dispose()
}
