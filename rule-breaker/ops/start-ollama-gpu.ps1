# Rule Breaker GPU-pinned Ollama instances
param(
  [Parameter(Mandatory=$true)][ValidateSet('positive','neutral')][string]$Role,
  [ValidateSet(8192,16384,32768)][int]$CtxStage,
  [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$cfg = @{
  positive = @{ Uuid='GPU-3d34d77c-1173-6bc7-a96d-c2d9b7c4e670'; Port=11437; Ctx=8192; BudgetMiB=9500; Overhead=2923429888 }
  neutral  = @{ Uuid='GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586'; Port=11438; Ctx=8192; BudgetMiB=18000; Overhead=6895435776 }
}[$Role]
if (!$PSBoundParameters.ContainsKey('CtxStage')) { $CtxStage = $cfg.Ctx }
if ($DryRun) {
  "dry-run role=$Role port=$($cfg.Port) gpu=$($cfg.Uuid) num_ctx=$CtxStage budgetMiB=$($cfg.BudgetMiB) overhead=$($cfg.Overhead) kv=q8_0 flash=1 parallel=1 maxLoaded=1 vulkan=0 vkVisible=-1"
  exit 0
}

function Test-Listening([int]$Port) {
  $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
  return [bool]($listeners | Where-Object { $_.Port -eq $Port } | Select-Object -First 1)
}

function Assert-OllamaReady([int]$Port) {
  $ps = Invoke-RestMethod "http://127.0.0.1:$Port/api/ps" -TimeoutSec 2
  if ($null -eq $ps -or $null -eq $ps.PSObject.Properties['models'] -or $ps.models -isnot [array]) {
    throw "Ollama /api/ps readiness response on port $Port is missing a models array"
  }
}

if (Test-Listening 11434) {
  $other = Invoke-RestMethod 'http://127.0.0.1:11434/api/ps' -TimeoutSec 3
  if ($null -eq $other -or $null -eq $other.PSObject.Properties['models'] -or $other.models -isnot [array]) {
    throw 'Competing Ollama residency could not be verified'
  }
  $resident = @($other.models | Where-Object { $null -eq $_.size_vram -or $_.size_vram -gt 0 })
  if ($resident.Count -gt 0) {
    $rawUsage = nvidia-smi "--id=$($cfg.Uuid)" '--query-gpu=memory.used' '--format=csv,noheader,nounits'
    $usedMiB = 0
    if ($LASTEXITCODE -ne 0 -or ![int]::TryParse([string]$rawUsage, [ref]$usedMiB) -or $usedMiB -lt 0) {
      throw 'Target GPU headroom could not be verified while port 11434 has resident models'
    }
    if ($usedMiB -ge $cfg.BudgetMiB) { throw "Target GPU is at its VRAM budget while port 11434 has resident models" }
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

if (Test-Listening $cfg.Port) {
  Assert-OllamaReady $cfg.Port
  "ready existing Ollama on $($cfg.Port)"
  exit 0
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
$logDir = Join-Path $PSScriptRoot '..\var\logs'
[IO.Directory]::CreateDirectory($logDir) | Out-Null
$log = Join-Path $logDir "ollama-$Role.log"
$server = Start-Process -PassThru -WindowStyle Hidden -FilePath 'ollama' -ArgumentList 'serve' -RedirectStandardError $log -RedirectStandardOutput "$log.out"

$deadline = [DateTime]::UtcNow.AddSeconds(25)
while ([DateTime]::UtcNow -lt $deadline) {
  if ($server.HasExited) { throw "Ollama exited before readiness on $($cfg.Port)" }
  if (!(Test-Listening $cfg.Port)) { Start-Sleep -Milliseconds 400; continue }
  try {
    Assert-OllamaReady $cfg.Port
    "ready $Role on $($cfg.Port) pinned to $($cfg.Uuid)"
    exit 0
  } catch [System.Net.WebException] {
    if ($_.Exception.Response -or $_.Exception.Status -notin @('ConnectFailure','Timeout')) { throw }
    Start-Sleep -Milliseconds 400
  }
}
throw "Ollama readiness timed out on $($cfg.Port)"
